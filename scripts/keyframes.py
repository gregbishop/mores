"""one keyframe image per documentary section, via the local comfyui.

a python edge: reads cached sections, queues FLUX renders on 127.0.0.1:8188,
copies the finished frames into the film directory. no LLM, no cloud, and it
never touches the simulation.

    uv run python scripts/keyframes.py --run-id 1 --from-year 0 --to-year 200
    uv run python scripts/keyframes.py ... --dry-run   # print prompts only
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mores import db  # noqa: E402
from mores.naming import artifact_path, board_names  # noqa: E402

COMFY = "http://127.0.0.1:8188"
COMFY_HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))

from mores.filmstyle import KEYFRAME_DEFAULT as STYLE  # noqa: E402

# one visual motif per section index; the title steers the rest
MOTIFS = [
    "Seven small mudbrick settlements scattered across a river valley at dawn, "
    "cooking fires rising, figures at work between round houses.",
    "An abandoned shrine overgrown at the edge of a village, villagers walking "
    "past without looking, wind scattering dust over old offerings.",
    "Elders in a lamplit dwelling watching a ritual practiced by only a few, "
    "empty places on the woven mats around them.",
    "A column of settlers with carts and animals founding a new settlement on "
    "a green riverbank, the parent town small on the horizon behind them.",
    "Two settlements' peoples trading and intermarrying at a shared festival, "
    "their goods and garments mingling into one style.",
    "Warriors with hide shields overrunning a palisaded settlement at dusk, "
    "smoke over the rooftops, captives led away along a river path.",
]


def build_prompts(sections: list[dict]) -> list[tuple[str, str]]:
    prompts = []
    for row in sections:
        index = row["detail"].get("index", 0)
        title = row["detail"].get("title") or f"section {index + 1}"
        motif = MOTIFS[index % len(MOTIFS)]
        prompts.append((f"section-{index:02d}", STYLE + motif + f" Mood: {title}."))
    return prompts


def _workflow(prompt: str, seed: int, prefix: str) -> dict:
    return {
        "1": {"class_type": "UNETLoader",
              "inputs": {"unet_name": "flux1-dev.safetensors", "weight_dtype": "default"}},
        "2": {"class_type": "DualCLIPLoader",
              "inputs": {"clip_name1": "t5xxl_fp16.safetensors",
                         "clip_name2": "clip_l.safetensors", "type": "flux"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": "flux-ae.safetensors"}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": prompt}},
        "5": {"class_type": "FluxGuidance", "inputs": {"conditioning": ["4", 0], "guidance": 3.5}},
        "6": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["5", 0]}},
        "7": {"class_type": "EmptySD3LatentImage",
              "inputs": {"width": 1344, "height": 768, "batch_size": 1}},
        "8": {"class_type": "KSampler",
              "inputs": {"model": ["1", 0], "positive": ["5", 0], "negative": ["6", 0],
                         "latent_image": ["7", 0], "seed": seed, "steps": 20,
                         "cfg": 1.0, "sampler_name": "euler", "scheduler": "simple",
                         "denoise": 1.0}},
        "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
        "10": {"class_type": "SaveImage", "inputs": {"images": ["9", 0],
               "filename_prefix": prefix}},
    }


def _upload_image(path: Path) -> str:
    """put a local png into comfyui's input store; returns the stored name."""
    boundary = "----mores-upload"
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="image"; filename="{path.name}"\r\n'
        f"Content-Type: image/png\r\n\r\n"
    ).encode()
    body = head + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(
        COMFY + "/upload/image", data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with COMFY_HTTP.open(req, timeout=30) as response:
        return json.load(response)["name"]


def _workflow_img2img(
    prompt: str, seed: int, prefix: str, image_name: str, denoise: float = 0.55
) -> dict:
    """the text-to-image workflow re-rooted on an existing frame: a 'later'
    callback keeps its source's composition and subject while partial
    denoise lets time pass through it (plan 024)."""
    flow = _workflow(prompt, seed, prefix)
    flow["11"] = {"class_type": "LoadImage", "inputs": {"image": image_name}}
    flow["12"] = {"class_type": "VAEEncode",
                  "inputs": {"pixels": ["11", 0], "vae": ["3", 0]}}
    flow["8"]["inputs"]["latent_image"] = ["12", 0]
    flow["8"]["inputs"]["denoise"] = denoise
    del flow["7"]
    return flow


def _post(path: str, payload: dict) -> dict:
    req = urllib.request.Request(
        COMFY + path, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    with COMFY_HTTP.open(req, timeout=30) as response:
        return json.load(response)


def _history(prompt_id: str) -> dict:
    with COMFY_HTTP.open(f"{COMFY}/history/{prompt_id}", timeout=30) as response:
        return json.load(response).get(prompt_id) or {}


def _fetch_image(entry: dict, dest: Path) -> None:
    images = next(iter(entry["outputs"].values()))["images"]
    image = images[0]
    from urllib.parse import urlencode

    query = urlencode({"filename": image["filename"],
                       "subfolder": image.get("subfolder", ""),
                       "type": image.get("type", "output")})
    with COMFY_HTTP.open(f"{COMFY}/view?{query}", timeout=30) as response:
        dest.write_bytes(response.read())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dsn", help="postgres url (default $MORES_DATABASE_URL)")
    parser.add_argument("--run-id", type=int, required=True)
    parser.add_argument("--from-year", type=int)
    parser.add_argument("--to-year", type=int)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--film-dir", help="output base (default renders/run-<id>-film)")
    parser.add_argument("--motifs", help="json file: list of per-section scene motifs")
    parser.add_argument("--shots", help="storyboard.json: render one shot-NNN.png "
                                        "per storyboard shot instead of per section")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    base = Path(args.film_dir) if args.film_dir else Path("renders") / f"run-{args.run_id}-film"

    if args.motifs:
        global MOTIFS
        MOTIFS = json.loads(Path(args.motifs).read_text())

    if args.shots:
        from mores.naming import shot_name

        from mores import continuity
        from mores.qc import shot_seed

        board = json.loads(Path(args.shots).read_text())
        for name in board_names(board):
            artifact_path(base, 'keyframes', name, '.png')
        # CALLBACKS (plan 024): shots that return to an earlier shot are
        # resolved from that shot's pixels, never rolled fresh. reframes are
        # deterministic crops; 'later' shots are img2img from the source.
        callback_plans = {p.shot["name"]: p for p in continuity.resolve(board)}
        prompts = []
        seeds = {}
        prompt_by_name = {}
        for act in board["acts"]:
            # era-resolved style rides in the storyboard artifact (phase 10);
            # boards from before it fall back to the constant unchanged
            act_style = act.get("keyframe_style") or STYLE
            for i, shot in enumerate(act["shots"]):
                name = shot.get("name") or shot_name(act["index"], i, shot["scene"])
                # the SCENE leads the prompt — style follows, subordinate.
                # style-first made FLUX paint the era's nouns over the shot,
                # and for close-ups even a trailing era tail pulls the frame
                # back into a vista, so they get the bare medium instead.
                from mores.continuity import coverage
                from mores.filmstyle import CLOSEUP_STYLE

                note = shot.get("qc_note") or ""
                closeup = act.get("closeup_style") or CLOSEUP_STYLE
                tail = (closeup if coverage(shot["scene"]) == "close"
                        else (act_style if act_style.startswith(" ")
                              else f" {act_style}"))
                full = shot["scene"] + (f" {note}" if note else "") + tail
                prompt_by_name[name] = full
                if name in callback_plans:
                    continue  # resolved after the originals exist on disk
                prompts.append((name, full))
                # a qc re-roll must not reproduce the failed image
                seeds[name] = shot_seed(args.seed, shot.get("qc_attempts", 0))
    else:
        if args.from_year is None or args.to_year is None:
            print("--from-year and --to-year are required without --shots",
                  file=sys.stderr)
            return 2
        conn = db.connect(db.resolve_dsn(args.dsn))
        try:
            from mores.voice import sections_for

            sections = sections_for(conn, args.run_id, args.from_year, args.to_year)
        finally:
            conn.close()
        if not sections:
            print("no documentary sections cached — run `mores flavor documentary` "
                  "first", file=sys.stderr)
            return 2
        prompts = build_prompts(sections)
    for name, prompt in prompts:
        print(f"{name}: {prompt[:110]}…")
    if args.dry_run:
        print("dry run — nothing queued.")
        return 0

    out_dir = base / "keyframes"
    for name, _ in prompts:
        artifact_path(base, 'keyframes', name, '.png')
    out_dir.mkdir(parents=True, exist_ok=True)

    queued = []
    for name, prompt in prompts:
        if artifact_path(base, 'keyframes', name, '.png').is_file():
            print(f"present {name} — skipped")
            continue
        seed = seeds.get(name, args.seed) if args.shots else args.seed
        result = _post("/prompt", {"prompt": _workflow(
            prompt, seed, f"mores-doc-{name}")})
        queued.append((name, result["prompt_id"]))
        print(f"queued {name} -> {result['prompt_id']}", flush=True)

    remaining = dict(queued)
    deadline = time.time() + 60 * 240
    while remaining and time.time() < deadline:
        time.sleep(10)
        for name, prompt_id in list(remaining.items()):
            entry = _history(prompt_id)
            if entry.get("outputs"):
                _fetch_image(entry, artifact_path(base, 'keyframes', name, '.png'))
                print(f"done {name}")
                del remaining[name]
    if remaining:
        print(f"timed out waiting for: {', '.join(remaining)}", file=sys.stderr)
        return 1

    # -- callbacks (plan 024): now that originals exist, honour the returns.
    # chains (a reframe of a 'later') need their source rendered first, so
    # the resolution loops until a round makes no progress — one round per
    # chain level.
    resolved = 0
    if args.shots and callback_plans:
        from mores.qc import shot_seed as _seed

        for _round in range(4):
            round_resolved = 0
            # 'later' first (img2img — they can be roots for reframes), then
            # reframes (deterministic crops of whatever is now on disk)
            ordered = sorted(callback_plans.values(), key=lambda p: p.kind != "later")
            later_queue = []
            for plan in ordered:
                name = plan.shot["name"]
                dest = artifact_path(base, 'keyframes', name, '.png')
                if dest.is_file():
                    continue
                root_png = artifact_path(base, 'keyframes', plan.root['name'], '.png')
                if not root_png.is_file():
                    print(f"callback {name}: source frame {plan.root['name']} "
                          f"not on disk yet — next round", file=sys.stderr)
                    continue
                if plan.kind == "reframe":
                    w, h, x, y = plan.crop
                    subprocess.run(
                        ["ffmpeg", "-y", "-loglevel", "error", "-i", str(root_png),
                         "-vf",
                         f"crop=iw*{w:.4f}:ih*{h:.4f}:iw*{x:.4f}:ih*{y:.4f},"
                         f"scale=1344:768:flags=lanczos",
                         str(dest)],
                        check=True,
                    )
                    round_resolved += 1
                    print(f"reframed {name} from {plan.root['name']}")
                else:
                    uploaded = _upload_image(root_png)
                    # 0.55 keeps composition faithfully but big lighting
                    # shifts (day to firelit dusk) need more freedom —
                    # hand-tune with "denoise" in the callback declaration
                    denoise = float(plan.shot["callback"].get("denoise", 0.55))
                    result = _post("/prompt", {"prompt": _workflow_img2img(
                        prompt_by_name[name],
                        _seed(args.seed, plan.shot.get("qc_attempts", 0)),
                        f"mores-doc-{name}", uploaded, denoise=denoise)})
                    later_queue.append((name, result["prompt_id"]))
                    print(f"queued later-callback {name} from {plan.root['name']}")
            pending = dict(later_queue)
            deadline = time.time() + 60 * 60
            while pending and time.time() < deadline:
                time.sleep(10)
                for name, prompt_id in list(pending.items()):
                    entry = _history(prompt_id)
                    if entry.get("outputs"):
                        _fetch_image(entry, artifact_path(base, 'keyframes', name, '.png'))
                        round_resolved += 1
                        print(f"done later-callback {name}")
                        del pending[name]
            if pending:
                print(f"timed out waiting for callbacks: {', '.join(pending)}",
                      file=sys.stderr)
                return 1
            resolved += round_resolved
            if round_resolved == 0:
                break

    print(f"wrote {len(queued)} keyframe(s) + {resolved} callback(s) to {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
