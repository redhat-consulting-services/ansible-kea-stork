# Build, transfer, install

Four steps: **download** on a connected machine, **transfer** into the air-gap, **install** the controller, **deploy** to the hosts.

## 0. Prerequisites

| Where | Needs |
|-------|-------|
| Connected build machine | Internet, `python3` ≥ 3.10, `git`, GNU or BSD `tar` |
| Disconnected controller | RHEL 9, `python3.11` (AppStream), SSH access to targets |
| Targets (`stork`, `kea1`, `kea2`, `client`) | RHEL 9.8 CIS L2 + DISA STIG + site baseline, SELinux enforcing, non-root sudo user, mgmt + dhcp NIC, BaseOS/AppStream mirror or Satellite |

The target mirror must provide the packages in `offline_bundle/RHEL_PACKAGES_REQUIRED.txt` (PostgreSQL, createrepo_c, firewalld, rsync, openscap, …). They are **not** in the bundle.

## 1. Download (connected)

```bash
git clone <repo> kea && cd kea
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-controller.txt
ansible-playbook -i localhost, -c local playbooks/offline_bundle.yml
```

The play **fails before writing transfer tarballs** if `files/wheels` cannot
satisfy a disconnected Python 3.11 install (`scripts/verify_controller_wheels.py`).
Do not ship a bundle from a failed run.

This downloads:

- ISC Kea/Stork RPMs and `log4cplus` for aarch64 and x86_64 → `files/rpms/` (+ `SHA256SUMS`)
- Galaxy collections → `files/galaxy/` and `collections/`
- keama (dhcpd → Kea migration) is **not** downloaded here. Build it with `scripts/build_keama.sh` (needs podman) into `files/keama/`; the binaries are not committed
- Controller pip wheels for **Linux x86_64 / Python 3.11** → `files/wheels/`  
  (override with `-e controller_arch=aarch64 -e controller_python_version=3.12`)

Works from a Mac (Apple Silicon or Intel) as well as from Linux. Nothing is downloaded for the build machine's own platform.

It produces, in the repo root:

| File | Contents |
|------|----------|
| `kea-transfer-<ts>.tar.gz` | **Use this one.** Deploy tree + vendored deps for disconnected. Excludes lab inventory/UTM, `.git`, `.venv`, lab CA, `reports/`, `offline_bundle/` |
| `offline_bundle-<ts>.tar.gz` | Vendor payload only, for refreshing an existing tree ([docs/OFFLINE.md](docs/OFFLINE.md)) |

Check before you ship it:

```bash
(cd files/rpms && sha256sum -c SHA256SUMS)          # macOS: shasum -a 256 -c
(cd files/keama && sha256sum -c SHA256SUMS)
rpm -K files/rpms/x86_64/*.rpm                       # needs the keys in files/gpg imported
sha256sum kea-transfer-*.tar.gz > kea-transfer.sha256
```

Note: `SHA256SUMS` is written by `fetch_rpms.py` from whatever it downloaded. It catches corruption in transit, not a tampered upstream. The authenticity check is `gpgcheck=1` against `files/gpg/` on the targets.

## 2. Transfer

Move `kea-transfer-<ts>.tar.gz` and its `.sha256` through your approved media/diode process. On the far side:

```bash
sha256sum -c kea-transfer.sha256
mkdir kea && tar -C kea -xzf kea-transfer-*.tar.gz && cd kea
```

## 3. Install the controller (disconnected)

```bash
sudo dnf install -y python3.11
python3.11 -m venv .venv && source .venv/bin/activate
pip install --no-index --find-links=files/wheels -r requirements-controller.txt
ansible-galaxy collection list -p ./collections     # should show the pins from requirements.yml
```

If `collections/` is missing: `(cd files/galaxy && ansible-galaxy collection install -r requirements.yml -p ../../collections --force)`.

## 4. Configure

1. **Hosts:** replace every `CHANGE_ME_*` in `inventories/disconnected/hosts.yml` (mgmt + dhcp IPs).
2. **Site vars:** `inventories/disconnected/group_vars/all/main.yml`: CIDRs, interface names, `kea_subnet4`, `rhsm_server_hostname` (Satellite).
   `grep -rn CHANGE_ME inventories/disconnected` must return nothing.
3. **Secrets:**
   ```bash
   cp inventories/disconnected/group_vars/all/vault.yml.example \
      inventories/disconnected/group_vars/all/vault.yml
   $EDITOR inventories/disconnected/group_vars/all/vault.yml   # SSH user/key path, sudo, RHSM, DB, Stork admin, Kea API
   ansible-vault encrypt inventories/disconnected/group_vars/all/vault.yml
   ```
4. **TLS (optional):** `tls_enabled: true`. Use `tls_cert_source: byo` with certs from your PKI, see [docs/TLS-PKI.md](docs/TLS-PKI.md).

## 5. Deploy and verify

```bash
INV=inventories/disconnected; V=--ask-vault-pass

ansible -i $INV all -m ping $V                                         # SSH + sudo
# Optional once: ansible-playbook -i $INV playbooks/harden.yml $V  # CIS+STIG remediate; reboot if FIPS
ansible-playbook -i $INV playbooks/compliance.yml -e compliance_phase=before $V
ansible-playbook -i $INV playbooks/site.yml $V
ansible-playbook -i $INV playbooks/site.yml $V                         # 2nd run: changed=0
ansible-playbook -i $INV playbooks/smoke.yml $V
ansible-playbook -i $INV playbooks/compliance.yml -e compliance_phase=after $V
```

The `repos` role in `site.yml` runs `dnf install --assumeno` before installing anything. If a package can't be resolved from the mirror, it fails and lists what is missing.

Done when:

- `smoke.yml` passes (Kea active on both nodes, HA heartbeat OK, perfdhcp gets leases, both agents authorized)
- Stork UI is reachable at `http(s)://<stork-mgmt-ip>:443` with the vault admin password
- `reports/<host>-after-{cis,stig}.html` show no new failures vs `-before-{cis,stig}.html`

Failover test: [docs/README.md](docs/README.md#failover-test).

Replacing ISC dhcpd? Do [docs/MIGRATION.md](docs/MIGRATION.md) between steps 4 and 5.

## Updating versions

Change the pins in `scripts/fetch_rpms.py` **and** in `inventories/*/group_vars/all/main.yml` (`kea_rpm_nvr`, `stork_*_rpm_release`), then repeat steps 1–5.
