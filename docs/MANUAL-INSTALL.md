# Manual install — RHEL 9.8 (CIS L2 + DISA STIG + site baseline)

Fallback when Ansible cannot be used (or failed mid-run). Same architecture as
the playbooks: vendored ISC RPMs, local `file://` repo, no Cloudsmith/EPEL on
targets, SELinux **Enforcing**. Prefer `playbooks/site.yml` when possible.

Pinned packages in this tree (refresh with `scripts/fetch_rpms.py`):

| Component | Version |
|-----------|---------|
| Kea | **3.0.5** (`3.0.5-isc20261026134027.el9`) |
| Stork | **2.6.0** |
| OS | RHEL **9.8** (`x86_64` or `aarch64`) |

Topology options:

| Mode | Hosts |
|------|--------|
| **Single-node** (start here) | `stork` + `kea1` (+ optional test client) |
| **HA** (expand later) | add `kea2`, enable `libdhcp_ha` hot-standby |

Networks: **mgmt** (SSH, Stork UI, agent↔server) and **dhcp** (UDP/67 + HA peer TCP/8001).

---

## 1. Host baseline (STIG)

On each host (or a golden image):

```bash
sudo dnf install -y openscap-scanner scap-security-guide
DS=/usr/share/xml/scap/ssg/content/ssg-rhel9-ds.xml

# Optional: also remediate CIS L2 Server
sudo oscap xccdf eval --remediate \
  --profile xccdf_org.ssgproject.content_profile_cis \
  --results /var/tmp/cis-results.xml --report /var/tmp/cis-report.html "$DS"

# DISA STIG (enables FIPS — reboot afterward)
sudo oscap xccdf eval --remediate \
  --profile xccdf_org.ssgproject.content_profile_stig \
  --results /var/tmp/stig-results.xml --report /var/tmp/stig-report.html "$DS"

sudo fips-mode-setup --check   # expect "enabled" or pending reboot
sudo reboot                    # if FIPS pending
```

After reboot: `getenforce` → **Enforcing**; `update-crypto-policies --show` → DEFAULT or FUTURE (not LEGACY).

Non-root sudo user for day-2 ops; keep umask/`noexec` tmp mounts as STIG left them.

---

## 2. Prerequisites from BaseOS/AppStream

Do **not** enable EPEL as a repo. Install only what you need from the site mirror:

```text
# All roles
firewalld createrepo_c rsync curl openssl

# stork host
postgresql-server postgresql postgresql-contrib python3-psycopg2

# OpenSCAP (if not already)
openscap-scanner scap-security-guide
```

`log4cplus` comes from the **vendored** RPM tree (individual EPEL package), not a live EPEL repo.

---

## 3. Stage vendored ISC RPMs

From the transfer tree (`files/rpms/<arch>/` + `files/gpg/`):

```bash
ARCH=$(uname -m)   # x86_64 or aarch64
# Production paths (disconnected inventory). Lab uses /var/cache/kea-lab and kea-lab-local.
sudo mkdir -p /var/cache/kea/rpms /etc/pki/kea/gpg
sudo cp -a files/rpms/"$ARCH"/*.rpm /var/cache/kea/rpms/
sudo cp -a files/gpg/*.asc files/gpg/RPM-GPG-KEY-EPEL-9 /etc/pki/kea/gpg/
sudo rpm --import /etc/pki/kea/gpg/*

sudo createrepo_c /var/cache/kea/rpms

sudo tee /etc/yum.repos.d/kea-local.repo >/dev/null <<'EOF'
[kea-local]
name=ISC Kea and Stork local packages
baseurl=file:///var/cache/kea/rpms
enabled=1
gpgcheck=1
repo_gpgcheck=0
gpgkey=file:///etc/pki/kea/gpg/isc-kea-3-0.asc
       file:///etc/pki/kea/gpg/isc-stork.asc
       file:///etc/pki/kea/gpg/RPM-GPG-KEY-EPEL-9
metadata_expire=0
EOF

sudo dnf clean all
sudo dnf --disablerepo='*' --enablerepo=kea-local repolist
```

---

## 4. Addressing and firewall

### Interfaces

- **mgmt** (`eth0` / site name): SSH + Stork UI/agent
- **dhcp** (`eth1`): static IPv4 on the DHCP segment — **no** hypervisor DHCP on that L2

Example NetworkManager:

```bash
# Replace names/IPs for your site
sudo nmcli con mod "$DHCP_CON" ipv4.method manual \
  ipv4.addresses "${DHCP_IP}/24" connection.zone dhcp
sudo nmcli con up "$DHCP_CON"
```

### firewalld (Kea host)

```bash
sudo firewall-cmd --permanent --new-zone=dhcp || true
sudo firewall-cmd --reload
sudo firewall-cmd --permanent --zone=dhcp --add-service=dhcp
sudo firewall-cmd --permanent --zone=dhcp \
  --add-rich-rule='rule family="ipv4" destination address="255.255.255.255" accept'
# Bind dhcp NIC into zone dhcp (zone + NM connection.zone)

# stork-agent (from Stork mgmt IP only) — mgmt zone
sudo firewall-cmd --permanent --zone=public \
  --add-rich-rule="rule family=\"ipv4\" source address=\"${STORK_MGMT_IP}\" port port=\"8080\" protocol=\"tcp\" accept"

# Kea control HTTP — localhost only (stork-agent on same box)
sudo firewall-cmd --permanent --zone=public \
  --add-rich-rule='rule family="ipv4" source address="127.0.0.1" port port="8000" protocol="tcp" accept'

# HA only (when kea2 exists) — peer dhcp IP → TCP/8001 on dhcp zone
# sudo firewall-cmd --permanent --zone=dhcp \
#   --add-rich-rule="rule family=\"ipv4\" source address=\"${PEER_DHCP_IP}\" port port=\"8001\" protocol=\"tcp\" accept"

sudo firewall-cmd --reload
```

### firewalld (Stork host)

```bash
sudo firewall-cmd --permanent --zone=public \
  --add-rich-rule="rule family=\"ipv4\" source address=\"${MGMT_CIDR}\" port port=\"8080\" protocol=\"tcp\" accept"
sudo firewall-cmd --reload
# PostgreSQL stays on 127.0.0.1 only — no remote opening
```

Justifications: [HARDENING-DEVIATIONS.md](HARDENING-DEVIATIONS.md).

---

## 5. Stork server (stork host)

```bash
sudo dnf install -y postgresql-server postgresql postgresql-contrib python3-psycopg2
sudo dnf --enablerepo=kea-local install -y isc-stork-server

sudo postgresql-setup --initdb
# Ensure listen_addresses = 'localhost' (default)
sudo systemctl enable --now postgresql

sudo -u postgres createuser -P stork          # set DB password
sudo -u postgres createdb -O stork stork

# Initialize schema (package ships stork-tool)
sudo -u stork stork-tool db-create \
  --db-name stork --db-user stork --db-password 'DB_PASSWORD' \
  --db-host /var/run/postgresql || \
sudo -u stork stork-tool db-up \
  --db-name stork --db-user stork --db-password 'DB_PASSWORD' \
  --db-host localhost --db-port 5432

sudo tee /etc/stork/server.env >/dev/null <<EOF
STORK_DATABASE_HOST="localhost"
STORK_DATABASE_PORT="5432"
STORK_DATABASE_NAME="stork"
STORK_DATABASE_USER_NAME="stork"
STORK_DATABASE_PASSWORD="DB_PASSWORD"
STORK_REST_HOST="0.0.0.0"
STORK_REST_PORT="8080"
STORK_REST_STATIC_FILES_DIR="/usr/share/stork/www"
EOF
sudo chown root:stork-server /etc/stork/server.env
sudo chmod 0640 /etc/stork/server.env

sudo systemctl enable --now isc-stork-server
curl -fsS http://127.0.0.1:8080/api/version
```

Change the default `admin` password in the UI (or via `/api/sessions` + `/api/users/.../password`).

Obtain a **server token** for agent auto-registration:

```bash
sudo STORK_DATABASE_PASSWORD='DB_PASSWORD' stork-tool cert-export \
  --db-host localhost --db-port 5432 \
  --db-name stork --db-user stork \
  -f srvtkn -o /tmp/stork-srvtkn.token
sudo cat /tmp/stork-srvtkn.token
sudo rm -f /tmp/stork-srvtkn.token
```

(UI **Settings → Agents** also shows the token.)

Optional TLS: set `STORK_REST_TLS_CERTIFICATE` / `STORK_REST_TLS_PRIVATE_KEY` in `server.env` (ECDSA P-384+ or RSA 3072+). See [TLS-PKI.md](TLS-PKI.md).

---

## 6. Kea DHCP — single node (`kea1`)

```bash
sudo dnf --enablerepo=kea-local install -y \
  isc-kea-common isc-kea-dhcp4 isc-kea-hooks log4cplus

sudo mkdir -p /var/lib/kea /var/log/kea /var/run/kea
sudo chown kea:kea /var/lib/kea /var/log/kea /var/run/kea
```

Minimal `/etc/kea/kea-dhcp4.conf` (**no** HA hook):

```json
{
  "Dhcp4": {
    "interfaces-config": { "interfaces": [ "eth1" ] },
    "control-sockets": [
      {
        "socket-type": "unix",
        "socket-name": "/var/run/kea/kea4-ctrl-socket"
      },
      {
        "socket-type": "http",
        "socket-address": "127.0.0.1",
        "socket-port": 8000,
        "authentication": {
          "type": "basic",
          "realm": "kea-control",
          "clients": [
            { "user": "kea-api", "password": "CHANGE_ME_API_PASSWORD" }
          ]
        }
      }
    ],
    "lease-database": {
      "type": "memfile",
      "persist": true,
      "name": "/var/lib/kea/kea-leases4.csv"
    },
    "valid-lifetime": 3600,
    "multi-threading": {
      "enable-multi-threading": true,
      "thread-pool-size": 4,
      "packet-queue-size": 64
    },
    "hooks-libraries": [
      { "library": "/usr/lib64/kea/hooks/libdhcp_lease_cmds.so" },
      { "library": "/usr/lib64/kea/hooks/libdhcp_stat_cmds.so" },
      { "library": "/usr/lib64/kea/hooks/libdhcp_subnet_cmds.so" },
      { "library": "/usr/lib64/kea/hooks/libdhcp_host_cmds.so" }
    ],
    "subnet4": [
      {
        "id": 1,
        "subnet": "192.168.128.0/24",
        "pools": [ { "pool": "192.168.128.100-192.168.128.200" } ],
        "option-data": [
          { "name": "routers", "data": "192.168.128.1" },
          { "name": "domain-name-servers", "data": "8.8.8.8" }
        ]
      }
    ],
    "loggers": [
      {
        "name": "kea-dhcp4",
        "output_options": [
          { "output": "/var/log/kea/kea-dhcp4.log", "maxsize": 10485760, "maxver": 8 }
        ],
        "severity": "INFO",
        "debuglevel": 0
      }
    ]
  }
}
```

```bash
sudo chown root:kea /etc/kea/kea-dhcp4.conf
sudo chmod 0640 /etc/kea/kea-dhcp4.conf
sudo kea-dhcp4 -t /etc/kea/kea-dhcp4.conf
sudo systemctl enable --now kea-dhcp4
```

Control-channel check:

```bash
curl -sS -u kea-api:CHANGE_ME_API_PASSWORD \
  -H 'Content-Type: application/json' \
  -d '{"command":"config-get","service":["dhcp4"]}' \
  http://127.0.0.1:8000/
```

---

## 7. Stork agent (on each Kea host)

```bash
sudo dnf --enablerepo=kea-local install -y isc-stork-agent
sudo usermod -aG kea stork-agent

sudo tee /etc/stork/agent.env >/dev/null <<EOF
STORK_AGENT_HOST=${KEA_MGMT_IP}
STORK_AGENT_PORT=8080
STORK_AGENT_SERVER_URL=http://${STORK_MGMT_IP}:8080
EOF
sudo chown stork-agent:stork-agent /etc/stork/agent.env
sudo chmod 0640 /etc/stork/agent.env

sudo -u stork-agent stork-agent register \
  --server-url "http://${STORK_MGMT_IP}:8080" \
  --server-token "$SERVER_TOKEN" \
  --agent-host "${KEA_MGMT_IP}" \
  --agent-port 8080 \
  --non-interactive

sudo systemctl enable --now isc-stork-agent
```

Confirm the machine is **authorized** in the Stork UI.

---

## 8. Expand to HA later (`kea2`)

1. Build `kea2` the same way as `kea1` (RPMs, NIC, firewall **including** peer TCP/8001).
2. On **both** nodes, add `libdhcp_ha` to `hooks-libraries` (same subnet/pool/options; identical except `this-server-name` / peer `role`):

```json
{
  "library": "/usr/lib64/kea/hooks/libdhcp_ha.so",
  "parameters": {
    "high-availability": [
      {
        "this-server-name": "kea1",
        "mode": "hot-standby",
        "heartbeat-delay": 10000,
        "max-response-delay": 60000,
        "max-ack-delay": 5000,
        "max-unacked-clients": 5,
        "multi-threading": {
          "enable-multi-threading": true,
          "http-dedicated-listener": true,
          "http-listener-threads": 4,
          "http-client-threads": 4
        },
        "peers": [
          {
            "name": "kea1",
            "url": "http://KEA1_DHCP_IP:8001/",
            "role": "primary",
            "auto-failover": true,
            "basic-auth-user": "kea-api",
            "basic-auth-password": "CHANGE_ME_API_PASSWORD"
          },
          {
            "name": "kea2",
            "url": "http://KEA2_DHCP_IP:8001/",
            "role": "standby",
            "auto-failover": true,
            "basic-auth-user": "kea-api",
            "basic-auth-password": "CHANGE_ME_API_PASSWORD"
          }
        ]
      }
    ]
  }
}
```

3. `kea-dhcp4 -t` on both → restart `kea-dhcp4` (primary first is fine).
4. Heartbeat:

```bash
curl -sS -u kea-api:CHANGE_ME_API_PASSWORD \
  -H 'Content-Type: application/json' \
  -d '{"command":"ha-heartbeat","service":["dhcp4"]}' \
  http://127.0.0.1:8000/
```

5. Point DHCP relays at **both** `dhcp_ip` addresses.
6. Register stork-agent on `kea2`.

With Ansible instead: add `kea2` to inventory (with `kea_ha_role: standby`) and re-run `site.yml` — `kea_ha_enabled` flips on automatically when `groups['kea']` has two hosts.

---

## 9. Optional TLS

| Service | Notes |
|---------|--------|
| Stork UI | HTTPS only when TLS env vars set; server cert SAN = stork FQDN/mgmt IP |
| Kea control | `https` socket; leave `cert-required` **false** so stork-agent works without a Kea-trusted client cert |
| HA | mTLS on dedicated listener (`trust-anchor` / `cert-file` / `key-file`, `require-client-certs: true`) |

CA/leaves: [TLS-PKI.md](TLS-PKI.md) or `scripts/gen_lab_tls.sh`.

---

## 10. Smoke checks

```bash
# Kea
systemctl is-active kea-dhcp4
# Single-node: config-get (section 6). HA: ha-heartbeat (section 8).

# Stork
curl -fsS http://127.0.0.1:8080/api/version

# Optional client with perfdhcp (vendored isc-kea-perfdhcp)
sudo dnf --enablerepo=kea-local install -y isc-kea-perfdhcp isc-kea-common log4cplus
perfdhcp -4 -r 1 -n 5 -d 2 -W 2000000 -l eth1
```

Update AIDE after package installs if your STIG baseline requires it: `sudo aide --update` (then promote the new DB per site procedure).

---

## 11. Ansible mapping

| Manual step | Playbook / role |
|-------------|-----------------|
| STIG/CIS remediate | `playbooks/harden.yml` |
| Local repo + RPM sync | `roles/repos` |
| NIC / zone | `roles/dhcp_nic`, `roles/firewall` |
| Stork + PostgreSQL | `roles/postgresql`, `roles/stork_server` |
| Kea ± HA | `roles/kea_ha`, `roles/kea_dhcp4` |
| Agent register | `roles/stork_agent` |
| Regression scan | `playbooks/compliance.yml` |

Single-node inventory: keep only `kea1` under `kea:` in `hosts.yml`. See [README.md](README.md).
