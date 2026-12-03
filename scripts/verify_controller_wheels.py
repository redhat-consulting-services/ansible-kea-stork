#!/usr/bin/env python3
"""Verify files/wheels is complete for a disconnected controller install.

pip download / dry-run evaluate environment markers on the *packaging* host.
If that host is Python >= 3.14, marker-gated deps like
``ruamel-yaml-clib; python_version < "3.14"`` are skipped even when
``--python-version 3.11`` is set — and the air-gap install then fails.

This script walks Requires-Dist from wheel METADATA and evaluates markers for
the *target* environment (default: CPython 3.11 on Linux), then checks every
needed dist has a matching wheel under --wheels-dir.

With ``--repair``, missing wheels are downloaded into --wheels-dir (needs
network), then verification is re-run.

Exit 0 = OK. Exit 1 = missing wheels (do not ship the transfer tarball).
"""

from __future__ import annotations

import argparse
import email.message
import email.parser
import subprocess
import sys
import zipfile
from collections import defaultdict
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import Version


def _read_requirements(path: Path) -> list[Requirement]:
    reqs: list[Requirement] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        reqs.append(Requirement(line))
    return reqs


def _wheel_metadata(wheel: Path) -> email.message.Message:
    with zipfile.ZipFile(wheel) as zf:
        metas = [n for n in zf.namelist() if n.endswith(".dist-info/METADATA")]
        if not metas:
            raise RuntimeError(f"no METADATA in {wheel.name}")
        return email.parser.Parser().parsestr(zf.read(metas[0]).decode("utf-8"))


def _index_wheels(wheels_dir: Path) -> dict[str, list[tuple[Version, Path]]]:
    index: dict[str, list[tuple[Version, Path]]] = defaultdict(list)
    for whl in sorted(wheels_dir.glob("*.whl")):
        try:
            name, ver, _build, _tags = parse_wheel_filename(whl.name)
        except Exception as exc:  # noqa: BLE001 — report bad wheel names
            raise SystemExit(f"cannot parse wheel filename {whl.name}: {exc}") from exc
        index[canonicalize_name(name)].append((ver, whl))
    for name in index:
        index[name].sort(key=lambda item: item[0], reverse=True)
    return index


def _pick_wheel(
    index: dict[str, list[tuple[Version, Path]]],
    req: Requirement,
) -> Path | None:
    cname = canonicalize_name(req.name)
    for ver, path in index.get(cname, []):
        if req.specifier and ver not in req.specifier:
            continue
        return path
    return None


def _marker_env(python_version: str, platform_system: str) -> dict[str, str]:
    parts = python_version.split(".")
    major, minor = parts[0], parts[1] if len(parts) > 1 else "0"
    full = f"{major}.{minor}.0"
    return {
        "implementation_name": "cpython",
        "implementation_version": full,
        "os_name": "posix",
        "platform_machine": "x86_64",
        "platform_release": "",
        "platform_system": platform_system,
        "platform_version": "",
        "python_full_version": full,
        "python_version": f"{major}.{minor}",
        "sys_platform": "linux" if platform_system == "Linux" else platform_system.lower(),
    }


def _requires_dist(meta: email.message.Message) -> list[str]:
    return meta.get_all("Requires-Dist") or []


def find_missing(
    requirements: Path,
    wheels_dir: Path,
    python_version: str,
    platform_system: str,
) -> tuple[list[Requirement], int]:
    """Return (missing Requirement objects, resolved dist count)."""
    if not wheels_dir.is_dir():
        raise FileNotFoundError(f"wheels dir missing: {wheels_dir}")

    index = _index_wheels(wheels_dir)
    env = _marker_env(python_version, platform_system)
    roots = _read_requirements(requirements)

    missing: list[Requirement] = []
    seen: set[str] = set()
    queue: list[Requirement] = list(roots)

    while queue:
        req = queue.pop(0)
        if req.marker is not None and not req.marker.evaluate(env):
            continue
        cname = canonicalize_name(req.name)
        if cname in seen:
            continue
        seen.add(cname)

        wheel = _pick_wheel(index, req)
        if wheel is None:
            missing.append(req)
            continue

        meta = _wheel_metadata(wheel)
        for raw in _requires_dist(meta):
            try:
                child = Requirement(raw)
            except Exception as exc:  # noqa: BLE001
                print(f"WARN: skip unparsable Requires-Dist {raw!r}: {exc}", file=sys.stderr)
                continue
            if child.marker is not None and not child.marker.evaluate(env):
                continue
            queue.append(child)

    return missing, len(seen)


def repair_missing(
    missing: list[Requirement],
    wheels_dir: Path,
    python_version: str,
    arch: str,
) -> None:
    """Download missing dists into wheels_dir for the target platform."""
    if not missing:
        return
    # Strip markers — we already decided these are needed for the target env.
    specs = []
    for req in missing:
        spec = req.name
        if req.specifier:
            spec += str(req.specifier)
        specs.append(spec)
    # Deduplicate by canonical name, keep first specifier
    by_name: dict[str, str] = {}
    for req, spec in zip(missing, specs, strict=True):
        by_name.setdefault(canonicalize_name(req.name), spec)
    specs = list(by_name.values())
    print(f"Repair: downloading {len(specs)} missing wheel(s): {', '.join(specs)}")
    cmd = [
        sys.executable,
        "-m",
        "pip",
        "download",
        *specs,
        "-d",
        str(wheels_dir),
        "--only-binary=:all:",
        "--implementation",
        "cp",
        "--python-version",
        python_version,
        f"--platform=manylinux_2_34_{arch}",
        f"--platform=manylinux_2_28_{arch}",
        f"--platform=manylinux2014_{arch}",
    ]
    subprocess.check_call(cmd)


def verify(
    requirements: Path,
    wheels_dir: Path,
    python_version: str,
    platform_system: str,
    *,
    repair: bool,
    arch: str,
) -> int:
    try:
        missing, resolved = find_missing(
            requirements, wheels_dir, python_version, platform_system
        )
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if missing and repair:
        repair_missing(missing, wheels_dir, python_version, arch)
        missing, resolved = find_missing(
            requirements, wheels_dir, python_version, platform_system
        )

    if missing:
        lines = [
            f"{req}  (needed for target python_version="
            f"{_marker_env(python_version, platform_system)['python_version']})"
            for req in missing
        ]
        print(
            "ERROR: files/wheels is incomplete for disconnected controller install.\n"
            f"Target env: CPython {python_version} on {platform_system}.\n"
            "Missing (pip download skipped these — often marker evaluated on packaging host):\n  - "
            + "\n  - ".join(lines)
            + "\n\nFix: re-run with --repair (or playbooks/offline_bundle.yml), "
            "and do not transfer until this script exits 0.",
            file=sys.stderr,
        )
        return 1

    print(
        f"OK: {resolved} distributions resolvable from {wheels_dir} "
        f"for CPython {python_version} / {platform_system}"
    )
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--requirements",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "requirements-controller.txt",
    )
    p.add_argument(
        "--wheels-dir",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "files" / "wheels",
    )
    p.add_argument("--python-version", default="3.11", help="Target controller Python (major.minor)")
    p.add_argument("--platform-system", default="Linux")
    p.add_argument(
        "--arch",
        default="x86_64",
        help="Target manylinux arch for --repair downloads",
    )
    p.add_argument(
        "--repair",
        action="store_true",
        help="Download any missing wheels into --wheels-dir (needs network)",
    )
    args = p.parse_args()
    return verify(
        args.requirements,
        args.wheels_dir,
        args.python_version,
        args.platform_system,
        repair=args.repair,
        arch=args.arch,
    )


if __name__ == "__main__":
    sys.exit(main())
