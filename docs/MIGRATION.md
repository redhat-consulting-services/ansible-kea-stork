# Migrating ISC dhcpd → Kea

Converts an existing ISC DHCP (`dhcpd.conf`) DHCPv4 config into this project's Kea HA deployment with **keama 4.5.0** (ISC's Kea Migration Assistant). Every step runs offline.

## How it fits

```
dhcpd.conf ──► migrate.yml ──► migration/<ts>/ ──► review ──► group_vars/kea/migrated.yml ──► site.yml
               (keama on kea1)  keama.log                      (kea_dhcp4_migrated)            (kea-dhcp4 -t, deploy)
                                kea-dhcp4.keama.json
                                migrated.yml (draft)
```

- **keama binary:** `files/keama/{aarch64,x86_64}/keama`. ISC publishes no el9 or aarch64 package, so `scripts/build_keama.sh` builds it from ISC's source tarball (SHA-256 pinned) in UBI 9 containers. Refreshing needs podman on a connected machine. `files/keama/SHA256SUMS` covers the source tarball and both binaries. The binaries and tarball are not committed; run the script once before `migrate.yml`.
- **`playbooks/migrate.yml`** runs keama on `kea[0]`, fetches the result, and then deletes keama and the copy of `dhcpd.conf` from the host. **It deploys nothing.**
- **`scripts/keama_to_vars.py`** turns keama's output into `kea_dhcp4_migrated` (+ `kea_dhcp4_extra_hooks`). It refuses to write if keama left untranslated config or DDNS updates are enabled.
- **`kea_dhcp4` role:** the migrated keys (subnets, shared networks, reservations, classes, options, lifetimes, …) are rendered into `kea-dhcp4.conf`. The role keeps control of `interfaces-config`, control sockets, lease DB, hooks (HA, lease/stat/subnet/host/class_cmds, limits, legal_log, ping_check; bootp, lease_query, flex_option and radius when enabled) and logging. When `subnet4` / `valid-lifetime` are migrated, `kea_subnet4` / `kea_valid_lifetime` are ignored.

`migration/` is gitignored and excluded from the transfer tarball, because it contains site config.

## What does not migrate

| dhcpd feature | What to do |
|---------------|------------|
| **Leases** (`dhcpd.leases`) | Not converted. See [Cutover](#5-cutover) |
| `failover peer` | Ignored (keama prints a WARNING). Kea HA from this project replaces it |
| DDNS (`ddns-update-style interim`, keys, zones) | `kea-dhcp-ddns` is not deployed here. Set `ddns-update-style none` or plan D2 separately |
| `on commit/release/expiry`, `log()`, `execute()` | Not supported by Kea. Use hooks (`run_script`, `legal_log`) if you really need them |
| DHCPv6 (`dhcpd -6`) | Out of scope: this project deploys kea-dhcp4 only |
| Several directly attached DHCP interfaces | The role and firewall handle one `dhcp_interface`. Relayed subnets are fine |
| Changes made in the Stork UI | Overwritten by the next `site.yml`. `migrated.yml` is the source of truth |

## 1. Prepare dhcpd.conf

On the old server:

```bash
dhcpd -t -cf /etc/dhcp/dhcpd.conf          # must parse cleanly; keama treats any parse error as fatal
```

- Flatten `include` files into one file.
- Copy it to the controller. If it contains OMAPI or DDNS keys, keep it out of git and treat it as a secret.

## 2. Convert

```bash
ansible-playbook -i inventories/<env> playbooks/migrate.yml \
  -e dhcpd_conf=/path/to/dhcpd.conf --ask-vault-pass
```

Options: `-e keama_resolve=fatal` makes hostnames in `fixed-address` an error (the default `perform` resolves them on kea1). `-e keama_reservations_in_subnet=false` keeps host reservations global.

Output goes to `migration/<timestamp>/`:

| File | Use |
|------|-----|
| `keama.log` | keama's stdout/stderr and rc. **rc = number of problems found**, not pass/fail |
| `kea-dhcp4.keama.json` | Raw Kea config. `//` lines = **untranslated**, `///` lines = notes |
| `migrated.yml` | Draft inventory vars. Only written when nothing blocks |

## 3. Review

1. Read every `///` note and every UNTRANSLATED block in the summary.
2. Fix what you can **in a copy of dhcpd.conf** and repeat step 2 until it's clean. Edit the JSON by hand and run `scripts/keama_to_vars.py <json> <out.yml>` only as a last resort.
3. Check against the old server:
   - number of subnets, pools and reservations
   - option values, especially `routers`, `domain-name-servers` and vendor options
   - `client-classes[].test` expressions, which keama rewrites
   - **subnet `id`s**: Kea, Stork and lease stats are keyed on them. Keep them stable from now on.
4. If a feature you need is untranslated, `--accept-untranslated` writes the vars anyway. Only use it once you've reimplemented the feature or decided you don't need it.

## 4. Import and deploy (lab first)

```bash
cp migration/<ts>/migrated.yml inventories/<env>/group_vars/kea/migrated.yml
$EDITOR inventories/<env>/group_vars/kea/migrated.yml      # fill "Reviewed by"
ansible-playbook -i inventories/<env> playbooks/site.yml --ask-vault-pass \
  -e kea_dhcp4_reseed=true    # only if Kea is already deployed (see below)
ansible-playbook -i inventories/<env> playbooks/smoke.yml --ask-vault-pass
```

- **Stork owns DHCP data by default** (`kea_dhcp4_data_owner: stork`). Migrated keys seed the **first** deploy only. Once `kea-dhcp4.conf` exists, `site.yml` keeps whatever is live (including Stork edits). To import onto an existing Kea, pass `-e kea_dhcp4_reseed=true` once. This **replaces** any subnets, reservations and options that were edited in Stork.

- `site.yml` validates the rendered config with `kea-dhcp4 -t` **before** replacing the live one, so a bad import fails without taking Kea down.
- Run the full `site.yml`. `--limit kea` fails at `stork_agent`, which needs facts from the stork host.
- `smoke.yml` only checks that clients get leases. Also test a few real reservations and classes from a client on each relayed segment.

## 5. Cutover

**Before (lease time + 1 day ahead):** lower `default-lease-time` / `max-lease-time` on dhcpd (e.g. 1 h) so that few long leases are still outstanding at the switch.

**Window:**

1. Deploy Kea with the migrated config (step 4). Both nodes up, HA `hot-standby`, so check Stork → HA status.
2. Stop the old servers: `systemctl disable --now dhcpd`. **Never run both at the same time** on one segment.
3. Point relays (`ip helper-address` / DHCP relay) at **both** `kea1` and `kea2` `dhcp_ip`.
4. Watch leases in Stork and `/var/log/kea/kea-dhcp4.log`. When renewal with the old server fails, clients broadcast instead. With `authoritative: true`, Kea NAKs addresses it has no lease for, and the client starts over (DORA). Clients with a reservation get the same address back.

**Address conflicts:** Kea doesn't know dhcpd's active leases. Besides the short lease times above, the role loads the `ping_check` hook by default (`kea_dhcp4_ping_check_enabled: true`). Kea probes each address with ICMP before offering it, like dhcpd's `ping-check`. Tune it with `kea_dhcp4_ping_check_parameters`, and don't add it to `kea_dhcp4_extra_hooks` as well, because the role fails on duplicate hooks.

ISC also has an experimental KeaMA Leases tool ([dhcp.isc.org](https://dhcp.isc.org/)) for converting `dhcpd.leases`. It isn't bundled here.

**Rollback:** stop `kea-dhcp4` on both nodes, `systemctl enable --now dhcpd` on the old servers (their config is untouched), and point the relays back.

## Refreshing keama (connected)

```bash
./scripts/build_keama.sh       # KEAMA_VERSION / KEAMA_SHA256 / UBI_IMAGE override the pins
```

Get the new SHA-256 from Cloudsmith (`isc/keama`, raw package) and commit `scripts/build_keama.sh` and `files/keama/SHA256SUMS` (the binaries stay out of git).
