"""re-time an existing storyboard to a re-voiced timings.json.

a python edge (plan 026, voice casting): when a character is re-voiced
the lines land at new times but the shots — scenes, keyframes, clips —
are unchanged, so nothing is re-generated: each shot's start/seconds are
rewritten from the new beat spans, in order, and the cut is re-assembled.

    uv run python scripts/retime_storyboard.py --film-dir renders/run-6-oath-scene \
        --timings renders/run-6-oath-scene/audio/timings.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mores.cutting import beat_spans  # noqa: E402


def voice_onset(audio, rate: int, start: float, end: float, threshold: float = 0.03) -> float:
    """seconds of near-silence at the head of a beat before the first word."""
    seg = audio[int(start * rate):int(end * rate)]
    hop = rate // 100  # 10 ms bins
    for i in range(0, len(seg) - hop, hop):
        if float((seg[i:i + hop] ** 2).mean() ** 0.5) > threshold:
            return i / rate
    return 0.0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--film-dir", required=True)
    parser.add_argument("--timings", required=True)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--voice-onset", action="store_true",
                        help="cut into each lip-synced shot (film.json `lipsync`) at its first word: "
                             "the dubber mouths through leading silence, so a cut on the beat start "
                             "shows a moving mouth before the voice (2026-09-06)")
    parser.add_argument("--film", help="film.json (for --voice-onset; default <film-dir>/film.json)")
    args = parser.parse_args()

    film = Path(args.film_dir)
    board_path = film / "storyboard.json"
    board = json.loads(board_path.read_text())
    timings = json.loads(Path(args.timings).read_text())
    if len(timings["sections"]) != len(board["acts"]):
        print(f"{len(timings['sections'])} timed sections vs "
              f"{len(board['acts'])} acts — not the same script",
              file=sys.stderr)
        return 2
    for act, section in zip(board["acts"], timings["sections"]):
        spans = beat_spans(section["beats"])
        if len(spans) != len(act["shots"]):
            print(f"act {act['index'] + 1}: {len(spans)} beats vs "
                  f"{len(act['shots'])} shots — the script changed, "
                  "re-run the storyboard stage", file=sys.stderr)
            return 2
        # the act runs for the whole recording, pauses included — spans
        # only partition the spoken beats
        wav = Path(args.timings).parent / f"section-{act['index']:02d}.wav"
        act["seconds"] = round(sf.info(wav).duration, 3)
        if args.voice_onset:
            manifest = json.loads(Path(args.film or film / "film.json").read_text())
            dubbed = set(manifest.get("lipsync") or {})
            audio, rate = sf.read(wav)
            if audio.ndim > 1:
                audio = audio.mean(axis=1)
            for i, (shot, span) in enumerate(zip(act["shots"], spans)):
                if shot["name"] not in dubbed:
                    continue
                onset = voice_onset(audio, rate, span["start"], span["end"])
                if onset > 0.05:
                    span["start"] = round(span["start"] + onset, 3)
                    shot["clip_offset"] = round(onset, 3)
                    print(f"{shot['name']}: cut on the voice, {onset:.2f}s into the beat")
                elif "clip_offset" in shot:
                    del shot["clip_offset"]
        for i, (shot, span) in enumerate(zip(act["shots"], spans)):
            old = (shot.get("start"), shot.get("seconds"))
            shot["start"] = round(span["start"], 3)
            # a shot holds until the NEXT line starts, pause included: the cut
            # concatenates shot lengths, so a length that stops at the end of
            # the words puts the picture ahead of the sound by every pause
            # that follows (2026-09-06: ~6 s adrift by the 15th shot —
            # "audio and video are not in sync")
            end = spans[i + 1]["start"] if i + 1 < len(spans) else act["seconds"]
            shot["seconds"] = round(end - span["start"], 3)
            shot["line"] = span["text"]
            print(f"{shot['name']}: {old[0]}+{old[1]}s -> "
                  f"{shot['start']}+{shot['seconds']}s")
    if args.dry_run:
        print("dry run — storyboard untouched.")
        return 0
    board_path.write_text(json.dumps(board, indent=1))
    print(f"re-timed {board_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
