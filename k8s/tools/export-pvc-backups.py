#!/usr/bin/env python3
"""Export registered Kubernetes PVCs (and an etcd snapshot) into restore-ready
files on the PC.

Per PVC: a consistent copy is built in the pod's /tmp, briefly staged on the
PVC and downloaded from the owning node over SSH (SHA-256 checked). Targets
are independent: one failing target doesn't stop the others. The result is
written to <output>/summary.json; exit 0 = everything covered and exported,
3 = some exported but incomplete, 1 = nothing usable.
"""

from __future__ import annotations

import argparse
import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
from typing import Any


SUPPORTED_PROFILES = {"files", "sqlite-better-sqlite3"}
STAGE_DIR_NAME = ".home-cluster-backup-staging"
STALE_MINUTES = 360
ETCD_SNAPSHOT_DIR = "/var/lib/rancher/k3s/server/db/snapshots"
ETCD_MAX_AGE_HOURS = 13
CACHE_DIR = Path.home() / ".cache" / "home-cluster-backup"
SSH_USER = os.environ.get("HOME_CLUSTER_SSH_USER", "neo")

KUBECTL: list[str] = ["kubectl"]
_node_ips: dict[str, str] = {}


def run(
    command: list[str],
    *,
    capture: bool = False,
    check: bool = True,
    timeout: int = 600,
) -> subprocess.CompletedProcess[str]:
    print(f"+ {shlex.join(command)}", flush=True)
    return subprocess.run(
        command, check=check, text=True, capture_output=capture, timeout=timeout
    )


def kubectl_json(arguments: list[str]) -> dict[str, Any]:
    result = run([*KUBECTL, "--request-timeout=30s", *arguments, "-o", "json"], capture=True)
    return json.loads(result.stdout)


def cluster_uid(extra: list[str]) -> str | None:
    probe = [*KUBECTL, *extra, "--request-timeout=8s", "get", "namespace", "kube-system",
             "-o", "jsonpath={.metadata.uid}"]
    print(f"+ {shlex.join(probe)}", flush=True)
    try:
        result = subprocess.run(probe, text=True, capture_output=True, timeout=20)
    except subprocess.TimeoutExpired:
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def select_api_server(cluster: dict[str, Any]) -> None:
    """Use the context's server if it answers, else a cached voter; always
    check the cluster identity before anything reads or writes data."""
    KUBECTL.extend(["--context", cluster["context"]])
    expected = cluster["kubeSystemUid"]
    configured = os.environ.get("HOME_CLUSTER_API_SERVERS")
    cache = CACHE_DIR / "api-servers.json"
    fallbacks = (
        configured.split(",") if configured
        else json.loads(cache.read_text()) if cache.is_file()
        else []
    )
    for extra in [[], *([f"--server={s.strip()}"] for s in fallbacks)]:
        uid = cluster_uid(extra)
        if uid is None:
            continue
        if uid != expected:
            raise RuntimeError(f"Wrong cluster: kube-system uid {uid}, expected {expected}")
        if extra:
            print(f"context API server unreachable; using {extra[0]}", flush=True)
        KUBECTL.extend(extra)
        remember_api_servers(cache)
        return
    raise RuntimeError("No API server of the expected cluster is reachable")


def remember_api_servers(cache: Path) -> None:
    nodes = kubectl_json(["get", "nodes", "-l", "node-role.kubernetes.io/etcd=true"])
    servers = []
    for node in nodes["items"]:
        for address in node["status"]["addresses"]:
            if address["type"] == "InternalIP":
                servers.append(f"https://{address['address']}:6443")
    if servers:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(servers))


def node_ip(node: str) -> str:
    if node not in _node_ips:
        addresses = kubectl_json(["get", "node", node])["status"]["addresses"]
        internal = [a["address"] for a in addresses if a["type"] == "InternalIP"]
        if not internal:
            raise RuntimeError(f"Node {node} has no InternalIP")
        _node_ips[node] = internal[0]
    return _node_ips[node]


def ssh_base(ssh_client: str, node: str) -> list[str]:
    return [
        ssh_client, "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=4",
        "-o", f"HostKeyAlias={node}", "-l", SSH_USER, node_ip(node),
    ]


def ssh_capture(ssh_client: str, node: str, remote_command: str, timeout: int = 120) -> str:
    return run([*ssh_base(ssh_client, node), remote_command], capture=True, timeout=timeout).stdout


def target_key(target: dict[str, Any]) -> str:
    return f"{target['namespace']}/{target['pvc']}"


def archive_name(target: dict[str, Any]) -> str:
    # Namespaces and PVC names never contain "_", so this can't collide.
    return f"{target['namespace']}_{target['pvc']}.tar.gz"


def safe_archive_path(value: str) -> PurePosixPath:
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise ValueError(f"Unsafe archive path: {value!r}")
    return path


def validate_target(target: dict[str, Any]) -> None:
    key = target_key(target)
    for field in ("namespace", "pvc"):
        if not re.fullmatch(r"[a-z0-9]([a-z0-9.-]*[a-z0-9])?", target.get(field, "")):
            raise ValueError(f"{key}: invalid {field}")
    if target.get("profile") not in SUPPORTED_PROFILES:
        raise ValueError(f"{key}: unsupported profile {target.get('profile')!r}")
    if not target.get("podSelector"):
        raise ValueError(f"{key}: podSelector is required")
    if not target.get("mounts"):
        raise ValueError(f"{key}: at least one mount is required")

    sources = []
    for mount in target["mounts"]:
        if not PurePosixPath(mount["source"]).is_absolute():
            raise ValueError(f"{key}: mount source must be absolute")
        safe_archive_path(mount["archive"])
        sources.append(PurePosixPath(mount["source"]))
    archives = [mount["archive"] for mount in target["mounts"]]
    if len(archives) != len(set(archives)):
        raise ValueError(f"{key}: duplicate mount archive names")

    databases = target.get("databases", [])
    if target["profile"] == "sqlite-better-sqlite3" and not databases:
        raise ValueError(f"{key}: the SQLite profile requires a database")
    if target["profile"] == "files" and databases:
        raise ValueError(f"{key}: the files profile cannot declare databases")
    for database in databases:
        source = PurePosixPath(database["source"])
        if not source.is_absolute():
            raise ValueError(f"{key}: database source must be absolute")
        if not any(source.is_relative_to(s) for s in sources):
            raise ValueError(f"{key}: database {source} is not inside a mount")
        safe_archive_path(database["archive"])


def validate_registry(config: dict[str, Any]) -> list[dict[str, Any]]:
    if config.get("version") != 1:
        raise ValueError("Unsupported backup registry version")
    cluster = config.get("cluster", {})
    if not cluster.get("context") or not cluster.get("kubeSystemUid"):
        raise ValueError("Registry needs cluster.context and cluster.kubeSystemUid")
    targets = config.get("targets", [])
    for target in targets:
        validate_target(target)
    keys = [target_key(t) for t in targets]
    names = [archive_name(t) for t in targets]
    if len(keys) != len(set(keys)) or len(names) != len(set(names)):
        raise ValueError("The backup registry contains a duplicate PVC")
    return targets


def check_coverage(config: dict[str, Any], targets: list[dict[str, Any]]) -> tuple[list[str], set[str]]:
    """Return (unregistered PVCs, registered keys that exist)."""
    pvc_list = kubectl_json(["get", "pvc", "--all-namespaces"])
    existing = {f"{p['metadata']['namespace']}/{p['metadata']['name']}" for p in pvc_list["items"]}
    registered = {target_key(t) for t in targets}
    ignored = set(config.get("ignoredPvcs", []))
    return sorted(existing - registered - ignored), existing & registered


def find_pod(target: dict[str, Any]) -> dict[str, Any]:
    pod_list = kubectl_json(["-n", target["namespace"], "get", "pods", "-l", target["podSelector"]])
    ready = []
    for pod in pod_list["items"]:
        if pod["metadata"].get("deletionTimestamp"):
            continue
        conditions = {c["type"]: c["status"] for c in pod.get("status", {}).get("conditions", [])}
        if pod.get("status", {}).get("phase") == "Running" and conditions.get("Ready") == "True":
            ready.append(pod)
    if len(ready) != 1:
        raise RuntimeError(
            f"expected exactly one ready pod for selector {target['podSelector']!r}, found {len(ready)}"
        )
    return ready[0]


def resolve_storage(target: dict[str, Any], pod: dict[str, Any]) -> dict[str, str]:
    """Check that every configured mount is this PVC in one container and
    return container, node and the staging paths (pod side and host side)."""
    pvc_name = target["pvc"]
    pvc = kubectl_json(["-n", target["namespace"], "get", "pvc", pvc_name])
    pv_name = pvc.get("spec", {}).get("volumeName")
    if not pv_name:
        raise RuntimeError("PVC is not bound to a PV")
    pv_spec = kubectl_json(["get", "pv", pv_name]).get("spec", {})
    volume_root = pv_spec.get("local", {}).get("path") or pv_spec.get("hostPath", {}).get("path")
    if not volume_root or not PurePosixPath(volume_root).is_absolute():
        raise RuntimeError(f"PV {pv_name} is not a supported local filesystem volume")

    node = pod.get("spec", {}).get("nodeName", "")
    if not re.fullmatch(r"[a-zA-Z0-9.-]+", node):
        raise RuntimeError("unsafe or missing node name")

    claim_volumes = {
        v["name"] for v in pod["spec"].get("volumes", [])
        if v.get("persistentVolumeClaim", {}).get("claimName") == pvc_name
    }
    found: dict[str, tuple[str, str]] = {}
    for mount in target["mounts"]:
        source = mount["source"].rstrip("/") or "/"
        hits = [
            (c["name"], vm)
            for c in pod["spec"].get("containers", [])
            for vm in c.get("volumeMounts", [])
            if vm.get("name") in claim_volumes and vm.get("mountPath", "").rstrip("/") == source
        ]
        if len(hits) != 1:
            raise RuntimeError(f"mount {source}: expected one container mount of the PVC, found {len(hits)}")
        container, vm = hits[0]
        if vm.get("subPathExpr"):
            raise RuntimeError("subPathExpr is not supported")
        sub_path = PurePosixPath(vm.get("subPath", "."))
        if sub_path.is_absolute() or ".." in sub_path.parts:
            raise RuntimeError("unsafe volume subPath")
        found[source] = (container, str(sub_path))
    containers = {c for c, _ in found.values()}
    if len(containers) != 1:
        raise RuntimeError(f"mounts are spread over containers {sorted(containers)}")

    first = target["mounts"][0]["source"].rstrip("/") or "/"
    return {
        "container": containers.pop(),
        "node": node,
        "pod_stage_dir": str(PurePosixPath(first) / STAGE_DIR_NAME),
        "host_stage_dir": str(PurePosixPath(volume_root) / found[first][1] / STAGE_DIR_NAME),
    }


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def download_over_ssh(ssh_client: str, node: str, remote_path: str, destination: Path) -> str:
    remote_digest = ssh_capture(ssh_client, node, f"sudo sha256sum -- {shlex.quote(remote_path)}").split()[0]
    if not re.fullmatch(r"[0-9a-f]{64}", remote_digest):
        raise RuntimeError(f"Invalid remote SHA-256 for {remote_path}")
    command = [*ssh_base(ssh_client, node), f"sudo cat -- {shlex.quote(remote_path)}"]
    print(f"+ {shlex.join(command[:-1])} 'sudo cat -- <file>'", flush=True)
    with destination.open("wb") as output:
        result = subprocess.run(command, stdout=output, stderr=subprocess.PIPE, timeout=1800)
    if result.returncode != 0:
        message = result.stderr.decode(errors="replace").strip()
        raise RuntimeError(f"SSH download failed with exit {result.returncode}: {message}")
    local_digest = sha256_file(destination)
    if local_digest != remote_digest:
        raise RuntimeError(f"SHA-256 mismatch after SSH download: remote {remote_digest}, local {local_digest}")
    print(f"verified SSH transfer SHA-256: {local_digest}", flush=True)
    return local_digest


class Pod:
    def __init__(self, namespace: str, name: str, container: str) -> None:
        self.prefix = [*KUBECTL, "-n", namespace, "exec", name, "-c", container, "--"]

    def sh(self, command: str, *, check: bool = True, timeout: int = 600) -> subprocess.CompletedProcess[str]:
        return run([*self.prefix, "sh", "-ceu", command], check=check, timeout=timeout)

    def exec(self, *argv: str, timeout: int = 900) -> None:
        run([*self.prefix, *argv], timeout=timeout)


def export_target(
    target: dict[str, Any],
    output_directory: Path,
    sqlite_helper: Path,
    ssh_client: str,
    run_id: str,
    warnings: list[str],
) -> dict[str, Any]:
    key = target_key(target)
    pod_object = find_pod(target)
    storage = resolve_storage(target, pod_object)
    pod_name = pod_object["metadata"]["name"]
    pod = Pod(target["namespace"], pod_name, storage["container"])
    q = shlex.quote

    tag = f"hcb-{run_id}-{archive_name(target).removesuffix('.tar.gz')}"
    work = f"/tmp/{tag}"
    archive = f"/tmp/{tag}.tar.gz"
    helper = f"/tmp/{tag}-sqlite.mjs"
    stage_dir = storage["pod_stage_dir"]
    stage_file = f"{stage_dir}/{tag}.tar.gz"
    host_stage_file = f"{storage['host_stage_dir']}/{tag}.tar.gz"
    local_archive = output_directory / archive_name(target)
    partial = local_archive.with_name(local_archive.name + ".partial")
    partial.unlink(missing_ok=True)

    # Leftovers of crashed runs older than STALE_MINUTES; never touches a
    # parallel run's fresh files.
    pod.sh(
        f"find /tmp -maxdepth 1 -name 'hcb-*' -mmin +{STALE_MINUTES} -exec rm -rf {{}} +; "
        f"if [ -d {q(stage_dir)} ]; then find {q(stage_dir)} -type f -mmin +{STALE_MINUTES} -delete; fi; "
        f"mkdir -p {q(work)} {q(stage_dir)}"
    )
    try:
        for mount in target["mounts"]:
            source = mount["source"].rstrip("/")
            destination = str(PurePosixPath(work) / safe_archive_path(mount["archive"]))
            pod.sh(
                f"mkdir -p {q(destination)} && cp -a {q(source + '/.')} {q(destination + '/')} && "
                f"rm -rf {q(destination + '/' + STAGE_DIR_NAME)}"
            )

        if target["profile"] == "sqlite-better-sqlite3":
            run([*KUBECTL, "-n", target["namespace"], "cp", "-c", storage["container"],
                 str(sqlite_helper), f"{pod_name}:{helper}"], timeout=120)
            for database in target["databases"]:
                destination = str(PurePosixPath(work) / safe_archive_path(database["archive"]))
                pod.sh(
                    f"mkdir -p {q(str(PurePosixPath(destination).parent))} && "
                    f"rm -f {q(destination)} {q(destination + '-wal')} {q(destination + '-shm')}"
                )
                pod.exec("node", helper, database["source"], destination)

        pod.exec("tar", "-C", work, "-czf", archive, ".")
        pod.sh(f"cp {q(archive)} {q(stage_file + '.partial')} && mv {q(stage_file + '.partial')} {q(stage_file)} && sync")
        digest = download_over_ssh(ssh_client, storage["node"], host_stage_file, partial)

        with tarfile.open(partial, "r:gz") as tar:
            files = {m.name.removeprefix("./") for m in tar.getmembers() if m.isfile()}
        if not files:
            raise RuntimeError("archive contains no files")
        for mount in target["mounts"]:
            prefix = str(safe_archive_path(mount["archive"])) + "/"
            if not any(name.startswith(prefix) for name in files):
                warnings.append(f"{key}: mount {mount['source']} is empty in the archive")
        for database in target.get("databases", []):
            expected = str(safe_archive_path(database["archive"]))
            if expected not in files:
                raise RuntimeError(f"archive is missing {expected}")
            if expected + "-wal" in files or expected + "-shm" in files:
                raise RuntimeError("archive contains live SQLite sidecar files")
        if any(STAGE_DIR_NAME in name for name in files):
            raise RuntimeError("archive contains backup staging files")

        os.replace(partial, local_archive)
        size = local_archive.stat().st_size
        print(f"exported: {key} -> {local_archive} ({size} bytes)", flush=True)
        return {"key": key, "file": local_archive.name, "bytes": size, "sha256": digest}
    finally:
        cleanup = pod.sh(
            f"rm -rf {q(work)} {q(archive)} {q(helper)} {q(stage_file)} {q(stage_file + '.partial')}; "
            f"rmdir {q(stage_dir)} 2>/dev/null || true",
            check=False, timeout=120,
        )
        if cleanup.returncode != 0:
            warnings.append(f"{key}: pod cleanup failed (exit {cleanup.returncode}); "
                            f"files /tmp/{tag}* may remain in {pod_name}")
            try:
                ssh_capture(ssh_client, storage["node"], f"sudo rm -f -- {q(host_stage_file)}")
            except Exception as error:
                warnings.append(f"{key}: staging file {host_stage_file} on {storage['node']} may remain: {error}")
        partial.unlink(missing_ok=True)


def export_etcd_snapshot(output_directory: Path, ssh_client: str) -> dict[str, Any]:
    """Copy the newest scheduled k3s etcd snapshot from the first voter that
    has a fresh one. Stable local name, so Restic groups it over time."""
    nodes = kubectl_json(["get", "nodes", "-l", "node-role.kubernetes.io/etcd=true"])["items"]
    errors = []
    for node in nodes:
        name = node["metadata"]["name"]
        ready = {c["type"]: c["status"] for c in node["status"]["conditions"]}.get("Ready")
        if ready != "True":
            errors.append(f"{name}: not Ready")
            continue
        try:
            line = ssh_capture(
                ssh_client, name,
                f"sudo find {ETCD_SNAPSHOT_DIR} -maxdepth 1 -type f -name 'etcd-snapshot-*' "
                "-printf '%T@ %p\\n' | sort -n | tail -1",
            ).strip()
            if not line:
                raise RuntimeError("no snapshots")
            mtime, remote = line.split(" ", 1)
            age = (datetime.datetime.now().timestamp() - float(mtime)) / 3600
            if age > ETCD_MAX_AGE_HOURS:
                raise RuntimeError(f"newest snapshot is {age:.1f} h old")
            local = output_directory / "etcd-snapshot.db"
            partial = local.with_name(local.name + ".partial")
            try:
                digest = download_over_ssh(ssh_client, name, remote, partial)
                if partial.stat().st_size == 0:
                    raise RuntimeError("snapshot is empty")
                os.replace(partial, local)
            finally:
                partial.unlink(missing_ok=True)
            print(f"exported: etcd {remote} from {name} ({age:.1f} h old)", flush=True)
            return {"key": "etcd", "file": local.name, "bytes": local.stat().st_size,
                    "sha256": digest, "source": f"{name}:{remote}"}
        except Exception as error:
            errors.append(f"{name}: {error}")
    raise RuntimeError("; ".join(errors) or "no etcd voters found")


def resolve_ssh_client(explicit: Path | None) -> str:
    candidates = [str(explicit)] if explicit else []
    if os.environ.get("HOME_CLUSTER_SSH"):
        candidates.append(os.environ["HOME_CLUSTER_SSH"])
    # WSL's own ssh first: a VPN on Windows blocks the Windows ssh.exe.
    if shutil.which("ssh"):
        candidates.append(shutil.which("ssh"))
    candidates.append("/mnt/c/Program Files/Git/usr/bin/ssh.exe")
    for candidate in candidates:
        if Path(candidate).is_file():
            return candidate
    raise FileNotFoundError("No SSH client found; pass --ssh-client or set HOME_CLUSTER_SSH")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--check", action="store_true",
                        help="resolve everything (pods, storage, SSH) without exporting")
    parser.add_argument("--etcd-snapshot", action="store_true",
                        help="also copy the newest etcd snapshot")
    parser.add_argument("--ssh-client", type=Path)
    parser.add_argument("--target", action="append", default=[],
                        help="only this namespace/PVC; may be given more than once")
    arguments = parser.parse_args()

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    lock = (CACHE_DIR / "export.lock").open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise RuntimeError("another export is running") from None

    config = json.loads(arguments.config.read_text(encoding="utf-8"))
    targets = validate_registry(config)
    select_api_server(config["cluster"])
    ssh_client = resolve_ssh_client(arguments.ssh_client)

    unregistered, existing = check_coverage(config, targets)
    if arguments.target:
        unknown = set(arguments.target) - {target_key(t) for t in targets}
        if unknown:
            raise ValueError(f"Unknown backup targets: {', '.join(sorted(unknown))}")
        targets = [t for t in targets if target_key(t) in arguments.target]

    run_id = datetime.datetime.now().strftime("%Y%m%dT%H%M%S") + f"-{os.getpid()}"
    summary: dict[str, Any] = {"runId": run_id, "exported": [], "failed": [],
                               "unregistered": unregistered, "warnings": []}
    for pvc in unregistered:
        print(f"NOT COVERED: {pvc} is not in the registry", flush=True)

    arguments.output.mkdir(parents=True, exist_ok=True)
    sqlite_helper = Path(__file__).with_name("sqlite-online-backup.mjs")
    if not sqlite_helper.is_file():
        raise FileNotFoundError(sqlite_helper)

    for target in targets:
        key = target_key(target)
        try:
            if key not in existing:
                raise RuntimeError("PVC does not exist")
            if arguments.check:
                storage = resolve_storage(target, find_pod(target))
                ssh_capture(ssh_client, storage["node"], f"sudo test -d {shlex.quote(str(PurePosixPath(storage['host_stage_dir']).parent))}")
                print(f"ok: {key} -> {storage['container']} on {storage['node']}", flush=True)
                summary["exported"].append({"key": key, "check": True})
            else:
                summary["exported"].append(
                    export_target(target, arguments.output, sqlite_helper, ssh_client, run_id, summary["warnings"])
                )
        except Exception as error:
            print(f"FAILED: {key}: {error}", flush=True)
            summary["failed"].append({"key": key, "error": str(error)})

    if arguments.etcd_snapshot and not arguments.target:
        try:
            if arguments.check:
                print("ok: etcd snapshot export not tried in --check", flush=True)
            else:
                summary["exported"].append(export_etcd_snapshot(arguments.output, ssh_client))
        except Exception as error:
            print(f"FAILED: etcd: {error}", flush=True)
            summary["failed"].append({"key": "etcd", "error": str(error)})

    for warning in summary["warnings"]:
        print(f"WARNING: {warning}", flush=True)
    (arguments.output / "summary.json").write_text(json.dumps(summary, indent=2))
    if not summary["exported"]:
        return 1
    if summary["failed"] or summary["unregistered"]:
        return 3
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"backup export failed: {error}", file=sys.stderr)
        raise SystemExit(1)
