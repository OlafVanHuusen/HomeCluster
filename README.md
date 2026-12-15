# HomeNetworkStuff

Config as code for the home k3s mini-cluster (neonode1, neonode2, Surface).

- `ansible/` – base OS setup of the nodes + the k3s cluster (Ansible)
- `k8s/` – Kubernetes manifests (websites, cloudflared, tools)
- **`docs/KNOWLEDGE.md` – start here:** status, access, operations, known issues

## Layout

```
ansible/
  ansible.cfg                  # defaults: inventory, user neo, vault password file
  requirements.yml             # pinned Galaxy collections
  site.yml                     # main playbook
  inventory/
    hosts.yml                  # groups: cluster (all nodes), base (managed by the base role)
    group_vars/all/main.yml    # shared vars: LAN, SSIDs, connection settings
    group_vars/all/vault.yml   # encrypted secrets (Wi-Fi password) – create with ansible-vault
    host_vars/<host>.yml       # per-host differences (static IP, ...)
```

Hosts connect by IP from `host_vars` with `HostKeyAlias=<inventory name>`, so no
`~/.ssh/config` is needed on the control node, only the key and `known_hosts`.

## Control node setup (WSL, one-time)

Ansible doesn't run natively on Windows. Current ansible-core needs Python ≥ 3.13,
so use **Ubuntu 26.04** in WSL (Python 3.14, same as the nodes).

1. In PowerShell: `wsl --list --online`, then `wsl --install -d Ubuntu-26.04`, create a user.
2. Let WSL store Linux permissions on the Windows drive. Otherwise every directory
   under `/mnt/c` is world-writable and **Ansible ignores `ansible.cfg`** there:
   ```bash
   sudo tee /etc/wsl.conf <<'EOF'
   [automount]
   options = "metadata,umask=22,fmask=11"
   EOF
   ```
   Then in PowerShell `wsl --shutdown` and reopen Ubuntu.
3. Install Ansible and ansible-lint (pinned; bump deliberately, like `requirements.yml`):
   ```bash
   sudo apt update && sudo apt install -y pipx git
   pipx install ansible-core==2.22.0
   pipx inject --include-apps ansible-core ansible-lint==26.11.0   # same venv → same ansible-core
   pipx ensurepath   # then reopen the shell
   ```
4. Copy the SSH key and known hosts (not the Windows `config`, it has Windows paths):
   ```bash
   mkdir -p ~/.ssh && chmod 700 ~/.ssh
   cp /mnt/c/Users/lclic/.ssh/{id_ed25519,id_ed25519.pub,known_hosts} ~/.ssh/
   chmod 600 ~/.ssh/id_ed25519 ~/.ssh/known_hosts
   ```
5. Vault password (also store it in your password manager):
   ```bash
   mkdir -p ~/.ansible && (umask 077; read -rsp 'Vault password: ' p && echo "$p" > ~/.ansible/vault-pass)
   ```
6. Collections and secrets, from `ansible/`:
   ```bash
   ansible-galaxy collection install -r requirements.yml
   ansible-vault create inventory/group_vars/all/vault.yml
   # content:  vault_wifi_psk: "<Wi-Fi password>"
   #           vault_wifi_ssids: ["<extender SSID>", "<router SSID>"]
   ```

## Usage (from `ansible/`)

```bash
ansible all -m ping                    # can Ansible reach every node?
ansible-playbook site.yml              # step 1: read-only sanity check
ansible-playbook site.yml --check --diff   # dry run: show what WOULD change
ansible surface -a "uptime"            # ad-hoc command on one host
ansible-vault edit inventory/group_vars/all/vault.yml
```

Always run `ansible-lint` and `--check --diff` before a real run.

A freshly installed node that is still on DHCP isn't reachable at its `static_ip`;
bootstrap it with `-e ansible_host=<dhcp-ip> --limit <host>`.
