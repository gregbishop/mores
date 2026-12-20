"""write an ambient music bed matched to a narration's length.

    uv run python scripts/music_bed.py --match renders/run-1-story-audio/narration.wav \
        --out renders/run-1-story-film/music.wav
"""

from __future__ import annotations

import argparse
import sys
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mores.ambient import SAMPLE_RATE, drone  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    length = parser.add_mutually_exclusive_group(required=True)
    length.add_argument("--seconds", type=float)
    length.add_argument("--match", help="wav whose duration the bed matches")
    parser.add_argument("--out", required=True)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--mode", choices=["drone", "war"], default="drone",
                        help="war = deep drum pulse over the drone (plan 025)")
    args = parser.parse_args()

    seconds = args.seconds
    if args.match:
        with wave.open(args.match) as handle:
            seconds = handle.getnframes() / handle.getframerate()

    import soundfile as sf

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    from mores.ambient import war_drums

    render = war_drums if args.mode == "war" else drone
    sf.write(out, render(seconds + 1.0, seed=args.seed), SAMPLE_RATE)
    print(f"wrote {out} ({seconds + 1.0:.1f}s, seed {args.seed}, {args.mode})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
