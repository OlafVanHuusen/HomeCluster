# HomeCluster

Config as code for the home k3s cluster (neonode1, neonode2, neonode3,
Surface).

- **[docs/KNOWLEDGE.md](docs/KNOWLEDGE.md) – start here:** status, access,
  operations, runbooks, risks
- [docs/TODO.md](docs/TODO.md) – parked work by importance
- [docs/HISTORY.md](docs/HISTORY.md) – past events and test results

## Layout

```
ansible/
  ansible.cfg, .ansible-lint, requirements.yml   # pinned collections
  site.yml          # host check (all nodes) + base role (neonode1/2/3)
  k3s.yml           # k3s servers + agents, CoreDNS add-on tweak
  kured.yml         # kured guard script on the hosts
  netcheck.yml      # internet outage logger on neonode3
  longhorn.yml      # Longhorn host prerequisites
  inventory/
    hosts.yml                    # groups: cluster, base, k3s_cluster (k3s_server, k3s_agent)
    group_vars/all/main.yml      # connection settings, timezone
    group_vars/all/vault.yml     # encrypted: vault_k3s_token
    group_vars/k3s_cluster.yml   # k3s version, token, API endpoint, kubelet args
    group_vars/k3s_server.yml    # server config.yaml
    group_vars/k3s_agent.yml     # agent config.yaml
    host_vars/<host>.yml         # static IP, host key alias, k3s interface, switches
  roles/
    base/             # sudo, ssh, lid, time, battery, logs, packages
    kured_guard/      # reboot guard for kured
    netcheck/         # outage logger (Python, stdlib only)
    longhorn_prereqs/ # iSCSI, NFS, dm_crypt
k8s/
  sites/              # ns "sites": cloudflared, str8ts, moodswings, wgenial
  kube-system/        # kured, kured guard RBAC, CoreDNS PDB
  storage/            # StorageClass local-path-retain
  backup/             # targets.json (backup registry), restore-drill/
  tools/              # backup exporter + Windows runner, pvc-load.sh
  hello/, longhorn/   # NOT APPLIED (kept as reference)
docs/
```

Hosts connect by IP from `host_vars` with `HostKeyAlias=<host_key_alias>`, so
no `~/.ssh/config` is needed on the control node, only the key and
`known_hosts`.

## Control node setup (WSL, one-time)

Ansible doesn't run natively on Windows. ansible-core needs Python ≥ 3.13 →
**Ubuntu 26.04** in WSL (Python 3.14, same as the nodes).

1. PowerShell: `wsl --install -d Ubuntu-26.04`, create a user.
2. Let WSL store Linux permissions on the Windows drive, otherwise every
   directory under `/mnt/c` is world-writable and **Ansible ignores
   `ansible.cfg`**:
   ```bash
   sudo tee /etc/wsl.conf <<'EOF'
   [automount]
   options = "metadata,umask=22,fmask=11"
   EOF
   ```
   Then `wsl --shutdown` in PowerShell and reopen Ubuntu.
3. Ansible, ansible-lint and `netaddr` (needed by k3s-ansible), pinned:
   ```bash
   sudo apt update && sudo apt install -y pipx git
   pipx install ansible-core==2.22.0
   pipx inject --include-apps ansible-core ansible-lint==26.11.0
   pipx inject ansible-core netaddr
   pipx ensurepath   # then reopen the shell
   ```
4. SSH key and known hosts (not the Windows `config`, it has Windows paths):
   ```bash
   mkdir -p ~/.ssh && chmod 700 ~/.ssh
   cp /mnt/c/Users/lclic/.ssh/{id_ed25519,id_ed25519.pub,known_hosts} ~/.ssh/
   chmod 600 ~/.ssh/id_ed25519 ~/.ssh/known_hosts
   ```
5. Vault password (the encrypted `vault.yml` is in Git; the password is in the
   password manager):
   ```bash
   mkdir -p ~/.ansible && (umask 077; read -rsp 'Vault password: ' p && echo "$p" > ~/.ansible/vault-pass)
   ```
6. Collections, from `ansible/`: `ansible-galaxy collection install -r requirements.yml`
7. kubectl in `~/.local/bin`, kubeconfig context `home` → `https://192.168.178.213:6443`.

## Usage (from `ansible/`)

```bash
ansible all -m ping                         # reach every node?
ansible-lint                                # before every real run
ansible-playbook site.yml --check --diff    # dry run: what WOULD change
ansible-playbook site.yml --limit neonode2 --tags logs
ansible-vault edit inventory/group_vars/all/vault.yml
```

`k8s/tools/*.sh` are stored without the executable bit → run them with `bash`.
