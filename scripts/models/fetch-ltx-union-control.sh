#!/bin/bash
# Owner-run fetch only. Agents may inspect this file or run bash -n, never fetch weights.
# Upstream file/hash verified 2026-09-08 from the pinned Hugging Face file page.
set -euo pipefail

revision='16930da7927888d1bb8ddad07513188dd6f503f9'
filename='ltx-2.3-22b-ic-lora-union-control-ref0.5.safetensors'
sha256='149e34b148e15f6fea8b0a86e949264f6ed47183a073b30683b5e851a6b9d3f1'
model_dir="${LTX_MODELS:-$HOME/ltx-models}/ltx-2.3-union-control"
destination="$model_dir/$filename"

if [[ -f "$destination" ]]; then
    printf '%s  %s\n' "$sha256" "$destination" | shasum -a 256 -c -
    exit 0
fi

mkdir -p "$model_dir"
partial="$destination.partial"
url="https://huggingface.co/Lightricks/LTX-2.3-22b-IC-LoRA-Union-Control/resolve/$revision/$filename"
curl --fail --location --retry 2 --connect-timeout 20 --continue-at - --output "$partial" "$url"
printf '%s  %s\n' "$sha256" "$partial" | shasum -a 256 -c -
# Keep an existing destination intact if another fetch completed meanwhile.
ln "$partial" "$destination"
rm "$partial"
printf 'Union Control adapter verified. No service was restarted.\n'
