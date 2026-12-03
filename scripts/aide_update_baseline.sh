#!/usr/bin/env bash
# Update (or initialize) the AIDE baseline after legitimate package installs.
# Safe to run when aide is absent. Intended for Ansible handlers (CIS/STIG hosts).
#
# AIDE --check/--update exit status is a bitfield:
#   1 = new files, 2 = removed, 4 = changed (OR'd → values 1–7 are OK).
# Values > 7 are real errors. The previous handler only accepted rc<=1, so
# post-install updates (rc=5/7) failed the stork/kea plays.
set -u

if ! command -v aide >/dev/null 2>&1; then
  exit 0
fi

DBDIR="${AIDE_DBDIR:-/var/lib/aide}"
DB="${DBDIR}/aide.db.gz"
DBNEW="${DBDIR}/aide.db.new.gz"

promote_new_db() {
  if [[ -f "${DBNEW}" ]]; then
    mv -f "${DBNEW}" "${DB}"
  fi
}

if [[ ! -f "${DB}" ]]; then
  set +e
  aide --init
  rc=$?
  set -e
  if (( rc > 7 )); then
    exit "${rc}"
  fi
  promote_new_db
  exit 0
fi

set +e
aide --update
rc=$?
set -e
if (( rc > 7 )); then
  exit "${rc}"
fi
promote_new_db
exit 0
