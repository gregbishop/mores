#!/bin/bash
# fetch the LTX-2.3 DEV transformer (q8, mlx) that the ltx-2-mlx `a2v`
# audio-to-video pipeline needs for CFG guidance — the installed pack only
# carries the distilled transformer. ONE file, ~38 GB, into the same
# model folder the pipeline already uses. claude never downloads weights;
# run manually:
#   bash scripts/models/fetch-ltx-dev.sh
# Pinned revision and LFS SHA-256 verified from upstream metadata.
set -euo pipefail

REPO="dgrauet/ltx-2.3-mlx-q8"
FILE="transformer-dev.safetensors"
# PIN: fetched 2026-09-05 (20.6 GB q8)
REVISION="6671a7572a530862d1d60ce393b5d93491e3f76b"
DEST="${LTX_MODELS:-$HOME/ltx-models}/ltx-2.3-mlx"
sha256="bd28c73e333581a81c4b3e2213051bfcce989fdb40682d22f062cf8b691455e2"
destination="$DEST/$FILE"

verify() {
  printf '%s  %s\n' "$2" "$1" | shasum -a 256 -c -
}

if [[ -f "$destination" ]]; then
  verify "$destination" "$sha256"
  exit 0
fi
mkdir -p "$DEST"
partial="$destination.partial"
url="https://huggingface.co/$REPO/resolve/$REVISION/$FILE"
curl --fail --location --proto '=https' --proto-redir '=https' --retry 2 \
  --connect-timeout 20 --max-time 7200 --continue-at - --output "$partial" "$url"
verify "$partial" "$sha256"
# An independently completed destination must never be overwritten.
ln "$partial" "$destination"
rm "$partial"
echo "LTX DEV transformer verified at $REVISION"
