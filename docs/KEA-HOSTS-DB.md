# Kea host reservations in PostgreSQL

Kea DHCPv4 host reservations live in a **PostgreSQL hosts database** on the
existing Stork PostgreSQL instance, so they can be managed from the **Stork UI**.
Leases stay in **memfile** (CSV), because Stork's Leases List only supports memfile.

## How it fits together

```text
 kea1 ──┐  TLS 1.3 (libpq verify-full), SCRAM            stork host
        ├──────────────────────────────────────────▶  PostgreSQL 13
 kea2 ──┘  tcp/5432, only from Kea mgmt IPs             ├─ db stork      (Stork server)
                                                        └─ db kea_hosts  (role kea)
 Stork UI ─▶ stork-agent ─▶ Kea host_cmds ─▶ reservation-add/del ─▶ kea_hosts
```

Both HA nodes read the same database, so a reservation added on one node is
visible on the other immediately (checked by `smoke.yml`).

## Inventory

`group_vars/all/main.yml` (both inventories):

| Variable | Default | Meaning |
|----------|---------|---------|
| `kea_hosts_db_enabled` | `true` | Turn the feature on/off |
| `kea_hosts_db_name` / `kea_hosts_db_user` | `kea_hosts` / `kea` | Database and login role |
| `kea_hosts_db_host` | stork `mgmt_ip` | IPv4 the Kea nodes connect to |
| `kea_hosts_db_port` | `5432` | |
| `kea_hosts_db_tls` | `tls_enabled` | TLS for Kea → PostgreSQL |
| `kea_hosts_db_tls_server_name` | stork inventory name | DNS name checked against the stork certificate (see TLS) |
| `vault_kea_hosts_db_password` | vault | ≥ 16 characters |

Role defaults (`roles/kea_dhcp4/defaults/main.yml`): `kea_dhcp4_hosts_db_options`
(merged into `hosts-database`) and `kea_dhcp4_hosts_db_auto_upgrade`.

## New packages (need approval at the site)

| Package | Where | Source | Why |
|---------|-------|--------|-----|
| `isc-kea-pgsql` | Kea nodes | `files/rpms/` (`fetch_rpms.py`) | `libdhcp_pgsql.so` |
| `isc-kea-admin` | Kea nodes | vendored | `kea-admin` schema init/upgrade |
| `libpq` | Kea nodes | RHEL AppStream | dependency of `isc-kea-pgsql` |
| `postgresql` (client) | Kea nodes | RHEL AppStream | `psql`, used by `kea-admin` and the connectivity check |

## What the playbook does

**stork host** (`roles/postgresql`, `roles/firewall`):

1. `listen_addresses = 'localhost,<mgmt_ip>'`.
2. Server TLS: the stork `tls_certs` leaf is copied into the data dir
   (`kea-hosts-server.{crt,key}`, `postgres` 0600). `ssl = on`, minimum TLS 1.2.
3. `pg_hba.conf`: `hostssl kea_hosts kea <kea mgmt IP>/32 scram-sha-256` per Kea
   node (`host` when TLS is off).
4. Role `kea` (LOGIN, no other privileges, vault password, SCRAM), database
   `kea_hosts` owned by `kea`, `CONNECT` revoked from `PUBLIC`.
5. firewalld: `5432/tcp` from each Kea mgmt IP only.
6. After any PostgreSQL restart, `isc-stork-server` is restarted too. Its
   pooled connections otherwise fail with `broken pipe`, and logins fail.

**Kea nodes** (`roles/kea_dhcp4/tasks/hosts_db.yml`, before rendering the config):

1. Install the packages above.
2. systemd drop-in `kea-dhcp4.service.d/pgsql-tls.conf` with the libpq TLS
   environment (see TLS).
3. Connectivity check with `psql` using the same settings Kea will use, so a
   firewall, `pg_hba`, TLS or password problem fails the play with a clear message.
4. Schema, once per run: `kea-admin db-version`. If there's no schema, run
   `db-init`. Otherwise run `db-upgrade`, which is a no-op when the schema is current.
5. `kea-dhcp4.conf`: `libdhcp_pgsql.so` is the first hook, plus a `hosts-database`
   block. Both are **Ansible-managed keys**. Subnets and other DHCP data stay
   Stork-owned (see "Config ownership").

## TLS

Kea 3.0.5's PostgreSQL backend has **no TLS parameters**: its connection string
only carries host, port, dbname, user, password and timeouts. It does use
**libpq**, which reads standard environment variables for anything not in the
connection string. The drop-in sets:

```ini
Environment="PGSSLMODE=verify-full"           # encrypt + verify chain and name
Environment="PGSSLROOTCERT=/etc/pki/kea/ca.crt"
Environment="PGHOSTADDR=<stork mgmt IP>"
```

**Why `PGHOSTADDR`:** RHEL 9 ships libpq 13, which checks only **DNS** SANs.
IP SAN matching arrived in PostgreSQL 14. So Kea's `hosts-database.host` is the
stork **DNS name** (`kea_hosts_db_tls_server_name`), which libpq checks
against the certificate. `PGHOSTADDR` makes libpq connect to the IP directly,
so **no DNS lookup is needed**.

- With BYO certificates, the stork leaf **must** carry
  `kea_hosts_db_tls_server_name` as a DNS SAN.
- `PGHOSTADDR` applies to every libpq connection that `kea-dhcp4` opens. That's
  fine while the hosts DB is Kea's only PostgreSQL backend. Revisit this if leases or a
  config backend ever move to PostgreSQL.
- When `tls_enabled: false` (the disconnected default), the connection is cleartext
  on the mgmt network. SCRAM still protects the password, but reservation data isn't
  encrypted. Enable TLS for production.

Lab check (2026-11-12): `pg_stat_ssl` showed both Kea nodes on `TLSv1.3`,
`TLS_AES_256_GCM_SHA384`.

## Outage behaviour (tested in the lab)

`hosts-database` uses `on-fail: serve-retry-continue` and `retry-on-startup: true`.
DHCP keeps running while PostgreSQL is down, without reservations from the DB.

**`max-reconnect-tries: 0` disables reconnecting.** In the lab, Kea logged
`DHCP4_DB_RECONNECT_DISABLED` and never recovered after PostgreSQL came back.
The default is therefore `17280` tries × `5000` ms = 24 h. With that setting,
both nodes logged `DHCP4_DB_RECONNECT_SUCCEEDED` within seconds of PostgreSQL
returning, without a restart. A node that doesn't query the DB during the outage
reconnects on its first lookup afterwards, which takes about 5 s.

## Config ownership

Stork edits `kea-dhcp4.conf` (subnets via `subnet_cmds`, saved with
`config-write`). The playbook never overwrites those edits: it re-renders only
the Ansible-managed keys (interfaces, sockets, lease DB, hooks/HA, loggers,
threading, `hosts-database`) and carries every other key over from the live file.
Kea restarts only when the managed section changes. See
[HARDENING-DEVIATIONS.md](HARDENING-DEVIATIONS.md#kea-configuration-owned-by-stork-kea_dhcp4_data_owner-stork).

The file holds the DB password and is `kea:kea 0640`, not world-readable. Kea itself
must be able to write it for `config-write`, so it can't be `root:kea`.

## Verification

`playbooks/smoke.yml` (play "Verify Kea host reservations database"):

1. No hook **load** errors in the Kea log since `libdhcp_pgsql.so` last loaded.
2. `reservation-get-page` returns `0` or `3` (empty) on every node, not `1` (DB error).
3. A test reservation (MAC `02:00:5e:00:53:01`, no IP) is added on the first
   node, read on every node, and then deleted.

Manual checks:

- **Stork:** add a reservation in the UI and confirm it appears in the host list.
  In the lab, a reservation added through Kea showed up in Stork within about 40 s, with
  data source `api` on both daemons. That means it came from the DB and is editable.
- **Site:** renew one iDRAC and check that `lease4-get-all` shows `ipmi-<tag>`.
- **Connections from the PostgreSQL side:**
  `sudo -u postgres psql -c "select a.client_addr, s.ssl, s.version from pg_stat_activity a join pg_stat_ssl s using(pid) where a.datname='kea_hosts'"`

## Moving existing JSON reservations

Use Stork's built-in migration (host list → migrate). It runs `config-write` per
batch, so don't run `site.yml` or edit the config while it runs. Reservations in
the DB aren't affected by the Stork bug where editing a shared network deletes
config-file reservations in that network.

## Upgrades and rollback

- **Kea upgrade:** the playbook installs packages with `state: present` and
  **doesn't upgrade them**. Upgrade the Kea RPMs (including `isc-kea-pgsql` and
  `isc-kea-admin`) on **both** nodes first, then run `site.yml`. It runs
  `kea-admin db-upgrade` once (`kea_dhcp4_hosts_db_auto_upgrade`). Kea checks the schema
  version when it connects. Expect a newer Kea to reject an older schema until
  it's upgraded (not tested here). Keep the gap short. To do it by hand:
  `kea-admin db-upgrade pgsql -h <name> -u kea -p … -n kea_hosts` with the same
  `PGSSLMODE`/`PGSSLROOTCERT`/`PGHOSTADDR` environment.
- **Rollback:** set `kea_hosts_db_enabled: false` and run `site.yml`. That removes
  `hosts-database`, the hook and the drop-in. Reservations stay in `kea_hosts` but
  Kea stops using them. The PostgreSQL side (role, DB, `pg_hba`, firewall) isn't torn down.

## Known issues (not caused by this change)

- **Stork Leases List empty** (`bare " in non-quoted-field`, Stork #2734): the agent
  can't parse JSON in the CSV `user_context` column. Use Lease Search or `lease4-get-all`.
- Lease tracking needs `STORK_AGENT_ENABLE_LEASE_TRACKING=1` on the agent. It isn't set
  by this playbook (the lab's stork-server logs "This feature is not enabled").
