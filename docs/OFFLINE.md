# Offline / disconnected deployment

## What is vendored vs BaseOS/AppStream

| Source | How it gets to the air-gap |
|--------|----------------------------|
| ISC Kea/Stork RPMs + `log4cplus` | `files/rpms/{aarch64,x86_64}/` via `offline_bundle.yml` |
| Ansible Galaxy collections | `files/galaxy/` (tarballs) + installed `collections/` |
| Controller Python (`ansible-core`, `ansible-lint`) | `files/wheels/` (PyPI wheels) |
| GPG keys for local RPM repo | `files/gpg/` |
| keama (dhcpd → Kea migration) | `files/keama/` (built from ISC source, see [MIGRATION.md](MIGRATION.md)) |
| RHEL packages (PostgreSQL, firewalld, OpenSCAP, …) | **Not** vendored — site BaseOS/AppStream |

**Host reservations DB** (`kea_hosts_db_enabled`, [KEA-HOSTS-DB.md](KEA-HOSTS-DB.md))
adds four packages on the **Kea nodes** that need site approval: `isc-kea-pgsql`
and `isc-kea-admin` (vendored in `files/rpms/`), plus `libpq` and `postgresql` (the
client) from AppStream. Make sure the AppStream mirror the Kea nodes use carries both.

Deploy time must not call Cloudsmith, Galaxy, PyPI, or EPEL.

## Connected: refresh vendors

From a machine with network + `python3`/`pip` + `ansible-galaxy`:

```bash
cd /path/to/kea
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-controller.txt   # once, to get ansible-galaxy
ansible-playbook -i localhost, -c local playbooks/offline_bundle.yml
```

That play:

> **Controller Python: 3.10–3.12** (ansible-core 2.16's supported range), for
> this play and for the project `.venv`. On Python 3.14 ansible-core 2.16 crashes
> (`ssl.PROTOCOL_TLSv1` was removed): `ansible-galaxy` won't start, and `uri`/`get_url`
> fail on the controller. The play checks this before deleting anything. Create
> the venv with `python3.12 -m venv .venv && .venv/bin/pip install -r requirements-controller.txt`.

1. Runs `scripts/fetch_rpms.py` → `files/rpms/`
2. `ansible-galaxy collection download` → `files/galaxy/`
3. Installs collections → `./collections/` (matches `ansible.cfg` `collections_path`)
4. `pip download` → `files/wheels/` from `requirements-controller.txt`
5. **`scripts/verify_controller_wheels.py --repair`** — resolves deps for target
   CPython 3.11 (not the packaging host). Fills marker-gated gaps pip skipped
   and **aborts before creating tarballs** if anything is still missing.
6. Builds:
   - `offline_bundle-*.tar.gz` — vendor payload only
   - `kea-transfer-*.tar.gz` — air-gap tree (`inventories/disconnected` only; lab/UTM excluded)

Do not hand-copy a half-built tree to the air-gap. If step 5 fails on the
connected host, fix and re-run `offline_bundle.yml` until it exits 0.

## Disconnected: controller bootstrap

Extract `kea-transfer-*.tar.gz` (or sync the working tree **including** the fetched `files/rpms`, `files/keama`, `files/galaxy`, `files/wheels`, and `collections/`; none of these are in git).

```bash
cd kea   # extracted tree
python3.11 -m venv .venv   # RHEL 9: dnf install python3.11 (python3 is 3.9)
source .venv/bin/activate
# No "pip install --upgrade pip" — that needs PyPI. Use the venv's bundled pip.
pip install --no-index --find-links=files/wheels -r requirements-controller.txt

# If collections/ was not transferred, install from local Galaxy tarballs:
(cd files/galaxy && ansible-galaxy collection install \
  -r requirements.yml -p ../../collections --force)
```

Confirm `ansible-galaxy collection list -p ./collections` shows pinned versions from `requirements.yml`.

## Disconnected: deploy to hosts

1. Ensure targets (and controller if needed) can install packages listed in `offline_bundle/RHEL_PACKAGES_REQUIRED.txt` / that file inside the transfer tree from **BaseOS/AppStream**.
2. Fill `inventories/disconnected/` + vault.
3. Run:

```bash
ansible-playbook -i inventories/disconnected playbooks/site.yml --vault-password-file ...
```

`site.yml` syncs `files/rpms/<arch>/` onto each host and builds a local `file://` repo — no external ISC/EPEL repo.

## Optional: vendor-only archive

If the git tree already exists on the disconnected side, unpack `offline_bundle-*.tar.gz` and copy:

| Bundle path | Into tree |
|-------------|-----------|
| `rpms/` | `files/rpms/` |
| `gpg/` | `files/gpg/` |
| `galaxy/` | `files/galaxy/` |
| `wheels/` | `files/wheels/` |

Then `(cd files/galaxy && ansible-galaxy collection install -r requirements.yml -p ../../collections --force)` (or use `kea-transfer-*.tar.gz`, which already includes `collections/`).

Then run the controller bootstrap `pip` / `(cd files/galaxy && ansible-galaxy …)` steps above.

## x86_64 validation before production

On a RHEL 9.8 x86_64 CIS L2 + DISA STIG + site-baseline host:

1. Optional: `harden.yml` (CIS + STIG remediations; reboot if FIPS pending)
2. `compliance.yml` (`compliance_phase=before`)
3. `site.yml` (uses `files/rpms/x86_64`)
4. `compliance.yml` (`compliance_phase=after`)
5. `smoke.yml`

Watch for: AppStream dependency resolution, SELinux AVCs, hook path `/usr/lib64/kea/hooks`.
