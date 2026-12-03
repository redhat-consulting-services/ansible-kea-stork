#!/usr/bin/env python3
"""Download pinned ISC Kea/Stork RPMs (and required third-party deps) into files/rpms/."""

from __future__ import annotations

import hashlib
import os
import sys
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
OUT = os.path.join(ROOT, "files", "rpms")
GPG = os.path.join(ROOT, "files", "gpg")

KEA_VER = "3.0.5-isc20261026134027.el9"
KEA_PKGS = [
    "isc-kea-common",
    "isc-kea-dhcp4",
    "isc-kea-hooks",
    "isc-kea-perfdhcp",
    # Host reservations in PostgreSQL (kea_hosts_db_enabled): libdhcp_pgsql.so
    # and kea-admin (schema init/upgrade). Need libpq + postgresql from AppStream.
    "isc-kea-pgsql",
    "isc-kea-admin",
]
STORK = {
    "aarch64": {
        "isc-stork-server": "2.6.0.261009212504-1",
        "isc-stork-agent": "2.6.0.261009212500-1",
    },
    "x86_64": {
        "isc-stork-server": "2.6.0.261009212733-1",
        "isc-stork-agent": "2.6.0.261009212727-1",
    },
}

# Individual EPEL packages only — hosts must not enable the full EPEL repo.
# Provides liblog4cplus-2.0.so.3 required by isc-kea-common.
EPEL_PKGS = {
    "aarch64": [
        (
            "log4cplus-2.0.5-15.el9.aarch64.rpm",
            "https://dl.fedoraproject.org/pub/epel/9/Everything/aarch64/Packages/l/"
            "log4cplus-2.0.5-15.el9.aarch64.rpm",
        ),
    ],
    "x86_64": [
        (
            "log4cplus-2.0.5-15.el9.x86_64.rpm",
            "https://dl.fedoraproject.org/pub/epel/9/Everything/x86_64/Packages/l/"
            "log4cplus-2.0.5-15.el9.x86_64.rpm",
        ),
    ],
}
EPEL_GPG_URL = "https://dl.fedoraproject.org/pub/epel/RPM-GPG-KEY-EPEL-9"
EPEL_GPG_FILE = "RPM-GPG-KEY-EPEL-9"


def download(url: str, dest: str) -> None:
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    print(f"GET {url}")
    urllib.request.urlretrieve(url, dest)
    print(f"  -> {dest} ({os.path.getsize(dest)} bytes)")


def main() -> int:
    download(EPEL_GPG_URL, os.path.join(GPG, EPEL_GPG_FILE))

    for arch in ("aarch64", "x86_64"):
        for pkg in KEA_PKGS:
            fn = f"{pkg}-{KEA_VER}.{arch}.rpm"
            url = f"https://dl.cloudsmith.io/public/isc/kea-3-0/rpm/el/9/{arch}/{fn}"
            download(url, os.path.join(OUT, arch, fn))
        for pkg, ver in STORK[arch].items():
            fn = f"{pkg}-{ver}.{arch}.rpm"
            url = (
                "https://dl.cloudsmith.io/public/isc/stork/rpm/"
                f"any-distro/any-version/{arch}/{fn}"
            )
            download(url, os.path.join(OUT, arch, fn))
        for fn, url in EPEL_PKGS[arch]:
            download(url, os.path.join(OUT, arch, fn))

    manifest = os.path.join(OUT, "SHA256SUMS")
    lines = []
    for arch in ("aarch64", "x86_64"):
        for name in sorted(os.listdir(os.path.join(OUT, arch))):
            if not name.endswith(".rpm"):
                continue
            path = os.path.join(OUT, arch, name)
            h = hashlib.sha256()
            with open(path, "rb") as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    h.update(chunk)
            lines.append(f"{h.hexdigest()}  {arch}/{name}")
    with open(manifest, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print(f"Wrote {manifest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
