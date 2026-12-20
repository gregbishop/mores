"""cut the documentary: motion clips and Ken Burns over keyframes, narration
underneath. pure ffmpeg orchestration — no model anywhere.

per section: if a wan clip exists (scripts/motion_clips.py) the section OPENS
in real motion and settles into the pan for the rest of its narration;
otherwise the pan carries the whole section.

    uv run python scripts/assemble_documentary.py --run-id 1
    uv run python scripts/assemble_documentary.py --run-id 1 \
        --film-dir renders/run-1-event-film --audio-dir renders/run-1-event-audio
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import wave
from pathlib import Path
from mores.naming import artifact_path, board_names

FPS = 30
WIDTH, HEIGHT = 1920, 1080


def _film_name(args, film) -> str:
    """the cut carries the film's title (mores.naming.film_name), never the
    name of the stage that wrote it."""
    import json

    from mores.naming import film_name

    title = getattr(args, "title", None)
    manifest = film / "film.json"
    if not title and manifest.is_file():
        title = json.loads(manifest.read_text()).get("title")
    return film_name(title) if title else "documentary"


def _final_path(args, film: Path) -> Path:
    name = _film_name(args, film)
    final = artifact_path(film, '.', name, '.mp4')
    if args.music:
        artifact_path(film, '.', name, '-scored.mp4')
    return final


def _concat_line(path: Path) -> str:
    # FFmpeg's concat parser uses its own quoting, not subprocess argv quoting.
    quoted = str(path.resolve()).replace("'", "'\\''")
    return f"file '{quoted}'\n"


def _wav_duration(path: Path) -> float:
    with wave.open(str(path)) as handle:
        return handle.getnframes() / handle.getframerate()


def _clip_duration(path: Path) -> float:
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True, check=True,
    )
    return float(probe.stdout.strip())


def _kb_filter(frames: int, index: int) -> str:
    if index % 2 == 0:
        return (
            f"zoompan=z='min(zoom+{0.12 / frames:.8f},1.12)'"
            f":x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
            f":d={frames}:s={WIDTH}x{HEIGHT}:fps={FPS}"
        )
    return (
        f"zoompan=z=1.10:x='(iw-iw/zoom)*on/{frames}'"
        f":y='ih/2-(ih/zoom/2)'"
        f":d={frames}:s={WIDTH}x{HEIGHT}:fps={FPS}"
    )


def _segment(image: Path, clip: Path | None, audio: Path, out: Path,
             seconds: float, index: int) -> None:
    if clip is not None:
        clip_seconds = min(_clip_duration(clip), seconds)
        kb_seconds = max(0.0, seconds - clip_seconds)
        kb_frames = max(1, int(kb_seconds * FPS))
        filter_chain = (
            f"[0:v]scale=-2:{HEIGHT}:flags=lanczos,"
            f"crop={WIDTH}:{HEIGHT},fps={FPS},format=yuv420p[clip];"
            f"[1:v]scale=4032:2304:flags=lanczos,"
            f"{_kb_filter(kb_frames, index)},format=yuv420p[kb];"
            f"[clip][kb]concat=n=2:v=1:a=0[v]"
        )
        command = [
            "ffmpeg", "-y", "-loglevel", "error",
            "-i", str(clip),
            "-loop", "1", "-t", f"{kb_seconds + 1:.3f}", "-i", str(image),
            "-i", str(audio),
            "-filter_complex", filter_chain,
            "-map", "[v]", "-map", "2:a",
            "-t", f"{seconds:.3f}",
            "-c:v", "libx264", "-preset", "medium", "-crf", "19",
            "-c:a", "aac", "-b:a", "192k",
            str(out),
        ]
    else:
        frames = max(1, int(seconds * FPS))
        filter_chain = (
            f"scale=4032:2304:flags=lanczos,{_kb_filter(frames, index)},"
            "format=yuv420p"
        )
        command = [
            "ffmpeg", "-y", "-loglevel", "error",
            "-loop", "1", "-i", str(image), "-i", str(audio),
            "-filter_complex", filter_chain,
            "-t", f"{seconds:.3f}",
            "-c:v", "libx264", "-preset", "medium", "-crf", "19",
            "-c:a", "aac", "-b:a", "192k",
            str(out),
        ]
    subprocess.run(command, check=True)


CLIP_SECONDS = 121 / 24


def _normalize_clip(clip: Path, out: Path, seconds: float | None = None,
                    lead_frames: int = 0, offset: float = 0.0) -> None:
    """re-encode a clip to a uniform 1080p30 video-only part, trimmed to length.

    lead_frames: hold the first frame this many source frames (24 fps) before
    the clip plays — for lip-dubbed shots, whose mouths run ahead of the words
    by the dubber's fixed offset (measured 10 frames, 2026-09-06)."""
    trim = [] if seconds is None else ["-t", f"{seconds:.3f}"]
    # a clip shorter than its shot holds its last frame to the length: a
    # short part shifts every later shot off its line (2026-09-06)
    hold = "" if seconds is None else f",tpad=stop_mode=clone:stop_duration={seconds:.3f}"
    lead = f"tpad=start_mode=clone:start_duration={lead_frames / 24:.3f}," if lead_frames else ""
    # offset: the shot starts this far into the clip (storyboard `clip_offset`,
    # set by retime --voice-onset so a speaking shot opens on its first word)
    skip = ["-ss", f"{offset:.3f}"] if offset else []
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", *skip, "-i", str(clip),
         "-vf", f"{lead}scale=-2:{HEIGHT}:flags=lanczos,crop={WIDTH}:{HEIGHT},"
                f"fps={FPS},format=yuv420p{hold}",
         *trim,
         "-an", "-c:v", "libx264", "-preset", "medium", "-crf", "19", str(out)],
        check=True,
    )


def _lay_music(final: Path, music: Path) -> None:
    """mix an ambient bed far under the narration, in place."""
    scored = artifact_path(final.parent, '.', final.stem, '-scored.mp4')
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", str(final), "-i", str(music),
         "-filter_complex",
         "[1:a]volume=0.14,apad[m];"
         "[0:a][m]amix=inputs=2:duration=first:normalize=0[a]",
         "-map", "0:v", "-map", "[a]",
         "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", str(scored)],
        check=True,
    )
    scored.replace(final)


def _kb_part(image: Path, out: Path, seconds: float, index: int) -> None:
    """a Ken Burns video-only filler part for a shot without a clip."""
    frames = max(1, int(seconds * FPS))
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-i", str(image),
         "-filter_complex",
         f"scale=4032:2304:flags=lanczos,{_kb_filter(frames, index)},format=yuv420p",
         "-t", f"{seconds:.3f}", "-an",
         "-c:v", "libx264", "-preset", "medium", "-crf", "19", str(out)],
        check=True,
    )


def _assemble_full_motion(args, film: Path, audio_dir: Path) -> int:
    import json

    board = json.loads(Path(args.storyboard).read_text())
    _final_path(args, film)
    artifact_path(film, 'segments', 'acts', '.txt')
    for act in board['acts']:
        artifact_path(film, 'segments', f"act-{act['index']:02d}", '.txt')
        artifact_path(film, 'segments', f"act-{act['index']:02d}", '.mp4')
    for name in board_names(board):
        artifact_path(film, 'keyframes', name, '.png')
        artifact_path(film, 'clips', name, '.mp4')
        artifact_path(film, 'segments', name, '-v.mp4')
    segments_dir = film / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)

    from mores.cutting import shot_seconds
    from mores.naming import shot_name

    act_files = []
    missing = 0
    # lip-dubbed shots: film.json `lipsync` names them, `lipdub_lead_frames`
    # (default 0) is how far the dubber's mouths run ahead of the words
    manifest = json.loads((film / "film.json").read_text()) if (film / "film.json").is_file() else {}
    dubbed = set(manifest.get("lipsync") or {})
    dub_lead = int(manifest.get("lipdub_lead_frames") or 0)
    for act_pos, act in enumerate(board["acts"]):
        audio = audio_dir / f"section-{act['index']:02d}.wav"
        if not audio.is_file():
            print(f"missing narration {audio}", file=sys.stderr)
            return 2
        if act["shots"] and all("seconds" in shot for shot in act["shots"]):
            # beat-anchored board: each shot carries its narration span
            durations = [shot["seconds"] for shot in act["shots"]]
        else:
            durations = shot_seconds(
                [shot["scene"] for shot in act["shots"]], act["seconds"]
            )
        parts = []
        for i, shot in enumerate(act["shots"]):
            name = shot.get("name") or shot_name(act["index"], i, shot["scene"])
            seconds = durations[i]
            part = artifact_path(film, 'segments', name, '-v.mp4')
            clip = artifact_path(film, 'clips', name, '.mp4')
            image = artifact_path(film, 'keyframes', name, '.png')
            if args.dry_run:
                state = "clip" if clip.is_file() else (
                    "KB-fill" if image.is_file() else "MISSING")
                print(f"  {name}: {state} ({seconds:.1f}s)")
                if state != "clip":
                    missing += 1
                continue
            if clip.is_file():
                _normalize_clip(clip, part, seconds,
                                lead_frames=dub_lead if name in dubbed else 0,
                                offset=float(shot.get("clip_offset") or 0.0))
            elif image.is_file():
                _kb_part(image, part, seconds, i)
                missing += 1
            else:
                print(f"no clip and no keyframe for {name}", file=sys.stderr)
                return 2
            parts.append(part)
        if args.dry_run:
            continue
        concat_list = artifact_path(film, 'segments', f"act-{act['index']:02d}", '.txt')
        concat_list.write_text(
            "".join(_concat_line(p) for p in parts)
        )
        act_out = artifact_path(film, 'segments', f"act-{act['index']:02d}", '.mp4')
        print(f"cutting act {act['index'] + 1} "
              f"({len(parts)} shots, {act['seconds']:.1f}s)…", flush=True)
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error",
             "-f", "concat", "-safe", "0", "-i", str(concat_list),
             "-i", str(audio),
             "-t", f"{act['seconds']:.3f}",
             "-map", "0:v", "-map", "1:a",
             "-c:v", "libx264", "-preset", "medium", "-crf", "19",
             "-c:a", "aac", "-b:a", "192k", str(act_out)],
            check=True,
        )
        act_files.append(act_out)

    if args.dry_run:
        print(f"dry run — {missing} shot(s) would use Ken Burns filler.")
        return 0

    final_list = artifact_path(film, 'segments', 'acts', '.txt')
    final_list.write_text(
        "".join(_concat_line(p) for p in act_files)
    )
    final = _final_path(args, film)
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
         "-i", str(final_list), "-c", "copy", str(final)],
        check=True,
    )
    if args.music:
        _lay_music(final, Path(args.music))
        print(f"laid music bed: {args.music}")
    if missing:
        print(f"note: {missing} shot(s) used Ken Burns filler (no clip yet)")
    print(f"wrote {final}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", type=int, required=True)
    parser.add_argument("--film-dir", help="film base (default renders/run-<id>-film)")
    parser.add_argument("--audio-dir", help="narration wavs (default renders/run-<id>-audio)")
    parser.add_argument("--storyboard", help="storyboard.json: full-motion cut — "
                                             "every shot is a clip, KB only as filler")
    parser.add_argument("--title", help="film title for the output name "
                        "(default: the title in <film-dir>/film.json, "
                        "else 'documentary')")
    parser.add_argument("--music", help="ambient bed wav (scripts/music_bed.py) "
                                        "mixed far under the narration")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    film = Path(args.film_dir) if args.film_dir else Path("renders") / f"run-{args.run_id}-film"
    audio_dir = (Path(args.audio_dir) if args.audio_dir
                 else Path("renders") / f"run-{args.run_id}-audio")
    if args.storyboard:
        return _assemble_full_motion(args, film, audio_dir)
    _final_path(args, film)
    artifact_path(film, 'segments', 'concat', '.txt')
    keyframes = sorted((film / "keyframes").glob("section-*.png"))
    if not keyframes:
        print("no keyframes — run scripts/keyframes.py first", file=sys.stderr)
        return 2

    plan = []
    for image in keyframes:
        image = artifact_path(film, 'keyframes', image.stem, '.png')
        artifact_path(film, 'segments', image.stem, '.mp4')
        audio = audio_dir / f"{image.stem}.wav"
        if not audio.is_file():
            print(f"missing narration {audio} — run `mores voice` first",
                  file=sys.stderr)
            return 2
        clip = artifact_path(film, 'clips', image.stem, '.mp4')
        plan.append((image, clip if clip.is_file() else None, audio,
                     _wav_duration(audio)))

    for image, clip, audio, seconds in plan:
        motion = "clip+pan" if clip else "pan"
        print(f"  {image.stem}: {seconds:6.1f}s  [{motion}]")
    total = sum(seconds for _, _, _, seconds in plan)
    print(f"  total: {total / 60:.1f} minutes")
    if args.dry_run:
        print("dry run — nothing rendered.")
        return 0

    segments_dir = film / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    segment_paths = []
    for index, (image, clip, audio, seconds) in enumerate(plan):
        out = artifact_path(film, 'segments', image.stem, '.mp4')
        print(f"rendering {out.name} ({seconds:.1f}s)…", flush=True)
        _segment(image, clip, audio, out, seconds, index)
        segment_paths.append(out)

    concat_list = artifact_path(film, 'segments', 'concat', '.txt')
    concat_list.write_text(
        "".join(_concat_line(p) for p in segment_paths)
    )
    final = _final_path(args, film)
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
         "-i", str(concat_list), "-c", "copy", str(final)],
        check=True,
    )
    if args.music:
        _lay_music(final, Path(args.music))
        print(f"laid music bed: {args.music}")
    print(f"wrote {final}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
