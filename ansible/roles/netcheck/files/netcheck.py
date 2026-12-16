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
  router_dns   internet fine, router DNS fails      -> FRITZ!Box DNS
  ok

Only changes are logged (one JSON line each) to /var/log/netcheck/events.jsonl
and the journal. `netcheck report [days]` summarises them.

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
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

GATEWAY = os.environ.get("NETCHECK_GATEWAY", "192.168.178.1")
INTERNET = os.environ.get("NETCHECK_INTERNET", "1.1.1.1 8.8.8.8 9.9.9.9").split()
DNS_NAME = os.environ.get("NETCHECK_DNS_NAME", "www.google.com")
INTERVAL = float(os.environ.get("NETCHECK_INTERVAL", "10"))
LOG_DIR = os.environ.get("LOGS_DIRECTORY", "/var/log/netcheck")
EVENTS = os.path.join(LOG_DIR, "events.jsonl")

UPNP = f"http://{GATEWAY}:49000/igdupnp/control/"
WANCOMMON = ("WANCommonIFC1", "urn:schemas-upnp-org:service:WANCommonInterfaceConfig:1")
WANIP = ("WANIPConn1", "urn:schemas-upnp-org:service:WANIPConnection:1")

CAUSE_TEXT = {
    "lan": "router/LAN: FRITZ!Box not answering",
    "dsl_down": "Telekom: DSL line not synced",
    "ppp_down": "Telekom: DSL synced but no PPP session",
    "isp_down": "Telekom: first hop after the router dead",
    "upstream": "Telekom/upstream: first hop ok, internet unreachable",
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
    if not r["dns_router"] and r["dns_direct"]:
        return "router_dns"
    return "ok"


def log(event):
    line = json.dumps(event, ensure_ascii=False)
    print(line, flush=True)
    os.makedirs(LOG_DIR, exist_ok=True)
    with open(EVENTS, "a") as fh:
        fh.write(line + "\n")


def run():
    pool = ThreadPoolExecutor(max_workers=8)
    state, since, prev_fritz, prev_upnp_ok = None, now(), {}, True
    log({"t": now().isoformat(timespec="seconds"), "event": "start",
         "gateway": GATEWAY, "internet": INTERNET, "interval_s": INTERVAL})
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
            log({"t": ts.isoformat(timespec="seconds"), "event": "ppp_reconnect",
                 "uptime_before": prev_fritz["ppp_uptime"], "uptime_now": f["ppp_uptime"],
                 "ppp_error": f.get("ppp_error")})
        if f.get("dsl") == "Up" and prev_fritz.get("dsl") == "Up" and \
                (f["down_kbit"], f["up_kbit"]) != (prev_fritz["down_kbit"], prev_fritz["up_kbit"]):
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
            ev = {"t": ts.isoformat(timespec="seconds"), "event": "state", "state": cause,
                  "text": CAUSE_TEXT[cause], "prev": state,
                  "prev_duration_s": round((ts - since).total_seconds()), "probe": r}
            if cause in ("isp_down", "upstream"):
                ev["mtr"] = snapshot()
            if state is not None or cause != "ok":
                log(ev)
            state, since = cause, ts

        time.sleep(max(0.0, INTERVAL - (time.monotonic() - t0)))


def report(days=7):
    cutoff = now() - timedelta(days=days)
    rows, other = [], []
    try:
        lines = open(EVENTS).read().splitlines()
    except FileNotFoundError:
        sys.exit(f"no log yet at {EVENTS}")
    for ln in lines:
        e = json.loads(ln)
        t = datetime.fromisoformat(e["t"])
        if t < cutoff:
            continue
        if e["event"] == "state" and e["prev"] not in (None, "ok"):
            rows.append((t - timedelta(seconds=e["prev_duration_s"]), e["prev"], e["prev_duration_s"]))
        elif e["event"] not in ("state",):
            other.append((t, e["event"], {k: v for k, v in e.items() if k not in ("t", "event")}))
    print(f"Outages in the last {days} day(s) (from {EVENTS}):\n")
    total = {}
    for start, cause, dur in rows:
        total.setdefault(cause, [0, 0])
        total[cause][0] += 1
        total[cause][1] += dur
        print(f"  {start:%Y-%m-%d %H:%M:%S}  {dur:>6}s  {cause:<11} {CAUSE_TEXT[cause]}")
    if not rows:
        print("  none")
    print("\nBy cause:")
    for cause, (n, s) in sorted(total.items(), key=lambda x: -x[1][1]):
        print(f"  {cause:<11} {n:>4}x  {s:>7}s total  {CAUSE_TEXT[cause]}")
    if other:
        print("\nOther events:")
        for t, ev, d in other:
            print(f"  {t:%Y-%m-%d %H:%M:%S}  {ev:<22} {json.dumps(d, ensure_ascii=False)}")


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
