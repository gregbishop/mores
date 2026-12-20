"""fetch finished keyframes from comfyui history by prefix.

the keyframe stage queues renders and then polls; if the poller dies, the
images still finish server-side and sit in comfyui's history. this collector
walks the history, matches `mores-doc-<shot>` prefixes against the
storyboard's shots, and saves any keyframe missing on disk — the resumable
half the queue/collect split always intended (motion_clips.py has it;
keyframes.py grew it the day a poller was killed mid-batch).

    uv run python scripts/collect_keyframes.py --film-dir renders/run-3-myth-film
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path
from urllib.parse import urlencode
from mores.naming import artifact_path, board_names

COMFY = "http://127.0.0.1:8188"
COMFY_HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--film-dir", required=True)
    args = parser.parse_args()

    film = Path(args.film_dir)
    board = json.loads((film / "storyboard.json").read_text())
    for name in board_names(board):
        artifact_path(film, 'keyframes', name, '.png')
    wanted = {
        shot["name"]
        for act in board["acts"]
        for shot in act["shots"]
        if shot.get("name") and not artifact_path(film, 'keyframes', shot['name'], '.png').is_file()
    }
    if not wanted:
        print("nothing missing — all keyframes present")
        return 0

    with COMFY_HTTP.open(f"{COMFY}/history?max_items=500", timeout=30) as response:
        history = json.load(response)

    saved = 0
    for entry in history.values():
        outputs = entry.get("outputs") or {}
        for node in outputs.values():
            for image in node.get("images", []):
                filename = image.get("filename", "")
                for name in list(wanted):
                    if filename.startswith(f"mores-doc-{name}"):
                        query = urlencode({
                            "filename": filename,
                            "subfolder": image.get("subfolder", ""),
                            "type": image.get("type", "output"),
                        })
                        with COMFY_HTTP.open(f"{COMFY}/view?{query}", timeout=30) as r:
                            artifact_path(film, 'keyframes', name, '.png').write_bytes(r.read())
                        wanted.discard(name)
                        saved += 1
                        print(f"collected {name}")
    print(f"saved {saved}; still missing: {sorted(wanted) if wanted else 'none'}")
    return 0 if not wanted else 1


if __name__ == "__main__":
    sys.exit(main())
