# Home cluster: handbook

What exists, how to reach it, how to run it. **State as of 2026-12-20.**

- Repo layout + control-node setup: [../README.md](../README.md)
- Past events and test results: [HISTORY.md](HISTORY.md)
- Parked work: [TODO.md](TODO.md)
- Roadmap and design decisions: plan file `../home-cluster-summary.md` (next
  to the repo, not in Git)

---

## 1. Status

- **k3s v1.37.4+k3s1, embedded etcd, 4 nodes:** voters **neonode3** (first
  server, API/kubeconfig `.213`), **neonode2**, **surface**; **neonode1** =
  agent. neonode1/2/3 wired, the Surface on Wi-Fi.
- **Public sites on the cluster:** `str8ts.clicque.de`, `moodswings.clicque.de`
  via Cloudflare tunnel `home-cluster`. Test copy of Wgenial at
  `wgenial-k8s.clicque.de`; production Wgenial stays on the Surface.
- **Still on the Surface (Docker):** Wgenial, tacta, unstable-unicorns, RPS
  arena (+ MySQL), the str8ts fallback and the agent pipeline (§6).
- **Patching:** unattended-upgrades daily, kured reboots one node at a time
  03:00–06:00 Europe/Berlin (§7).
- **Backups:** PVCs + etcd snapshot daily 13:00 from the Windows PC into
  Restic (§7). Temporary target, not off-site.
- Risks: §8.

---

## 2. Hardware and network

| | neonode1 | neonode2 | surface | neonode3 |
|---|---|---|---|---|
| Model | HP 255 G6 | Lenovo B50-70 | Surface Go 2 | Fujitsu Futro S940n (fanless) |
| CPU / RAM | AMD A6-9220 2C / 8 GB (6.7 GiB) | i3-4030U 2C4T / 8 GB (7.2 GiB, mixed sticks) | m3-8100Y 2C4T / 8 GB | J5005 4C4T / 4 GB DDR4 (3.3 GiB; 2nd slot free, max 8 GB) |
| k3s role | agent | server + etcd | server + etcd | server + etcd, first server |
| Disk (fio p99 fdatasync) | WD 1 TB HDD (78 ms) | KingSpec 128 GB SATA SSD (3.3 ms) | 128 GB NVMe (1.8 ms) | 32 GB M.2 SATA SSD (5.3 ms) |
| OS | Ubuntu Server 26.04 | Ubuntu Server 26.04 | Ubuntu Desktop 24.04.5 | Ubuntu Server 26.04 |
| Network | `enp2s0` wired | `enp8s0` wired | `wlp1s0` Wi-Fi (NetworkManager) | `eno1` wired |
| IP (static) | 192.168.178.210 | 192.168.178.211 | 192.168.178.212 | 192.168.178.213 |
| Battery | ~87 % health, no charge limit | ~77 % health, `Long_Life` selected (TODO: reads 100 %) | UEFI limit (~50 %) | none |
| Location | | | | LAN switch, uninsulated roof space |

- **Router:** FRITZ!Box 7430, `192.168.178.1` (gateway + DNS), DHCP pool
  `.20–.150`. Reserved: nodes `.210–.213`, VIPs `.220–.229` (kube-vip later).
- **Static IPs are set by hand** on every node, Ansible doesn't touch the
  network: wired nodes in `/etc/netplan/00-installer-config.yaml` (DHCP
  originals in `/root/*.dhcp.bak` or `*.pre-wired`), the Surface in
  NetworkManager profiles. A new Wi-Fi node gets its netplan by hand too.
- **Extender** (TP-Link, only the Surface uses it): MAC-NAT, so DHCP
  reservations don't work for its clients. The Surface knows both SSIDs
  (extender first, router as fallback; switching takes ~40 s, IP kept).
- Wi-Fi power saving: default (on) on the Surface.
- Laptop batteries act as a UPS. Accepted single points of failure: router,
  switch, extender, home power, internet.
- **Boot stick:** Ubuntu Server 26.04 installer + memtest86+ 9.00 (GRUB
  entries; UEFI needs Secure Boot off).

---

## 3. Access

### SSH (from the Windows PC)

`~/.ssh/config` aliases with `HostKeyAlias` (host keys don't depend on IPs):

| Alias | User | Notes |
|---|---|---|
| `neonode1`, `neonode2`, `neonode3` | `neo` | key `~/.ssh/id_ed25519`, NOPASSWD sudo, key-only login |
| `surface` | `neo` | same key; password login still allowed |
| `surface-dev` | `claudedev` | key `id_ed25519_surface_dev`; runs the agent pipeline (docker group, no sudo) |

- **University VPN on → Windows ssh (Git Bash/PowerShell) can't reach the LAN**
  ("connect: Permission denied"); WSL can. From WSL (no aliases):
  `ssh -o HostKeyAlias=<node> neo@<ip>`.
- Windows OpenSSH rejects files in `~/.ssh` that got an inherited ACL after a
  rewrite → `icacls <file> /inheritance:r` + grant user/SYSTEM/Admins full
  access. Git Bash's ssh doesn't check.

### Control node (WSL)

- Distro **`Ubuntu-26.04`**, always select it explicitly:
  `wsl -d Ubuntu-26.04`, user `lclic`. Setup: README.
- Repo used in place from `/mnt/c/Users/lclic/IdeaProjects/Remove Dev + general Home Server stuff/HomeCluster`.
- `kubectl` in `~/.local/bin`, context **`home`** →
  `https://192.168.178.213:6443` (neonode3). If neonode3 is down:
  `kubectl --server https://192.168.178.211:6443 ...` (or `.212`).
- On the nodes: `sudo kubectl` (k3s config is 0600).
- Multi-step jobs: put them in a script and run
  `wsl -d Ubuntu-26.04 -- bash -l /mnt/c/.../script.sh` from PowerShell
  (quoting through PowerShell → wsl → bash breaks easily; Git Bash mangles
  `/mnt/c` paths).

### Secrets (none in Git in plain text)

| Secret | Where |
|---|---|
| Ansible vault password | WSL `~/.ansible/vault-pass` (+ password manager) |
| k3s token | `ansible/inventory/group_vars/all/vault.yml` (`vault_k3s_token` = password part of `/var/lib/rancher/k3s/server/token`, same on all voters) |
| `home-cluster` tunnel token | WSL `~/.secrets/cf-home-cluster-token` → Secret `sites/cloudflared-token` (created by hand) |
| GHCR pull token | Secret `sites/ghcr-pull` (classic PAT, `read:packages`, no expiry; created by hand, used by Wgenial) |
| Surface tunnel token | cloudflared command line on the Surface (visible in `ps`, TODO) |
| Surface GHCR login | claudedev's `~/.docker/config.json` |
| Restic password | DPAPI file `%LOCALAPPDATA%\HomeClusterBackup\restic-password.dpapi` (this Windows user only) + password manager |

### Web UIs and accounts

- **Cloudflare** (Zero Trust → Networks → Tunnels): tunnels `home-cluster` and
  the Surface's; routes and DNS CNAMEs are managed there by hand.
- **GitHub:** `OlafVanHuusen/HomeCluster` (this repo, private),
  `OlafVanHuusen/remoteClaudeCode` (agent pipeline). Images on GHCR
  (`sd-str8ts` and `moodswings` public).
- **CasaOS** on the Surface: `http://192.168.178.212` (web terminal).
- **Tailscale** on the Surface (`100.64.113.23`): phone access only.

---

## 4. Ansible

Run from `ansible/` in WSL; `ansible-lint` and `--check --diff` before a real
run.

### Inventory groups

- `cluster`: all 4 nodes (play 1 of `site.yml`, read-only host check; runs
  even with `--tags`).
- `base`: neonode1/2/3. The Surface isn't managed by the base role
  (production host, NetworkManager, timesyncd, password SSH).
- `k3s_cluster` (`group_vars/k3s_cluster.yml`: version, token, API endpoint,
  kubelet reservations) with children `k3s_server` = neonode3, neonode2,
  surface and `k3s_agent` = neonode1. **Order matters:** the first server is
  the join address + API endpoint, and gets `cluster-init` (see "Replace a
  dead etcd voter").
- Every host needs `host_key_alias` in host_vars.

### Playbooks

| Playbook | Hosts | What |
|---|---|---|
| `site.yml` | `cluster`, `base` | host check, then base role (tags below) |
| `k3s.yml` | `k3s_cluster` | k3s servers (serial, waits for voter status), agents; `--tags addons` = CoreDNS ×2 |
| `kured.yml` | `k3s_cluster` | kured guard script + config on the hosts (§7) |
| `netcheck.yml` | neonode3 | outage logger (below) |
| `longhorn.yml` | `k3s_cluster` | Longhorn host prerequisites (still installed; Longhorn itself isn't) |

Base role tags: `packages` (chrony, `apt autoremove`), `sudo`, `ssh`
(key-only), `lid` (ignore lid close), `time` (chrony, TZ UTC,
`chrony-onoffline.timer`: IPv6 sources stay offline after any link drop),
`battery` (charge mode via tmpfiles.d), `logs` (journal only, rsyslog purged,
`base_journal_*` limits; no `/var/log/syslog`, use `journalctl`). Switching a
feature off removes its file.

**`k3s.yml` is not idempotent:** every full run restarts k3s on every server,
one at a time. A joining server can fail its first start with etcd
`member count is unequal` (learner race); systemd retries, re-run the play
afterwards. `--tags kubeconfig` doesn't fetch the kubeconfig (upstream bug).

k3s config: node-ip + `flannel-iface` (`k3s_iface`) pinned, traefik +
servicelb disabled (CasaOS holds :80, traffic comes via cloudflared), etcd
heartbeat 500 / election 5000 ms (inherited, kept until measured),
`config.yaml` 0600, kubelet `system-reserved` 250m/1 GiB (Surface 3 GiB) and
eviction at memory < 200 Mi / disk < 10 %.

A node still on DHCP: `-e ansible_host=<dhcp-ip> --limit <host>`.

### netcheck (internet outage logger)

Host service on **neonode3** (wired, independent of k3s). Every 10 s: ping
FRITZ!Box, FRITZ!Box UPnP status (DSL sync, PPP; needs "Statusinformationen
über UPnP übertragen"), TTL-2 ping (Telekom's first router answers "TTL
exceeded"), pings to 1.1.1.1/8.8.8.8/9.9.9.9, DNS via router and direct.
States: `lan` / `dsl_down` / `ppp_down` / `isp_down` / `upstream` /
`dns_down` / `router_dns` / `ok`. Logs changes, PPP reconnects, DSL rate
changes and mtr snapshots to `/var/log/netcheck/events.jsonl`. `lan` also
covers the switch/cable between neonode3 and the router. Metrics:
`http://192.168.178.213:9469/metrics` (not scraped yet).

---

## 5. Kubernetes

### What runs

| Namespace | Workload | Details |
|---|---|---|
| `kube-system` | CoreDNS ×2, local-path-provisioner, metrics-server, kured (DaemonSet) | k3s add-ons; CoreDNS PDB |
| `sites` | `cloudflared` ×2 | tunnel `home-cluster`, `cloudflare/cloudflared:2026.11.2`, readiness/liveness `/ready`, PDB, hard spread |
| `sites` | `str8ts` ×2 | static nginx, digest-pinned, `trafficDistribution: PreferSameNode`, `preStop` sleep 5 s, PDB, hard spread |
| `sites` | `moodswings` ×1 | node + socket.io + SQLite; PVC `moodswings-data` on **neonode3**; `Recreate`; uid 1000 with `command: [node, server/index.js]` (skips the image's gosu entrypoint) |
| `sites` | `wgenial` ×1 | test copy; SvelteKit + SQLite; PVC `wgenial-data` on **neonode3**; `Recreate`; private image via Secret `ghcr-pull` |

**Storage:** k3s local-path only. Both PVCs live on neonode3, their PVs are
patched to `Retain`; new claims use StorageClass `local-path-retain`
(`k8s/storage/`). Draining neonode3 = moodswings + wgenial down until it's
back (~2–3 min). `k8s/hello/` and `k8s/longhorn/` are NOT APPLIED.

### Traffic path

```
visitor → Cloudflare edge → tunnel "home-cluster" → cloudflared pod
        → Service <app>.sites.svc.cluster.local:80 → app pod
```

Routes (Cloudflare dashboard, not in Git): `str8ts.clicque.de` →
`http://str8ts.sites.svc.cluster.local:80`, `moodswings.clicque.de` →
`http://moodswings.sites…`, `wgenial-k8s.clicque.de` → `http://wgenial.sites…`.

### Recipe: moving a site from the Surface

1. Manifests in `k8s/sites/<app>/`: Deployment pinned by digest, ClusterIP
   Service. Stateful → PVC (`local-path-retain`) + 1 replica + `Recreate`.
2. Stateful: register the PVC in `k8s/backup/targets.json`, then freeze
   writes (stop the Surface container), tar its data, scale the app to 0,
   `bash k8s/tools/pvc-load.sh --node <node> --expect <dirs> sites <pvc> app.tar.gz`,
   scale up. Run a backup and check it lands in Restic.
3. Test route `<app>-k8s.clicque.de` on `home-cluster`, test in a browser.
4. Cutover in the dashboard: delete the hostname on the Surface tunnel →
   delete the DNS CNAME → add the hostname on `home-cluster`. Expect ~75 s of
   errors. Then delete the test route + DNS record.
5. Surface container stays as fallback (stateless: running; stateful:
   stopped, keep it out of the pipeline's deployer).

Rollback = reverse step 4 with the Surface's service URL (str8ts
`http://localhost:8103`). Stateful: copy the PVC data back first, the cluster
holds the only live copy.

### Lessons

- Small stateless apps: `PreferSameNode` (cross-node hop costs ~10 ms).
- Apps that exit instantly on SIGTERM need a `preStop` sleep for zero-loss
  rollouts.
- Pods don't rebalance after a node comes back;
  `kubectl -n sites rollout restart deploy/<app>` if needed.
- A node that dies: NotReady after ~70 s, pods replaced after the 300 s
  toleration.

---

## 6. The Surface (production Docker host)

| Container | Port (127.0.0.1 unless noted) | Note |
|---|---|---|
| `sd-wgenial` | 8102 | **production Wgenial** |
| `sd-tacta` | 8104 | |
| `sd-str8ts` | 8103 | fallback for the cluster's str8ts |
| `sd-moodswings` | 8101 | **stopped**, stale data (the cluster PVC is the live copy) |
| `sd-hello`, `sd-probe` | 8100, 8199 | leftovers (TODO) |
| `unstable-unicorns` | 8001, 8081 | public image, Compose in `/DATA/Stuff`, updated by `watchtower` (label-enable, 5 min) |
| `rps-frontend-prod` | 3000 | |
| `rps-backend-prod` | **0.0.0.0:8080** | starts `rps-bot-*` containers via `docker.sock` |
| `rps-mysql-prod` | – | MySQL 8, ~8 GB |

- Served by the Surface's own cloudflared tunnel. **After any network/IP
  change: `sudo systemctl restart cloudflared`**, check the sites; it once
  stopped retrying and every site returned 502.
- **Agent pipeline** (`../remoteClaudeCode/`, see its docs): GitHub issue →
  Claude implements → Codex reviews → owner merges → GHCR image → `deployctl`
  deploys via Compose on ports 8100–8199 → `<slug>.clicque.de`. Runs as
  `claudedev` with systemd user timers. Deploys to the Surface only.
- **RPS arena:** self-hosted GitHub Actions runner (user neo,
  `/home/neo/actions-runner`), `deploy.yaml` is `workflow_dispatch` only.
- Network: NetworkManager profiles; polkit denies `nmcli` over SSH → `sudo
  nmcli`.
- Docker comes from Docker's repo, not in unattended-upgrades (an update
  restarts every container) → update by hand. Kernel updates + reboots go
  through kured like the other nodes.
- Differs from the base role: timezone Europe/Berlin (pipeline timers),
  timesyncd, SSH password login on.

---

## 7. Runbooks

```bash
# Cluster health (WSL)
kubectl get nodes -o wide
kubectl get pods -A -o wide
kubectl get pdb -A

# Internet outages (neonode3)
ssh neonode3 'sudo netcheck report'       # last 7 days; `report 30`
ssh neonode3 'netcheck once'              # one probe now
ssh neonode3 'journalctl -u netcheck -f'  # live
```

### etcdctl

```bash
# on a voter; use another voter if neonode3 is the one being worked on
E='sudo etcdctl --cacert=/var/lib/rancher/k3s/server/tls/etcd/server-ca.crt
  --cert=/var/lib/rancher/k3s/server/tls/etcd/server-client.crt
  --key=/var/lib/rancher/k3s/server/tls/etcd/server-client.key
  --endpoints=https://192.168.178.213:2379,https://192.168.178.211:2379,https://192.168.178.212:2379'
$E endpoint status -w table   # 3 rows, same RAFT INDEX, no ERRORS, no learner
$E endpoint health
$E member list -w table
```

### Node maintenance by hand (drain → reboot → uncordon)

kured does this automatically; by hand only for special cases. One node at a
time, all checks before the next. Order: agent → non-leader voters → leader.
Not during the 13:00 backup. While neonode3 is down add
`--server https://192.168.178.211:6443` to kubectl.

1. **Pre-check:** all nodes Ready; `$E endpoint status` + `health` fine (losing
   one voter is only OK if the other two are healthy); every PDB allows 1
   disruption.
2. **Drain:** `kubectl drain <node> --ignore-daemonsets --delete-emptydir-data
   --timeout=5m`. Hangs on a PDB = the other replica isn't Ready → stop,
   don't `--force`.
3. **Reboot:** `ssh <node> 'sudo systemctl reboot'`.
4. **Post-check:** node Ready with the expected kernel; voter: same raft index
   again; `sudo journalctl -k -b | grep -c 'DENIED" operation="signal"'` → 0.
5. **Uncordon:** `kubectl uncordon <node>`.
6. **Sites:** `curl -sI https://{str8ts,moodswings,wgenial-k8s}.clicque.de` →
   200/200/303.

### Automatic reboots (kured)

kured (`k8s/kube-system/kured.yaml`, chart 6.1.0) reboots nodes with
`/var/run/reboot-required`, one at a time:

1. Every 10 min in the window **03:00–06:00 Europe/Berlin** (and ~1×/min for
   its metric) each node's kured pod runs `/usr/local/sbin/kured-guard` on the
   host. Exit 0 only if a reboot is pending, no hold file, every node Ready
   and uncordoned, all 3 voters report `[+]etcd-readiness ok`, every PDB
   allows ≥ 1 disruption.
2. Takes the lock (annotation `weave.works/kured-node-lock` on DaemonSet
   `kube-system/kured`), drains (10 min timeout), reboots.
3. After boot it uncordons, holds the lock 10 more minutes, releases. A node
   that never comes back keeps the lock forever → no further reboots until a
   human looks.

Guard files come from `kured.yml` (role `kured_guard`): script,
`/etc/kured-guard/{kubeconfig,guard.conf,hold}`; token of ServiceAccount
`kube-system/kured-guard` (read nodes + PDBs, `/readyz`).

```bash
ssh <node> 'journalctl -t kured-guard --since -1h'   # why it did/didn't reboot
kubectl -n kube-system logs ds/kured --all-pods --since=1h
kubectl -n kube-system get ds kured -o jsonpath='{.metadata.annotations}'  # lock holder
ssh <node> 'sudo /usr/local/sbin/kured-guard; echo $?'                     # dry check
# pause all reboots / resume
kubectl -n kube-system annotate ds kured weave.works/kured-node-lock='{"nodeID":"manual"}'
kubectl -n kube-system annotate ds kured weave.works/kured-node-lock-
```

Hold one host long-term: `kured_guard_hold: true` + reason in host_vars, run
`kured.yml`.

### Other cluster operations

- **k3s upgrade:** bump `k3s_version` in `group_vars/k3s_cluster.yml`, run
  `k3s.yml`. Check the release's containerd version.
- **Replace a dead etcd voter.** Trap: the first host in `k3s_server` gets
  `cluster-init`; if that host has an empty disk, `k3s.yml` starts a second,
  separate cluster. The replacement must never be first.
  1. The 2 survivors are voters (`kubectl get nodes`, `$E endpoint status`).
  2. `kubectl delete node <dead>` (k3s removes its etcd member); check
     `$E member list`.
  3. If the dead node was first in `hosts.yml`: move a survivor to the top,
     run `k3s.yml --limit <new first>`, then `--limit <other survivor>`, check
     voters after each.
  4. Reinstalled node: OS, static IP, SSH key + sudo by hand, then
     `site.yml --limit <node>`; a reused disk first gets
     `sudo /usr/local/bin/k3s-uninstall.sh`.
  5. `k3s.yml --limit <node>` (waits until it's a voter).
- **Remote IP change** (by hand): schedule a rollback first
  (`systemd-run --on-active=180 --unit=netrollback <restore + netplan apply>`),
  apply via `systemd-run --on-active=2 netplan apply`, SSH to the new IP, then
  `systemctl stop netrollback.timer`.
- **Surface Wi-Fi driver reload:** `sudo systemctl restart k3s` afterwards
  (the reload deletes `flannel.1`'s routes).

### PVC backups (Windows PC, temporary)

- Scheduled Task `HomeCluster-PVC-Backup`, daily 13:00. Missed runs start when
  the PC is back and this user logs in; failures retry every 2 h (5×). Entry
  point `k8s/tools/run-pvc-backup.ps1` (run by hand for an on-demand backup),
  logs in `D:\HomeServerBackups\logs`.
- `k8s/backup/targets.json` lists every PVC with its backup profile, plus
  the cluster's `kube-system` UID (the exporter refuses other clusters). An
  unregistered PVC makes the run **incomplete** (alert); the registered ones
  are still saved. SQLite profile: online copy with the app's
  `better-sqlite3` + `integrity_check`.
- Data path: archive in the pod's `/tmp`, staged on the PVC, streamed over
  SSH (WSL ssh, `neo`, `HostKeyAlias`), SHA-256 compared, staging removed.
  Not `kubectl cp` (kubernetes#142376 can truncate exec streams). Also copies
  the newest etcd snapshot (< 13 h) from the first Ready voter.
- Exit 0 complete / 3 partial / 1 nothing. One Restic snapshot per item (tags
  `home-cluster-pvc,<ns>/<pvc>` or `home-cluster-etcd`), retention 7 daily /
  weekly / monthly / yearly. `--check` resolves pods, storage, SSH without
  exporting. API fallback: last-seen voters
  (`~/.cache/home-cluster-backup/api-servers.json`).
- Alerts: Windows toast on failure, and when the last success is > 48 h old.
- Repo `D:\HomeServerBackups\home-cluster-restic`. Old combined snapshots
  (before 2026-12-18) are forgotten 90 days after they were taken.
- Not covered: production Wgenial and RPS MySQL on the Surface.

### Restoring a PVC backup

Drill: repeat after changes to the exporter or `pvc-load.sh`, and every few
months (last passed 2026-12-18, see HISTORY).

1. **Restic → PC** (PowerShell; password via DPAPI like
   `run-pvc-backup.ps1`): `restic -r D:\HomeServerBackups\home-cluster-restic
   restore latest --tag 'home-cluster-pvc,sites/wgenial-data' --host
   $env:COMPUTERNAME --target <dir>` → archive under
   `<dir>\D\HomeServerBackups\home-cluster-staging\current\`.
2. **Offline check:** `bash k8s/tools/pvc-load.sh --check-only --expect … <ns> <pvc> <archive>`
   (gzip, tar, safe paths, expected folders, SQLite integrity).
3. **Drill target:** `kubectl apply -f k8s/backup/restore-drill/00-namespace-pvcs.yaml`,
   copy Secret `ghcr-pull` into `restore-drill`, load with
   `bash k8s/tools/pvc-load.sh --node neonode1 --expect data,cards restore-drill drill-moodswings-data <archive>`
   (wgenial: `--expect data,backups`), `kubectl apply -f k8s/backup/restore-drill/10-apps.yaml`,
   test `/healthz` + a page. **Same day:** `kubectl delete ns restore-drill`
   and delete the plaintext restore (a leftover drill PVC fails the 13:00
   backup).
4. **Real restore** (old data kept): scale the app to 0, delete its PVC (PV is
   `Retain` → `Released`, folder stays), recreate the claim with
   `storageClassName: local-path-retain`, `pvc-load.sh --node <node> …` (another
   node moves the app), scale to 1, test. Later delete the old PV + folder by
   hand.

`pvc-load.sh` refuses: damaged gzip/tar, absolute or `..` paths, missing
`--expect` folders, failed SQLite check, unbound PVC without `--node`, wrong
node, a pod using the claim, an existing loader pod (lock), a non-empty claim.

---

## 8. Known risks

1. **Backups:** the PC is in the same house, not append-only; etcd restore is
   untested; the Surface's production data isn't backed up (TODO).
2. **Single API endpoint** (neonode3) for kubectl and joins until kube-vip.
   The backup exporter has its own fallback.
3. **local-path PVCs** on neonode3 only: no failover for moodswings/wgenial.
4. **Pinned images:** the pipeline deploys to the Surface only → cluster apps
   update only when their manifest digests are bumped.
5. **Surface as a voter:** on Wi-Fi, also the production Docker host.
6. **No monitoring/alerting** beyond the PC's backup toasts.

---

## 9. Decisions and gotchas

### Standing decisions

- etcd voters neonode2, neonode3, Surface; neonode1 = agent. New nodes need
  ≥ 8 GB RAM and an fio test before etcd (exception: neonode3 with 4 GB).
- Production target for etcd: wired + SSD.
- No network provisioning in Ansible; static IPs by hand.
- Surface Wi-Fi power saving stays on until it causes problems.

### Tool gotchas

- **Ansible:** `ansible-lint` needs `ansible/.ansible-lint` (excludes
  `collections/`, offline) or it crawls `/mnt/c` for ages.
  `ansible-config dump` opens a pager. Ad-hoc JSON callback needs
  `ANSIBLE_LOAD_CALLBACK_PLUGINS=1`.
- **kubectl:** `-w` watches one resource type only. `kubectl run --rm -it` with
  a short command prints its output twice (harmless).
- **Git Bash:** a crashing forked `bash.exe` drops `bash.exe.stackdump` into
  the cwd (ignored via `*.stackdump`); prefer absolute paths.
- **Windows:** `New-NetIPAddress` on a DHCP adapter turns DHCP off.
- **Checksums:** compare sorted file lists with `LC_ALL=C sort` (busybox and
  GNU sort differ otherwise).
- **neonode1's console** can show stale scrollback; don't read it as current.
