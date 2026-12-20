#!/usr/bin/env python3
"""Internet outage logger: was it our router/LAN or Telekom?

Every INTERVAL seconds it checks, in parallel:
  gw      ping the FRITZ!Box (192.168.178.1)
  fritz   ask the FRITZ!Box over UPnP: DSL sync up? PPP session connected?
          PPP uptime (drops = reconnect), sync rates (change = DSL resync)
  isp     TTL-2 ping: does Telekom's first router (BNG) answer?
  inet    ping 1.1.1.1 / 8.8.8.8 / 9.9.9.9 (up if any answers)
  dns     DNS query via the FRITZ!Box and directly via 1.1.1.1

and puts the round into one bucket (first match wins):
  lan          FRITZ!Box doesn't answer ping (router hung/rebooting,
               or the switch/cable between neonode3 and the router)
  dsl_down     router fine, DSL not synced         -> Telekom line (or modem)
  ppp_down     DSL synced, no PPP session          -> Telekom login/BNG
  isp_down     PPP up, Telekom's first hop dead     -> Telekom access network
  upstream     first hop fine, internet unreachable -> Telekom backbone/peering
  dns_down     internet pings fine, no DNS server answers
  router_dns   internet fine, router DNS fails      -> FRITZ!Box DNS
  ok

Only changes are logged (one JSON line each) to /var/log/netcheck/events.jsonl
and the journal. `netcheck report [days]` summarises them.
With NETCHECK_METRICS_PORT set, the latest round is served as Prometheus
metrics on http://<host>:<port>/metrics.

Needs: python3 (stdlib only), ping, mtr (optional, for snapshots).
FRITZ!Box: Heimnetz > Netzwerk > Netzwerkeinstellungen >
"Statusinformationen über UPnP übertragen" must be on.
"""
import json
import os
import random
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

GATEWAY = os.environ.get("NETCHECK_GATEWAY", "192.168.178.1")
INTERNET = os.environ.get("NETCHECK_INTERNET", "1.1.1.1 8.8.8.8 9.9.9.9").split()
DNS_NAME = os.environ.get("NETCHECK_DNS_NAME", "www.google.com")
INTERVAL = float(os.environ.get("NETCHECK_INTERVAL", "10"))
LOG_DIR = os.environ.get("LOGS_DIRECTORY", "/var/log/netcheck")
EVENTS = os.path.join(LOG_DIR, "events.jsonl")
METRICS_PORT = int(os.environ.get("NETCHECK_METRICS_PORT", "0"))

UPNP = f"http://{GATEWAY}:49000/igdupnp/control/"
WANCOMMON = ("WANCommonIFC1", "urn:schemas-upnp-org:service:WANCommonInterfaceConfig:1")
WANIP = ("WANIPConn1", "urn:schemas-upnp-org:service:WANIPConnection:1")

CAUSE_TEXT = {
    "lan": "router/LAN: FRITZ!Box not answering",
    "dsl_down": "Telekom: DSL line not synced",
    "ppp_down": "Telekom: DSL synced but no PPP session",
    "isp_down": "Telekom: first hop after the router dead",
    "upstream": "Telekom/upstream: first hop ok, internet unreachable",
    "dns_down": "DNS: neither the FRITZ!Box nor 1.1.1.1 answers (pings ok)",
    "router_dns": "router: FRITZ!Box DNS failing (internet ok)",
    "ok": "all good",
}


def now():
    return datetime.now(timezone.utc).astimezone()


def ping(host, tries=2, timeout=1):
    for _ in range(tries):
        r = subprocess.run(["ping", "-n", "-c1", f"-W{timeout}", host],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        if r.returncode == 0:
            m = re.search(r"time=([\d.]+)", r.stdout)
            return float(m.group(1)) if m else 0.0
    return None


def upnp(service, action, timeout=3):
    path, urn = service
    body = ('<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
            f'<u:{action} xmlns:u="{urn}"/></s:Body></s:Envelope>').encode()
    req = urllib.request.Request(UPNP + path, data=body, headers={
        "Content-Type": 'text/xml; charset="utf-8"', "SOAPAction": f"{urn}#{action}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        xml = r.read().decode(errors="replace")
    return dict(re.findall(r"<New(\w+)>([^<]*)</New\1>", xml))


def fritz_status():
    try:
        link = upnp(WANCOMMON, "GetCommonLinkProperties")
        conn = upnp(WANIP, "GetStatusInfo")
        return {
            "dsl": link.get("PhysicalLinkStatus"),
            "down_kbit": int(link.get("Layer1DownstreamMaxBitRate", 0)) // 1000,
            "up_kbit": int(link.get("Layer1UpstreamMaxBitRate", 0)) // 1000,
            "ppp": conn.get("ConnectionStatus"),
            "ppp_uptime": int(conn.get("Uptime", 0)),
            "ppp_error": conn.get("LastConnectionError"),
        }
    except Exception as e:  # router busy/hung, or UPnP status disabled
        return {"error": type(e).__name__}


def dns_query(server, name=DNS_NAME, timeout=2):
    qid = random.randint(0, 0xFFFF)
    pkt = struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0)
    pkt += b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\0"
    pkt += struct.pack(">HH", 1, 1)
    for _ in range(2):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(timeout)
            try:
                s.sendto(pkt, (server, 53))
                data = s.recv(512)
            except OSError:
                continue
            if len(data) >= 12:
                rid, flags, _, ancount = struct.unpack(">HHHH", data[:8])
                if rid == qid and flags & 0xF == 0 and ancount > 0:
                    return True
    return False


def isp_hop(tries=2):
    """Ping 1.1.1.1 with TTL 2: the packet dies at Telekom's first router (BNG),
    which answers "Time to live exceeded". Telekom's routers drop normal pings,
    so this is the only way to see if the first hop past our line is alive.
    Returns the answering router's IP, or None."""
    for _ in range(tries):
        out = subprocess.run(["ping", "-n", "-c1", "-W1", "-t2", INTERNET[0]],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True).stdout
        m = re.search(r"From (\d+\.\d+\.\d+\.\d+).*Time to live exceeded", out)
        if m and m.group(1) != GATEWAY:
            return m.group(1)
    return None


def snapshot():
    try:
        return subprocess.run(["mtr", "-n", "-r", "-c", "3", INTERNET[0]], capture_output=True,
                              text=True, timeout=30).stdout
    except Exception as e:
        return f"mtr failed: {e}"


def classify(r):
    f = r["fritz"]
    inet_ok = any(v is not None for v in r["inet"].values())
    if r["gw"] is None:
        return "lan"
    if f.get("dsl") and f["dsl"] != "Up":
        return "dsl_down"
    if f.get("ppp") and f["ppp"] != "Connected":
        return "ppp_down"
    if not inet_ok:
        if r["isp"] is None:
            return "isp_down"
        return "upstream"
    if not r["dns_router"] and not r["dns_direct"]:
        return "dns_down"
    if not r["dns_router"]:
        return "router_dns"
    return "ok"


_log_lock = threading.Lock()


def log(event):
    line = json.dumps(event, ensure_ascii=False)
    with _log_lock:
        print(line, flush=True)
        os.makedirs(LOG_DIR, exist_ok=True)
        with open(EVENTS, "a") as fh:
            fh.write(line + "\n")


def mtr_event(state, state_t):
    log({"t": now().isoformat(timespec="seconds"), "event": "mtr",
         "for_state": state, "state_t": state_t, "mtr": snapshot()})


# --- Prometheus metrics (latest round, rendered once per round) ---

_metrics = {"body": b""}


def render_metrics(r, state, since, ts, counts, changes):
    out = []

    def metric(name, typ, help_text, samples):
        out.append(f"# HELP netcheck_{name} {help_text}")
        out.append(f"# TYPE netcheck_{name} {typ}")
        for labels, value in samples:
            lab = ",".join(f'{k}="{v}"' for k, v in labels.items())
            out.append(f"netcheck_{name}{{{lab}}} {value}" if lab else f"netcheck_{name} {value}")

    metric("state", "gauge", "1 for the current classification, 0 for the others.",
           [({"state": s}, int(s == state)) for s in CAUSE_TEXT])
    metric("state_since_timestamp_seconds", "gauge", "When the current state began.",
           [({}, since.timestamp())])
    metric("last_round_timestamp_seconds", "gauge", "When the last probe round finished.",
           [({}, ts.timestamp())])
    probes = [({"probe": "gw", "target": GATEWAY}, r["gw"] is not None),
              ({"probe": "isp", "target": "ttl2"}, r["isp"] is not None),
              ({"probe": "dns", "target": GATEWAY}, r["dns_router"]),
              ({"probe": "dns", "target": INTERNET[0]}, r["dns_direct"]),
              ({"probe": "fritz_upnp", "target": GATEWAY}, "error" not in r["fritz"])]
    probes += [({"probe": "inet", "target": h}, v is not None) for h, v in r["inet"].items()]
    metric("probe_success", "gauge", "1 if the probe answered in the last round.",
           [(lab, int(ok)) for lab, ok in probes])
    rtts = [({"target": GATEWAY}, r["gw"])] + [({"target": h}, v) for h, v in r["inet"].items()]
    metric("ping_rtt_seconds", "gauge", "Ping round-trip time (only targets that answered).",
           [(lab, v / 1000) for lab, v in rtts if v is not None])
    f = r["fritz"]
    if "error" not in f:
        metric("fritz_dsl_up", "gauge", "1 if the FRITZ!Box reports DSL sync.",
               [({}, int(f.get("dsl") == "Up"))])
        metric("fritz_ppp_connected", "gauge", "1 if the PPP session is connected.",
               [({}, int(f.get("ppp") == "Connected"))])
        metric("fritz_ppp_uptime_seconds", "gauge", "PPP session uptime.", [({}, f["ppp_uptime"])])
        metric("fritz_dsl_rate_kbps", "gauge", "DSL sync rate.",
               [({"direction": "down"}, f["down_kbit"]), ({"direction": "up"}, f["up_kbit"])])
    metric("events_total", "counter", "FRITZ!Box events seen since netcheck started.",
           [({"event": k}, v) for k, v in counts.items()])
    metric("state_changes_total", "counter", "Changes into each state since netcheck started.",
           [({"state": s}, v) for s, v in changes.items()])
    _metrics["body"] = ("\n".join(out) + "\n").encode()


class _MetricsHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/metrics":
            self.send_error(404)
            return
        body = _metrics["body"]
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def serve_metrics():
    if not METRICS_PORT:
        return
    try:
        srv = ThreadingHTTPServer(("", METRICS_PORT), _MetricsHandler)
    except OSError as e:  # keep logging outages even without metrics
        log({"t": now().isoformat(timespec="seconds"), "event": "metrics_failed",
             "port": METRICS_PORT, "error": str(e)})
        return
    threading.Thread(target=srv.serve_forever, daemon=True).start()


def run():
    pool = ThreadPoolExecutor(max_workers=8)
    # Own worker: mtr takes up to 30 s and must not stall the probe rounds.
    mtr_pool, mtr_fut = ThreadPoolExecutor(max_workers=1), None
    state, since, prev_fritz, prev_upnp_ok = None, now(), {}, True
    counts = {"ppp_reconnect": 0, "dsl_rate_change": 0}
    changes = {s: 0 for s in CAUSE_TEXT}
    log({"t": now().isoformat(timespec="seconds"), "event": "start",
         "gateway": GATEWAY, "internet": INTERNET, "interval_s": INTERVAL})
    serve_metrics()
    while True:
        t0 = time.monotonic()
        fut = {
            "gw": pool.submit(ping, GATEWAY),
            "fritz": pool.submit(fritz_status),
            "isp": pool.submit(isp_hop),
            "dns_router": pool.submit(dns_query, GATEWAY),
            "dns_direct": pool.submit(dns_query, INTERNET[0]),
            **{f"inet:{h}": pool.submit(ping, h) for h in INTERNET},
        }
        res = {k: v.result() for k, v in fut.items()}
        r = {"gw": res["gw"], "fritz": res["fritz"], "isp": res["isp"],
             "dns_router": res["dns_router"], "dns_direct": res["dns_direct"],
             "inet": {h: res[f"inet:{h}"] for h in INTERNET}}
        cause, ts = classify(r), now()

        f = r["fritz"]
        # Events the FRITZ!Box reports even if we missed the outage itself.
        if "ppp_uptime" in f and "ppp_uptime" in prev_fritz and f["ppp_uptime"] < prev_fritz["ppp_uptime"]:
            counts["ppp_reconnect"] += 1
            log({"t": ts.isoformat(timespec="seconds"), "event": "ppp_reconnect",
                 "uptime_before": prev_fritz["ppp_uptime"], "uptime_now": f["ppp_uptime"],
                 "ppp_error": f.get("ppp_error")})
        if f.get("dsl") == "Up" and prev_fritz.get("dsl") == "Up" and \
                (f["down_kbit"], f["up_kbit"]) != (prev_fritz["down_kbit"], prev_fritz["up_kbit"]):
            counts["dsl_rate_change"] += 1
            log({"t": ts.isoformat(timespec="seconds"), "event": "dsl_rate_change",
                 "before": [prev_fritz["down_kbit"], prev_fritz["up_kbit"]],
                 "now": [f["down_kbit"], f["up_kbit"]]})
        # UPnP status lost/back while the router still pings (router busy, UPnP
        # switched off, or a different router). Logged once per change.
        upnp_ok = "error" not in f
        if r["gw"] is not None and upnp_ok != prev_upnp_ok:
            log({"t": ts.isoformat(timespec="seconds"),
                 "event": "fritz_upnp_back" if upnp_ok else "fritz_upnp_unreachable",
                 **({} if upnp_ok else {"error": f["error"]})})
            prev_upnp_ok = upnp_ok
        if upnp_ok:
            prev_fritz = f

        if cause != state:
            t_iso = ts.isoformat(timespec="seconds")
            log({"t": t_iso, "event": "state", "state": cause,
                 "text": CAUSE_TEXT[cause], "prev": state,
                 "prev_duration_s": round((ts - since).total_seconds()), "probe": r})
            if cause in ("isp_down", "upstream") and (mtr_fut is None or mtr_fut.done()):
                mtr_fut = mtr_pool.submit(mtr_event, cause, t_iso)
            if state is not None:
                changes[cause] += 1
            state, since = cause, ts

        render_metrics(r, state, since, ts, counts, changes)
        time.sleep(max(0.0, INTERVAL - (time.monotonic() - t0)))


# --- Report ---

def read_events():
    try:
        fh = open(EVENTS)
    except FileNotFoundError:
        sys.exit(f"no log yet at {EVENTS}")
    events, bad = [], 0
    with fh:
        for ln in fh:
            try:
                e = json.loads(ln)
                e["_t"] = datetime.fromisoformat(e["t"])
            except (ValueError, KeyError, TypeError):  # e.g. a line cut off by a crash
                bad += 1
                continue
            events.append(e)
    return events, bad


def outages(events, end):
    """(start, end, cause, how) per non-ok state. how: closed / restart / ongoing.
    restart = netcheck (or the node) restarted mid-outage, so the real end is unknown."""
    out, cur = [], None
    for e in events:
        if e["event"] == "start":
            if cur:
                out.append((cur[0], e["_t"], cur[1], "restart"))
            cur = None
        elif e["event"] == "state":
            if cur:
                out.append((cur[0], e["_t"], cur[1], "closed"))
            cur = (e["_t"], e["state"]) if e["state"] != "ok" else None
    if cur:
        out.append((cur[0], end, cur[1], "ongoing"))
    return out


def report(days=7):
    end = now()
    cutoff = end - timedelta(days=days)
    events, bad = read_events()
    print(f"Outages in the last {days} day(s) (from {EVENTS}):\n")
    total = {}
    rows = [o for o in outages(events, end) if o[1] > cutoff]
    for start, stop, cause, how in rows:
        shown = max(start, cutoff)
        dur = round((stop - shown).total_seconds())
        total.setdefault(cause, [0, 0])
        total[cause][0] += 1
        total[cause][1] += dur
        notes = []
        if start < cutoff:
            notes.append(f"began {start:%Y-%m-%d %H:%M:%S}")
        if how == "ongoing":
            notes.append("ONGOING")
        elif how == "restart":
            notes.append("end unknown: netcheck restarted")
        note = f"  ({', '.join(notes)})" if notes else ""
        bound = "<=" if how == "restart" else "  "
        print(f"  {shown:%Y-%m-%d %H:%M:%S}  {bound}{dur:>6}s  {cause:<11} "
              f"{CAUSE_TEXT.get(cause, cause)}{note}")
    if not rows:
        print("  none")
    print("\nBy cause:")
    for cause, (n, s) in sorted(total.items(), key=lambda x: -x[1][1]):
        print(f"  {cause:<11} {n:>4}x  {s:>7}s total  {CAUSE_TEXT.get(cause, cause)}")
    other = [e for e in events if e["_t"] >= cutoff and e["event"] != "state"]
    if other:
        print("\nOther events:")
        for e in other:
            if e["event"] == "mtr":
                d = {"for_state": e.get("for_state")}
            elif e["event"] == "start":
                d = {}
            else:
                d = {k: v for k, v in e.items() if k not in ("t", "_t", "event")}
            print(f"  {e['_t']:%Y-%m-%d %H:%M:%S}  {e['event']:<22} {json.dumps(d, ensure_ascii=False)}")
    if bad:
        print(f"\n(skipped {bad} unreadable line(s) in {EVENTS})")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "report":
        report(int(sys.argv[2]) if len(sys.argv) > 2 else 7)
    elif len(sys.argv) > 1 and sys.argv[1] == "once":
        r = {"gw": ping(GATEWAY), "fritz": fritz_status(),
             "isp": isp_hop(), "dns_router": dns_query(GATEWAY),
             "dns_direct": dns_query(INTERNET[0]), "inet": {h: ping(h) for h in INTERNET}}
        print(json.dumps(r, indent=2), "\n->", classify(r), "-", CAUSE_TEXT[classify(r)])
    else:
        run()
