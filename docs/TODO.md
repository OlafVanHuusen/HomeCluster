# To-do

Parked work, by importance. Roadmap steps (kube-vip, monitoring, backup box,
Longhorn pilot, more migrations) live in the plan file
`../home-cluster-summary.md`. `A#` / `S#` = findings in the 2026-12-16 audits
(local only).

## 1 · Risk if left alone

- [ ] **Production Wgenial + RPS MySQL on the Surface have no off-host
  backup** (A17, S6). Only the cluster PVCs are in the PC backup.
- [ ] **Stale `sd-moodswings` on the Surface** (S1): the deployer still treats
  it as healthy, so a new moodswings image digest would start the stopped
  copy with 2026-11-27 data. Don't publish a new moodswings image until the
  container is removed or excluded from the deployer.
- [ ] **neonode2 battery:** `Long_Life` is selected but the battery reads
  100 % (2026-12-20). Check after a discharge cycle whether the cap works
  (A10); an old Li-ion at 100 % 24/7 can swell.
- [ ] **etcd restore never tested.** Snapshots are in the PC backup; a restore
  also needs `vault_k3s_token`. Drill it once on a throwaway setup.

## 2 · Should do

- [ ] Surface: cloudflared token on the command line (visible in `ps`) →
  root-only token file; SSH password login still on; `rps-backend-prod`
  listens on `0.0.0.0:8080` (LAN-exposed).
- [ ] Surface disk 75 % (2026-12-20): Timeshift snapshot (~20 GiB), agent
  worktrees, Docker caches, 26 exited `rps-bot-*` containers, leftover images,
  npm cache (S4).
- [ ] Surface logs: journal ~1 GiB + rsyslog (outside the base role, A3);
  Docker log rotation for RPS/watchtower/unicorns; `/root/.docker/config.json`
  is a directory (S5).
- [ ] Check whether the Surface's own `docker login ghcr.io` (claudedev) uses
  an expiring PAT; it failed once already (see HISTORY 11-18).
- [ ] `ansible/roles/base/tasks/time.yml`: on a fresh host `--check`
  "installs" the onoffline units without writing them, then tries to start a
  timer that doesn't exist (A22).
- [ ] SSH/Ansible hardening: passphrase on `id_ed25519` + ssh-agent (later
  FIDO2), `from="192.168.178.0/24"` in each node's authorized_keys, review
  pinned collections, maybe `--ask-become-pass` instead of NOPASSWD.
  `claudedev` on the Surface is in the `docker` group = root-equivalent.

## 3 · Blocked

**On monitoring** (Prometheus or similar; also decides where alerts go when
the PC is off: ntfy, e-mail or Telegram):

- [ ] kured notifications (`configuration.notifyUrl`).
- [ ] Backup freshness check that works without the PC: per-app "last
  completed snapshot" alert; move log setup inside the `catch`; task time
  limit < retry interval; clean transcripts + plaintext staging after each
  run (A16).
- [ ] Replace the kured guard with kured's `--prometheus-url` + alert
  blocking, then delete `ansible/kured.yml`, role `kured_guard`,
  `k8s/kube-system/kured-guard-rbac.yaml`, the `kured_guard_hold*` host_vars
  and the files on the nodes.
- [ ] Scrape netcheck (`neonode3:9469/metrics`).

**On the Longhorn pilot:**

- [ ] `longhorn_prereqs` skips iSCSI enable/verify in `--check` (A22).
- [ ] Backup exporter's CSI path (untested, no CSI storage today).

## 4 · Low value / deferred

- [ ] Regression tests for export/restore (A25).
- [ ] netcheck: keep open outages across restarts, separate the UPnP error
  paths, rotate `events.jsonl` (grows only on state changes), committed test
  fixtures (A24, A25).
- [ ] Surface slow etcd reads: correlate leader changes, peer latency, fsync,
  API latency and Wi-Fi quality before changing anything (A6). Long-term:
  replace the Surface as a voter.
- [ ] Measure etcd and decide whether heartbeat 500 / election 5000 ms can go
  back towards the defaults now that two voters are wired + SSD.
- [ ] Root-folder clutter next to the repo: `_backup-before-rewrite-2026-12-15/`,
  `home-cluster-audit-2026-12-16.md`, `bash.exe.stackdump` (D5, keep for now).
- [ ] `docs/AUDIT-2026-12-16.md` stays local, uncommitted (user decision).

## 5 · Hardware chores

- [ ] Shelly plug IPs after the router swap (HTTP RPC, no auth:
  `http://<ip>/rpc/Switch.GetStatus?id=0` → `apower`).
- [ ] neonode1: BIOS battery charge limit (fallback idea: Shelly-switched
  charge cycling, discuss first); maybe less iGPU RAM in BIOS (~1.3 GB
  reserved); clean the fan (79–89 °C at low load).
- [ ] neonode2: RAM labels (Samsung `M471B5273DH0-CK0` = 1.5 V, not DDR3L, next
  to a Hynix stick) + memtest86+.
- [ ] Wipe + recycle the old Seagate 500 GB (worn).
- [ ] neonode3: memtest86+ pass, BIOS "power on after AC loss", power
  measurement, heat re-check in summer (fanless, uninsulated roof space).
- [ ] Surface: delete old Wi-Fi profiles (OldRouterWiFi ×3, ShellyPlugMG3
  setup); SMART verdict (A10).
- [ ] Futro S930 from a friend: 8 GB RAM + fio test before it joins etcd.

## 6 · Surface host + agent pipeline (parked)

- [ ] `sd-hello` + `sd-probe` still run although "retired"; `sd-probe` holds
  port 8199, which PR previews need (S2).
- [ ] Failed user-level `agent-doctor.service`, queue triage, old blockers
  wgenial#11 (Claude CLI login), tacta#1 (3× NO-GO review) (S3).
- [ ] Sync agentctl/deployctl to the host (watchdog + PR previews are coded
  but not installed), then a previews + watchdog drill.
- [ ] claudedev's `gh` token lacks `read:packages`.
- [ ] remoteClaudeCode docs: old IP `192.168.2.148`, label previews/watchdog
  as checkout-only, deployed revision in OPERATIONS.md, links to
  `HomeNetworkStuff/docs/...` → `HomeCluster`.
