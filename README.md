# Kea + Stork lab

Ansible that deploys **ISC Kea 3.0.5 LTS** (DHCPv4, HA hot-standby) and **Stork 2.6.0** onto **RHEL 9.8 hosts hardened to CIS Level 2 + DISA STIG + a site-specific baseline**. The same code runs in the lab (aarch64, UTM on Apple Silicon) and in the disconnected environment (x86_64). Only the inventory changes.

## What it builds

| Host | Runs |
|------|------|
| `stork` | stork-server + PostgreSQL (localhost only) |
| `kea1` | kea-dhcp4 (+ stork-agent); HA primary when `kea2` exists |
| `kea2` | kea-dhcp4 HA standby + stork-agent (**optional** — omit for single-node) |
| `client` | perfdhcp, for testing (optional) |

Two networks: **mgmt** (SSH, Stork UI, agent↔server) and **dhcp** (DHCP traffic; HA peer traffic when dual-node).

**Single-node:** leave only `kea1` in group `kea` — HA/`libdhcp_ha` stays off (`kea_ha_enabled` auto). Add `kea2` later and re-run `site.yml` to enable hot-standby.

## How it works

- **Packages:** the ISC RPMs and `log4cplus` are not committed. `python3 scripts/fetch_rpms.py` downloads the pinned versions into `files/rpms/{aarch64,x86_64}/` (checked against `files/rpms/SHA256SUMS`). They are copied to each host, which serves them from a local `file://` repo. Hosts never reach Cloudsmith or EPEL. Everything else (PostgreSQL, firewalld, …) comes from the site's BaseOS/AppStream.
- **Hardening is kept intact:** SELinux stays enforcing (custom modules ship as `.te` source), firewalld opens only the ports each host role needs, and crypto-policies stay DEFAULT/FUTURE. Optional `harden.yml` remediates CIS L2 + DISA STIG via OpenSCAP (STIG enables FIPS — reboot after). Deviations are listed in [docs/HARDENING-DEVIATIONS.md](docs/HARDENING-DEVIATIONS.md).
- **Optional TLS:** `tls_enabled: true` turns on HTTPS for the Stork UI and Kea control, plus mTLS between the HA peers. Certs come from a generated lab CA or your own PKI ([docs/TLS-PKI.md](docs/TLS-PKI.md) · [docs/KEA-HOSTS-DB.md](docs/KEA-HOSTS-DB.md)).
- **dhcpd migration:** keama (built from ISC source for both arches by `scripts/build_keama.sh` into `files/keama/`; not committed) converts `dhcpd.conf`. The reviewed result goes into inventory as `kea_dhcp4_migrated`.
- **Air-gap:** `playbooks/offline_bundle.yml` collects the RPMs, Galaxy collections and pip wheels into one transfer tarball.

## Playbooks

| Playbook | Purpose |
|----------|---------|
| `site.yml` | Full deploy (bootstrap → repos → TLS → SELinux → firewall → PostgreSQL/Stork → Kea HA → agents) |
| `smoke.yml` | Checks that Kea is active, HA heartbeat answers, perfdhcp gets leases, and agents are authorized in Stork |
| `harden.yml` | OpenSCAP `--remediate` for CIS L2 + DISA STIG (baseline; reboot if FIPS pending) |
| `compliance.yml` | OpenSCAP CIS L2 + STIG scan, run with `-e compliance_phase=before` or `after` (reports go to `reports/`) |
| `offline_bundle.yml` | Builds the vendor payload and transfer tarball on a connected machine |
| `migrate.yml` | Converts an ISC `dhcpd.conf` to Kea with keama for review. Deploys nothing ([docs/MIGRATION.md](docs/MIGRATION.md)) |

## Docs

- **[BUILD.md](BUILD.md)**: download, transfer, install, verify
- **[docs/MANUAL-INSTALL.md](docs/MANUAL-INSTALL.md)**: hand-install on RHEL 9.8 STIG if Ansible fails
- **[docs/MIGRATION.md](docs/MIGRATION.md)**: ISC dhcpd → Kea migration and cutover
- [docs/README.md](docs/README.md): variables, role test gates, failover test, single-node → HA
- [docs/OFFLINE.md](docs/OFFLINE.md) · [docs/HARDENING-DEVIATIONS.md](docs/HARDENING-DEVIATIONS.md) · [docs/TLS-PKI.md](docs/TLS-PKI.md) · [docs/UTM.md](docs/UTM.md)

## License

Copyright 2026 Red Hat Consulting Services. Licensed under the Apache License 2.0;
see [LICENSE](LICENSE) and [NOTICE](NOTICE). ISC Kea, Stork and keama are not included in this repository; they are downloaded or built by `scripts/fetch_rpms.py` and `scripts/build_keama.sh` and stay under their own licenses (MPL 2.0).
