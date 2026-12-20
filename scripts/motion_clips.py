"""animate each documentary keyframe into a short motion clip via wan 2.2.

a python edge over the local comfyui: uploads each keyframe, queues an
image-to-video render with a per-section motion prompt, and collects the
clips into the film directory. house reality: wan on this mac renders with
euler only — other samplers "succeed" and produce noise.

    uv run python scripts/motion_clips.py --run-id 1
    uv run python scripts/motion_clips.py --run-id 1 --dry-run
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
import uuid
from pathlib import Path
from mores.naming import artifact_path, board_names

COMFY = "http://127.0.0.1:8188"
COMFY_HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))

# what MOVES in each section — the keyframe already supplies the look
MOTION = [
    "Villagers walk slowly between the mudbrick houses, cooking smoke drifts "
    "and curls upward, birds glide across the sky, water ripples gently. "
    "Subtle natural motion, cinematic.",
    "The robed figure walks slowly away down the path, plants sway in a "
    "light wind, dust drifts across the cracked ground. Subtle natural "
    "motion, cinematic.",
    "The lamp flame flickers and dances, the seated elders sway and gesture "
    "gently in conversation, shadows move on the wall. Subtle natural "
    "motion, cinematic.",
    "The caravan of riders and carts advances steadily along the riverbank, "
    "animals stepping, water rippling, birds circling overhead. Subtle "
    "natural motion, cinematic.",
    "The gathered people shift and gesture in conversation, robes swaying, "
    "dust motes drifting in the shaft of light. Subtle natural motion, "
    "cinematic.",
    "The column of warriors marches forward along the road, shields swaying, "
    "smoke billowing over the rooftops, the sun shimmering on the river. "
    "Subtle natural motion, cinematic.",
]

NEGATIVE = ("blurry, distorted, deformed, static image, jittery, flickering, "
            "artifacts, low quality, watermark, text")


def _workflow(image_name: str, motion: str, seed: int, prefix: str) -> dict:
    return {
        "1": {"class_type": "UNETLoader",
              "inputs": {"unet_name": "wan2.2_ti2v_5B_fp16.safetensors",
                         "weight_dtype": "default"}},
        "2": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["1", 0], "shift": 8.0}},
        "3": {"class_type": "CLIPLoader",
              "inputs": {"clip_name": "umt5_xxl_fp8_e4m3fn_scaled.safetensors",
                         "type": "wan"}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["3", 0], "text": motion}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["3", 0], "text": NEGATIVE}},
        "6": {"class_type": "VAELoader", "inputs": {"vae_name": "wan2.2_vae.safetensors"}},
        "7": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "8": {"class_type": "Wan22ImageToVideoLatent",
              "inputs": {"vae": ["6", 0], "start_image": ["7", 0],
                         "width": 1280, "height": 704, "length": 121, "batch_size": 1}},
        "9": {"class_type": "KSampler",
              "inputs": {"model": ["2", 0], "positive": ["4", 0], "negative": ["5", 0],
                         "latent_image": ["8", 0], "seed": seed, "steps": 30,
                         "cfg": 5.0, "sampler_name": "euler", "scheduler": "simple",
                         "denoise": 1.0}},
        "10": {"class_type": "VAEDecode", "inputs": {"samples": ["9", 0], "vae": ["6", 0]}},
        "11": {"class_type": "CreateVideo", "inputs": {"images": ["10", 0], "fps": 24}},
        "12": {"class_type": "SaveVideo",
               "inputs": {"video": ["11", 0], "filename_prefix": prefix,
                          "format": "auto", "codec": "auto"}},
    }


def _post_json(path: str, payload: dict) -> dict:
    req = urllib.request.Request(
        COMFY + path, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    with COMFY_HTTP.open(req, timeout=30) as response:
        return json.load(response)


def _upload(image: Path) -> str:
    boundary = uuid.uuid4().hex
    name = f"mores-{image.stem}-{boundary[:8]}.png"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="image"; filename="{name}"\r\n'
        "Content-Type: image/png\r\n\r\n"
    ).encode() + image.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(
        COMFY + "/upload/image", data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with COMFY_HTTP.open(req, timeout=30) as response:
        return json.load(response)["name"]


def _history(prompt_id: str) -> dict:
    with COMFY_HTTP.open(f"{COMFY}/history/{prompt_id}", timeout=30) as response:
        return json.load(response).get(prompt_id) or {}


def _fetch_output(entry: dict, dest: Path) -> None:
    from urllib.parse import urlencode

    for output in entry["outputs"].values():
        for key in ("video", "gifs", "images"):
            for item in output.get(key, []):
                query = urlencode({"filename": item["filename"],
                                   "subfolder": item.get("subfolder", ""),
                                   "type": item.get("type", "output")})
                with COMFY_HTTP.open(f"{COMFY}/view?{query}", timeout=30) as response:
                    dest.write_bytes(response.read())
                return
    raise ValueError("no video output found in history entry")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", type=int, required=True)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--only", help="comma-separated section indexes to (re)render")
    parser.add_argument("--film-dir", help="film base (default renders/run-<id>-film)")
    parser.add_argument("--motions", help="json file: list of per-section motion prompts")
    parser.add_argument("--shots", help="storyboard.json: animate shot-NNN keyframes")
    parser.add_argument("--queue-only", action="store_true",
                        help="queue renders and exit; collect later")
    parser.add_argument("--collect-only", action="store_true",
                        help="fetch finished renders recorded in queue.json")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if args.motions:
        global MOTION
        MOTION = json.loads(Path(args.motions).read_text())

    film = Path(args.film_dir) if args.film_dir else Path("renders") / f"run-{args.run_id}-film"
    clips_dir = film / "clips"
    queue_file = artifact_path(film, '.', 'queue', '.json')

    if args.shots:
        from mores.naming import shot_name

        board = json.loads(Path(args.shots).read_text())
        for name in board_names(board):
            artifact_path(film, 'keyframes', name, '.png')
            artifact_path(film, 'clips', name, '.mp4')
        plan = []
        number = 0
        for act in board["acts"]:
            for i, shot in enumerate(act["shots"]):
                name = shot.get("name") or shot_name(act["index"], i, shot["scene"])
                plan.append((number, name, artifact_path(film, 'keyframes', name, '.png'),
                             shot["motion"]))
                number += 1
    else:
        keyframes = sorted((film / "keyframes").glob("section-*.png"))
        plan = [
            (int(image.stem.split("-")[1]), image.stem, image,
             MOTION[int(image.stem.split("-")[1]) % len(MOTION)])
            for image in keyframes
        ]
    if not plan:
        print("no keyframes — run scripts/keyframes.py first", file=sys.stderr)
        return 2
    if args.only:
        wanted = {int(part) for part in args.only.split(",")}
        plan = [item for item in plan if item[0] in wanted]

    if not args.collect_only:
        for _index, name, _image, motion in plan:
            print(f"{name}: {motion[:100]}…")
        if args.dry_run:
            print("dry run — nothing queued.")
            return 0

    queued: dict[str, str] = {}
    if queue_file.is_file():
        queued = json.loads(queue_file.read_text())
    for name in queued:
        artifact_path(film, 'clips', name, '.mp4')
    for _, name, _, _ in plan:
        artifact_path(film, 'keyframes', name, '.png')
        artifact_path(film, 'clips', name, '.mp4')
    clips_dir.mkdir(parents=True, exist_ok=True)

    if not args.collect_only:
        for index, name, image, motion in plan:
            if artifact_path(film, 'clips', name, '.mp4').is_file():
                print(f"present {name} — skipped")
                continue
            if name in queued:
                print(f"already queued {name}")
                continue
            if not image.is_file():
                print(f"missing keyframe {image} — skipped", file=sys.stderr)
                continue
            uploaded = _upload(image)
            result = _post_json("/prompt", {"prompt": _workflow(
                uploaded, motion, args.seed + index, f"mores-clip-{name}")})
            queued[name] = result["prompt_id"]
            artifact_path(film, '.', 'queue', '.json').write_text(json.dumps(queued, indent=1))
            print(f"queued {name} -> {result['prompt_id']}", flush=True)
        if args.queue_only:
            print(f"queued; collect later with --collect-only ({queue_file})")
            return 0

    pending = {name: pid for name, pid in queued.items()
               if not artifact_path(film, 'clips', name, '.mp4').is_file()}
    deadline = time.time() + 60 * 60 * 8
    while pending and time.time() < deadline:
        for name, prompt_id in list(pending.items()):
            entry = _history(prompt_id)
            if entry.get("outputs"):
                _fetch_output(entry, artifact_path(film, 'clips', name, '.mp4'))
                print(f"done {name}", flush=True)
                del pending[name]
        if pending:
            time.sleep(60)
    if pending:
        print("still rendering: " + ", ".join(sorted(pending)), file=sys.stderr)
        return 1
    print(f"wrote clips to {clips_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
