# Home cluster: knowledge file

Everything needed to understand, access and operate the home k3s cluster and
this repo. **State as of 2026-12-02.**

The roadmap, decisions and detailed history live in the plan file
`../home-cluster-summary.md` (next to this repo, not in Git). This file is the
operator's handbook: what exists, how to reach it, how to run it.

---

## 1. Status at a glance

- **k3s HA cluster** (v1.37.4+k3s1 since 2026-12-17, embedded etcd) on 4 nodes since
  2026-12-16: **3 control-plane + etcd voters** neonode3 (first server / API
  endpoint `.213`), neonode2, surface; **neonode1 = agent** (worker only).
  neonode1/2/3 are wired; only the Surface is on Wi-Fi.
- **Re-shuffle (decided 2026-12-05) done 2026-12-16:** neonode2 on a 128 GB
  SATA SSD + Ethernet, back in etcd; neonode1 out of etcd → agent, moved to
  Ethernet (`enp2s0`, same IP `.210`). Leftovers: Longhorn replica nodes,
  kube-vip (§10 item 8).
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

| | neonode1 | neonode2 | surface | neonode3 |
|---|---|---|---|---|
| Model | HP 255 G6 | Lenovo B50-70 | Surface Go 2 | Fujitsu Futro S940n (fanless thin client) |
| CPU / RAM | AMD A6-9220 2C / 8 GB | i3-4030U 2C4T / 8 GB | m3-8100Y 2C4T / 8 GB | Pentium Silver J5005 4C4T / 4 GB DDR4 (3.3 GiB visible; 1 of 2 slots free, BIOS max 8 GB) |
| k3s role | agent (since 2026-12-16) | server + etcd | server + etcd | server + etcd, first server |
| Disk | 1 TB HDD (fsync p99 78 ms) | KingSpec 128 GB SATA SSD since 2026-12-06 (3.3 ms) | 128 GB NVMe (1.8 ms) | 32 GB M.2 SATA SSD (5.3 ms) |
| OS / kernel | Ubuntu Server 26.04, 7.0.0-44 | Ubuntu Server 26.04 (fresh 2026-12-06), 7.0.0-44 | Ubuntu Desktop 24.04.5 | Ubuntu Server 26.04, 7.0.0-44 |
| Wi-Fi chip / iface | Intel 3168 (`iwlwifi`) / `wlp3s0` (unused since 2026-12-16) | Realtek `rtl8723be` / `wlp9s0` (unused) | `wlp1s0` (NetworkManager, **in use**) | none |
| Ethernet | `enp2s0` (1 Gbit/s, **in use**) | `enp8s0` (**in use**) | none | `eno1` (RTL8111, 1 Gbit/s, **in use**) |
| IP (static) | 192.168.178.210 | 192.168.178.211 | 192.168.178.212 | 192.168.178.213 |

Wired nodes keep their static IP in `/etc/netplan/00-installer-config.yaml`
(set by hand, `base_netplan_manage: false`); neonode1's old Wi-Fi netplan is
in `/root/02-wifi.yaml.pre-wired`, its Wi-Fi watchdog timer is disabled.
| Location | | | | at the LAN switch in the uninsulated roof space |

- **Router:** FRITZ!Box 7430, `192.168.178.1` (gateway + DNS), DHCP pool
  `.20–.150`. Reserved: nodes `.210–.213`, VIPs `.220–.229` (kube-vip later).
- **Extender:** TP-Link "HomeWiFi_EXT" (BSSID `xx:xx:xx:xx:xx:xx`) does
  MAC-NAT: the LAN sees its clients as `xx:xx:xx:xx:xx:xx` → DHCP
  reservations don't work → static IPs on the machines. Every node knows both
  SSIDs ("HomeWiFi_EXT" first, "HomeWiFi" as fallback, same
  password; fallback tested: ~40 s gap, IP kept).
- **Power meters:** Shelly Plug M Gen3 plugs (HTTP RPC, no auth:
  `http://<ip>/rpc/Switch.GetStatus?id=0` → `apower`). Their IPs changed with
  the router swap (were `.5`/`.6`), new ones not found yet.
- **Boot stick** (USB, Ubuntu Server 26.04 installer written by Rufus as
  FAT32): `w.sh` (Wi-Fi diagnosis → `wifi-log.txt`) and `wifi.sh`
  (interactive netplan Wi-Fi setup) for a node without network. Since
  2026-12-02 also **memtest86+ 9.00** (`boot/memtest86plus-x64`, two extra
  GRUB menu entries; UEFI needs Secure Boot off; original menu in
  `boot/grub/grub.cfg.bak`).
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
| `neonode3` | `neo` | same key + NOPASSWD sudo; password SSH login still on until the base role runs |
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
- Repo is used in place from `/mnt/c/Users/lclic/IdeaProjects/Remove Dev + general Home Server stuff/HomeCluster`
  (needs the `metadata` mount option, else Ansible ignores `ansible.cfg`).
- `kubectl` v1.37.2 in `~/.local/bin`, kubeconfig context **`home`** →
  `https://192.168.178.213:6443` (neonode3, since 2026-12-16; backup of the
  old config `~/.kube/config.bak-2026-12-16`). If neonode3 is down:
  `kubectl --server https://192.168.178.211:6443 ...` (or `.212`).
- On the nodes themselves: `sudo kubectl` (k3s config is 0600).
- SSH from WSL (no aliases): `ssh -o HostKeyAlias=<node> neo@<ip>`; the
  known_hosts entries are keyed by inventory name. **When the PC's university
  VPN is on, Windows ssh (Git Bash/PowerShell) can't reach the LAN
  ("connect: Permission denied") but WSL can** (2026-12-16). Without VPN Git
  Bash `ssh neonode1` works too. Multi-step kubectl jobs: write a script and run it with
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
| Restic repository password | Windows DPAPI file `%LOCALAPPDATA%\HomeClusterBackup\restic-password.dpapi`; decryptable only by this Windows user on this PC. Copy in the password manager (2026-12-17) |

### Web UIs and accounts

- **Cloudflare dashboard** (Zero Trust → Networks → Tunnels): tunnel
  `home-cluster` (cluster) and the Surface's tunnel. Public hostnames
  (routes) and DNS CNAMEs are managed there by hand.
- **GitHub:** `OlafVanHuusen/HomeCluster` (this repo, private; named HomeNetworkStuff until 2026-12-17),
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
  k3s.yml                 k3s cluster (prereq, servers, agents, add-ons)
  inventory/
    hosts.yml             groups: cluster, base (neonode1/2), k3s_server
    group_vars/all/       LAN, SSIDs, connection; vault.yml (encrypted)
    group_vars/k3s_server.yml   k3s version + config.yaml
    host_vars/<host>.yml  static IP, Wi-Fi iface, per-host switches
  roles/base/             base OS setup (one tasks file per topic)
k8s/
  hello/                  learning app (NOT APPLIED, deleted 2026-12-17)
  longhorn/               Longhorn HelmChart (NOT APPLIED, uninstalled 2026-12-17)
  kube-system/            PDB for k3s's CoreDNS
  storage/                StorageClass local-path-retain (use for new PVCs)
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

- `cluster`: all 4 nodes (sanity play).
- `base`: neonode1, neonode2, neonode3. The Surface isn't managed by the base
  role (production host, different setup); its host_vars describe its current
  state so it could join later without changes.
- `k3s_cluster` (vars: version, token, `api_endpoint`) with children
  `k3s_server` = neonode3, neonode2, surface and `k3s_agent` = neonode1.
  **Order matters:** the first server's IP is the join address + kubectl
  endpoint (neonode3 since 2026-12-16; neonode1 originally bootstrapped etcd).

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
ansible-playbook k3s.yml                    # all servers (rolling), then agents
ansible-playbook k3s.yml --limit neonode1   # one node (server or agent)
ansible-playbook k3s.yml --tags addons      # only CoreDNS → 2 replicas
```

k3s config (`group_vars/k3s_server.yml`): node-ip + flannel-iface pinned,
traefik + servicelb disabled (CasaOS holds :80; traffic comes via
cloudflared), etcd heartbeat 500 ms / election 5000 ms (Wi-Fi + HDD),
`config.yaml` mode 0600. Agents (`group_vars/k3s_agent.yml`): node-ip +
flannel-iface only. Upstream bug: `--tags kubeconfig` doesn't fetch the
kubeconfig. Joining a server: etcd adds it as a learner first; the first k3s
start can fail with `member count is unequal` (race), systemd restarts it and
it gets promoted — re-run the play afterwards so it finishes cleanly (seen
with neonode2 2026-12-16).

### `netcheck.yml` (internet outage logger)

Role `netcheck` → systemd service on **neonode3** (wired, so Wi-Fi can't fake
outages; host-level, independent of k3s), live since 2026-12-03. Every 10 s:
ping FRITZ!Box, FRITZ!Box UPnP status (DSL sync, PPP session + uptime, sync
rates; needs "Statusinformationen über UPnP übertragen" on), TTL-2 ping to
1.1.1.1 (= Telekom's BNG answers "TTL exceeded"; Telekom routers drop normal
pings), pings to 1.1.1.1/8.8.8.8/9.9.9.9, DNS via router and direct. Each
round → `lan` / `dsl_down` / `ppp_down` / `isp_down` / `upstream` /
`router_dns` / `ok`. Logs only changes (+ PPP reconnects, DSL rate changes,
mtr snapshot on Telekom-side outages) to `/var/log/netcheck/events.jsonl`.
Caveat: `lan` also covers the switch/cable between neonode3 and the router.

---

## 6. Kubernetes

### What runs

| Namespace | Workload | Details |
|---|---|---|
| `kube-system` | CoreDNS ×2, local-path-provisioner, metrics-server | k3s add-ons |
| `hello` | `whoami` ×3 (traefik/whoami) | learning app, `http://<any node>:30080` |
| `sites` | `cloudflared` ×2 | tunnel `home-cluster`, `cloudflare/cloudflared:2026.11.2`, token from Secret `cloudflared-token`, liveness on `/ready` |
| `sites` | `str8ts` ×2 | static nginx, image pinned by digest, Service `trafficDistribution: PreferSameNode`, `preStop` sleep 5 s |
| `sites` | `moodswings` ×1 | node + socket.io, SQLite; local-path PVC `moodswings-data` (1 Gi) **on neonode3** (moved from neonode2 on 2026-12-02, ~2 min downtime, checksum `54b52500…` unchanged); `Recreate`; runs as uid 1000 with `command: [node, server/index.js]` (skips the image's gosu entrypoint) |
| `sites` | `wgenial` ×1 | parallel test copy; SvelteKit + SQLite; local-path PVC `wgenial-data` (1 Gi) **on neonode3** (moved from neonode1 on 2026-12-05, 39 files, per-file md5 identical); `Recreate`; exact Surface image digest; private GHCR pull via manually-created Secret `ghcr-pull` |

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

# Internet outages: router vs Telekom (neonode3)
ssh neonode3 'sudo netcheck report'       # last 7 days; `report 30` for 30
ssh neonode3 'netcheck once'              # one probe right now
ssh neonode3 'journalctl -u netcheck -f'  # live
```

### Node maintenance (drain → reboot → uncordon)

One node at a time; finish all checks before the next. Order: agent
(neonode1) → voters that are not leader → leader last. Not during the 13:00
PVC backup.

**Downtime facts.** moodswings + wgenial use local-path PVCs on **neonode3**:
their pods can't move, so draining neonode3 = both sites down until it is back
(~2–3 min). str8ts, cloudflared, CoreDNS have 2 replicas + PDBs and hard
spread, so other drains are invisible from outside.

**API server.** The kubeconfig points at neonode3 (.213). While neonode3 is
down, add `--server https://192.168.178.211:6443` to every kubectl command.

```bash
# etcdctl on a voter (neonode3 shown; use another voter if neonode3 is the target)
E='sudo etcdctl --cacert=/var/lib/rancher/k3s/server/tls/etcd/server-ca.crt
  --cert=/var/lib/rancher/k3s/server/tls/etcd/server-client.crt
  --key=/var/lib/rancher/k3s/server/tls/etcd/server-client.key
  --endpoints=https://192.168.178.213:2379,https://192.168.178.211:2379,https://192.168.178.212:2379'
```

1. **Pre-check** (all must hold, else stop):
   - `kubectl get nodes`: all Ready.
   - `$E endpoint status -w table` on a voter: 3 rows, same RAFT INDEX (±a
     few), no ERRORS, IS LEARNER false everywhere. `$E endpoint health`: 3×
     healthy. Losing one voter is fine *only* if the other two are healthy.
   - `kubectl get pdb -A`: ALLOWED DISRUPTIONS 1 everywhere.
2. **Drain:** `kubectl drain <node> --ignore-daemonsets
   --delete-emptydir-data --timeout=5m`. Hangs on a PDB = the other replica
   isn't Ready → stop, don't `--force`.
3. **Node-specific step before reboot**, e.g. one-off file removals.
4. **Reboot:** `ssh <node> 'sudo systemctl reboot'`.
5. **Post-check:**
   - `kubectl get node <node> -o wide`: Ready, expected KERNEL-VERSION.
   - Voter: `$E endpoint status -w table` → 3 rows, same raft index again.
   - `ssh <node> 'sudo journalctl -k -b | grep -c "DENIED\" operation=\"signal\""'`
     → 0 (other denials, e.g. profile `who` reading `/etc/passwd`, are
     Ubuntu's own profiles and unrelated).
6. **Uncordon:** `kubectl uncordon <node>`. Pods don't rebalance by
   themselves; that's fine (spread + PDBs only need 2 nodes).
7. **Sites:** `curl -sI https://{str8ts,moodswings,wgenial-k8s}.clicque.de`
   → 200/200/303.

### Automatic reboots (kured)

`unattended-upgrades` installs patches daily but never reboots. kured
(`k8s/kube-system/kured.yaml`, chart 6.1.0 = kured 1.23.0) reboots nodes that
have `/var/run/reboot-required`, one at a time:

1. Every 10 min inside the window **03:00–06:00 Europe/Berlin** (and
   ~1×/min for kured's metric) each node's kured pod runs
   `/usr/local/sbin/kured-guard` on the host. Exit 0 only if a reboot is
   pending, there's no hold file, every node is Ready and uncordoned, all 3
   voters' API servers report `[+]etcd-readiness ok` (that voter's own etcd
   member), and every PDB allows ≥ 1 disruption.
2. Takes the cluster-wide lock (annotation `weave.works/kured-node-lock` on
   DaemonSet `kube-system/kured`). Only one holder → one node at a time.
3. Drains (10 min timeout; on failure: uncordon, release, retry later),
   reboots.
4. After boot its kured pod uncordons the node, holds the lock 10 more
   minutes (etcd settles), then releases it. A node that never comes back
   keeps the lock forever (no TTL) → no further reboots until a human looks.

Guard files come from `ansible/kured.yml` (role `kured_guard`): script,
`/etc/kured-guard/{kubeconfig,guard.conf,hold}`. Its token belongs to
ServiceAccount `kube-system/kured-guard` (`kured-guard-rbac.yaml`: read nodes
+ PDBs, `/readyz` only).

```bash
ssh <node> 'journalctl -t kured-guard --since -1h'   # why it did/didn't reboot
kubectl -n kube-system logs ds/kured --all-pods --since=1h
kubectl -n kube-system get ds kured -o jsonpath='{.metadata.annotations}'  # lock holder
ssh <node> 'sudo /usr/local/sbin/kured-guard; echo $?'                     # dry check

# Pause all reboots (manual lock) / resume
kubectl -n kube-system annotate ds kured weave.works/kured-node-lock='{"nodeID":"manual"}'
kubectl -n kube-system annotate ds kured weave.works/kured-node-lock-
```

One host long-term: `kured_guard_hold: true` + reason in host_vars, run
`kured.yml` (none set today; the Surface's was lifted 2026-12-18). A hand-made
`/etc/kured-guard/hold` works too but the next `kured.yml` run removes it.

### PC-based PVC backups (temporary phase 7a target)

- Windows Scheduled Task `HomeCluster-PVC-Backup` runs every day at 13:00
  local time. Missed runs start after the PC is back and this Windows user logs
  in; failed runs retry every two hours, up to five times. It also runs on
  battery and refuses overlapping instances.
- Entry point: `k8s/tools/run-pvc-backup.ps1`. Logs are written to
  `D:\HomeServerBackups\logs`. Run the script manually in PowerShell for an
  on-demand backup.
- `k8s/backup/targets.json` is the registry, incl. `cluster.context` +
  `cluster.kubeSystemUid` (the exporter refuses any other cluster). Every
  current PVC must be registered (or in `ignoredPvcs`); an unregistered one
  makes the run **incomplete** (alert), the registered ones are still saved.
  Every `mounts[].source` must be a mount of that PVC in one container. The
  SQLite profile uses the app's `better-sqlite3` for an online copy +
  `integrity_check` (files and DB are copied a few seconds apart, not one
  atomic point in time).
- Data path: consistent archive in the pod's `/tmp/hcb-<run>-…`, briefly
  staged in `<first mount>/.home-cluster-backup-staging/`, streamed from the
  node over SSH, SHA-256 compared, staging removed (leftovers of crashed runs
  are deleted after 6 h). Bulk data does not use `kubectl cp`. Archive name
  `<ns>_<pvc>.tar.gz`.
- Also copies the newest scheduled **etcd snapshot** (k3s takes one every
  12 h on each voter, `/var/lib/rancher/k3s/server/db/snapshots`) from the
  first Ready voter whose newest is < 13 h old → `etcd-snapshot.db`. A
  restore also needs the server token (`vault_k3s_token`); etcd restore itself
  is untested.
- Each target is independent; exporter writes `summary.json` and exits 0
  (complete), 3 (partial) or 1 (nothing). The wrapper checks the SHA-256s,
  makes **one Restic snapshot per item** (tags `home-cluster-pvc,<ns>/<pvc>`
  or `home-cluster-etcd`), then prunes; partial → snapshots of what worked +
  failure toast. Only one exporter runs at a time (lock in
  `~/.cache/home-cluster-backup/`). `--check` resolves pods, storage and SSH
  without exporting.
- SSH uses WSL's own `ssh` first (VPN-proof), to the node's InternalIP as
  `neo` with `HostKeyAlias=<node>`. kubectl: if the context's API server
  doesn't answer, the exporter tries the voters it saw last time
  (`~/.cache/home-cluster-backup/api-servers.json`; `HOME_CLUSTER_API_SERVERS`
  overrides).
- **Alerts:** a failed run shows a Windows toast; each run also warns if the
  last successful run is older than 48 h. Background: every run failed
  silently 2026-12-06 → 12-16 (kubeconfig pointed only at the powered-off
  neonode1, then the VPN blocked Windows ssh); fixed 2026-12-16, snapshot
  `38876603`.
- The encrypted Restic repository is
  `D:\HomeServerBackups\home-cluster-restic`; current export staging is next
  to it. Retention is 7 daily, 7 weekly, 7 monthly and 7 yearly snapshots
  per item. List snapshots by running the Restic executable with `-r` and
  that path after loading the DPAPI-protected password. The 8 combined
  snapshots from before 2026-12-18 (tag `home-cluster-pvc` only, both apps
  in one) are their own retention group that never grows, so the policy
  would keep them forever; the wrapper forgets each one 90 days after it was
  taken (last one 2027-03-17).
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

### Restore drill / restoring a PVC backup

Last drill **2026-12-18, passed** (snapshot `20ccb445` of 2026-12-17 20:19,
~10 min end to end): both archives gzip-OK, uid 1000 everywhere, SQLite
`integrity_check ok`, row counts = live; loaded into fresh PVCs on neonode1,
checksums = PC side; both apps started, `/healthz` 200, moodswings serves
pages + card images, wgenial login page 200. Repeat after changes to the
exporter or `pvc-load.sh`, and at least every few months.

1. **Restic → PC** (PowerShell; password via DPAPI like
   `run-pvc-backup.ps1`): `restic -r D:\HomeServerBackups\home-cluster-restic
   restore latest --tag 'home-cluster-pvc,sites/wgenial-data' --host
   $env:COMPUTERNAME --target <dir>` (comma = both tags) →
   `<dir>\D\HomeServerBackups\home-cluster-staging\current\
   sites_wgenial-data.tar.gz`. Older state: `restic snapshots`, restore by
   ID (before 2026-12-18: one snapshot with both apps, `<ns>-<pvc>.tar.gz`).
2. **Check before loading** (WSL): `gzip -t`, `tar -tzvf` (owner `node/node`,
   folders as in `targets.json`), SQLite `pragma integrity_check`, checksum:
   `find . -type f -exec md5sum {} + | LC_ALL=C sort -k2 | md5sum`.
3. **Fresh PVC**: `kubectl apply -f k8s/backup/restore-drill/00-namespace-pvcs.yaml`
   and copy the pull secret for wgenial: `kubectl -n sites get secret
   ghcr-pull -o json | python3 -c 'import json,sys; s=json.load(sys.stdin);
   s["metadata"]={"name":"ghcr-pull","namespace":"restore-drill"};
   print(json.dumps(s))' | kubectl apply -f -` (no jq in WSL).
4. **Load** (WSL): `bash k8s/tools/pvc-load.sh --node neonode1 --expect
   data,cards restore-drill drill-moodswings-data <archive>.tar.gz` (wgenial:
   `--expect data,backups`). It re-does the step-2 checks itself, loads only
   into an empty claim and compares checksum, file count and owners
   in the volume against the archive; "OK: … matches the archive" or it
   exits non-zero.
5. **Start + test**: `kubectl apply -f k8s/backup/restore-drill/10-apps.yaml`,
   port-forward, `/healthz`, a page, in-pod `integrity_check` with the app's
   own `better-sqlite3`.
6. **Clean up the same day**: `kubectl delete ns restore-drill` (PVs are
   Delete → folders go too), delete the plaintext restore on the PC. A drill
   PVC left behind makes the 13:00 backup fail (unregistered PVC).

**`pvc-load.sh` refuses** (tested 2026-12-18): damaged/truncated gzip,
unreadable tar, absolute or `..` paths, missing `--expect` folder, failed
SQLite `integrity_check`, unbound PVC without `--node`, `--node` ≠ the bound
volume's node, any pod using the claim, an existing loader pod (= lock; a
leftover needs a manual delete), a non-empty claim. `--check-only` does only
the offline checks (use it before the downtime starts).

**Real restore into a live app** (fresh claim, old data kept):

1. Restic restore + `pvc-load.sh --check-only … <archive>`.
2. `kubectl get pv`: the app's PV must show `Retain` (both are, since
   2026-12-16). Note the PV name and node.
3. `kubectl -n sites scale deploy/<app> --replicas=0`.
4. `kubectl -n sites delete pvc <app>-data` → PV goes `Released`, its
   folder stays on the node (= fallback).
5. Recreate the claim: in `k8s/sites/<app>/00-pvc.yaml` switch
   `storageClassName` to `local-path-retain` (only possible now, the field is
   immutable), `kubectl apply` it.
6. `pvc-load.sh --node <node> --expect … sites <app>-data <archive>` (another
   node = moves the app there).
7. Scale to 1, test the site. Once happy: `kubectl delete pv <old PV>` and
   remove its folder on the node by hand.

Production Wgenial and RPS MySQL on the Surface are not in this backup.

### Longhorn pilot preparation

- **Status 2026-12-02: paused mid-way, continue later.** Longhorn itself is
  now installed via `k8s/longhorn/10-helmchart.yaml` (k3s HelmChart, committed
  bcadc5a "initial longhorn stuff"); the `longhorn-system` pods run on the
  nodes, but no volume uses it yet (Wgenial still on local-path). Its CSI
  sidecars restart a lot (20–40× in ~2 days, seen 2026-12-02), most likely API
  timeouts during neonode2's Wi-Fi drops; check this when resuming. Replica
  disks only on nodes labelled for it (`createDefaultDiskLabeledNodes`). The
  notes below are the preparation history. neonode3 (4 GB, 32 GB SSD) is not
  meant as a replica disk; it only needs `longhorn.yml` prerequisites if
  Longhorn volumes should be mountable there.
- Before the install: host prerequisites for the V1 data engine
  were applied to all three k3s nodes on 2026-11-29 with
  `ansible-playbook longhorn.yml`. The `longhorn_prereqs` role installs
  `open-iscsi`, `nfs-common` and `cryptsetup`, loads/persists `iscsi_tcp`, and
  enables `iscsid`.
- `multipathd` was active on neonode1/2 even though `multipath -ll` listed no
  managed devices. The role disables it because it can claim Longhorn iSCSI
  devices. All nodes passed the role's package/service/module verification.
- Planned pilot: Longhorn 1.13.0, V1 engine, two replicas stored only on
  neonode1 and neonode2. Do not use the Surface as a replica disk (only ~29 GiB
  free and it still hosts production Docker). This is a learning setup: two
  storage nodes, HDDs, Wi-Fi, and neonode1's two CPU cores are below Longhorn's
  production recommendations.
- `k8s/longhorn/00-namespace.yaml` was applied on 2026-11-29 because
  `longhornctl check preflight` unexpectedly requires the `longhorn-system`
  namespace to exist. The namespace is otherwise empty; Longhorn is still not
  installed. The first official preflight passed package, `iscsid`,
  `multipathd`, NFSv4 and CoreDNS checks on every node, but reported that the
  `nfs` and `dm_crypt` kernel modules were not loaded anywhere. Both are now
  loaded and persisted by the prerequisite role. The repeated official
  preflight at 03:40 local time passed every check on all three nodes with only
  `info` results and no `error` or warning section.

- **After any Wi-Fi driver reload** (manual or watchdog):
  `sudo systemctl restart k3s` on that node. Unloading the driver deletes the
  VXLAN device `flannel.1`; flannel recreates it without routes → the node is
  cut off from the pod network.
- **Safe remote network change** (IP moves): schedule a rollback first
  (`systemd-run --on-active=180 --unit=netrollback ...`), apply via
  `systemd-run --on-active=2 ...`, SSH to the new IP, then
  `systemctl stop netrollback.timer`. Netplan backups on the laptops:
  `/root/02-wifi.yaml.*.bak`.
- **k3s upgrade:** bump `k3s_version`, run `k3s.yml`.
- **Replace a dead etcd voter.** Trap: the first host in `k3s_server` gets
  `cluster-init`; if that host has an empty disk, `k3s.yml` starts a second,
  separate cluster instead of joining. So the replacement must never be first.
  1. Check the 2 survivors are voters: `kubectl get nodes`, and on a survivor
     `sudo etcdctl ... endpoint status -w table` (certs in
     `/var/lib/rancher/k3s/server/tls/etcd`).
  2. `kubectl delete node <dead>` (k3s then removes its etcd member);
     confirm with `etcdctl ... member list`.
  3. If the dead node was first in `hosts.yml`: move a survivor to the top.
     That changes `api_endpoint`: run `k3s.yml --limit <new first>`, then
     `--limit <other survivor>`, check voters after each.
  4. New/reinstalled node: OS + `site.yml --limit <node>`; a reused disk first
     gets `sudo /usr/local/bin/k3s-uninstall.sh`.
  5. `ansible-playbook k3s.yml --limit <node>` (waits until it is a voter).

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
   container can't signal each other (gosu hangs). Fixed in containerd 2.3.8
   (PR #14590), shipped with k3s v1.37.4; our workaround role
   `k3s_apparmor_fix` was removed 2026-12-17; its profile file
   `/etc/apparmor.d/k3s-cri-containerd` was deleted on all nodes the same day
   (the loaded copy stays until each reboot, then containerd loads its own).
   Docker containers use Docker's own `docker-default` profile, fixed in
   Docker 29.10.1 (moby/profiles#58). Surface updated 2026-12-18 to Docker
   29.10.2 / containerd.io 2.4.3, kured hold lifted, kured rebooted it into
   7.0.0-44: all containers up, 0 AppArmor denials. Docker's repo is not in
   unattended-upgrades → Docker updates stay manual (they restart every
   container).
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
6. **API endpoint = one node only** (neonode3 since 2026-12-16; kubeconfig +
   join address) until kube-vip. The backup exporter has its own fallback.
7. Surface cloudflared token is visible in `ps`.

---

## 10. What's next

1. neonode2: controlled `rtl8723be aspm=0` test on kernel 7.0.0-43, then the
   lower-probability Bluetooth/extender/IOMMU tests only if needed.
2. Exercise the Wgenial parallel copy through its test hostname.
3. Move only the stateless RPS frontend as the next practice migration; keep
   its backend, Docker sandboxes, and MySQL on the Surface.
4. **Continue the Longhorn pilot** (installed, paused 2026-12-02, see §8
   "Longhorn pilot preparation"). Pilot it with the disposable Wgenial copy now that automated off-node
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
   (Futro S930, ≥ 8 GB RAM + fio test before joining etcd).
8. **Node re-shuffle** (plan §11 "NEW ORDER", 2026-12-05): steps 1–4 done
   2026-12-16 (kubeconfig/join address now neonode3). Left: revisit Longhorn
   replica nodes (was neonode1/2 HDDs), kube-vip. Also: all high-restart pods
   are on the Surface (not neonode2).

---

## 11. Decisions and gotchas

### Standing decisions

- etcd voters = neonode2, neonode3, Surface; neonode1 = agent (decided
  2026-12-05, done 2026-12-16). Laptop C (Core 2 Duo) dropped. More hardware
  later (plan §10).
- etcd over Wi-Fi + HDD is accepted for practice; wired + SSD is the
  production target. First wired + SSD node = neonode3 (S940n, bought
  2026-12). It tries etcd with its stock 4 GB RAM (decided 2026-12-02,
  exception to the "≥ 8 GB before etcd" rule); otherwise it's used wherever
  it fits.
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
