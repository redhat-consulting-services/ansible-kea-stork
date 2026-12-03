#!/usr/bin/env python3
"""Turn keama output (Kea JSON with comments) into kea_dhcp4_migrated inventory vars.

keama marks what it could not translate by commenting it out with "//" and adds
"///" notes. Untranslated blocks (and DDNS updates, which this project does not
deploy) stop the conversion unless --accept-untranslated is given. Keys the
kea_dhcp4 role manages itself (HA hook, control sockets, lease DB, logging,
interfaces) are dropped.

Usage: keama_to_vars.py <keama-output.json> <vars-out.yml> [--accept-untranslated]
"""

from __future__ import annotations

import argparse
import json
import sys

import yaml

# Must match kea_dhcp4_managed_keys in roles/kea_dhcp4/defaults/main.yml
MANAGED_KEYS = [
    "interfaces-config",
    "control-socket",
    "control-sockets",
    "lease-database",
    "hooks-libraries",
    "loggers",
    "multi-threading",
    "hosts-database",
    "hosts-databases",
]


def strip_comments(text: str) -> str:
    """Remove #, // and /* */ comments outside JSON strings (Kea's comment syntax)."""
    out = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
            out.append(c)
        elif c == "#" or text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
            continue
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
            continue
        else:
            out.append(c)
        i += 1
    return "".join(out)


def scan_comments(text: str) -> tuple[list[list[str]], list[str]]:
    """Return (untranslated blocks from '//' lines, '///' notes)."""
    blocks: list[list[str]] = []
    notes: list[str] = []
    current: list[str] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if s.startswith("//") and not s.startswith("///"):
            current.append(f"{lineno:5}: {s[2:].rstrip()}")
            continue
        if current:
            blocks.append(current)
            current = []
        if s.startswith("///"):
            notes.append(f"{lineno:5}: {s[3:].strip()}")
    if current:
        blocks.append(current)
    return blocks, notes


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("keama_json")
    ap.add_argument("vars_out")
    ap.add_argument("--accept-untranslated", action="store_true",
                    help="write vars even if keama left untranslated config")
    args = ap.parse_args()

    with open(args.keama_json, encoding="utf-8") as fh:
        raw = fh.read()

    blocks, notes = scan_comments(raw)
    try:
        dhcp4 = json.loads(strip_comments(raw))["Dhcp4"]
    except (json.JSONDecodeError, KeyError) as exc:
        print(f"ERROR: cannot parse keama output as Kea Dhcp4 JSON: {exc}", file=sys.stderr)
        return 2

    blocking: list[str] = []
    if blocks:
        blocking.append(f"{len(blocks)} untranslated block(s) commented out by keama")
    if dhcp4.get("dhcp-ddns", {}).get("enable-updates"):
        blocking.append("dhcp-ddns.enable-updates is true, but kea-dhcp-ddns is not deployed")

    dropped = [k for k in MANAGED_KEYS if k in dhcp4]
    migrated = {k: v for k, v in dhcp4.items() if k not in MANAGED_KEYS}
    # The role already loads these; anything else keama needs is carried over.
    # Keep in sync with kea_dhcp4_command_hooks in roles/kea_dhcp4/defaults/main.yml.
    # Conditional hooks (bootp, lease_query, flex_option, radius) are NOT listed: if
    # keama emits them they are carried over, and the role's duplicate check
    # catches clashes with role toggles (e.g. kea_dhcp4_bootp_enabled).
    builtin_hooks = ("libdhcp_ha.so", "libdhcp_lease_cmds.so", "libdhcp_stat_cmds.so",
                     "libdhcp_subnet_cmds.so", "libdhcp_host_cmds.so",
                     "libdhcp_class_cmds.so", "libdhcp_limits.so",
                     "libdhcp_legal_log.so", "libdhcp_ping_check.so")
    extra_hooks = [h for h in dhcp4.get("hooks-libraries", [])
                   if not h.get("library", "").endswith(builtin_hooks)]

    print(f"Source: {args.keama_json}")
    print(f"Keys migrated: {', '.join(migrated) or '(none)'}")
    print(f"Keys dropped (managed by kea_dhcp4 role): {', '.join(dropped) or '(none)'}")
    print(f"Subnets: {len(migrated.get('subnet4', []))}  "
          f"Shared networks: {len(migrated.get('shared-networks', []))}  "
          f"Client classes: {len(migrated.get('client-classes', []))}")
    if extra_hooks:
        print("Extra hooks (kea_dhcp4_extra_hooks): "
              + ", ".join(h.get("library", "?") for h in extra_hooks))
    if notes:
        print(f"\nkeama notes ({len(notes)}), review each:")
        print("\n".join(notes))
    for b in blocks:
        print("\nUNTRANSLATED (commented out by keama):")
        print("\n".join(b))

    if blocking and not args.accept_untranslated:
        print("\nNOT WRITTEN:", "; ".join(blocking), file=sys.stderr)
        print("Fix dhcpd.conf and re-run keama, or edit the keama output by hand, then re-run. "
              "--accept-untranslated writes anyway.", file=sys.stderr)
        return 1

    header = (
        "---\n"
        f"# Generated by scripts/keama_to_vars.py from {args.keama_json}\n"
        "# Reviewed by: CHANGE_ME (name + date). Rendered into kea-dhcp4.conf by the\n"
        "# kea_dhcp4 role; kea_subnet4 is ignored while this defines subnet4.\n"
    )
    with open(args.vars_out, "w", encoding="utf-8") as fh:
        fh.write(header)
        yaml.safe_dump({"kea_dhcp4_migrated": migrated, "kea_dhcp4_extra_hooks": extra_hooks}, fh,
                       sort_keys=False, default_flow_style=False, width=120)
    print(f"\nWrote {args.vars_out}")
    if blocking:
        print("WARNING: written with --accept-untranslated:", "; ".join(blocking))
    return 0


if __name__ == "__main__":
    sys.exit(main())
