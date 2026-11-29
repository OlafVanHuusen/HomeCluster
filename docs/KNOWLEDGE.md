# Home cluster: knowledge file

Everything needed to understand, access and operate the home k3s cluster and
this repo. **State as of 2026-11-29.**

The roadmap, decisions and detailed history live in the plan file
`../home-cluster-summary.md` (next to this repo, not in Git). This file is the
operator's handbook: what exists, how to reach it, how to run it.

---

## 1. Status at a glance

- **k3s HA cluster** (v1.37.2+k3s1, embedded etcd) on 3 nodes: neonode1,
  neonode2, surface. All three are control-plane + etcd voters, all on Wi-Fi.
- **Live on the cluster:** `str8ts.clicque.de` (since 2026-11-25) and
  `moodswings.clicque.de` (since 2026-11-27), via the Cloudflare tunnel
  `home-cluster` (2 cloudflared pods). A full parallel copy of Wgenial is
  healthy at `wgenial-k8s.clicque.de`; production Wgenial is still on the
  Surface.
- **Still on the Surface (Docker):** sd-tacta, sd-wgenial, unstable-unicorns,
  rps-* (MySQL), plus the agent pipeline. `sd-hello` and `sd-probe` were
  retired on 2026-11-28; keep `sd-tacta` there for now.
- **Open problems:** neonode2's RTL8723BE receive path still drops despite the
  rollback from kernel 7.0.0-44 (§9.1), the PC is only a temporary backup
  target (§9.4), and cluster images are pinned while the pipeline doesn't
  update them (§9.5).

| Phase | What | Status |
|---|---|---|
| 0 | Hardware inventory | ✅ |
| 1 | Buy gear (switch, cables, backup box) | ⏸ deferred, no purchases for now |
| 2 | Ubuntu Server, SSH keys, static IPs | ✅ |
| 3 | Ansible repo, base role, netplan | ✅ |
| 4 | k3s HA + kubectl hands-on | ✅ |
| 5 | Backup box + S3 target for etcd snapshots | ⏸ no hardware |
| 6 | Move the websites in | 🔄 2 live + Wgenial parallel copy |
| 7 | Backups, Longhorn, off-site, GitOps, monitoring, kube-vip, VLANs | 🔄 PC PVC backups done |
| 8 | Retire the Surface's Docker/CasaOS setup | – |

---

## 2. Hardware and network

| | neonode1 | neonode2 | surface |
|---|---|---|---|
| Model | HP 255 G6 | Lenovo B50-70 | Surface Go 2 |
| CPU / RAM | AMD A6-9220 2C / 8 GB | i3-4030U 2C4T / 8 GB | m3-8100Y 2C4T / 8 GB |
| Disk | 1 TB HDD (fsync p99 78 ms) | 500 GB HDD (91 ms) | 128 GB NVMe (1.8 ms) |
| OS / kernel | Ubuntu Server 26.04, 7.0.0-43 (-44 installed, not booted) | Ubuntu Server 26.04, 7.0.0-43 (GRUB-pinned; -44 installed) | Ubuntu Desktop 24.04.5 |
| Wi-Fi chip / iface | Intel 3168 (`iwlwifi`) / `wlp3s0` | Realtek `rtl8723be` / `wlp9s0` | `wlp1s0` (NetworkManager) |
| Ethernet | `enp2s0` (unused) | `enp8s0` (unused) | none |
| IP (static) | 192.168.178.210 | 192.168.178.211 | 192.168.178.212 |

- **Router:** FRITZ!Box 7430, `192.168.178.1` (gateway + DNS), DHCP pool
  `.20–.150`. Reserved: nodes `.210–.212`, VIPs `.220–.229` (kube-vip later).
- **Extender:** TP-Link "HomeWiFi_EXT" (BSSID `xx:xx:xx:xx:xx:xx`) does
  MAC-NAT: the LAN sees its clients as `xx:xx:xx:xx:xx:xx` → DHCP
  reservations don't work → static IPs on the machines. Every node knows both
  SSIDs ("HomeWiFi_EXT" first, "HomeWiFi" as fallback, same
  password; fallback tested: ~40 s gap, IP kept).
- **Power meters:** Shelly Plug M Gen3 plugs (HTTP RPC, no auth:
  `http://<ip>/rpc/Switch.GetStatus?id=0` → `apower`). Their IPs changed with
  the router swap (were `.5`/`.6`), new ones not found yet.
- **Boot stick** (USB): `w.sh` (Wi-Fi diagnosis → `wifi-log.txt`) and
  `wifi.sh` (interactive netplan Wi-Fi setup) for a node without network.
- Wi-Fi power saving is off on neonode1/2 and on (default) on the Surface.
- The laptop batteries act as a UPS. neonode2 is capped at ~60 %
  (`Long_Life`); neonode1 has no charge limit.
- **Accepted single points of failure:** router, extender, home power,
  internet.

---

## 3. Access

### SSH (from the Windows PC)

`~/.ssh/config` aliases with `HostKeyAlias` (host keys don't depend on IPs):

| Alias | User | Notes |
|---|---|---|
| `neonode1`, `neonode2` | `neo` | key `~/.ssh/id_ed25519`, NOPASSWD sudo, key-only login |
| `surface` | `neo` | same key; password login still allowed |
| `surface-dev` | `claudedev` | key `id_ed25519_surface_dev`; runs the agent pipeline (docker group, no sudo) |

- Windows gotcha: rewriting a file in `~/.ssh` gives it an ACL that Windows
  OpenSSH rejects → `icacls <file> /inheritance:r` + grant user/SYSTEM/Admins
  full access. Git Bash's ssh doesn't care.
- First SSH after idle can take 1–4 s, pings over Wi-Fi 400–1200 ms (extender).
- Backup of the PC's SSH config: `~/.ssh/config.bak-2026-11-12`.

### Control node (WSL)

- Distro **`Ubuntu-26.04`** (NOT the default distro): `wsl -d Ubuntu-26.04`,
  user `lclic`. Setup steps are in `README.md`.
- ansible-core 2.22.0 + ansible-lint 26.11.0 via pipx. k3s-ansible also
  needs `netaddr` in the same venv (for `ansible.utils.ipwrap`):
  `pipx inject ansible-core netaddr` (not in the README setup steps yet).
- Repo is used in place from `/mnt/c/Users/lclic/IdeaProjects/Remove Dev + general Home Server stuff/HomeNetworkStuff`
  (needs the `metadata` mount option, else Ansible ignores `ansible.cfg`).
- `kubectl` v1.37.2 in `~/.local/bin`, kubeconfig context **`home`** →
  `https://192.168.178.210:6443`. If neonode1 is down:
  `kubectl --server https://192.168.178.211:6443 ...`.
- On the nodes themselves: `sudo kubectl` (k3s config is 0600).
- SSH from inside WSL is unreliable; for quick checks use Git Bash
  `ssh neonode1`. Multi-step kubectl jobs: write a script and run it with
  `wsl -d Ubuntu-26.04 -- bash -l /mnt/c/.../script.sh` (nested quoting
  through PowerShell → wsl → bash breaks easily).

### Secrets (none are in Git in plain text)

| Secret | Where |
|---|---|
| Ansible vault password | WSL `~/.ansible/vault-pass` (+ password manager) |
| Wi-Fi PSK, k3s join token | `ansible/inventory/group_vars/all/vault.yml` (encrypted: `vault_wifi_psk`, `vault_k3s_token`) |
| `home-cluster` tunnel token | WSL `~/.secrets/cf-home-cluster-token` → k8s Secret `sites/cloudflared-token` (created by hand) |
| Surface tunnel token | on the cloudflared command line on the Surface (visible in `ps`, to-do) |
| GHCR pull login | claudedev's `~/.docker/config.json` on the Surface (30-day PAT; renewed 2026-11-18) → k8s Secret `sites/ghcr-pull` (created by hand; currently used by Wgenial) |
| Restic repository password | Windows DPAPI file `%LOCALAPPDATA%\HomeClusterBackup\restic-password.dpapi`; decryptable only by this Windows user on this PC |

### Web UIs and accounts

- **Cloudflare dashboard** (Zero Trust → Networks → Tunnels): tunnel
  `home-cluster` (cluster) and the Surface's tunnel. Public hostnames
  (routes) and DNS CNAMEs are managed there by hand.
- **GitHub:** `OlafVanHuusen/HomeNetworkStuff` (this repo, private),
  `OlafVanHuusen/remoteClaudeCode` (agent pipeline). Images on GHCR
  (`ghcr.io/olafvanhuusen/...`; `sd-str8ts` and `moodswings` are public).
- **CasaOS** on the Surface: `http://192.168.178.212` (has a web terminal).
- **Tailscale** on the Surface (`100.64.113.23`): only for the phone.

---

## 4. Repo layout

```
README.md                 control-node setup + Ansible basics
docs/KNOWLEDGE.md         this file
ansible/
  ansible.cfg             inventory, roles, vault password file
  requirements.yml        pinned collections (k3s-ansible pinned to a commit)
  site.yml                play 1: read-only sanity check; play 2: base role
  k3s.yml                 k3s cluster (prereq, AppArmor fix, servers, add-ons)
  inventory/
    hosts.yml             groups: cluster, base (neonode1/2), k3s_server
    group_vars/all/       LAN, SSIDs, connection; vault.yml (encrypted)
    group_vars/k3s_server.yml   k3s version + config.yaml
    host_vars/<host>.yml  static IP, Wi-Fi iface, per-host switches
  roles/base/             base OS setup (one tasks file per topic)
  roles/k3s_apparmor_fix/ TEMPORARY Ubuntu 26.04 AppArmor workaround
k8s/
  hello/                  learning app: whoami ×3, NodePort :30080
  sites/                  ns "sites": public websites + cloudflared
    cloudflared/  str8ts/  moodswings/  wgenial/
  backup/targets.json     every PVC and its application-aware backup profile
  tools/                  PVC restore/export helpers + Windows backup runner
```

---

## 5. Ansible

Run everything from `ansible/` in WSL. Before a real run:
`ansible-lint` and `--check --diff`.

### Inventory groups

- `cluster`: all 3 nodes (sanity play).
- `base`: neonode1, neonode2 only. The Surface isn't managed by the base role
  (production host, different setup); its host_vars describe its current
  state so it could join later without changes.
- `k3s_server`: all 3. **Order matters:** the first host (neonode1)
  bootstrapped etcd.

### `site.yml` + base role

```bash
ansible-playbook site.yml                          # everything
ansible-playbook site.yml --limit neonode2 --tags wifidriver
```

| Tag | What it manages |
|---|---|
| `packages` | iw, chrony |
| `sudo` | NOPASSWD sudo for `neo` |
| `ssh` | key-only login (`sshd_config.d/10-no-password.conf`) |
| `lid` | ignore lid close (logind drop-in) |
| `powersave` | udev rule: Wi-Fi power saving off |
| `time` | chrony, TZ UTC, `chrony-onoffline.timer` (chrony sources stuck offline after Wi-Fi reconnects) |
| `battery` | charge limit via tmpfiles.d (`base_battery_charge_types`) |
| `wifidriver` | `/etc/modprobe.d/wifi-options.conf` from `base_wifi_module_options`; change → reload modules listed in `base_wifi_module_reload_modules`, netplan apply, restart k3s (~90 s pod-network gap) |
| `watchdog` | `wifi-watchdog.timer` (neonode1): pings the gateway every minute, 3 fails → `rmmod`/`modprobe` driver, netplan apply, restart k3s; 15 min cooldown; `journalctl -u wifi-watchdog` |
| `network` | netplan `/etc/netplan/02-wifi.yaml` (both SSIDs, static IP, `accept-ra: true`); runs last; auto-rollback after 180 s if the node doesn't come back. Can't change a node's IP (do IP moves by hand, plan §9). Rollback path not tested live yet. |

Bootstrap a fresh node still on DHCP: `-e ansible_host=<dhcp-ip> --limit <host>`.

### `k3s.yml`

Uses the `k3s.orchestration` collection (k3s-io/k3s-ansible, pinned commit).
**Not idempotent:** every full run restarts k3s on every server, one at a
time (`serial: 1`, waits for etcd voter status).

```bash
ansible-playbook k3s.yml                    # all servers (rolling)
ansible-playbook k3s.yml --tags apparmor    # only the AppArmor fix (no restart)
ansible-playbook k3s.yml --tags addons      # only CoreDNS → 2 replicas
```

k3s config (`group_vars/k3s_server.yml`): node-ip + flannel-iface pinned,
traefik + servicelb disabled (CasaOS holds :80; traffic comes via
cloudflared), etcd heartbeat 500 ms / election 5000 ms (Wi-Fi + HDD),
`config.yaml` mode 0600. Upstream bug: `--tags kubeconfig` doesn't fetch the
kubeconfig.

---

## 6. Kubernetes

### What runs

| Namespace | Workload | Details |
|---|---|---|
| `kube-system` | CoreDNS ×2, local-path-provisioner, metrics-server | k3s add-ons |
| `hello` | `whoami` ×3 (traefik/whoami) | learning app, `http://<any node>:30080` |
| `sites` | `cloudflared` ×2 | tunnel `home-cluster`, `cloudflare/cloudflared:2026.11.2`, token from Secret `cloudflared-token`, liveness on `/ready` |
| `sites` | `str8ts` ×2 | static nginx, image pinned by digest, Service `trafficDistribution: PreferSameNode`, `preStop` sleep 5 s |
| `sites` | `moodswings` ×1 | node + socket.io, SQLite; local-path PVC `moodswings-data` (1 Gi) **on neonode2**; `Recreate`; runs as uid 1000 with `command: [node, server/index.js]` (skips the image's gosu entrypoint) |
| `sites` | `wgenial` ×1 | parallel test copy; SvelteKit + SQLite; local-path PVC `wgenial-data` (1 Gi) **on neonode1**; `Recreate`; exact Surface image digest; private GHCR pull via manually-created Secret `ghcr-pull` |

### Traffic path

```
visitor → Cloudflare edge → tunnel "home-cluster" → cloudflared pod
        → Service <app>.sites.svc.cluster.local:80 → app pod
```

Routes (public hostname → service URL) are set in the Cloudflare dashboard,
not in Git. Current routes: `str8ts.clicque.de`, `moodswings.clicque.de`, and
the test route `wgenial-k8s.clicque.de` →
`http://wgenial.sites.svc.cluster.local:80`.

### Recipe: moving a site from the Surface

1. Write manifests in `k8s/sites/<app>/` (Deployment pinned by digest,
   ClusterIP Service). Stateful → PVC + 1 replica + `Recreate`.
2. Stateful only: stop the Surface container, tar its data
   (`ssh surface 'sudo tar -C <data dir> -cf - <dirs>' > app.tar`), scale the
   app to 0, `k8s/tools/pvc-load.sh sites <pvc> app.tar [node]`, compare
   checksums, scale up.
3. Test route `<app>-k8s.clicque.de` on `home-cluster`, test in a browser.
4. Cutover in the dashboard: delete the hostname on the Surface tunnel →
   delete the DNS CNAME → add the hostname on `home-cluster`. Expect ~75 s of
   errors. Then delete the test route + its DNS record.
5. Leave the Surface container as fallback (stateless: running; stateful:
   stopped, so there is only one live copy of the data).

Rollback = reverse step 4 with the Surface service URL (str8ts
`http://localhost:8103`, moodswings `http://localhost:8101` after
`docker start sd-moodswings` and copying the PVC data back first).

### Things learned in tests

- Deleting a stateless pod: 0 failed requests. `poweroff` of a node: 1/430
  failed; node NotReady after ~67 s, pods replaced after the 300 s default
  toleration; etcd kept quorum.
- Cross-node pod traffic (VXLAN over Wi-Fi) ≈ 13 ms median vs 0.6 ms local →
  `PreferSameNode` for small stateless apps.
- `topologySpreadConstraints` with `ScheduleAnyway` only spread pods when
  they're created. After a node problem pods stay where they landed (today
  neonode1 runs no app pods) → `kubectl -n sites rollout restart deploy/<app>`
  to spread them again.

---

## 7. The Surface (production Docker host)

- Containers (ports bound to `127.0.0.1`, served by its own cloudflared
  tunnel): `sd-moodswings` 8101 (**stopped**, moved), `sd-wgenial` 8102,
  `sd-str8ts` 8103 (fallback), `sd-tacta` 8104,
  `unstable-unicorns` 8001/8081, `rps-frontend-prod` 3000,
  `rps-backend-prod` **0.0.0.0:8080** (LAN-exposed), `rps-mysql-prod`,
  `watchtower` (updates unstable-unicorns). `sd-hello` and `sd-probe` were
  deleted on 2026-11-28.
- `sd-wgenial` remains the production copy. On 2026-11-28 a consistent live
  SQLite snapshot plus uploads and the backup tree was copied to the cluster;
  the Surface container was not stopped or changed.
- **Agent pipeline** (`../remoteClaudeCode/`, read its `docs/KNOWLEDGE.md`):
  GitHub issue with label → Claude implements → Codex reviews → owner merges
  → GHCR image → `deployctl` deploys via Compose on ports 8100–8199 →
  `<slug>.clicque.de`. Runs as `claudedev` with systemd user timers.
- **Pipeline status (last checked 2026-11-18, may be stale):** timers, codex
  and gh logins OK, but the Claude CLI login as claudedev had expired ("OAuth
  session expired" → wgenial#11 blocked; needs an interactive re-login as
  claudedev, then `agentctl retry`). tacta#1 blocked (3× NO-GO review). PR
  previews (`pr-<n>-<slug>.clicque.de`, commit 79deb2d) are coded but **not
  installed** on the host; the host's deployctl also lacks the watchdog
  (f91e983). claudedev's `gh` token lacks `read:packages`. The GHCR login in
  `~/.docker/config.json` is a 30-day PAT → pulls fail ("denied") when it
  expires (happened 2026-10-19 → fixed 2026-11-18). The pipeline's docs still
  list the Surface's old IP 192.168.2.148.
- **unstable-unicorns:** public image
  `ghcr.io/kathiaurina/unstable-unicorns:latest`, Compose project in
  `/DATA/Stuff`, updated by watchtower (label-enable, every 5 min, anonymous
  pulls).
- **RPS arena:** built and deployed by a self-hosted GitHub Actions runner
  (user neo, `/home/neo/actions-runner`, systemd unit
  `actions.runner.OlafVanHuusen-RockPaperScissorsArena.surface-rpsarena`).
  `deploy.yaml` is `workflow_dispatch` only → never auto-deploys (last deploy
  2026-03-15).
- Leftovers (not running): `cardmarketdashboard-*` and `postgres:16-alpine`
  images, ~30 exited `rps-bot-*` containers.
- **Network:** static `192.168.178.212` via NetworkManager profiles
  "HomeWiFi_EXT" (uuid `45b6b3b7-aff7-4d9a-bd98-2d21d28bea08`) + clone
  "HomeWiFi"; DHCP backup
  `/root/90-NM-45b6b3b7-aff7-4d9a-bd98-2d21d28bea08.yaml.dhcp.bak`. polkit
  denies `nmcli` changes over SSH → use `sudo nmcli`. Old profiles
  (OldRouterWiFi ×3, ShellyPlugMG3 setup) are still there.
- Differs from the laptops: timezone Europe/Berlin (pipeline timers may rely
  on it), timesyncd instead of chrony, SSH password login on, Wi-Fi powersave
  on (decided 2026-11-25: stays on until it causes problems).
- **After any network/IP change: `sudo systemctl restart cloudflared`** on the
  Surface, otherwise every site there returns 502.

---

## 8. Runbooks

```bash
# Cluster health (WSL)
kubectl get nodes -o wide
kubectl get pods -A -o wide
kubectl -n kube-system get pods -l k8s-app=kube-dns

# Maintenance on a node
kubectl drain <node> --ignore-daemonsets --delete-emptydir-data
kubectl uncordon <node>

# neonode2 Wi-Fi drops (Git Bash)
ssh neonode2 'sudo journalctl -k -b | grep -c "AP off"'

# Wi-Fi watchdog log (neonode1)
ssh neonode1 'journalctl -u wifi-watchdog --since today'
```

### PC-based PVC backups (temporary phase 7a target)

- Windows Scheduled Task `HomeCluster-PVC-Backup` runs every day at 13:00
  local time. Missed runs start after the PC is back and this Windows user logs
  in; failed runs retry every two hours, up to five times. It also runs on
  battery and refuses overlapping instances.
- Entry point: `k8s/tools/run-pvc-backup.ps1`. Logs are written to
  `D:\HomeServerBackups\logs`. Run the script manually in PowerShell for an
  on-demand backup.
- `k8s/backup/targets.json` is the registry. The exporter refuses to run if a
  current PVC is not registered, so every new stateful service needs a target
  and a suitable consistency profile. The current SQLite profile uses the
  application's `better-sqlite3` to make and integrity-check an online copy.
- Data path: make the consistent archive in the application pod's `/tmp`,
  briefly copy the completed archive to a hidden directory on its PVC, stream
  it from the owning node over SSH, compare SHA-256, then remove all staging
  files. Bulk data does not use `kubectl cp`.
- The encrypted Restic repository is
  `D:\HomeServerBackups\home-cluster-restic`; current export staging is next
  to it. Retention is 7 daily, 7 weekly, 7 monthly and 7 yearly snapshots.
  List snapshots by running the Restic executable with `-r` and that path
  after loading the DPAPI-protected password.
- Kubernetes has no generic built-in command that makes application-consistent
  backups of arbitrary local-path PVCs. CSI snapshots also require a capable
  storage driver and are not automatically database-consistent. The longer
  term direction is Velero with Kopia and object storage (plus database hooks),
  once the backup box exists.
- Upstream Kubernetes issue
  [`kubernetes/kubernetes#142376`](https://github.com/kubernetes/kubernetes/issues/142376)
  can truncate an
  exec/cp stream when the remote process exits before buffered output drains.
  That is why the exporter uses SSH as the actual file-transfer protocol.

- **After any Wi-Fi driver reload** (manual or watchdog):
  `sudo systemctl restart k3s` on that node. Unloading the driver deletes the
  VXLAN device `flannel.1`; flannel recreates it without routes → the node is
  cut off from the pod network.
- **Safe remote network change** (IP moves): schedule a rollback first
  (`systemd-run --on-active=180 --unit=netrollback ...`), apply via
  `systemd-run --on-active=2 ...`, SSH to the new IP, then
  `systemctl stop netrollback.timer`. Netplan backups on the laptops:
  `/root/02-wifi.yaml.*.bak`.
- **k3s upgrade:** bump `k3s_version`, run `k3s.yml`; check the release
  notes' containerd version (AppArmor fix, §9.2).

---

## 9. Known issues

1. **neonode2 RTL8723BE receive stalls.** `rtlwifi: AP off, try to reconnect
   now` means five consecutive two-second watchdog periods with no received
   beacon and no unicast traffic. Signal is strong (~-35 dBm average), stable
   neonode1 is weaker on the same extender, and TX retry/failure counters are
   clean: this is the Realtek card/driver/PCI receive path going deaf, not weak
   RF. Reconnects repeatedly produce an IOMMU/DMA warning through
   `_rtl8723be_return_beacon_queue_skb`. The strongest mechanism to test is
   PCIe ASPM: BIOS/ACPI says ASPM is unsupported and the kernel says it disabled
   it, but the link still shows L0s/L1 and the module has `aspm=1`.
   `fwlps=0` did not help. Kernel **7.0.0-44** strongly amplified the fault
   (156 events in ~71 h versus 2 and 5 in week-long `-43` boots), but the Wi-Fi
   module source hashes are identical and current `-43` still reproduced two
   events under transfer work, so `-44` is an amplifier rather than the whole
   cause. GRUB remains pinned to `7.0.0-43`; retain it as rollback when testing
   `-45` or later. The controlled `aspm=0` test started 2026-11-29 00:47 UTC
   on `-43`: the live module parameter is `0`, PCI `LnkCtl` reports ASPM
   disabled, ordinary Wi-Fi power saving remains off, and the starting count
   is 2 `AP off` events from before the change. Check the delta after one hour,
   then observe 24–48 h and run one bounded SSH transfer. Permanent reliability
   fix for an etcd voter is Ethernet or a better-supported adapter.
2. **Ubuntu 26.04 AppArmor bug** (kernel ≥ 7.0.0-42): processes in one
   container can't signal each other (gosu hangs). Temporary role
   `k3s_apparmor_fix` installs a fixed profile. Remove once k3s ships a
   containerd with PR #14487 (probably ≥ 2.3.8; k3s v1.37.2 has 2.3.7).
   Removal steps are at the top of `roles/k3s_apparmor_fix/tasks/main.yml`.
3. **etcd on HDD + Wi-Fi** is practice only. Production target: wired + SSD.
4. **PC PVC backups are operational but temporary.** Automated,
   application-consistent backups of both current PVCs started 2026-11-29;
   the initial Restic repository check found no errors and the real scheduled
   task completed with result code 0. The PC is outside the cluster, which is
   good failure-domain separation, but it is still in the same home and is not
   append-only/off-site. `moodswings-data` and `wgenial-data` also remain
   single-node local-path volumes between backups, and etcd snapshots remain
   local only. Move the repository to a dedicated backup box/object store and
   add an encrypted off-site copy later.
5. **Pinned images:** cluster apps use image digests; the pipeline still
   deploys only to the Surface → app updates don't reach the cluster until
   the manifests are bumped or the pipeline targets the cluster.
6. **API endpoint = neonode1 only** (kubeconfig + join address) until kube-vip.
7. Surface cloudflared token is visible in `ps`.

---

## 10. What's next

1. neonode2: controlled `rtl8723be aspm=0` test on kernel 7.0.0-43, then the
   lower-probability Bluetooth/extender/IOMMU tests only if needed.
2. Exercise the Wgenial parallel copy through its test hostname.
3. Move only the stateless RPS frontend as the next practice migration; keep
   its backend, Docker sandboxes, and MySQL on the Surface.
4. Pilot Longhorn with the disposable Wgenial copy now that automated off-node
   PVC backups exist. Do not block easy stateless moves on the rest of phase 7.
5. Decide how apps get updated on the cluster (agent pipeline → k8s, or
   GitOps), then revisit `unstable-unicorns` after its rewrite. Full RPS arena
   remains last: its backend starts bot containers via `docker.sock`, and its
   MySQL volume is about 8 GB.
6. Phase 5 backup box (Futro S720?) + off-site (Hetzner Storage Box or
   family), then the remaining phase 7 work (kube-vip, monitoring, GitOps,
   VLANs).
7. Smaller to-dos: Surface cloudflared token → root-only file; Shelly plug
   IPs (`/rpc/Switch.GetStatus?id=0`); neonode1 BIOS charge limit; old Wi-Fi
   profiles on the Surface; SSH/Ansible hardening; later more nodes
   (Futro S930 / S940n, ≥ 8 GB RAM + fio test before joining etcd).

---

## 11. Decisions and gotchas

### Standing decisions

- Cluster = neonode1, neonode2, Surface (3 etcd voters). Laptop C (Core 2 Duo)
  dropped. More hardware later (plan §10).
- etcd over Wi-Fi + HDD is accepted for practice; wired + SSD is the
  production target. No purchases or cabling for now.
- The plan file (`../home-cluster-summary.md`) is the single source of truth
  for the roadmap; everything for the project lives in its folder.

### Tool gotchas

- **Ansible:** `ansible-lint` needs `ansible/.ansible-lint` (excludes
  `collections/`, offline), otherwise it crawls `/mnt/c` for ages.
  `ansible-config dump` opens a pager. Ad-hoc `ansible` with a JSON callback
  needs `ANSIBLE_LOAD_CALLBACK_PLUGINS=1`.
- **kubectl:** `-w` watches only one resource type. `kubectl run --rm -it`
  with a short command prints its output twice (attach fallback), harmless.
  whoami's `/api` JSON keys are lowercase.
- **Git Bash:** a crashing forked `bash.exe` drops `bash.exe.stackdump` into
  the current directory (ignored via `*.stackdump`). Prefer absolute paths
  over `cd` into repo folders. Git Bash also mangles `/mnt/c/...` paths →
  call `wsl` from PowerShell.
- **Windows:** `New-NetIPAddress` on a DHCP network adapter turns DHCP off for
  it.
- **neonode1's physical console** can show stale scrollback (e.g. an old
  `ip a` with 192.168.2.x from the previous router), not the current state.
