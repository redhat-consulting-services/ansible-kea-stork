# Kea + Stork Ansible lab

Reproducible Ansible deployment of **ISC Kea 3.0.5 LTS** (DHCPv4 HA hot-standby) and **Stork 2.6.0** (server + agents) on **RHEL 9.8 CIS Level 2 Server + DISA STIG + site baseline**.

ISC packages (and Kea’s `log4cplus` dep) are **local RPMs** under [`files/rpms/{aarch64,x86_64}/`](../files/rpms/), downloaded by `scripts/fetch_rpms.py` (not committed to git). At deploy time a local `file://` yum repo is built on each host — **no Cloudsmith or EPEL repo** on the targets. Other RHEL packages (PostgreSQL, firewalld, createrepo_c, …) still come from BaseOS/AppStream.

## Topology

| Host | Role |
|------|------|
| `stork` | stork-server + PostgreSQL (localhost only) |
| `kea1` | kea-dhcp4 + stork-agent (required) |
| `kea2` | kea-dhcp4 HA standby + stork-agent (optional) |
| `client` | isc-kea-perfdhcp on the isolated DHCP segment (optional) |

Networks: **mgmt** (Ansible, Stork UI, agent↔server) and **dhcp** (isolated DHCP; HA peer when dual-node).

### Single-node → HA later

1. Inventory: only `kea1` under `kea:` (comment out / omit `kea2`). `kea_ha_enabled` becomes false; config omits `libdhcp_ha`.
2. Deploy: `site.yml` as usual (stork + kea1).
3. Expand: add `kea2` with `kea_ha_role: standby` and `kea_ha_this_server_name: kea2`, re-run `site.yml`. Peers and HA hook appear automatically when `groups['kea']` has two hosts. Point relays at both `dhcp_ip`s.

Override anytime with `kea_ha_enabled: false` in group_vars even if two hosts are listed.

If Ansible is unavailable, use the hand-install path: [MANUAL-INSTALL.md](MANUAL-INSTALL.md).

**UTM / hypervisor DHCP:** the dhcp segment must **not** run a second DHCP server. Put the **secondary** NIC on a UTM **Host Network** (shared UUID across `kea1`/`kea2`/`client`) — not Shared. See **[UTM.md](UTM.md)** and `./scripts/utm_set_dhcp_network.py`. Inventory `dhcp_ip` values are applied as **static** addresses on `dhcp_interface` by the `dhcp_nic` role.

**Control-plane TLS (optional):** set `tls_enabled: true` in group_vars. Ansible generates an ECDSA **P-384** lab CA under `files/tls-ca/` (gitignored), deploys it to `tls_certs_dest/ca.crt` (not the OS trust bundle), enables **HTTPS** for the Stork UI (`https://<stork-mgmt-ip>:443`, server cert only), **HTTPS** for Kea control (basic-auth; `cert-required` left false so stork-agent works), and **mTLS** between Kea HA peers. Ansible/`curl` verify via `ca_path` / `--cacert`. BYO PEMs: `tls_cert_source: byo` + [`docs/TLS-PKI.md`](TLS-PKI.md).

Cleartext UI (`tls_enabled: false`) listens on **`:8080`** (`stork_ui_port` follows TLS). Stork always sends `Strict-Transport-Security`; browsers then force HTTPS and login fails (“invalid credentials” / blank). Prefer TLS for browser use, or clear HSTS for the host and open `http://<mgmt_ip>:8080` with `vault_stork_admin_password` (not `admin`/`admin` after `site.yml`).

## Before first run

### 1. Vendored RPMs

Download them on a connected machine (the RPMs are not in git), then confirm both arches:

```bash
python3 scripts/fetch_rpms.py
ls files/rpms/aarch64 files/rpms/x86_64
sha256sum -c files/rpms/SHA256SUMS
```

### 2. Hosts, users, and addressing

| Inventory | SSH user / key |
|-----------|----------------|
| `inventories/lab` | `ansible_user: jd`; `ansible_ssh_private_key_file` → `~/.ssh/id_ed25519` (edit path in group_vars) |
| `inventories/disconnected` | `vault_ansible_user` + `vault_ansible_ssh_private_key_file` (controller path to the private key) |

Edit [`inventories/lab/hosts.yml`](../inventories/lab/hosts.yml) (and `inventories/disconnected/hosts.yml`):

| Placeholder | Meaning |
|-------------|---------|
| `CHANGE_ME_STORK_MGMT_IP` | Stork host mgmt IP / SSH target |
| `CHANGE_ME_KEA1_MGMT_IP` / `CHANGE_ME_KEA1_DHCP_IP` | kea1 mgmt + dhcp NIC IPs |
| `CHANGE_ME_KEA2_MGMT_IP` / `CHANGE_ME_KEA2_DHCP_IP` | kea2 (omit host for single-node) |
| `CHANGE_ME_CLIENT_MGMT_IP` / `CHANGE_ME_CLIENT_DHCP_IP` | client (optional) |

### 3. Networks, interfaces, DHCP pool

Edit [`inventories/lab/group_vars/all/main.yml`](../inventories/lab/group_vars/all/main.yml):

| Variable | Example |
|----------|---------|
| `mgmt_network_cidr` | `192.168.64.0/24` |
| `dhcp_network_cidr` | `10.0.0.0/24` |
| `mgmt_interface` / `dhcp_interface` | `enp0s1` / `enp0s2` |
| `kea_subnet4` subnet/pool/routers/DNS | lab DHCP parameters |

### 4. Secrets (vault)

```bash
cp inventories/lab/group_vars/all/vault.yml.example \
   inventories/lab/group_vars/all/vault.yml
# Edit passwords (Stork admin: ≥12 chars, upper/lower/digit/special)
ansible-vault encrypt inventories/lab/group_vars/all/vault.yml
```

### 5. Controller prep

**Connected lab:**

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-controller.txt
ansible-galaxy collection install -r requirements.yml -p ./collections
```

**Disconnected:** do not use Galaxy/PyPI. Refresh vendors on a connected host with `playbooks/offline_bundle.yml`, transfer `kea-transfer-*.tar.gz` (or the tree), then follow [OFFLINE.md](OFFLINE.md) (`pip install --no-index --find-links=files/wheels` + local collections).

SSH: **not root**. Set `ansible_ssh_private_key_file` to the **path** of the private key on the controller (never commit the key). Lab: group_vars path; disconnected: `vault_ansible_ssh_private_key_file`. **sudo password** comes from `vault_ansible_become_password` → `ansible_become_password` (no `-K` needed once set in vault).

## Image Builder VM prep

1. [Red Hat Image Builder](https://console.redhat.com/insights/image-builder): RHEL **9.8**, CIS Level 2 Server.
2. Build **aarch64** (UTM / Apple M3) and optional **x86_64** staging images.
3. Dual NICs (mgmt = UTM **Shared**, dhcp = UTM **Host** network — see [UTM.md](UTM.md)); create lab user `jd` (disconnected: your site user) with SSH key and **password-required** sudo; SELinux **Enforcing**. Do not enable root SSH.
4. Ensure BaseOS/AppStream available for PostgreSQL / createrepo_c / OpenSCAP.

## Lab bring-up

`site.yml` starts with the `bootstrap` role: sets hostname (`inventory_hostname`, or `kea_hostname` / `kea_domain`) and registers via `subscription-manager` using `vault_rhsm_org_id` + `vault_rhsm_activation_key`. Put those in vault before the first run.

```bash
# Optional once on fresh hosts: CIS L2 + DISA STIG remediations (FIPS → reboot after).
ansible-playbook -i inventories/lab playbooks/harden.yml --ask-vault-pass
# ansible -i inventories/lab stork_servers:kea:dhcp_clients -b -m reboot

# Sudo password from vault (vault_ansible_become_password). Add -K only if not in vault.
ansible-playbook -i inventories/lab playbooks/compliance.yml \
  -e compliance_phase=before --ask-vault-pass

ansible-playbook -i inventories/lab playbooks/site.yml --ask-vault-pass

ansible-playbook -i inventories/lab playbooks/compliance.yml \
  -e compliance_phase=after --ask-vault-pass

ansible-playbook -i inventories/lab playbooks/smoke.yml --ask-vault-pass
```

Second `site.yml` run should report zero changes.

### Uninstall / start over

Tear down what `site.yml` installed (ISC packages, configs, Stork DB, firewall openings, TLS under `tls_certs_dest`, local RPM repo). Requires an explicit confirm:

```bash
ansible-playbook -i inventories/lab playbooks/uninstall.yml \
  -e uninstall_confirm=yes --ask-vault-pass

# Stork host only (e.g. reset admin/admin):
ansible-playbook -i inventories/lab playbooks/uninstall.yml \
  -e uninstall_confirm=yes --limit stork_servers --ask-vault-pass

# Also remove PostgreSQL packages + data, createrepo_c, … :
#   -e uninstall_remove_rhel_deps=true
# Restore dhcp NIC to DHCP (lab): -e uninstall_revert_dhcp_nic=true
```

Then re-run `site.yml`. Hostname / RHSM are left alone.

### Role test gates

| After | Test |
|-------|------|
| `time_sync` | skew vs controller ≤ `time_sync_max_skew_seconds` (printed per host); `chronyc -n sources` shows a `*` source |
| `repos` | `dnf repolist` shows lab `kea-lab-local` or prod `kea-local`; RPM cache under `isc_rpm_target_dir` |

| `firewall` | zone rules match host role |
| `selinux_policy` | `getenforce` → Enforcing |
| `postgresql` | `5432` on localhost, plus Kea mgmt IPs when `kea_hosts_db_enabled` (`hostssl`) |
| `stork_server` | UI `:443` HTTPS or `:8080` HTTP; vault admin login |
| `kea_ha` + `kea_dhcp4` | `kea-dhcp4 -t`; HA hook only if `kea_ha_enabled`; re-run of `site.yml` after a Stork edit reports `changed=0` and keeps the edit |
| `stork_agent` | both machines authorized in Stork |
| `kea_client` | `command -v perfdhcp` |

## Failover test

```bash
ansible-playbook -i inventories/<env> playbooks/failover_test.yml -e failover_confirm=yes --ask-vault-pass
```

This is disruptive: the primary is down for about 2 minutes. The playbook stops the primary,
waits out `max-response-delay` (60 s), then emulates **retrying clients** (6 MACs,
DHCP `secs=10`). It checks that the standby goes `partner-down` and hands out leases,
restarts the primary, and waits for both peers to return to `hot-standby`.

Stopping `kea1` and running `perfdhcp` alone is **not** a valid test. In hot-standby,
the standby only takes over once `max-unacked-clients` (5) *different* clients have
been retrying for longer than `max-ack-delay` (5 s). That protects against split-brain when
only the peer link fails. `perfdhcp -r 1` sends one MAC with `secs=0`, so the standby
correctly stays in `communication-interrupted`.

## Offline bundle

On a connected host (needs network once):

```bash
ansible-playbook -i localhost, -c local playbooks/offline_bundle.yml
```

Vendors ISC RPMs, Galaxy collections (`files/galaxy/` + `./collections/`), and controller pip wheels (`files/wheels/`). Emits `offline_bundle-*.tar.gz` and a full-tree `kea-transfer-*.tar.gz` for air-gap. BaseOS/AppStream stay on-site — see [OFFLINE.md](OFFLINE.md).

## Integration notes

- Stork 2.4 → Kea 3.0 via **direct HTTP control-sockets** (no Control Agent).
- Control Basic Auth username should start with `stork`.
- HA: multi-threading + `http-dedicated-listener` on `kea_ha_dedicated_port`.
- Admin password changed via REST; agent registration uses server token (`--non-interactive`).
- AIDE DB update runs as a post-install handler when enabled — see [HARDENING-DEVIATIONS.md](HARDENING-DEVIATIONS.md).

## Docs

- [OFFLINE.md](OFFLINE.md)
- [HARDENING-DEVIATIONS.md](HARDENING-DEVIATIONS.md)
- [KEA-HOSTS-DB.md](KEA-HOSTS-DB.md) (host reservations in PostgreSQL)
- [TLS-PKI.md](TLS-PKI.md) — least-privilege certs from a real PKI / BYO layout
- [UTM.md](UTM.md) — Host Network on the secondary NIC (no UTM DHCP)
- [MIGRATION.md](MIGRATION.md) — ISC dhcpd → Kea with keama
