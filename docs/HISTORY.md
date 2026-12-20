# History

One-time events, experiments and their numbers, oldest first. Current state:
[KNOWLEDGE.md](KNOWLEDGE.md). Open work: [TODO.md](TODO.md).

## 2026-11 · Setup

- **11-03 / 11-08:** plan written, work started. Laptop C (Core 2 Duo, 3 GB)
  dropped. Early on the router changed from a Speedport (`192.168.2.x`) to the
  FRITZ!Box 7430 (`192.168.178.x`); the Shelly plugs lost their `.5`/`.6`
  addresses then.
- **Hardware tests (phase 2):** power idle/full neonode1 8.4/33.8 W, neonode2
  8.5/18.9 W. fio p99 fdatasync: neonode1 WD 1 TB HDD 78 ms, neonode2 Seagate
  500 GB HDD 91 ms (both far above etcd's 10 ms). SMART long test on neonode1
  passed.
- **11-12:** decisions: etcd over Wi-Fi + HDD for practice with relaxed
  timeouts (heartbeat 500 / election 5000 ms), wired + SSD as the production
  target; no purchases for now. Lenovo `Long_Life` charge mode found not to
  persist across reboots → tmpfiles.d entry in the base role.
- **11-18:** Ansible repo skeleton + read-only sanity playbook. Surface GHCR
  pulls had failed since 10-19 (expired 30-day PAT in claudedev's docker
  login) → re-login. Claude CLI login of claudedev found expired (wgenial#11
  blocked).
- **11-23:** base role (sudo, ssh, lid, powersave, time, battery) + Wi-Fi
  netplan template with automatic rollback applied to neonode1/2. Surface
  capacity check: 4.5 GiB free RAM, 31 GB free disk, NVMe fio p99 1.76 ms →
  fine as a k3s server. chrony on Wi-Fi reconnect: IPv6 sources stuck offline
  → `chrony-onoffline.timer`.
- **11-24:** k3s HA v1.37.2 with neonode1 (bootstrap), neonode2, Surface as
  etcd voters, via a pinned `k3s-io/k3s-ansible` (commit `f6b040a`).
  Upstream bug: `--tags kubeconfig` doesn't fetch the kubeconfig.
- **11-25 · first app + failover:** `k8s/hello/` (whoami ×3, NodePort 30080):
  self-healing, scaling, rolling update, rollback, drain (1 of 49 requests
  failed). Lessons: CoreDNS with 1 replica = SPOF (→ 2 replicas via
  `k3s.yml --tags addons`); apps that die instantly on SIGTERM need a
  `preStop` sleep.
- **11-25 · neonode1 Wi-Fi watchdog:** the Intel 3168 firmware crashed
  ("Microcode SW error"), link "up" but dead for ~6 h. Built a watchdog timer
  (ping gateway, 3 fails → reload driver, netplan apply, restart k3s). Lesson:
  unloading a Wi-Fi driver deletes `flannel.1`; flannel recreates it without
  routes → restart k3s.
- **11-25 · str8ts on the cluster:** new tunnel `home-cluster`, cloudflared
  ×2, str8ts ×2 pinned by digest. Latency same median as the Surface (~40 ms
  TTFB) but cross-node VXLAN over Wi-Fi ≈ 13 ms vs 0.6 ms local →
  `trafficDistribution: PreferSameNode`. Failover: pod delete 0/57 failed;
  `poweroff` neonode2 → 1/430 failed, NotReady after ~67 s, pods replaced
  after the 300 s toleration, etcd kept quorum. Cutover 23:48: ~74 s of
  errors (old tunnel catch-all 404, then propagation flapping).
- **11-26/27 · moodswings + AppArmor bug:** pod crash-looped, `gosu` spun at
  100 % CPU. Cause: Ubuntu 26.04 kernels ≥ 7.0.0-42 with
  `apparmor_restrict_unprivileged_unconfined=1` stack container processes as
  `cri-containerd.apparmor.d//&unconfined`; containerd's profile only allowed
  signals to the unstacked label → processes in one container couldn't signal
  each other. Workaround role `k3s_apparmor_fix` (131 → 0 denials). The
  deployment runs as uid 1000 with `command: [node, server/index.js]` since.
  Latency vs Surface: game messages 31 vs 28 ms median. Cutover 11-27 ~00:15
  UTC: `sd-moodswings` stopped, 136 files loaded via `pvc-load.sh`, checksum
  `54b52500…` identical.
- **11-26 → 12-06 · neonode2 Realtek saga:** `rtlwifi: AP off` reconnects
  (receive path goes deaf despite −35 dBm signal). `fwlps=0` didn't help.
  Kernel 7.0.0-44 amplified it (154 events in 3 days vs 2–5 per week on -43) →
  GRUB pinned to -43, but -43 still reproduced it; driver source identical.
  Last experiment `aspm=0` (11-29). Its cloudflared pod restarted 24× in 37 h.
  Ended by putting neonode2 on Ethernet (12-06); the card is unused since.
- **11-28:** Wgenial parallel copy on the cluster (live SQLite snapshot +
  uploads from the Surface, production untouched), test route
  `wgenial-k8s.clicque.de`. `sd-hello` + `sd-probe` were declared retired but
  kept running on the Surface.
- **11-29 · PC backups (phase 7a):** daily Scheduled Task at 13:00,
  application-consistent SQLite copies, SSH transfer with SHA-256, encrypted
  Restic repo on `D:`. Longhorn V1 host prerequisites (`longhorn.yml`): open-iscsi,
  nfs-common, cryptsetup, `iscsi_tcp`/`nfs`/`dm_crypt` modules, unused
  `multipathd` disabled; official preflight passed on all three nodes.

## 2026-12 · neonode3, re-shuffle, housekeeping

- **12-02 · neonode3** (Futro S940n, eBay ~€52): offline install, static
  `.213` via the safe remote network change, wired at the roof-space switch.
  Tests: SMART ok (4279 h), fio p99 5.3 ms, 15 min stress max 69 °C at ~10 °C
  room without throttling, memtester 2300 MB ok, LAN ~112 MB/s. User decision:
  try etcd with the stock 4 GB. Joined as 4th etcd member. moodswings PVC
  moved neonode2 → neonode3 (down ~2 min, checksum unchanged).
- **12-02 · heat check:** neonode1 79–89 °C at ~13 % CPU (lid closed), neonode2
  71 °C; disabling CPU boost made no measurable difference → cooling problem
  (fan cleaning on the to-do list). Longhorn installed via HelmChart (commit
  `bcadc5a`), no volumes; its CSI sidecars restarted 20–40× in two days.
- **12-03:** `netcheck` outage logger live on neonode3.
- **12-05 · new order:** a 128 GB SSD arrived. Decision: neonode2 (stronger,
  but its Seagate had 186,750 load cycles and 295 uncorrectables) gets the SSD
  and stays etcd; neonode1 becomes the agent. wgenial PVC moved neonode1 →
  neonode3 (39 files, per-file md5 identical; gotcha: compare sorted checksum
  lists with `LC_ALL=C sort`). neonode2 removed from etcd.
- **12-06:** neonode2 reinstalled on the SSD (fio p99 3.26 ms), wired
  `enp8s0`, static `.211`.
- **12-06 → 12-16:** neonode1 stayed powered off (clean poweroff) → the
  cluster ran 10 days on 2 of 3 voters. The PC backup failed silently the whole time
  (kubeconfig pointed only at neonode1, then the university VPN blocked
  Windows ssh).
- **12-16 · re-shuffle done:** backup fixed (WSL ssh, API-server fallback,
  failure toasts; snapshot `38876603`), kubeconfig → neonode3. Inventory got
  `k3s_cluster` / `k3s_agent`. neonode2 joined (first start hit the etcd
  learner race `member count is unequal`, systemd retry fixed it). neonode1
  drained, uninstalled, moved to Ethernet `enp2s0`, rejoined as agent. Full
  cluster + repo audit (local only; audit + housekeeping plan deleted 2026-12-20).

### Housekeeping 2026-12-16 → 12-20

- **Data safety:** PVs of `moodswings-data` + `wgenial-data` set to `Retain`;
  StorageClass `local-path-retain` for new claims; Restic password copied to
  the password manager; GHCR pull PAT checked (classic, `read:packages`, no
  expiry).
- **Repo renamed** HomeNetworkStuff → HomeCluster (GitHub, local folder,
  Scheduled Task path).
- **Logs:** rsyslog purged, journald capped (neonode3 disk 73 % → 54 %).
- **Removed:** Longhorn (34 of 47 pods; first uninstall failed until
  `deletingConfirmationFlag: true` was in the HelmChart values), namespace
  `hello`. Manifests kept, marked NOT APPLIED.
- **Config:** stale `server`/`tls-san` `.210` in two voters' `config.yaml`
  rewritten; cloudflared readiness/liveness on `/ready`; PDBs + hard spread for
  cloudflared, str8ts, CoreDNS; kubelet reservations + eviction thresholds.
- **k3s v1.37.2 → v1.37.4** (containerd 2.3.8 with the AppArmor fix) →
  `k3s_apparmor_fix` role and its profile files deleted.
- **kured** instead of manual reboots, with a guard script (voters, nodes,
  PDBs). First round 12-18: neonode3 (moodswings/wgenial down ~2.5 min) →
  neonode2 → neonode1, leader moved each time, 0 AppArmor denials. Surface:
  Docker 29.8.1 → 29.10.2 (moby's `docker-default` profile fix), hold lifted,
  rebooted by kured into 7.0.0-44 (sysctl
  `apparmor_restrict_unprivileged_unconfined` was 0 there anyway).
- **Ansible:** `HostKeyAlias={{ inventory_hostname }}` broke `delegate_to`
  (wrong host key) → per-host `host_key_alias`.
- **Backups:** `pvc-load.sh` rewritten to never delete (offline checks,
  lock, empty-claim only, checksum/owner compare); exporter targets
  independent, one Restic snapshot per item, etcd snapshot included. Restore
  drill 12-18 passed (snapshot `20ccb445`, both apps started from fresh PVCs).
- **12-20 · Wi-Fi provisioning removed** from the base role (netplan Wi-Fi
  template + rollback handlers, powersave, driver options, watchdog); restore
  from commit `4e7b2d3` if ever needed. Leftover files on neonode1 removed.
  Link-cycle test on wired neonode1: 4 IPv6 chrony sources stayed offline
  after the link came back → `chrony-onoffline.timer` stays.
- **12-20 · netcheck:** `dns_down` state, report shows ongoing / clipped /
  restart-cut outages, background mtr, Prometheus metrics on `:9469`.
  Observation: the FRITZ!Box reconnects PPP daily around 03:00–03:30.
