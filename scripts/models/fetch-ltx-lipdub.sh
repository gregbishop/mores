#!/bin/bash
# fetch the LTX-2.3 LipDub IC-LoRA for the ltx-2-mlx `lipdub` pipeline
# (plan 026, audio-driven mouths at the model level). claude never downloads
# weights; run manually:
#   bash scripts/models/fetch-ltx-lipdub.sh
#
# the lora re-dubs an EXISTING clip's lips to a reference audio track inside
# the same model that generated the motion — the candidate for keeping
# dynamic performances and still getting mouths that match the line.
# Pinned revision and LFS SHA-256 verified from upstream metadata.
set -euo pipefail

REPO="Lightricks/LTX-2.3-22b-IC-LoRA-LipDub"
# PIN: fetched 2026-09-05
REVISION="1456334c3d69924de5083e553733b108ed1147f2"
DEST="${LTX_MODELS:-$HOME/ltx-models}/ltx-2.3-lipdub-lora"
FILE="ltx-2.3-22b-ic-lora-dubit-0.9.safetensors"
sha256="fc415b12cb639e78511bc264f85080c2f7b188e334c1d9fade76b310e2bc419c"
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
ln "$partial" "$destination"
rm "$partial"
echo "LTX LipDub adapter verified at $REVISION"
