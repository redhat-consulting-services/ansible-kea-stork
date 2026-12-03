#!/usr/bin/env python3
"""Attach UTM VMs' secondary NIC to a Host Network (no DHCP).

UTM defaults new/extra NICs to Shared networking, which runs a hypervisor DHCP
server and races Kea. Host Networks do not offer DHCP — required for the lab
dhcp segment.

VMs must be stopped. Prefer quitting UTM before writing, or at least stop the
listed VMs (utmctl stop …).

Examples:
  ./scripts/utm_set_dhcp_network.py --list-networks
  ./scripts/utm_set_dhcp_network.py --ensure-network kea-lab-dhcp
  ./scripts/utm_set_dhcp_network.py --network kea-lab-dhcp kea1 kea2 client
  ./scripts/utm_set_dhcp_network.py --network-uuid 36CE93F5-... kea1 kea2 client
"""
from __future__ import annotations

import argparse
import plistlib
import sys
import uuid
from pathlib import Path

UTM_DOCS = Path.home() / "Library/Containers/com.utmapp.UTM/Data/Documents"
UTM_PREFS = (
    Path.home()
    / "Library/Containers/com.utmapp.UTM/Data/Library/Preferences/com.utmapp.UTM.plist"
)


def die(msg: str, code: int = 1) -> None:
    print(f"error: {msg}", file=sys.stderr)
    raise SystemExit(code)


def load_plist(path: Path) -> dict:
    with path.open("rb") as f:
        return plistlib.load(f)


def save_plist(path: Path, data: dict) -> None:
    with path.open("wb") as f:
        plistlib.dump(data, f)


def load_host_networks() -> dict[str, str]:
    """Return {name: uuid} from UTM preferences."""
    if not UTM_PREFS.is_file():
        return {}
    prefs = load_plist(UTM_PREFS)
    raw = prefs.get("HostNetworks")
    if raw is None:
        return {}
    if isinstance(raw, (bytes, bytearray)):
        nested = plistlib.loads(bytes(raw))
    elif isinstance(raw, dict):
        nested = raw
    else:
        die(f"unexpected HostNetworks type: {type(raw)}")
        return {}

    # Observed shapes: {Name, Uuid} single dict, or list of such, or name->uuid map.
    out: dict[str, str] = {}
    if isinstance(nested, dict) and "Name" in nested and "Uuid" in nested:
        out[str(nested["Name"])] = str(nested["Uuid"]).upper()
    elif isinstance(nested, dict):
        for k, v in nested.items():
            if isinstance(v, dict) and "Uuid" in v:
                name = str(v.get("Name", k))
                out[name] = str(v["Uuid"]).upper()
            elif isinstance(v, str) and len(v) >= 32:
                out[str(k)] = v.upper()
    elif isinstance(nested, list):
        for item in nested:
            if isinstance(item, dict) and "Name" in item and "Uuid" in item:
                out[str(item["Name"])] = str(item["Uuid"]).upper()
    return out


def save_host_networks(networks: dict[str, str]) -> None:
    """Write HostNetworks as a list of {Name, Uuid} (UTM-readable)."""
    prefs = load_plist(UTM_PREFS) if UTM_PREFS.is_file() else {}
    entries = [{"Name": name, "Uuid": uid} for name, uid in sorted(networks.items())]
    prefs["HostNetworks"] = plistlib.dumps(entries)
    UTM_PREFS.parent.mkdir(parents=True, exist_ok=True)
    save_plist(UTM_PREFS, prefs)


def ensure_network(name: str) -> str:
    nets = load_host_networks()
    if name in nets:
        print(f"host network exists: {name} ({nets[name]})")
        return nets[name]
    new_uuid = str(uuid.uuid4()).upper()
    nets[name] = new_uuid
    save_host_networks(nets)
    print(f"created host network: {name} ({new_uuid})")
    print("Note: open UTM → Settings → Host Networks once to confirm it appears.")
    return new_uuid


def vm_config_path(name: str) -> Path:
    # Accept bare name, name.utm, or path
    candidates = [
        Path(name),
        UTM_DOCS / name,
        UTM_DOCS / f"{name}.utm",
        UTM_DOCS / f"{name}.utm" / "config.plist",
    ]
    for c in candidates:
        if c.is_file() and c.name == "config.plist":
            return c
        if c.suffix == ".utm" and (c / "config.plist").is_file():
            return c / "config.plist"
        if (c.with_suffix(".utm") / "config.plist").is_file():
            return c.with_suffix(".utm") / "config.plist"
    die(f"VM not found under {UTM_DOCS}: {name}")
    raise AssertionError


def set_secondary_host_nic(config_path: Path, host_uuid: str, nic_index: int) -> None:
    cfg = load_plist(config_path)
    nets = cfg.setdefault("Network", [])
    if not isinstance(nets, list):
        die(f"{config_path}: Network is not a list")

    while len(nets) <= nic_index:
        # Minimal VirtIO NIC template matching existing Shared entries.
        nets.append(
            {
                "Index": len(nets),
                "Mode": "Shared",
                "MacAddress": "52:54:00:00:00:%02x" % (0x10 + len(nets)),
                "IsolateFromHost": False,
                "PortForward": [],
            }
        )

    nic = nets[nic_index]
    if not isinstance(nic, dict):
        die(f"{config_path}: Network[{nic_index}] is not a dict")

    old_mode = nic.get("Mode")
    old_uuid = nic.get("HostNetUuid")
    nic["Mode"] = "Host"
    nic["HostNetUuid"] = host_uuid.upper()
    # Shared-only keys are harmless if left; Host mode uses HostNetUuid.
    save_plist(config_path, cfg)
    print(
        f"{config_path.parent.name}: NIC[{nic_index}] "
        f"Mode {old_mode!r}→Host HostNetUuid {old_uuid!r}→{host_uuid.upper()}"
    )


def show_status(vm_names: list[str]) -> None:
    print("Host networks:")
    nets = load_host_networks()
    if not nets:
        print("  (none)")
    for name, uid in sorted(nets.items()):
        print(f"  {name}: {uid}")
    print("VMs:")
    for name in vm_names:
        path = vm_config_path(name)
        cfg = load_plist(path)
        for i, nic in enumerate(cfg.get("Network") or []):
            if not isinstance(nic, dict):
                continue
            print(
                f"  {path.parent.stem}[{i}]: Mode={nic.get('Mode')} "
                f"HostNetUuid={nic.get('HostNetUuid', '-')}"
            )


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--list-networks", action="store_true", help="List UTM Host Networks")
    p.add_argument("--status", action="store_true", help="Show NIC modes for VMs")
    p.add_argument("--ensure-network", metavar="NAME", help="Create Host Network NAME if missing")
    p.add_argument("--network", metavar="NAME", help="Host Network name to attach (default: kea-lab-dhcp)")
    p.add_argument("--network-uuid", metavar="UUID", help="Host Network UUID (overrides --network)")
    p.add_argument("--nic-index", type=int, default=1, help="NIC index for dhcp segment (default: 1)")
    p.add_argument(
        "vms",
        nargs="*",
        default=["kea1", "kea2", "client"],
        help="UTM VM names (default: kea1 kea2 client)",
    )
    args = p.parse_args()

    if args.list_networks:
        for name, uid in sorted(load_host_networks().items()):
            print(f"{name}\t{uid}")
        return

    if args.status:
        show_status(args.vms)
        return

    if args.ensure_network:
        ensure_network(args.ensure_network)
        if not args.network and not args.network_uuid:
            return

    host_uuid = args.network_uuid
    if not host_uuid:
        name = args.network or "kea-lab-dhcp"
        nets = load_host_networks()
        if name not in nets:
            host_uuid = ensure_network(name)
        else:
            host_uuid = nets[name]
            print(f"using host network: {name} ({host_uuid})")

    for vm in args.vms:
        set_secondary_host_nic(vm_config_path(vm), host_uuid, args.nic_index)

    print("Done. Start the VMs and confirm guests have no DHCP from the hypervisor on eth1.")


if __name__ == "__main__":
    main()
