"""render the same lines in every candidate voice to cast a character.

a python edge over the local kokoro packs (plan 026, voice casting): one
wav per candidate plus one audition reel with a second of silence between
takes, in the order printed — the printed key is the only label, nothing
is spoken that isn't the character's line.

    uv run python scripts/audition_voices.py --out renders/run-6-oath-scene/audition \
        --voices af_bella af_nicole --line "Protection always has a price." \
        --line "Regret does not rebuild walls, Lord."
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mores.naming import artifact_path  # noqa: E402
from mores.voice import SAMPLE_RATE, _kokoro_engine  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    parser.add_argument("--voices", nargs="+", required=True)
    parser.add_argument("--line", action="append", required=True)
    args = parser.parse_args()

    out = Path(args.out)
    takes = [artifact_path(out, ".", f"{n:02d}-{voice}", ".wav")
             for n, voice in enumerate(args.voices, start=1)]
    reel_path = artifact_path(out, ".", "audition-reel", ".wav")
    out.mkdir(parents=True, exist_ok=True)
    gap = np.zeros(SAMPLE_RATE, dtype=np.float32)
    reel = []
    text = " ".join(args.line)
    for n, voice in enumerate(args.voices, start=1):
        pieces = _kokoro_engine(voice)(text)
        audio = np.concatenate([wave for _graphemes, wave in pieces])
        sf.write(takes[n - 1], audio, SAMPLE_RATE)
        reel += [audio, gap, gap]
        print(f"take {n}: {voice}  ({len(audio) / SAMPLE_RATE:.1f}s)")
    sf.write(reel_path, np.concatenate(reel), SAMPLE_RATE)
    print(f"reel: {reel_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
