# UTM networking for the Kea lab

The lab needs **two** guest NICs on `kea1` / `kea2` / `client`:

| NIC | UTM mode | Purpose |
|-----|----------|---------|
| 0 (mgmt) | **Shared** | SSH / Ansible / Stork UI (`192.168.64.0/24` typical) |
| 1 (dhcp) | **Host** + shared Host Network UUID | Isolated DHCP + Kea HA — **no hypervisor DHCP** |

`stork` only needs Shared (mgmt).

If NIC 1 is left on **Shared** (UTM default for a new adapter), macOS/UTM offers DHCP (often `.1` / hostname like `<user>-mac`) and races Kea. Smoke/`perfdhcp` then fails or leases come from the wrong server.

Official note: [UTM Host Networks](https://docs.getutm.app/preferences/macos/) — *“when a host network is used, no DHCP will be provided”*.

## One-time: create the Host Network

**GUI**

1. UTM → **Settings…** (⌘,) → **Host Networks**
2. Add a network, name it e.g. `kea-lab-dhcp`
3. Copy/note its UUID (or use the script below)

**Script** (creates if missing):

```bash
./scripts/utm_set_dhcp_network.py --ensure-network kea-lab-dhcp
./scripts/utm_set_dhcp_network.py --list-networks
```

## Attach NIC 1 on each DHCP VM

Stop VMs first (`utmctl stop kea1` …) or quit UTM.

**GUI** (each of `kea1`, `kea2`, `client`):

1. Edit VM → **Devices** → second **Network**
2. **Network Mode** → **Host**
3. Select the **same** Host Network (`kea-lab-dhcp`) on all three
4. Save, start VMs

**Script** (writes `config.plist` `Network[1].Mode=Host` + `HostNetUuid`):

```bash
# optional: stop VMs
utmctl stop kea1; utmctl stop kea2; utmctl stop client

./scripts/utm_set_dhcp_network.py --network kea-lab-dhcp kea1 kea2 client
./scripts/utm_set_dhcp_network.py --status kea1 kea2 client
```

Then start the VMs and run `site.yml` (`dhcp_nic` pins static `dhcp_ip` on `dhcp_interface`).

## Inventory alignment

| Var | Lab example |
|-----|-------------|
| `mgmt_interface` | `eth0` |
| `dhcp_interface` | `eth1` |
| `mgmt_network_cidr` | `192.168.64.0/24` (Shared) |
| `dhcp_network_cidr` | `192.168.128.0/24` (Host network; pick any unused private range) |
| host `dhcp_ip` | Static addresses on that Host network (`.3`/`.4`/`.5`, etc.) |

## Verify guests are not using UTM DHCP on eth1

```bash
# on kea1 / client — should be ipv4.method=manual after site.yml, and
# must NOT show dhcp_server_identifier from the Mac/.1
nmcli -g ipv4.method,IP4.ADDRESS con show 'Wired connection 2'
nmcli -f DHCP4.OPTION con show 'Wired connection 2' | grep -i server || true
```

If you still see a lease from `.1`, NIC 1 is still Shared (or another DHCP server is on that L2).
