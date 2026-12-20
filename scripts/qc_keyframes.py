"""judge every keyframe BEFORE a clip is spent on it, via gemma vision.

each shot's rendered keyframe is checked against its intended scene and the
act's visual world for the four failure kinds the pipeline has actually
produced: anachronisms (parked cars in a bronze-age street), legible text
("BARAEOP KLAMIM" on a stele), style breaks (photoreal frames in a fresco
film), and scene mismatches. verdicts land in storyboard.json per shot.

    uv run python scripts/qc_keyframes.py --film-dir renders/run-3-myth-film
    uv run python scripts/qc_keyframes.py --film-dir ... --reroll

with --reroll, a failing shot inside its render budget has its keyframe
DELETED and its attempt count bumped — the keyframe stage re-renders it on
a shifted seed (the house idiom: delete = request a re-roll). a shot that
exhausts the budget stays flagged for a human or a reworded scene. run the
loop as: qc --reroll -> keyframes --shots -> qc --reroll -> ... until clean.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mores import filmstyle, qc  # noqa: E402
from mores.naming import artifact_path, board_names  # noqa: E402

ENDPOINT = "http://127.0.0.1:1234/v1/chat/completions"
MODEL_HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))
MODEL = "google/gemma-3-27b"


def judge(image_path: Path, scene: str, style_world: str,
          line: str | None = None) -> dict:
    system, user = qc.check_prompt(scene, style_world, line)
    img = base64.b64encode(image_path.read_bytes()).decode()
    body = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": [
                {"type": "text", "text": user},
                {"type": "image_url",
                 "image_url": {"url": "data:image/png;base64," + img}},
            ]},
        ],
        "max_tokens": 300,
    }
    req = urllib.request.Request(
        ENDPOINT, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with MODEL_HTTP.open(req, timeout=300) as response:
        text = json.load(response)["choices"][0]["message"]["content"].strip()
    return qc.parse_verdict(text)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--film-dir", required=True)
    parser.add_argument("--only", help="comma-separated shot names to re-judge")
    parser.add_argument("--force", action="store_true",
                        help="re-judge shots that already carry a qc verdict")
    parser.add_argument("--reroll", action="store_true",
                        help="delete failing keyframes still inside the render "
                             "budget and bump their attempt count")
    parser.add_argument("--max-attempts", type=int, default=qc.DEFAULT_MAX_ATTEMPTS)
    args = parser.parse_args()

    film = Path(args.film_dir)
    board_path = artifact_path(film, '.', 'storyboard', '.json')
    board = json.loads(board_path.read_text())
    for name in board_names(board):
        artifact_path(film, 'keyframes', name, '.png')

    passed = failed = rerolled = exhausted = skipped = 0
    for act in board["acts"]:
        style_world = act.get("keyframe_style") or filmstyle.style_world(None)
        for shot in act["shots"]:
            name = shot.get("name")
            if not name:
                continue
            if args.only and name not in set(args.only.split(",")):
                continue
            image = artifact_path(film, 'keyframes', name, '.png')
            if shot.get("qc") and not (args.force or args.only):
                # act on the stored verdict without spending another judgment
                if (args.reroll and image.is_file()
                        and shot["qc"]["verdict"] == "fail"):
                    if qc.may_reroll(shot, args.max_attempts):
                        qc.bump_attempts(shot)
                        shot["qc_note"] = qc.corrective_note(shot["qc"]["problems"], style_world)
                        # the verdict is spent: the re-rendered frame must be
                        # judged fresh, never re-deleted on this stale fail
                        del shot["qc"]
                        image.unlink()
                        rerolled += 1
                        print(f"re-rolled {name} (attempt {shot['qc_attempts']}, "
                              f"stored verdict)")
                        artifact_path(film, '.', 'storyboard', '.json').write_text(json.dumps(board, indent=1))
                    elif not all(
                        p["kind"] == "style" for p in shot["qc"]["problems"]
                    ):
                        exhausted += 1
                        print(f"{name}: render budget spent — needs a human")
                else:
                    skipped += 1
                continue
            if not image.is_file():
                print(f"missing keyframe {name} — skipped", file=sys.stderr)
                continue
            try:
                verdict = judge(image, shot["scene"], style_world,
                                shot.get("line"))
            except qc.QCError as exc:
                # an unreadable answer must never pass or delete anything
                print(f"unreadable verdict for {name}: {exc}", file=sys.stderr)
                continue
            except Exception as exc:
                print(f"failed {name}: {exc}", file=sys.stderr)
                continue
            qc.record_verdict(shot, verdict)
            if verdict["verdict"] == "pass":
                passed += 1
                print(f"pass {name}")
            else:
                failed += 1
                reasons = "; ".join(
                    f"{p['kind']}: {p['detail']}" for p in verdict["problems"]
                )
                print(f"FAIL {name} — {reasons}")
                if args.reroll:
                    if qc.may_reroll(shot, args.max_attempts):
                        qc.bump_attempts(shot)
                        shot["qc_note"] = qc.corrective_note(verdict["problems"], style_world)
                        del shot["qc"]  # spent — the fresh render judges fresh
                        image.unlink()
                        rerolled += 1
                        print(f"  re-rolled (attempt {shot['qc_attempts']}) — "
                              f"re-run keyframes --shots to re-render")
                    elif all(p["kind"] == "style" for p in verdict["problems"]):
                        print("  advisory only (style) — kept")
                    else:
                        exhausted += 1
                        print("  render budget spent — needs a human or a "
                              "reworded scene")
            artifact_path(film, '.', 'storyboard', '.json').write_text(json.dumps(board, indent=1))
    print(f"{passed} pass, {failed} fail ({rerolled} re-rolled, "
          f"{exhausted} at budget), {skipped} already judged")
    return 1 if exhausted else 0


if __name__ == "__main__":
    sys.exit(main())
