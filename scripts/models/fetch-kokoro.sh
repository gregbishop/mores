#!/bin/bash
# kokoro-82m tts weights (documentary narrator) — run manually, never
# auto-invoked. --dry-run to preview. pinned + checksum-verified; the voice
# stage refuses to run until these files exist, and never downloads them.
set -euo pipefail

repo="hexgrad/Kokoro-82M"
rev="f3ff3571791e39611d31c381e3a41a3af07b4987"
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
dest="${MORES_MODEL_DIR:-$(cd "$here/../.." && pwd)/models}/kokoro"

# src|size|sha256, verified against the pinned upstream revision.
artifacts=(
  "config.json|2351|5abb01e2403b072bf03d04fde160443e209d7a0dad49a423be15196b9b43c17f"
  "kokoro-v1_0.pth|327212226|496dba118d1a58f5f3db2efc88dbdc216e0483fc89fe6e47ee1f2c53f18ad1e4"
  "voices/af_heart.pt|523425|0ab5709b8ffab19bfd849cd11d98f75b60af7733253ad0d67b12382a102cb4ff"
  "voices/am_michael.pt|523435|9a443b79a4b22489a5b0ab7c651a0bcd1a30bef675c28333f06971abbd47bd37"
  "voices/bm_george.pt|523430|f1bc812213dc59774769e5c80004b13eeb79bd78130b11b2d7f934542dab811b"
  # audition bank for character casting (plan 026): the best-graded female
  # voices in VOICES.md. pinned + checksummed like the rest.
  "voices/af_bella.pt|523425|8cb64e02fcc8de0327a8e13817e49c76c945ecf0052ceac97d3081480e8e48d6"
  "voices/af_nicole.pt|523430|c5561808bcf5250fe8c5f5de32caf2d94f27e57e95befdb098c5c85991d4c5da"
  "voices/af_kore.pt|523420|8bfbc512321c3db49dff984ac675fa5ac7eaed5a96cc31104d3a9080e179d69d"
  "voices/af_sarah.pt|523425|49bd364ea3be9eb3e9685e8f9a15448c4883112a7c0ff7ab139fa4088b08cef9"
  "voices/af_aoede.pt|523425|c03bd1a4c3716c2d8eaa3d50022f62d5c31cfbd6e15933a00b17fefe13841cc4"
  "voices/bf_emma.pt|523420|d0a423deabf4a52b4f49318c51742c54e21bb89bbbe9a12141e7758ddb5da701"
  "voices/bf_isabella.pt|523440|cdd4c37003805104d1d08fb1e05855c8fb2c68de24ca6e71f264a30aaa59eefd"
)

verify() {
  printf '%s  %s\n' "$2" "$1" | shasum -a 256 -c -
}

dry=0
[[ "${1:-}" == "--dry-run" ]] && dry=1
echo "artifact set: kokoro-82m tts (~0.33 GB) -> $dest"

for line in "${artifacts[@]}"; do
  IFS='|' read -r src size sha <<<"$line"
  destination="$dest/$src"
  if [[ -f "$destination" ]] && verify "$destination" "$sha"; then
    continue
  fi
  echo "  missing or changed: $src ($size bytes) <- $repo @ $rev"
  if [[ "$dry" -eq 1 ]]; then
    continue
  fi
  mkdir -p "$(dirname "$destination")"
  partial="$destination.partial"
  url="https://huggingface.co/$repo/resolve/$rev/$src"
  curl --fail --location --proto '=https' --proto-redir '=https' --retry 2 \
    --connect-timeout 20 --max-time 7200 --continue-at - --output "$partial" "$url"
  verify "$partial" "$sha"
  # The previous file remains intact until its replacement passes verification.
  mv "$partial" "$destination"
done
if [[ "$dry" -eq 1 ]]; then
  echo "dry run — nothing downloaded."
else
  echo "done. the voice stage can now run: uv run mores voice --run-id <n> ..."
fi
