#!/usr/bin/env bash
# Build ISC keama (ISC DHCP -> Kea config migration tool) for RHEL 9 on both arches.
# ISC publishes no el9/aarch64 package, so build the pinned source in UBI 9 containers.
# Needs podman (on macOS: a running podman machine; x86_64 builds run emulated).
# Output: files/keama/{aarch64,x86_64}/keama + files/keama/SHA256SUMS
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT="$ROOT/files/keama"
BUILD="$ROOT/.build/keama"   # under the repo so podman machine can mount it

KEAMA_VERSION=${KEAMA_VERSION:-4.5.0}
KEAMA_SHA256=${KEAMA_SHA256:-bf79d401b6f1b507713615ad49ecfdd372ac715d426b5fc0f42ce2dcef1f9960}
KEAMA_URL="https://dl.cloudsmith.io/public/isc/keama/raw/names/Keama/versions/${KEAMA_VERSION}/keama-${KEAMA_VERSION}.tar.gz"
UBI_IMAGE=${UBI_IMAGE:-registry.access.redhat.com/ubi9/ubi:9.6}
TARBALL="keama-${KEAMA_VERSION}.tar.gz"

sha256() { if command -v sha256sum >/dev/null; then sha256sum "$@"; else shasum -a 256 "$@"; fi; }

mkdir -p "$BUILD/src" "$OUT/src"
if [[ ! -f "$OUT/src/$TARBALL" ]]; then
  echo "GET $KEAMA_URL"
  curl -sSfL -o "$OUT/src/$TARBALL" "$KEAMA_URL"
fi
echo "${KEAMA_SHA256}  $OUT/src/$TARBALL" | sha256 -c -
cp "$OUT/src/$TARBALL" "$BUILD/src/"

for arch in aarch64 x86_64; do
  case $arch in aarch64) platform=linux/arm64 ;; x86_64) platform=linux/amd64 ;; esac
  mkdir -p "$BUILD/$arch" "$OUT/$arch"
  echo "Building keama $KEAMA_VERSION for $arch ($UBI_IMAGE)"
  podman run --rm --platform "$platform" \
    -v "$BUILD/src:/src:ro" -v "$BUILD/$arch:/out" \
    -e TARBALL="$TARBALL" -e KEAMA_VERSION="$KEAMA_VERSION" \
    "$UBI_IMAGE" bash -euc '
      dnf -y -q install gcc make perl-interpreter >/dev/null
      mkdir /build && tar -xzf "/src/$TARBALL" -C /build
      cd "/build/keama-$KEAMA_VERSION"
      ./configure >/tmp/configure.log 2>&1 || { tail -40 /tmp/configure.log; exit 1; }
      make -j"$(nproc)" >/tmp/make.log 2>&1 || { tail -60 /tmp/make.log; exit 1; }
      install -m 0755 keama/keama /out/keama
      /out/keama -h 2>&1 | head -3 || true
    '
  install -m 0755 "$BUILD/$arch/keama" "$OUT/$arch/keama"
done

(cd "$OUT" && sha256 src/"$TARBALL" aarch64/keama x86_64/keama > SHA256SUMS)
echo "Wrote $OUT/SHA256SUMS"
