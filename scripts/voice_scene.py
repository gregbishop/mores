"""voice a spoken scene: one kokoro voice per speaker, beat timings kept.

a python edge (plan 026): the scene's lines are "SPEAKER: text" beats; each
speaker is cast in the film manifest's `voices` map (the narrator is a
speaker too). lines are voiced in order with the house pauses — a longer
breath after narration, a shorter one inside dialogue — and the result is
written in the voice stage's own shape (section wav + timings.json), so
the storyboard re-timer and the cut consume it unchanged.

    uv run python scripts/voice_scene.py --film renders/run-6-oath-scene/film.json \
        --audio-dir renders/run-6-oath-scene/audio
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mores.naming import artifact_path  # noqa: E402
from mores.voice import SAMPLE_RATE, _kokoro_engine  # noqa: E402

PAUSE_AFTER_NARRATION = 0.7
PAUSE_IN_DIALOGUE = 0.45


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--film", required=True, help="film.json with a voices map")
    parser.add_argument("--audio-dir", required=True)
    parser.add_argument("--lines", help="text file of SPEAKER: line per line "
                                        "(default: the beats already in "
                                        "<audio-dir>/timings.json)")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    manifest = json.loads(Path(args.film).read_text())
    voices = manifest.get("voices")
    if not voices:
        print("film.json has no voices map — cast the speakers first",
              file=sys.stderr)
        return 2
    audio_dir = Path(args.audio_dir)
    outputs = {name: artifact_path(audio_dir, ".", name, "")
               for name in ("section-00.wav", "narration.wav", "timings.json")}
    backups = {name: artifact_path(audio_dir, ".", f"previous-{name}", "")
               for name in outputs}
    if any(path.is_dir() for path in backups.values()):
        raise ValueError("unsafe film artifact path")
    if args.lines:
        lines = [ln.strip() for ln in Path(args.lines).read_text().splitlines()
                 if ln.strip()]
    else:
        timings = json.loads(outputs["timings.json"].read_text())
        lines = [b["text"] for b in timings["sections"][0]["beats"]]

    beats, missing = [], set()
    for line in lines:
        speaker = line.split(":", 1)[0].strip()
        if speaker not in voices:
            missing.add(speaker)
        beats.append((speaker, line.split(":", 1)[1].strip()))
    if missing:
        print(f"uncast speakers: {sorted(missing)}", file=sys.stderr)
        return 2
    for speaker, text in beats:
        print(f"{speaker} [{voices[speaker]}]: {text[:60]}")
    if args.dry_run:
        return 0

    engines = {s: _kokoro_engine(v) for s, v in voices.items()}
    pieces, timed, cursor = [], [], 0.0
    for speaker, text in beats:
        wave = np.concatenate([w for _g, w in engines[speaker](text)])
        seconds = len(wave) / SAMPLE_RATE
        timed.append({"text": f"{speaker}: {text}", "start": round(cursor, 3),
                      "end": round(cursor + seconds, 3)})
        pause = (PAUSE_AFTER_NARRATION if speaker == "NARRATOR"
                 else PAUSE_IN_DIALOGUE)
        pieces += [wave, np.zeros(int(pause * SAMPLE_RATE), dtype=np.float32)]
        cursor += seconds + pause

    # keep the previous take next to the new one — nothing to revert to here
    for name, path in outputs.items():
        if path.is_file():
            shutil.copy(path, backups[name])
    audio = np.concatenate(pieces)
    sf.write(outputs["section-00.wav"], audio, SAMPLE_RATE)
    sf.write(outputs["narration.wav"], audio, SAMPLE_RATE)
    outputs["timings.json"].write_text(json.dumps(
        {"sample_rate": SAMPLE_RATE,
         "sections": [{"index": 0, "beats": timed}]}, indent=1))
    print(f"voiced {len(timed)} lines, {cursor:.1f}s -> {audio_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
