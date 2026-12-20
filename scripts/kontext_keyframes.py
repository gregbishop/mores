"""re-shoot a scene's keyframes as Kontext edits of canonical references.

a python edge (plan 026): reads <film-dir>/storyboard.json plus the film
manifest's scene_refs (cast portraits, prop sheets, set master) and runs
one mflux-generate-kontext edit per shot, so every frame of the scene is
the same faces in the same room. resumable: existing outputs are skipped.

    uv run python scripts/kontext_keyframes.py \
        --film-dir renders/run-6-oath-scene --film renders/run-6-oath-scene/film.json
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mores.scenecast import build_prompt, pick_reference  # noqa: E402
from mores.naming import artifact_path, board_names  # noqa: E402

MFLUX = os.path.expanduser(os.environ.get("MORES_MFLUX_EXECUTABLE", shutil.which("mflux-generate-kontext") or "mflux-generate-kontext"))
WIDTH, HEIGHT = 1344, 768
SEED_BASE = 4613  # the pact year; + shot index * 1009, the qc reroll stride
FALLBACK_TAIL = (
    "Cinematic epic war-film still: dramatic volumetric light, weathered "
    "realistic detail, rich moody color grade. No text, no letters, no "
    "writing anywhere."
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--film-dir", required=True)
    parser.add_argument("--film", required=True, help="film.json with scene_refs")
    parser.add_argument("--only", nargs="*", help="shot names to (re)render")
    parser.add_argument("--seed-shift", type=int, default=0,
                        help="re-roll offset added to every seed")
    parser.add_argument("--steps", type=int, default=20)
    parser.add_argument("--quantize", type=int, default=4)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    film_dir = Path(args.film_dir)
    board = json.loads((film_dir / "storyboard.json").read_text())
    for name in board_names(board):
        artifact_path(film_dir, 'keyframes', name, '.png')
    manifest = json.loads(Path(args.film).read_text())
    refs = manifest.get("scene_refs")
    if not refs:
        print("film.json has no scene_refs — add cast/props/set first",
              file=sys.stderr)
        return 2
    cast, props = refs.get("cast", {}), refs.get("props", {})
    default, pair = refs["set"], refs.get("pair")
    if not args.dry_run:
        for entry in [*cast.values(), *props.values(), default,
                      *([pair] if pair else [])]:
            ref = film_dir / entry["ref"]
            if not ref.is_file():
                print(f"missing reference {ref}", file=sys.stderr)
                return 2

    out_dir = film_dir / "keyframes"
    out_dir.mkdir(exist_ok=True)
    jobs = []
    for act in board["acts"]:
        tail = act.get("closeup_style") or FALLBACK_TAIL
        for i, shot in enumerate(act["shots"]):
            if args.only and shot["name"] not in args.only:
                continue
            out = artifact_path(film_dir, 'keyframes', shot['name'], '.png')
            if out.is_file() and not args.only:
                continue
            subject = pick_reference(shot["scene"], shot.get("line", ""),
                                     cast, props, default, pair=pair)
            # a qc re-roll (deleted png, bumped attempts) lands on a fresh
            # seed without any flag — the loop is qc --reroll -> this script
            attempts = int(shot.get("qc_attempts", 0))
            jobs.append({
                "name": shot["name"],
                "out": out,
                "ref": film_dir / subject["ref"],
                "prompt": build_prompt(shot["scene"], subject, cast, tail,
                                       minor_cast=(subject is pair
                                                   or subject in props.values())),
                "seed": SEED_BASE + i * 1009 + attempts * 251 + args.seed_shift,
            })

    for job in jobs:
        print(f"{job['name']}  <- {job['ref'].name}  seed {job['seed']}")
        if args.dry_run:
            print(f"    {job['prompt']}")
    if args.dry_run or not jobs:
        print(f"{len(jobs)} shots to render{' (dry run)' if args.dry_run else ''}.")
        return 0

    started = time.monotonic()
    for n, job in enumerate(jobs, start=1):
        t0 = time.monotonic()
        result = subprocess.run(
            [MFLUX, "--prompt", job["prompt"],
             "--image-path", str(job["ref"]),
             "--width", str(WIDTH), "--height", str(HEIGHT),
             "--steps", str(args.steps), "--quantize", str(args.quantize),
             "--seed", str(job["seed"]), "--output", str(job["out"])],
            capture_output=True, text=True)
        if result.returncode != 0 or not job["out"].is_file():
            print(f"FAILED {job['name']}:\n{result.stderr[-2000:]}",
                  file=sys.stderr)
            return 1
        took = time.monotonic() - t0
        print(f"[{n}/{len(jobs)}] {job['name']} in {took / 60:.1f} min "
              f"({(time.monotonic() - started) / 60:.0f} min elapsed)",
              flush=True)
    print(f"done: {len(jobs)} keyframes in "
          f"{(time.monotonic() - started) / 60:.0f} min")
    return 0


if __name__ == "__main__":
    sys.exit(main())
