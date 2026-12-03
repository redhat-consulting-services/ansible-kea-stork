#!/usr/bin/env bash
# Generate ECDSA lab CA + leaf certs for Kea/Stork control-plane TLS.
# Default curve: secp384r1 (P-384). Override with TLS_EC_CURVE (e.g. secp521r1).
# Usage: gen_lab_tls.sh <state_dir> <ca_cn> <days> <leaf_spec...>
# leaf_spec: <relpath>:<dns1,dns2>:<ip1,ip2>
#   relpath examples: stork  kea1  clients/stork-agent
# Outputs: <state_dir>/<relpath>/server.crt|key  OR for clients/* basename.crt|key
set -euo pipefail

STATE_DIR=${1:?state dir}
CA_CN=${2:?ca cn}
DAYS=${3:?days}
shift 3

TLS_EC_CURVE=${TLS_EC_CURVE:-secp384r1}
TLS_CA_ORG=${TLS_CA_ORG:-kea}
GENERATED=0

mkdir -p "$STATE_DIR"
CA_KEY="$STATE_DIR/ca.key"
CA_CRT="$STATE_DIR/ca.crt"

if [[ ! -f "$CA_KEY" || ! -f "$CA_CRT" ]]; then
  openssl ecparam -name "$TLS_EC_CURVE" -genkey -noout -out "$CA_KEY"
  chmod 0600 "$CA_KEY"
  openssl req -new -x509 -key "$CA_KEY" -out "$CA_CRT" -days "$DAYS" \
    -subj "/CN=${CA_CN}/O=${TLS_CA_ORG}"
  GENERATED=1
fi

issue_leaf() {
  local relpath=$1 dns_csv=$2 ip_csv=$3
  local out_dir base key csr crt conf
  base=$(basename "$relpath")
  if [[ "$relpath" == clients/* ]]; then
    # Flat: <state>/clients/stork-agent.crt (not clients/stork-agent/...)
    out_dir="$STATE_DIR/clients"
    mkdir -p "$out_dir"
    key="$out_dir/${base}.key"
    csr="$out_dir/${base}.csr"
    crt="$out_dir/${base}.crt"
    conf="$out_dir/${base}.openssl.cnf"
  else
    out_dir="$STATE_DIR/$relpath"
    mkdir -p "$out_dir"
    key="$out_dir/server.key"
    csr="$out_dir/server.csr"
    crt="$out_dir/server.crt"
    conf="$out_dir/openssl.cnf"
  fi

  if [[ -f "$key" && -f "$crt" ]]; then
    return 0
  fi

  {
    echo "[req]"
    echo "distinguished_name = dn"
    echo "req_extensions = ext"
    echo "prompt = no"
    echo "[dn]"
    echo "CN = ${base}"
    echo "O = ${TLS_CA_ORG}"
    echo "[ext]"
    echo "basicConstraints = CA:FALSE"
    echo "keyUsage = digitalSignature,keyEncipherment"
    echo "extendedKeyUsage = serverAuth,clientAuth"
    echo "subjectAltName = @san"
    echo "[san]"
    local i=1
    local d ip
    IFS=',' read -ra DNS_ARR <<<"$dns_csv"
    for d in "${DNS_ARR[@]}"; do
      [[ -z "$d" || "$d" == "-" ]] && continue
      echo "DNS.${i} = ${d}"
      i=$((i + 1))
    done
    i=1
    IFS=',' read -ra IP_ARR <<<"$ip_csv"
    for ip in "${IP_ARR[@]}"; do
      [[ -z "$ip" || "$ip" == "-" ]] && continue
      echo "IP.${i} = ${ip}"
      i=$((i + 1))
    done
  } >"$conf"

  openssl ecparam -name "$TLS_EC_CURVE" -genkey -noout -out "$key"
  chmod 0600 "$key"
  openssl req -new -key "$key" -out "$csr" -config "$conf"
  openssl x509 -req -in "$csr" -CA "$CA_CRT" -CAkey "$CA_KEY" -CAcreateserial \
    -out "$crt" -days "$DAYS" -extensions ext -extfile "$conf"
  rm -f "$csr"
  GENERATED=1
}

for spec in "$@"; do
  relpath=${spec%%:*}
  rest=${spec#*:}
  dns_csv=${rest%%:*}
  ip_csv=${rest#*:}
  issue_leaf "$relpath" "$dns_csv" "$ip_csv"
done

if [[ $GENERATED -eq 1 ]]; then
  echo "GENERATED $STATE_DIR"
else
  echo "OK $STATE_DIR"
fi
