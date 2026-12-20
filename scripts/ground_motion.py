"""ground each shot's motion prompt in its ACTUAL keyframe via gemma vision.

storyboard motion was authored from scene text before the keyframe existed,
so it can demand motion of things the image doesn't contain (grain pouring
from absent baskets). this pass shows gemma the real frame plus the intent
and rewrites the motion to move only what is visible. writes
`motion_grounded` per shot into storyboard.json, preserving the original.

    uv run python scripts/ground_motion.py --film-dir renders/run-1-event-film
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import urllib.request
from pathlib import Path
from mores.naming import artifact_path, board_names

ENDPOINT = "http://127.0.0.1:1234/v1/chat/completions"
MODEL_HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))
MODEL = "google/gemma-3-27b"

SYSTEM = (
    "you write motion directions for animating a single painted still frame "
    "into five seconds of video. you are given the frame and the director's "
    "intended motion. rewrite the motion so it ONLY moves things actually "
    "visible in the frame — people, animals, fire, smoke, water, cloth, "
    "light — plus at most one gentle camera move (slow push-in, drift, or "
    "hold). keep the director's intent where the frame supports it; replace "
    "what the frame cannot show. concrete verbs, 2-3 short sentences, no "
    "preamble. end with: Cinematic."
)

SAGA_SYSTEM = (
    "you write motion directions for animating a single cinematic war-film "
    "still into five seconds of video. you are given the frame and the "
    "director's intended motion. rewrite the motion so it ONLY moves things "
    "actually visible in the frame — people, blades, horses, fire, smoke, "
    "rain, cloth, light — plus one camera move, and the move may be bold "
    "(push, sweep, whip-pan, rise). this is a war drama: charges surge, "
    "banners whip, blades clash, fire licks — but structures stay rooted "
    "and nothing enters that the frame does not contain. concrete violent "
    "verbs, 2-3 short sentences, no preamble. end with: Cinematic."
)

DRAMA_SYSTEM = SYSTEM.replace(
    "plus at most one gentle camera move (slow push-in, drift, or hold)",
    "plus one camera move, and the move may be bold (push, sweep, rise). "
    "favour a dramatic honest reading of the frame: wind in cloth and flame, "
    "crowds surging, water and smoke alive — never static. but drama never "
    "breaks the world: trees, walls, and structures stay standing and "
    "rooted; nothing falls, collapses, or dislodges unless the scene itself "
    "depicts it. prefer 'sway' and 'stir' over 'whip' and 'thrash' for "
    "anything large",
)


def ground(image_path: Path, scene: str, motion: str, *, drama: bool = False,
           saga: bool = False) -> str:
    system = SAGA_SYSTEM if saga else (DRAMA_SYSTEM if drama else SYSTEM)
    img = base64.b64encode(image_path.read_bytes()).decode()
    body = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": [
                {"type": "text", "text":
                    f"intended scene: {scene}\n\nintended motion: {motion}\n\n"
                    "the actual frame is attached. write the grounded motion."},
                {"type": "image_url",
                 "image_url": {"url": "data:image/png;base64," + img}},
            ]},
        ],
        "max_tokens": 200,
    }
    req = urllib.request.Request(
        ENDPOINT, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with MODEL_HTTP.open(req, timeout=300) as response:
        text = json.load(response)["choices"][0]["message"]["content"].strip()
    return " ".join(text.split())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--film-dir", required=True)
    parser.add_argument("--only", help="comma-separated shot names to re-ground")
    parser.add_argument("--drama", action="store_true",
                    help="bold motion register for myth films")
    parser.add_argument("--saga", action="store_true",
                    help="war-drama motion register (plan 025): charges, "
                         "clashes, whipping banners; structures stay rooted")
    parser.add_argument("--force", action="store_true",
                        help="re-ground shots that already have motion_grounded")
    args = parser.parse_args()

    film = Path(args.film_dir)
    board_path = artifact_path(film, '.', 'storyboard', '.json')
    board = json.loads(board_path.read_text())
    for name in board_names(board):
        artifact_path(film, 'keyframes', name, '.png')

    done = 0
    skipped = 0
    for act in board["acts"]:
        for shot in act["shots"]:
            name = shot.get("name")
            if not name:
                continue
            if args.only and name not in set(args.only.split(",")):
                continue
            if shot.get("motion_grounded") and not (args.force or args.only):
                skipped += 1
                continue
            image = artifact_path(film, 'keyframes', name, '.png')
            if not image.is_file():
                print(f"missing keyframe {name} — skipped", file=sys.stderr)
                continue
            try:
                shot["motion_grounded"] = ground(image, shot["scene"], shot["motion"], drama=args.drama, saga=args.saga)
            except Exception as exc:
                print(f"failed {name}: {exc}", file=sys.stderr)
                continue
            done += 1
            artifact_path(film, '.', 'storyboard', '.json').write_text(json.dumps(board, indent=1))
            print(f"grounded {name}: {shot['motion_grounded'][:90]}…", flush=True)
    print(f"grounded {done} shot(s), kept {skipped} existing")
    return 0


if __name__ == "__main__":
    sys.exit(main())
