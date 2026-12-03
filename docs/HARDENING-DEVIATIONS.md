# Hardening deviations (CIS L2 + DISA STIG + site baseline)

Baseline assumption: the target hosts are hardened to three baselines:

| Baseline | Applied by | Checked by |
|----------|------------|------------|
| **CIS RHEL 9 Level 2 Server** (SSG profile `cis`) | Site build, or `playbooks/harden.yml` in the lab | `playbooks/compliance.yml` |
| **DISA STIG for RHEL 9** (SSG profile `stig`) | Site build, or `playbooks/harden.yml` in the lab | `playbooks/compliance.yml` |
| **Site baseline** | Site build only | **Not** checked by this repo. Review this document against it |

This deployment must not weaken any of them. SELinux stays **Enforcing**. Every
deviation below is deliberate, scoped and switchable in inventory.

Optional lab bring-up: run `playbooks/harden.yml` once before `site.yml` to apply
OpenSCAP `--remediate` for CIS + STIG. STIG remediations enable **FIPS mode**, so
reboot the hosts afterward (the playbook doesn't do this). The UTM lab VMs are
**not** hardened by default, so lab results don't prove STIG/site-baseline behaviour.

## Firewall openings (justified)

| Host | Opening | Justification |
|------|---------|---------------|
| stork | TCP `stork_ui_port` (443) from `stork_ui_allowed_cidrs` (default: any / `0.0.0.0/0`) | Stork UI/API (HTTPS when `tls_enabled`). Tighten CIDRs in inventory if required |
| all | CA PEM under `tls_certs_dest` when `tls_enabled` (not OS trust by default) | Explicit trust-anchor / `ca_path` for control-plane TLS ([TLS-PKI.md](TLS-PKI.md)) |
| kea | UDP 67 on dhcp zone (or mgmt/public when `dhcp_interface == mgmt_interface`) | DHCPv4. A shared NIC must stay in `public`, or SSH breaks |
| kea | TCP `kea_ha_dedicated_port` (8001) from HA peer dhcp IP | HA lease updates (skipped when single-node / `kea_ha_enabled: false`) |
| kea | TCP `stork_agent_port` (8080) from stork mgmt IP | Agent gRPC |
| kea | TCP `kea_control_http_port` (8000) from 127.0.0.1 | Local stork-agent → Kea API |
| stork | PostgreSQL 5432 | Localhost, **plus** TCP 5432 from each Kea mgmt IP when `kea_hosts_db_enabled` (host reservations DB). `pg_hba` allows only role `kea` → db `kea_hosts` from those IPs, `hostssl` + SCRAM when TLS is on ([KEA-HOSTS-DB.md](KEA-HOSTS-DB.md)) |

No NTP server port is opened. Hosts are NTP **clients** only (see Time sync).

## Time sync (`roles/time_sync`)

Clock skew silently breaks Stork↔agent gRPC mTLS (`tls: bad certificate`), Kea HA
(peers terminate above about 60 s skew), RHSM and our TLS CA. At the disconnected site,
a 2 h skew between stork and the Kea hosts caused exactly that.

| Change | Scope | Baseline impact |
|--------|-------|-----------------|
| Comment out foreign `server`/`pool` lines in `/etc/chrony.conf` and add `server <x> iburst maxpoll 16` | Only when `time_sync_servers` is set | Keeps STIG `maxpoll 16`. Replaces the remediation's unreachable servers with the site's internal source |
| `makestep 1.0 3` | Always (`time_sync_makestep`) | Lets chrony step a large initial offset instead of slewing it for months. Not forbidden by CIS/STIG. Check the site baseline |
| `refclock PHC /dev/ptp0` + load `ptp_kvm` (persisted in `/etc/modules-load.d`) | Only when `time_sync_kvm_ptp_refclock: true` | Loads a kernel module. **Deviation** if the site baseline blacklists modules (`install ptp_kvm /bin/false`). The role fails clearly if `/dev/ptp0` is missing |
| `port 0` / `cmdport 0` (STIG client-only) | Untouched | chronyd stays a client. `chronyc` still works as root over its Unix socket |
| Settings written into `chrony.conf`, not `/etc/chrony.d/` | Always | Stock and STIG-rewritten `chrony.conf` have no `confdir`/`include`, so drop-ins would be ignored |

`site.yml` starts with a skew pre-flight against the controller
(`time_sync_max_skew_seconds`, default 2 s), so the controller clock must be correct.

## Kea configuration owned by Stork (`kea_dhcp4_data_owner: stork`)

| Change | Justification | Revert |
|--------|---------------|--------|
| `/etc/kea/kea-dhcp4.conf` is `kea:kea 0640` (was `root:kea`) | Stork applies subnet/reservation edits at runtime and persists them through Kea `config-write`, which runs as `kea`. Without write access, edits are lost on restart | `kea_dhcp4_data_owner: ansible` (root-owned. Inventory overwrites Stork on every run) |
| Ansible re-renders only the managed keys (interfaces, sockets, lease DB, hooks/HA, loggers, threading) and keeps live DHCP data | Running `site.yml` doesn't revert UI changes. Kea is rewritten and restarted only when the managed section's hash changes (`/var/lib/kea/.ansible-managed.sha256`) | `-e kea_dhcp4_reseed=true` (one-shot: replace live data with inventory) |

SELinux: ISC's `kea-dhcp4` runs as `unconfined_service_t` (checked in the lab on
2026-11-12; `config-write` produced no AVCs). If the site baseline confines it,
collect AVCs and ship a module (see Custom SELinux modules).

## Kea host reservations DB (`kea_hosts_db_enabled`)

| Change | Justification |
|--------|---------------|
| PostgreSQL on stork listens on the mgmt IP and accepts `kea`@`kea_hosts` from Kea mgmt IPs | Reservations editable in Stork need a hosts DB (Kea has no file/SQLite backend). The Stork instance is reused, so no new DB server is added |
| PostgreSQL server TLS with the stork `tls_certs` leaf (copy in the data dir, `postgres` 0600) | Encrypts reservation data and the SCRAM exchange. ECDSA P-384 per [TLS-PKI.md](TLS-PKI.md) |
| `kea-dhcp4` drop-in sets `PGSSLMODE=verify-full`, `PGSSLROOTCERT`, `PGHOSTADDR` | Kea 3.0.5's pgsql backend has no TLS options. RHEL 9 libpq 13 ignores IP SANs, so Kea connects to the IP and checks a DNS name |
| New RPMs on Kea nodes: `isc-kea-pgsql`, `isc-kea-admin` (vendored, GPG-checked), `libpq`, `postgresql` client (AppStream) | Hook library, schema tool and its `psql` dependency. Need site approval |
| DB password in `kea-dhcp4.conf` (`kea:kea 0640`) | Kea has no external secret source for `hosts-database`. The file isn't world-readable |

When `tls_enabled: false`, the Kea → PostgreSQL connection is cleartext on the mgmt
network (SCRAM still protects the password). Enable TLS for production.

## Kea hook libraries

All of these come from the vendored `isc-kea-hooks` RPM (open source since Kea 3.0). Nothing is fetched at runtime.

| Hook | Default | Notes |
|------|---------|-------|
| `pgsql` | on with `kea_hosts_db_enabled` | Loaded first. PostgreSQL hosts DB backend (from `isc-kea-pgsql`) |
| `ddns_tuning` | off (on in the disconnected inventory) | Per-subnet hostname expressions (iDRAC `ipmi-<tag>`). Needs a `parameters` map, or Kea won't start |
| `lease_cmds`, `stat_cmds`, `subnet_cmds`, `host_cmds`, `class_cmds` | on | Stork management API. `subnet_cmds` fixes "no Kea servers with subnet_cmds or cb_cmds hook library available" |
| `limits` | on | Inactive until limits are set in a class/subnet `user-context` |
| `ha` | on with 2 Kea hosts | HA hot-standby over HTTPS + mTLS |
| `legal_log` | on | **Forensic lease log with personal data (MAC/IP history)**. Files `/var/log/kea/kea-legal4.YYYYMMDD.txt`, `kea:kea 0640`. Kea never deletes them. `kea-legal-log-prune.timer` deletes files older than `kea_dhcp4_legal_log_retention_days` (default 365, 0 = keep). Set this to your retention policy |
| `ping_check` | on | ICMP probe before offering an address (dhcpd `ping-check` equivalent). Uses `CAP_NET_RAW`, which the ISC unit already grants |
| `bootp` | **off** | BOOTP leases never expire, so unknown BOOTP clients can drain a pool. Enable with `kea_dhcp4_bootp_enabled` and restrict pools with `client-class` |
| `lease_query`, `flex_option`, `radius` | off until configured | Need parameters (`kea_dhcp4_lease_query_requesters`, `kea_dhcp4_flex_options`, `kea_dhcp4_radius_*`). Kea won't load them empty |
| `run_script` | never | Runs shell scripts on lease events. Not justified on a hardened host |

## Vendored RPMs / local repo

ISC packages are installed from a host-local `file://` repo (`isc_local_repo_name`: lab `kea-lab-local`, disconnected `kea-local`) populated from `files/rpms/{{ ansible_facts['architecture'] }}`. This avoids adding third-party network yum repositories on hardened hosts. GPG keys are shipped under `files/gpg/` and imported with `gpgcheck=1`.

## Custom SELinux modules

| Module | Status | Justification |
|--------|--------|---------------|
| *(none yet)* | Placeholder | Collect AVCs under Enforcing, commit the `.te` under `files/selinux/`, and enable it via `selinux_modules`. |

## AIDE

Post-install handlers run `scripts/aide_update_baseline.sh` when
`aide_update_after_install: true`: `aide --update` (or `--init` if no DB), then
promote `/var/lib/aide/aide.db.new.gz` → `aide.db.gz`. Exit codes 1–7 (new /
removed / changed bitflags) are treated as success after a legitimate package
install. Set `aide_update_after_install: false` to skip and update the baseline
out-of-band.

**Open decision:** with Stork owning DHCP data, every Stork save changes
`/etc/kea/kea-dhcp4.conf`, and the daily AIDE check will report it. Either exclude
that one file in `aide.conf` (`!/etc/kea/kea-dhcp4.conf`), or accept and review the
change reports. This repo doesn't change `aide.conf`.

## STIG / FIPS notes

| Topic | Approach |
|-------|----------|
| FIPS | STIG profile remediates `fips-mode-setup --enable`. Expect a reboot. Verify with `fips-mode-setup --check` before production DHCP cutover. |
| Crypto policy | Stay on DEFAULT or FUTURE (FIPS-compatible). Our UI/Kea/HA TLS stays RSA 3072+ or ECDSA P-384+ ([TLS-PKI.md](TLS-PKI.md)). |
| Stork gRPC crypto | **Exception:** Stork↔agent mTLS uses ISC's built-in ECDSA **P-256** CA (FIPS-approved curve), not our PEMs. ISC builds Stork with upstream Go, whose TLS stack doesn't follow RHEL crypto-policies or the kernel FIPS flag, so `FIPS:STIG` can neither break nor tighten it. Options if the baseline demands more: `GODEBUG=fips140=on` drop-ins (Go ≥ 1.24 builds only), or `stork-tool cert-import` of a P-384 CA + agent re-registration. Neither is done by this playbook. |
| Audit / logging | Do not disable auditd or clear audit rules for Kea/Stork. |
| Accounts / SSH | Non-root Ansible user. sudo with password (no passwordless sudo). |

## Other

| Topic | Approach |
|-------|----------|
| umask / tmp noexec | Not relaxed. Templates set explicit ownership/mode. Ansible `become_user` module tmp uses `/var/lib/pgsql/tmp` and `/var/lib/stork-agent/.ansible-tmp` (not `/tmp`) |
| Secrets | ansible-vault. `.example` committed |
| Kea paths | Default `/etc/kea`, `/var/lib/kea`, `/usr/lib64/kea/hooks` |

## OpenSCAP regression gate

`playbooks/compliance.yml` evaluates every entry in `openscap_profiles` (CIS + STIG)
and fails if any rule that passed before `site.yml` fails afterward. Reports in
`./reports/` are named `<host>-<phase>-<profile>.html`. The site baseline isn't
part of this gate. If it ships as SCAP content, add it to `openscap_profiles`.
