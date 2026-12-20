"""re-dub the speaking face in each dialogue shot to its line, inside LTX.

a python edge (plan 026): the model-level alternative to MuseTalk — the
ltx-2-mlx `lipdub` pipeline takes the shot's clip with the line's audio
muxed in and regenerates it with the mouth following the voice, keeping
the performance the clip already has. same manifest contract as
lipsync_scene.py: film.json `lipsync` maps shot -> speaker for shots whose
speaker's face is on screen. sources are the un-dubbed originals in
clips-mute/ (or clips/ when no original exists); results replace clips/.

    uv run python scripts/lipdub_scene.py --film-dir renders/run-6-oath-scene \
        --film renders/run-6-oath-scene/film.json
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from mores.naming import artifact_path, board_names

LTX_TOOL = Path.home() / "projects" / "ltx-2-mlx"
LTX_MODEL = Path.home() / "ltx-models" / "ltx-2.3-mlx"
LTX_GEMMA = Path.home() / "ltx-models" / "gemma-3-12b-it-4bit"
LIPDUB_LORA = (Path.home() / "ltx-models" / "ltx-2.3-lipdub-lora"
               / "ltx-2.3-22b-ic-lora-dubit-0.9.safetensors")
WIDTH, HEIGHT = 1280, 704
PROMPT = ("The character speaks the words of the audio aloud, lips and jaw "
          "articulating every syllable in sync with the voice; everything "
          "else in the shot unchanged. Cinematic, realistic.")


def sh(*cmd):
    return subprocess.run(cmd, check=True, text=True, capture_output=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--film-dir", required=True)
    parser.add_argument("--film", required=True)
    parser.add_argument("--only", nargs="*")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--line-length", action="store_true",
                        help="reference = the line's frames only (rounded UP to 8n+1), no silent tail: "
                             "the dubber then has words under every frame it animates")
    parser.add_argument("--test-out", help="write dubs here instead of replacing clips/ (a spike)")
    parser.add_argument("--lead-frames", type=int, default=0,
                        help="the dubber's mouths run this many frames AHEAD of the audio it is given "
                             "(measured 10 on 2026-09-06); delay the audio by as much so the mouth lands on the words")
    args = parser.parse_args()

    # absolute: the ltx cli runs from its own repo, so relative paths vanish
    film = Path(args.film_dir).resolve()
    manifest = json.loads(Path(args.film).read_text())
    board = json.loads((film / "storyboard.json").read_text())
    names = board_names(board)
    for name in names:
        for folder, suffix in (('clips', '.mp4'), ('clips-mute', '.mp4'),
                               ('lipdub', '.dubbed-from'), ('lipdub', '.wav'),
                               ('lipdub', '-ref.mp4'), ('lipdub', '-dubbed.mp4')):
            artifact_path(film, folder, name, suffix)
        if args.test_out:
            artifact_path(Path(args.test_out), '.', name, '.mp4')
    speakers = manifest.get("lipsync") or {}
    for name in speakers:
        artifact_path(film, 'clips', name, '.mp4')
        if name not in names:
            raise ValueError('film artifact in lipsync must name a storyboard shot')
    if not speakers:
        print("film.json has no lipsync map", file=sys.stderr)
        return 2
    if not LIPDUB_LORA.is_file():
        print(f"missing {LIPDUB_LORA} — run scripts/models/fetch-ltx-lipdub.sh",
              file=sys.stderr)
        return 2
    shots = {s["name"]: s for a in board["acts"] for s in a["shots"]}
    work = film / "lipdub"
    work.mkdir(exist_ok=True)
    mute = film / "clips-mute"
    mute.mkdir(exist_ok=True)

    jobs = []
    for name, speaker in speakers.items():
        if args.only and name not in args.only:
            continue
        shot = shots[name]
        source = artifact_path(film, 'clips-mute', name, '.mp4')
        if not source.is_file():
            source = artifact_path(film, 'clips', name, '.mp4')
        # resumable: a dub already produced from this very source is kept
        # a sidecar records which source (size+mtime) the dub was made from
        sidecar = artifact_path(film, 'lipdub', name, '.dubbed-from')
        stamp = f"{source.stat().st_size}:{int(source.stat().st_mtime)}" if source.is_file() else ""
        if sidecar.is_file() and sidecar.read_text().strip() == stamp and not args.only:
            print(f"{name}: already dubbed from current source — skipping")
            continue
        jobs.append((name, speaker, source, shot["start"], shot["seconds"]))
        print(f"{name}: {speaker} from {source.parent.name}/ "
              f"{shot['start']}s +{shot['seconds']}s")
    if args.dry_run or not jobs:
        print(f"{len(jobs)} shots{' (dry run)' if args.dry_run else ''}")
        return 0

    started = time.monotonic()
    done = 0
    for n, (name, speaker, source, start, seconds) in enumerate(jobs, 1):
        t0 = time.monotonic()
        wav = artifact_path(film, 'lipdub', name, '.wav')
        ref = artifact_path(film, 'lipdub', name, '-ref.mp4')
        out = artifact_path(film, 'lipdub', name, '-dubbed.mp4')
        # the dubber only makes 8n+1-frame clips and rounds DOWN, so never
        # hand it a reference the length of the line: hand it the whole
        # 121-frame clip (8*15+1, no rounding) with the line's audio padded
        # by silence; the cut trims to the line afterwards
        clip_seconds = float(subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(source)], capture_output=True, text=True).stdout.strip())
        lead = args.lead_frames / 24
        if args.line_length:
            # measured 2026-09-06: given a silent tail the dubber keeps the mouth moving through it,
            # so the words and the mouth drift apart. cut the reference to the line: 8n+1 frames
            # rounded UP, audio padded only to that (≤ 7 frames of silence)
            frames = int((seconds + lead) * 24 + 0.999); frames = frames if frames % 8 == 1 else (frames // 8 + 1) * 8 + 1
            ref_seconds = frames / 24
            sh("ffmpeg", "-loglevel", "error", "-y", "-ss", str(start), "-t", str(seconds),
               "-i", str(film / "audio" / "section-00.wav"), "-af",
               f"adelay={int(lead * 1000)}:all=1,apad=whole_dur={ref_seconds}", "-ar", "16000", "-ac", "1", str(wav))
            sh("ffmpeg", "-loglevel", "error", "-y", "-i", str(source), "-i", str(wav), "-frames:v", str(frames),
               "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", "-c:a", "aac", str(ref))
        else:
            sh("ffmpeg", "-loglevel", "error", "-y", "-ss", str(start), "-t", str(seconds),
               "-i", str(film / "audio" / "section-00.wav"), "-af",
               f"adelay={int(lead * 1000)}:all=1,apad=whole_dur={clip_seconds}", "-ar", "16000", "-ac", "1", str(wav))
            # the reference video carries visuals AND the target audio
            sh("ffmpeg", "-loglevel", "error", "-y", "-i", str(source), "-i", str(wav),
               "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", str(ref))
        run = subprocess.run(
            ["uv", "run", "ltx-2-mlx", "lipdub", "--reference-video", str(ref),
             "--lora", str(LIPDUB_LORA), "1.0", "--prompt", PROMPT,
             "--model", str(LTX_MODEL), "--gemma", str(LTX_GEMMA),
             "-W", str(WIDTH), "-H", str(HEIGHT), "--seed", "4613",
             "--output", str(out)],
            cwd=LTX_TOOL, text=True, capture_output=True)
        if run.returncode != 0 or not out.is_file():
            print(f"FAILED {name}:\n{run.stderr[-1500:]}", file=sys.stderr)
            continue
        if args.test_out:
            outdir = Path(args.test_out).resolve(); outdir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(out, artifact_path(outdir, '.', name, '.mp4')); done += 1
            print(f"[{n}/{len(jobs)}] TEST dub {name} -> {outdir / (name + '.mp4')} in {(time.monotonic() - t0) / 60:.1f} min", flush=True)
            continue
        clip = artifact_path(film, 'clips', name, '.mp4')
        if not (mute / clip.name).is_file() and clip.is_file():
            shutil.copy2(clip, artifact_path(film, 'clips-mute', name, '.mp4'))  # keep the original mtime
        # keep the clip silent like every other clip: the cut lays the
        # real recording; lipdub's audio is a vocoder reconstruction
        sh("ffmpeg", "-loglevel", "error", "-y", "-i", str(out), "-an",
           "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", str(clip))
        artifact_path(film, 'lipdub', name, '.dubbed-from').write_text(f"{source.stat().st_size}:{int(source.stat().st_mtime)}")
        done += 1
        print(f"[{n}/{len(jobs)}] dubbed {name} ({speaker}) in "
              f"{(time.monotonic() - t0) / 60:.1f} min", flush=True)
    print(f"lip-dubbed {done}/{len(jobs)} shots in "
          f"{(time.monotonic() - started) / 60:.0f} min; originals in {mute}")
    return 0 if done else 1


if __name__ == "__main__":
    sys.exit(main())
