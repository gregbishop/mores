"""animate every storyboard shot with ltx-2.3 mlx (the film's motion engine).

sequential — one ~4.5 min render at a time on the local GPU. uses the
grounded motion prompt when the grounding pass has written one, the raw
storyboard motion otherwise. skip-existing, so re-runs only fill gaps and a
deleted clip is a re-roll request.

    uv run python scripts/ltx_clips.py --film-dir renders/run-1-event-film
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from mores.naming import artifact_path, board_names

LTX_TOOL = Path.home() / "projects" / "ltx-2-mlx"
LTX_MODEL = Path.home() / "ltx-models" / "ltx-2.3-mlx"
LTX_GEMMA = Path.home() / "ltx-models" / "gemma-3-12b-it-4bit"

STYLE_TAIL = (
    " Weathered fresco painting style, cinematic. Trees and structures stay "
    "rooted and completely still; nothing new enters the frame."
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--film-dir", required=True)
    parser.add_argument("--only", help="comma-separated shot names to (re)render")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    film = Path(args.film_dir).resolve()
    board = json.loads((film / "storyboard.json").read_text())
    for name in board_names(board):
        artifact_path(film, 'keyframes', name, '.png')
        artifact_path(film, 'clips', name, '.mp4')
    # the fresco tail is documentary-genre; a saga board carries its own
    global STYLE_TAIL
    STYLE_TAIL = board.get("clip_style_tail") or STYLE_TAIL
    clips = film / "clips"
    clips.mkdir(exist_ok=True)
    wanted = set(args.only.split(",")) if args.only else None

    plan = []
    for act in board["acts"]:
        for shot in act["shots"]:
            name = shot.get("name")
            if not name or (wanted and name not in wanted):
                continue
            motion = shot.get("motion_grounded") or shot["motion"]
            plan.append((name, artifact_path(film, 'keyframes', name, '.png'), motion))

    todo = [(n, i, m) for n, i, m in plan if not artifact_path(film, 'clips', n, '.mp4').is_file()]
    print(f"{len(plan)} shots, {len(plan) - len(todo)} present, {len(todo)} to render")
    if args.dry_run:
        for name, _image, motion in todo[:5]:
            print(f"  {name}: {motion[:90]}…")
        print("dry run — nothing rendered.")
        return 0

    for position, (name, image, motion) in enumerate(todo, 1):
        if not image.is_file():
            print(f"missing keyframe {name} — skipped", file=sys.stderr)
            continue
        started = time.time()
        result = subprocess.run(
            ["uv", "run", "ltx-2-mlx", "generate",
             "--prompt", motion.rstrip() + STYLE_TAIL,
             "--image", str(image),
             "--distilled", "--model", str(LTX_MODEL),
             "--gemma", str(LTX_GEMMA),
             "-H", "704", "-W", "1280", "--frames", "121", "--frame-rate", "24",
             "-o", str(artifact_path(film, 'clips', name, '.mp4'))],
            cwd=LTX_TOOL, capture_output=True, text=True,
            env={**__import__("os").environ, "HF_HUB_OFFLINE": "1"},
        )
        elapsed = time.time() - started
        if result.returncode != 0 or not artifact_path(film, 'clips', name, '.mp4').is_file():
            print(f"FAILED {name} ({elapsed:.0f}s): "
                  f"{(result.stderr or result.stdout)[-200:]}", file=sys.stderr)
            continue
        print(f"[{position}/{len(todo)}] {name}  {elapsed / 60:.1f} min", flush=True)
    have = len(list(clips.glob("act*.mp4")))
    print(f"clips present: {have}/{len(plan)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
