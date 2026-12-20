#!/bin/bash
# fetch the FLUX.1 Kontext dev files used by mflux and ComfyUI.
#
# Run this script manually to download weights. the model is gated on
# hugging face — accept the FLUX.1-dev non-commercial license on the model
# page first, and be logged in (`huggingface-cli login`) if prompted:
#   https://huggingface.co/black-forest-labs/FLUX.1-Kontext-dev
#
# About 58 GB at the pinned revision: the installed workflows use both the
# Diffusers component layout (mflux) and the standalone checkpoint (ComfyUI).
# Fetch the explicit file inventory; do not silently fetch new repo artifacts.
set -euo pipefail

REPO="black-forest-labs/FLUX.1-Kontext-dev"
# PIN: fetched 2026-09-05
REVISION="24e9dedc4ef646698dc8eb4e18ae2cec3c9fea0d"

HF="${MORES_HF_EXECUTABLE:-hf}"
MODEL_PYTHON="${MORES_MFLUX_PYTHON:-python3}"
MODEL_SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
FILES=(
  "flux1-kontext-dev.safetensors"
  "ae.safetensors"
  "model_index.json"
  "text_encoder/config.json"
  "text_encoder/model.safetensors"
  "text_encoder_2/config.json"
  "text_encoder_2/model-00001-of-00002.safetensors"
  "text_encoder_2/model-00002-of-00002.safetensors"
  "text_encoder_2/model.safetensors.index.json"
  "tokenizer/merges.txt"
  "tokenizer/special_tokens_map.json"
  "tokenizer/tokenizer_config.json"
  "tokenizer/vocab.json"
  "tokenizer_2/special_tokens_map.json"
  "tokenizer_2/spiece.model"
  "tokenizer_2/tokenizer.json"
  "tokenizer_2/tokenizer_config.json"
  "transformer/config.json"
  "transformer/diffusion_pytorch_model-00001-of-00003.safetensors"
  "transformer/diffusion_pytorch_model-00002-of-00003.safetensors"
  "transformer/diffusion_pytorch_model-00003-of-00003.safetensors"
  "transformer/diffusion_pytorch_model.safetensors.index.json"
  "vae/config.json"
  "vae/diffusion_pytorch_model.safetensors"
)
"$HF" download "$REPO" "${FILES[@]}" --revision "$REVISION"
"$MODEL_PYTHON" - "$REPO" "$REVISION" "$MODEL_SCRIPT_DIR/fetch-flux-kontext.sha256" <<'EOF'
import hashlib
from pathlib import Path
import sys

from huggingface_hub import snapshot_download

repo, revision, manifest = sys.argv[1:]
snapshot = Path(snapshot_download(repo, revision=revision, local_files_only=True))
for line in Path(manifest).read_text().splitlines():
    expected, filename = line.split(maxsplit=1)
    with (snapshot / filename).open("rb") as source:
        actual = hashlib.file_digest(source, "sha256").hexdigest()
    if actual != expected:
        raise SystemExit(f"checksum mismatch: {filename}")
    print(f"verified {filename}")
print(f"verified {repo} @ {revision}")
EOF
echo "done — required FLUX files fetched and model checksums verified"
