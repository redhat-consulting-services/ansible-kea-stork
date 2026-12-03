# BYO TLS PEMs (`tls_cert_source: byo`)

Full least-privilege PKI guide: **[docs/TLS-PKI.md](../../docs/TLS-PKI.md)**.

When `tls_enabled: true` and `tls_cert_source: byo`, place PEMs here for **every
host in inventory** (single-node omits `kea2/`):

```text
ca.crt
<stork_inventory_hostname>/server.crt
<stork_inventory_hostname>/server.key
<kea_host>/server.crt
<kea_host>/server.key
clients/stork-agent.crt
clients/stork-agent.key
```

Example with canonical names (`stork` + `kea1` only):

```text
ca.crt
stork/server.crt
stork/server.key
kea1/server.crt
kea1/server.key
clients/stork-agent.crt
clients/stork-agent.key
```

Requirements: ECDSA **P-384+** (or RSA 3072+); SANs per host as in the PKI guide.

Default for the lab is `tls_cert_source: generated` (CA under `files/tls-ca/`).
