# Control-plane TLS / PKI guide

This lab’s TLS covers **control plane only** (Stork UI/API, Kea HTTP control, Kea HA). DHCP UDP is unchanged.

| Mode | Flag | Source |
|------|------|--------|
| Lab-generated CA | `tls_enabled: true`, `tls_cert_source: generated` | Ansible → `files/tls-ca/` |
| Bring-your-own | `tls_enabled: true`, `tls_cert_source: byo` | Operator PEMs → `files/tls/` |

**Algorithm:** ECDSA **P-384** (`secp384r1`) or higher (e.g. `secp521r1`). RSA 3072+ is acceptable if your PKI requires it. Do **not** use P-256 for new material.

---

## Least privilege: what to request from a PKI

Ask for the **smallest** set of identities that match how each process speaks TLS. Do not share one wildcard server cert across Stork and Kea.

### 1. Trust anchor (one)

| Artifact | Purpose | Who trusts it |
|----------|---------|---------------|
| **Issuing CA cert** (PEM), optionally intermediate chain | Verify all leaves below | Deployed to `tls_certs_dest/ca.crt` on hosts (not the OS trust bundle by default); Kea `trust-anchor`; Ansible/`curl` via `ca_path` / `--cacert` |

Private key of the CA **never** lands on Kea/Stork hosts. Only the CA (or intermediate) **certificate** is distributed.

### 2. Server certificates (TLS serverAuth)

| Cert | Deployed on | Key usage / EKU | Required SANs (examples) |
|------|-------------|-----------------|---------------------------|
| **stork** | stork host | `digitalSignature`, `keyEncipherment` (or EC equiv.); EKU **serverAuth** | DNS: FQDN + short name + `tls_dns_sans`; IP: `mgmt_ip` + `tls_ip_sans`; DNS/IP: `localhost` / `127.0.0.1` if local health checks use them |
| **kea1** | kea1 | same; EKU **serverAuth** (+ **clientAuth** if used for HA mTLS peer identity) | DNS: FQDN + short name; IP: `mgmt_ip`, **`dhcp_ip`** (HA URL), `127.0.0.1` |
| **kea2** | kea2 | same as kea1 | same pattern for kea2 addresses |

Notes:

- Stork UI is **HTTPS only** (no client-cert requirement on the UI). Operators authenticate with Stork login, not mTLS.
- Kea control listens on `127.0.0.1` by default; include `127.0.0.1` / `localhost` so local smoke/`uri` checks validate.
- Kea HA peer URLs use **`dhcp_ip`** and `https://`; that IP **must** be on the leaf SAN.

### 3. Client certificates (TLS clientAuth) — Kea HA / optional control mTLS

| Cert | Used by | EKU | Notes |
|------|---------|-----|-------|
| **kea1** / **kea2** leaves | HA dedicated listener (peer as TLS client) | Prefer **serverAuth + clientAuth** on the same leaf (common for HA), *or* separate client leaves if your PKI splits roles | HA sets `require-client-certs: true`; each peer presents its cert to the other |
| **stork-agent** (optional) | Only if you set `kea_control_cert_required: true` | **clientAuth** | **Not usable with current Stork agent:** the agent presents its **gRPC** registration cert to Kea, which will not chain to your PKI. Keep `kea_control_cert_required: false` (default). Control channel still uses **HTTPS + basic-auth**. |

### 4. What you do **not** need

- Client certs for human browsers hitting Stork UI  
- Certs on the DHCP client / perfdhcp host  
- Server cert on mgmt-only services other than Stork (PostgreSQL stays localhost, no TLS in this playbook)  
- A single SAN list that includes every host (prefer one leaf per role/host)

---

## BYO file layout (`files/tls/`)

```text
ca.crt                         # issuing CA (and intermediates if required — see below)
stork/server.crt
stork/server.key
kea1/server.crt
kea1/server.key
kea2/server.crt
kea2/server.key
clients/stork-agent.crt        # optional / future; unused while kea_control_cert_required=false
clients/stork-agent.key
```

If your PKI issues an **intermediate**, either:

- concatenate `leaf.crt` + `intermediate.crt` into each `server.crt` (leaf first), and put the **root** (or the trust anchor Kea should use) in `ca.crt`, or  
- put the full chain Kea/Stork should present in `server.crt` and the trust anchor only in `ca.crt`.

Keys: unencrypted PEM, mode `0640` on host, group `stork-server` or `kea` as deployed by the `tls_certs` role.

---

## Runtime mapping

| Component | TLS mode | Config |
|-----------|----------|--------|
| Stork UI/API `:443` (`stork_ui_port`) | HTTPS server | `STORK_REST_TLS_CERTIFICATE` / `PRIVATE_KEY` — **no** `STORK_REST_TLS_CA` (no UI mTLS) |
| Stork ↔ stork-agent gRPC `:8080` | **Separate** mTLS | **Not** our `tls_certs` PEMs. Stork generates its own CA + leaves in the DB (`stork-tool cert-export`), ECDSA **P-256** / SHA-256 (ISC default). Agent stores them under `/var/lib/stork-agent/` (`root-cert.pem`, `server-cert.pem`, `server-cert.sha256`). |
| Kea control `:8000` | HTTPS server | `trust-anchor`, `cert-file`, `key-file`; `cert-required: false` by default |
| Kea HA `:8001` | HTTPS + mTLS | peer `https://` URLs; HA `trust-anchor` / `cert-file` / `key-file`; `require-client-certs: true` |

**Do not** point stork-agent at `/etc/pki/kea*/…` for gRPC, and never set `SSL_CERT_FILE` on the agent service — Go would apply that trust store to gRPC and you get `tls: bad certificate` on ping/get-state while “Add machine” still works. After a Stork DB wipe, leftover `/var/lib/stork-agent/*` is the same symptom; the agent role compares CA fingerprints and re-registers when they diverge.

**STIG / ciphers:** Our UI/Kea/HA material is ECDSA **P-384+** (or RSA 3072+). Stork’s built-in gRPC PKI is **P-256** (ISC-generated; FIPS-approved curve, TLS 1.3 `TLS_AES_128_GCM_SHA256` observed). That is outside our PEM generator. To force P-384+ for gRPC you’d import an external Stork CA via `stork-tool cert-import` ([ISC KB](https://kb.isc.org/docs/importing-external-certificates-to-stork)) and re-register every agent — not done by this playbook today.

---

## Trust model (no OS trust bundle by default)

Self-signed / private CAs stay under **`tls_certs_dest/ca.crt`** (lab: `/etc/pki/kea-lab/ca.crt`, disconnected: `/etc/pki/kea/ca.crt`). They are **not** installed into `/etc/pki/ca-trust` (`tls_install_os_trust: false`).

| Consumer | How it trusts |
|----------|----------------|
| Kea control / HA | `trust-anchor` → `tls_certs_dest/ca.crt` |
| Ansible `uri` health/smoke | `ca_path: tls_certs_dest/ca.crt` |
| Host `curl` in roles/smoke | `--cacert tls_certs_dest/ca.crt` |
| stork-agent register only | Preflight: `curl --cacert tls_certs_dest/ca.crt`. Register: `--skip-tls-cert-verification` — **never** `SSL_CERT_FILE` on register or the service (Go applies it to gRPC too → Stork mTLS `bad certificate`). Do not put `STORK_AGENT_SERVER_URL` in `agent.env`. `STORK_AGENT_HOST` must be the reachable mgmt IP (not `0.0.0.0`). |
| Operator browser / Mac | Import `files/tls-ca/ca.crt` (generated) or your BYO root manually if you want UI verify |

Extra DNS/IP SANs: set `tls_dns_sans` / `tls_ip_sans` in `group_vars/all` or `stork_servers` (see inventory comments). Re-issue leaves after changes.

Set `tls_install_os_trust: true` only if you deliberately want the CA in the system bundle (unusual for self-signed).

---

## Checklist for a PKI ticket

1. Issuing CA / trust anchor PEM (no private key on app hosts).  
2. One **server** cert+key for **stork** (SANs: FQDN, mgmt IP, localhost as needed).  
3. One **server** (and HA client) cert+key for **kea1** (SANs: FQDN, mgmt IP, **dhcp IP**, localhost).  
4. Same for **kea2**.  
5. Curve **P-384+** (or RSA 3072+).  
6. Validity aligned with your rotation policy (lab default ~825 days for generated material).  
7. Confirm Stork UI will **not** require client certificates.  
8. Confirm Kea control will use HTTPS + basic-auth without mandatory client certs until Stork supports PKI client certs for Kea.
