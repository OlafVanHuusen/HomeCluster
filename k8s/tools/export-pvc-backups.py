#!/usr/bin/env python3
"""Export registered Kubernetes PVCs into restore-ready archives on the PC.

The script runs from WSL, builds a consistent archive in the pod's temporary
/tmp directory, briefly stages the finished archive on the PVC, and downloads
it from the owning node over SSH.  The PVC staging file is removed afterward.
"""

from __future__ import annotations

import argparse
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

# kubectl command prefix. select_api_server() appends --server=... when the
# kubeconfig's own API server is down
KUBECTL: list[str] = ["kubectl"]
DEFAULT_API_SERVERS = [
    "https://192.168.178.213:6443",  # neonode3
    "https://192.168.178.211:6443",  # neonode2
    "https://192.168.178.212:6443",  # surface
]
SSH_USER = os.environ.get("HOME_CLUSTER_SSH_USER", "neo")
_node_ips: dict[str, str] = {}


def run(
    command: list[str],
    *,
    capture: bool = False,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    print(f"+ {shlex.join(command)}", flush=True)
    return subprocess.run(
        command,
        check=check,
        text=True,
        capture_output=capture,
    )


def kubectl_json(arguments: list[str]) -> dict[str, Any]:
    result = run([*KUBECTL, *arguments, "-o", "json"], capture=True)
    return json.loads(result.stdout)


def api_ready(extra: list[str]) -> bool:
    probe = ["kubectl", *extra, "--request-timeout=8s", "get", "--raw", "/readyz"]
    print(f"+ {shlex.join(probe)}", flush=True)
    result = subprocess.run(probe, text=True, capture_output=True)
    return result.returncode == 0


def select_api_server() -> None:
    """Use the kubeconfig's server if it answers, else the first live voter."""
    if api_ready([]):
        return
    configured = os.environ.get("HOME_CLUSTER_API_SERVERS")
    servers = configured.split(",") if configured else DEFAULT_API_SERVERS
    for server in servers:
        extra = [f"--server={server.strip()}"]
        if api_ready(extra):
            print(f"kubeconfig API server unreachable; using {server}", flush=True)
            KUBECTL.extend(extra)
            return
    raise RuntimeError("No Kubernetes API server is reachable")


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
        ssh_client,
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=15",
        "-o",
        f"HostKeyAlias={node}",
        "-l",
        SSH_USER,
        node_ip(node),
    ]


def target_key(target: dict[str, Any]) -> str:
    return f"{target['namespace']}/{target['pvc']}"


def safe_archive_path(value: str) -> PurePosixPath:
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise ValueError(f"Unsafe archive path: {value!r}")
    return path


def validate_target(target: dict[str, Any]) -> None:
    key = target_key(target)
    if target.get("profile") not in SUPPORTED_PROFILES:
        raise ValueError(f"{key}: unsupported profile {target.get('profile')!r}")
    if not target.get("podSelector"):
        raise ValueError(f"{key}: podSelector is required")
    if not target.get("mounts"):
        raise ValueError(f"{key}: at least one mount is required")

    for mount in target["mounts"]:
        if not PurePosixPath(mount["source"]).is_absolute():
            raise ValueError(f"{key}: mount source must be absolute")
        safe_archive_path(mount["archive"])

    databases = target.get("databases", [])
    if target["profile"] == "sqlite-better-sqlite3" and not databases:
        raise ValueError(f"{key}: the SQLite profile requires a database")
    if target["profile"] == "files" and databases:
        raise ValueError(f"{key}: the files profile cannot declare databases")

    for database in databases:
        if not PurePosixPath(database["source"]).is_absolute():
            raise ValueError(f"{key}: database source must be absolute")
        safe_archive_path(database["archive"])


def find_pod(target: dict[str, Any]) -> dict[str, Any]:
    pod_list = kubectl_json(
        [
            "-n",
            target["namespace"],
            "get",
            "pods",
            "-l",
            target["podSelector"],
        ]
    )
    ready_pods = []
    for pod in pod_list["items"]:
        conditions = {
            condition["type"]: condition["status"]
            for condition in pod.get("status", {}).get("conditions", [])
        }
        if pod.get("status", {}).get("phase") == "Running" and conditions.get("Ready") == "True":
            ready_pods.append(pod)

    if len(ready_pods) != 1:
        raise RuntimeError(
            f"{target_key(target)}: expected exactly one ready pod for "
            f"selector {target['podSelector']!r}, found {len(ready_pods)}"
        )

    pod = ready_pods[0]
    claims = {
        volume["persistentVolumeClaim"]["claimName"]
        for volume in pod["spec"].get("volumes", [])
        if "persistentVolumeClaim" in volume
    }
    if target["pvc"] not in claims:
        raise RuntimeError(
            f"{target_key(target)}: pod {pod['metadata']['name']} does not mount the PVC"
        )
    return pod


def validate_coverage(config: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    targets = config.get("targets", [])
    for target in targets:
        validate_target(target)

    registered = [target_key(target) for target in targets]
    if len(registered) != len(set(registered)):
        raise ValueError("The backup registry contains a duplicate PVC")

    pvc_list = kubectl_json(["get", "pvc", "--all-namespaces"])
    existing = {
        f"{pvc['metadata']['namespace']}/{pvc['metadata']['name']}"
        for pvc in pvc_list["items"]
    }
    ignored = set(config.get("ignoredPvcs", []))
    unregistered = existing - set(registered) - ignored
    missing = set(registered) - existing
    if unregistered:
        raise RuntimeError(f"Unregistered PVCs: {', '.join(sorted(unregistered))}")
    if missing:
        raise RuntimeError(f"Configured PVCs do not exist: {', '.join(sorted(missing))}")

    resolved = []
    for target in targets:
        pod = find_pod(target)
        resolved.append((target, pod))
        print(
            f"covered: {target_key(target)} -> {pod['metadata']['name']} "
            f"({target['profile']})"
        )
    return resolved


def remote_shell(namespace: str, pod: str, container: str, command: str) -> None:
    run(
        [
            *KUBECTL,
            "-n",
            namespace,
            "exec",
            pod,
            "-c",
            container,
            "--",
            "sh",
            "-ceu",
            command,
        ]
    )


def resolve_ssh_client(explicit: Path | None) -> str:
    candidates = []
    if explicit is not None:
        candidates.append(str(explicit))
    configured = os.environ.get("HOME_CLUSTER_SSH")
    if configured:
        candidates.append(configured)
    # WSL's own ssh first: a VPN on Windows (seen 2026-12-16) blocks the
    # Windows ssh.exe from reaching the LAN while WSL still gets through.
    discovered = shutil.which("ssh")
    if discovered:
        candidates.append(discovered)
    candidates.append("/mnt/c/Program Files/Git/usr/bin/ssh.exe")

    for candidate in candidates:
        if Path(candidate).is_file():
            return candidate
    raise FileNotFoundError(
        "No SSH client found; pass --ssh-client or set HOME_CLUSTER_SSH"
    )


def resolve_storage(
    target: dict[str, Any], pod: dict[str, Any]
) -> tuple[str, str, str, str, str]:
    """Return container, node, container stage paths, and host stage path."""
    namespace = target["namespace"]
    pvc_name = target["pvc"]
    pvc = kubectl_json(["-n", namespace, "get", "pvc", pvc_name])
    pv_name = pvc.get("spec", {}).get("volumeName")
    if not pv_name:
        raise RuntimeError(f"{target_key(target)}: PVC is not bound to a PV")
    pv = kubectl_json(["get", "pv", pv_name])
    pv_spec = pv.get("spec", {})
    volume_root = (
        pv_spec.get("local", {}).get("path")
        or pv_spec.get("hostPath", {}).get("path")
    )
    if not volume_root or not PurePosixPath(volume_root).is_absolute():
        raise RuntimeError(
            f"{target_key(target)}: PV {pv_name} is not a supported local filesystem volume"
        )

    node = pod.get("spec", {}).get("nodeName")
    if not node or not re.fullmatch(r"[a-zA-Z0-9.-]+", node):
        raise RuntimeError(f"{target_key(target)}: unsafe or missing node name")

    claim_volume_names = {
        volume["name"]
        for volume in pod["spec"].get("volumes", [])
        if volume.get("persistentVolumeClaim", {}).get("claimName") == pvc_name
    }
    staging_mount = target["mounts"][0]["source"].rstrip("/") or "/"
    candidates: list[tuple[str, dict[str, Any]]] = []
    for container in pod["spec"].get("containers", []):
        for mount in container.get("volumeMounts", []):
            if (
                mount.get("name") in claim_volume_names
                and mount.get("mountPath", "").rstrip("/") == staging_mount
            ):
                candidates.append((container["name"], mount))

    if len(candidates) != 1:
        raise RuntimeError(
            f"{target_key(target)}: expected exactly one container mount for "
            f"staging source {staging_mount!r}, found {len(candidates)}"
        )
    container, volume_mount = candidates[0]
    if volume_mount.get("subPathExpr"):
        raise RuntimeError(f"{target_key(target)}: subPathExpr is not supported")
    sub_path = PurePosixPath(volume_mount.get("subPath", "."))
    if sub_path.is_absolute() or ".." in sub_path.parts:
        raise RuntimeError(f"{target_key(target)}: unsafe volume subPath")

    safe_name = re.sub(r"[^a-zA-Z0-9_.-]", "-", target_key(target))
    stage_directory_name = ".home-cluster-backup-staging"
    stage_filename = f"{safe_name}.tar.gz"
    container_stage_directory = str(
        PurePosixPath(staging_mount) / stage_directory_name
    )
    container_stage_file = str(
        PurePosixPath(container_stage_directory) / stage_filename
    )
    host_stage_file = str(
        PurePosixPath(volume_root)
        / sub_path
        / stage_directory_name
        / stage_filename
    )
    return (
        container,
        node,
        container_stage_directory,
        container_stage_file,
        host_stage_file,
    )


def ssh_capture(ssh_client: str, node: str, remote_command: str) -> str:
    command = [*ssh_base(ssh_client, node), remote_command]
    return run(command, capture=True).stdout


def sha256_file(path: Path) -> str:
    """Hash a file without loading the whole backup archive into memory."""
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def download_over_ssh(
    ssh_client: str,
    node: str,
    remote_path: str,
    destination: Path,
) -> None:
    remote_digest = ssh_capture(
        ssh_client,
        node,
        f"sudo sha256sum -- {shlex.quote(remote_path)}",
    ).split()[0]
    if not re.fullmatch(r"[0-9a-f]{64}", remote_digest):
        raise RuntimeError(f"Invalid remote SHA-256 for {remote_path}")

    command = [
        *ssh_base(ssh_client, node),
        f"sudo cat -- {shlex.quote(remote_path)}",
    ]
    print(f"+ {shlex.join(command[:-1])} 'sudo cat -- <staged archive>'", flush=True)
    with destination.open("wb") as output:
        result = subprocess.run(command, stdout=output, stderr=subprocess.PIPE)
    if result.returncode != 0:
        message = result.stderr.decode(errors="replace").strip()
        raise RuntimeError(f"SSH download failed with exit {result.returncode}: {message}")

    local_digest = sha256_file(destination)
    if local_digest != remote_digest:
        raise RuntimeError(
            f"SHA-256 mismatch after SSH download: remote {remote_digest}, "
            f"local {local_digest}"
        )
    print(f"verified SSH transfer SHA-256: {local_digest}", flush=True)


def export_target(
    target: dict[str, Any],
    pod: dict[str, Any],
    output_directory: Path,
    sqlite_helper: Path,
    ssh_client: str,
) -> None:
    namespace = target["namespace"]
    pod_name = pod["metadata"]["name"]
    safe_name = re.sub(r"[^a-zA-Z0-9_.-]", "-", target_key(target))
    remote_root = f"/tmp/home-cluster-backup-{safe_name}"
    remote_archive = f"/tmp/{safe_name}.tar.gz"
    remote_helper = f"/tmp/sqlite-online-backup-{safe_name}.mjs"
    local_archive = output_directory / f"{safe_name.replace('/', '_')}.tar.gz"
    partial_archive = local_archive.with_name(local_archive.name + ".partial")
    (
        container,
        node,
        container_stage_directory,
        container_stage_file,
        host_stage_file,
    ) = resolve_storage(target, pod)
    container_stage_partial = container_stage_file + ".partial"

    cleanup_command = (
        f"rm -rf {shlex.quote(remote_root)} "
        f"{shlex.quote(remote_archive)} {shlex.quote(remote_helper)}; "
        f"rm -f {shlex.quote(container_stage_file)} "
        f"{shlex.quote(container_stage_partial)}; "
        f"rmdir {shlex.quote(container_stage_directory)} 2>/dev/null || true"
    )
    remote_shell(namespace, pod_name, container, cleanup_command)
    partial_archive.unlink(missing_ok=True)

    try:
        remote_shell(
            namespace,
            pod_name,
            container,
            f"test ! -e {shlex.quote(container_stage_directory)} && "
            f"mkdir -p {shlex.quote(remote_root)}",
        )

        for mount in target["mounts"]:
            source = mount["source"].rstrip("/")
            destination = str(PurePosixPath(remote_root) / safe_archive_path(mount["archive"]))
            remote_shell(
                namespace,
                pod_name,
                container,
                f"mkdir -p {shlex.quote(destination)} && "
                f"cp -a {shlex.quote(source + '/.')} {shlex.quote(destination + '/')}",
            )

        if target["profile"] == "sqlite-better-sqlite3":
            run(
                [
                    *KUBECTL,
                    "-n",
                    namespace,
                    "cp",
                    "-c",
                    container,
                    str(sqlite_helper),
                    f"{pod_name}:{remote_helper}",
                ]
            )
            for database in target["databases"]:
                destination = str(
                    PurePosixPath(remote_root) / safe_archive_path(database["archive"])
                )
                remote_shell(
                    namespace,
                    pod_name,
                    container,
                    f"mkdir -p {shlex.quote(str(PurePosixPath(destination).parent))} && "
                    f"rm -f {shlex.quote(destination)} "
                    f"{shlex.quote(destination + '-wal')} {shlex.quote(destination + '-shm')}",
                )
                run(
                    [
                        *KUBECTL,
                        "-n",
                        namespace,
                        "exec",
                        pod_name,
                        "-c",
                        container,
                        "--",
                        "node",
                        remote_helper,
                        database["source"],
                        destination,
                    ]
                )

        run(
            [
                *KUBECTL,
                "-n",
                namespace,
                "exec",
                pod_name,
                "-c",
                container,
                "--",
                "tar",
                "-C",
                remote_root,
                "-czf",
                remote_archive,
                ".",
            ]
        )
        remote_shell(
            namespace,
            pod_name,
            container,
            f"mkdir {shlex.quote(container_stage_directory)} && "
            f"cp {shlex.quote(remote_archive)} {shlex.quote(container_stage_partial)} && "
            f"mv {shlex.quote(container_stage_partial)} {shlex.quote(container_stage_file)} && "
            "sync",
        )
        download_over_ssh(
            ssh_client,
            node,
            host_stage_file,
            partial_archive,
        )

        with tarfile.open(partial_archive, "r:gz") as archive:
            files = [member for member in archive.getmembers() if member.isfile()]
            names = {member.name.removeprefix("./") for member in files}
            if not files:
                raise RuntimeError(f"{target_key(target)}: archive contains no files")
            for database in target.get("databases", []):
                expected = str(safe_archive_path(database["archive"]))
                if expected not in names:
                    raise RuntimeError(
                        f"{target_key(target)}: archive is missing {expected}"
                    )
                if expected + "-wal" in names or expected + "-shm" in names:
                    raise RuntimeError(
                        f"{target_key(target)}: archive contains live SQLite sidecar files"
                    )

        os.replace(partial_archive, local_archive)
        print(
            f"exported: {target_key(target)} -> {local_archive} "
            f"({local_archive.stat().st_size} bytes)"
        )
    finally:
        run(
            [
                *KUBECTL,
                "-n",
                namespace,
                "exec",
                pod_name,
                "-c",
                container,
                "--",
                "sh",
                "-c",
                cleanup_command,
            ],
            check=False,
        )
        run(
            [
                *ssh_base(ssh_client, node),
                f"sudo rm -f -- {shlex.quote(host_stage_file)} "
                f"{shlex.quote(host_stage_file + '.partial')}; "
                f"sudo rmdir -- {shlex.quote(str(PurePosixPath(host_stage_file).parent))} "
                "2>/dev/null || true",
            ],
            check=False,
        )
        partial_archive.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    parser.add_argument(
        "--ssh-client",
        type=Path,
        help="SSH executable; defaults to WSL ssh, then Git for Windows ssh.exe",
    )
    parser.add_argument(
        "--target",
        action="append",
        default=[],
        help="Export only this namespace/PVC; may be supplied more than once",
    )
    arguments = parser.parse_args()

    config = json.loads(arguments.config.read_text(encoding="utf-8"))
    if config.get("version") != 1:
        raise ValueError("Unsupported backup registry version")

    select_api_server()

    resolved_targets = validate_coverage(config)
    if arguments.target:
        requested = set(arguments.target)
        known = {target_key(target) for target, _ in resolved_targets}
        unknown = requested - known
        if unknown:
            raise ValueError(f"Unknown backup targets: {', '.join(sorted(unknown))}")
        resolved_targets = [
            (target, pod)
            for target, pod in resolved_targets
            if target_key(target) in requested
        ]
    if arguments.check:
        print("Backup registry covers every current PVC.")
        return 0

    arguments.output.mkdir(parents=True, exist_ok=True)
    sqlite_helper = Path(__file__).with_name("sqlite-online-backup.mjs")
    if not sqlite_helper.is_file():
        raise FileNotFoundError(sqlite_helper)
    ssh_client = resolve_ssh_client(arguments.ssh_client)

    for target, pod in resolved_targets:
        export_target(target, pod, arguments.output, sqlite_helper, ssh_client)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"backup export failed: {error}", file=sys.stderr)
        raise SystemExit(1)
