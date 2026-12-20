"""spoken narration for documentary scripts.

a declared python edge over local weights only: the kokoro model is loaded
from files `scripts/models/fetch-kokoro.sh` has already placed on disk, never
downloaded here. no LLM is involved — the sections were written and guarded
by the flavour pass; this stage only reads them back and speaks them.
"""

from __future__ import annotations

import re
from pathlib import Path

from .naming import artifact_path

# the script writer sneaks markdown emphasis into narration (*found*), and
# the narrator dutifully read "asterisk found asterisk" into a finished
# film. what reaches the voice is spoken prose only.
_UNSPEAKABLE = re.compile(r"[*_#`~]+")


def spoken(text: str) -> str:
    """the text as the narrator should say it — markup stripped."""
    return _UNSPEAKABLE.sub("", text)

SAMPLE_RATE = 24000  # kokoro's native output rate
SECTION_PAUSE_SECONDS = 0.6
# speak sentence by sentence so every beat gets its own exact timestamp —
# the storyboard cuts on these, keeping the picture on the words
SENTENCE_SPLIT = r"(?<=[.!?…])\s+"

_REPO_ROOT = Path(__file__).resolve().parent.parent
MODEL_DIR = _REPO_ROOT / "models" / "kokoro"


def sections_for(conn, run_id: int, from_year: int, to_year: int) -> list[dict]:
    """the cached documentary sections of one window, in order."""
    rows = conn.execute(
        "select subject, text, detail from flavor_text "
        "where run_id=%s and kind='documentary_section' "
        "and detail->>'from_year' = %s and detail->>'to_year' = %s "
        "order by subject",
        (run_id, str(from_year), str(to_year)),
    ).fetchall()
    return [
        {"subject": subject, "text": text, "detail": detail or {}}
        for subject, text, detail in rows
    ]


def _kokoro_engine(voice: str):
    """a text -> float32 waveform callable over the pinned local weights."""
    import os

    # belt and braces: kokoro's own loader must never reach for the hub
    os.environ.setdefault("HF_HUB_OFFLINE", "1")

    config = MODEL_DIR / "config.json"
    weights = MODEL_DIR / "kokoro-v1_0.pth"
    voice_file = MODEL_DIR / "voices" / f"{voice}.pt"
    missing = [p for p in (config, weights, voice_file) if not p.is_file()]
    if missing:
        names = ", ".join(str(p) for p in missing)
        raise ValueError(
            f"kokoro weights missing ({names}) — run "
            "scripts/models/fetch-kokoro.sh first"
        )

    import numpy as np
    import torch
    from kokoro import KModel, KPipeline

    model = KModel(config=str(config), model=str(weights))
    pipeline = KPipeline(lang_code="a", model=model)
    pack = torch.load(voice_file, weights_only=True)

    def speak(text: str):
        pieces = []
        for graphemes, _phonemes, audio in pipeline(
            spoken(text), voice=pack, split_pattern=SENTENCE_SPLIT
        ):
            wave_piece = audio.numpy() if hasattr(audio, "numpy") else audio
            pieces.append((graphemes, np.asarray(wave_piece, dtype="float32")))
        return pieces

    return speak


def sections_by_subjects(conn, run_id: int, subjects: list[str]) -> list[dict]:
    """cached sections fetched in exactly the given order (a film's cut order)."""
    rows = dict(
        (subject, (text, detail))
        for subject, text, detail in conn.execute(
            "select subject, text, detail from flavor_text "
            "where run_id=%s and kind='documentary_section' and subject = any(%s)",
            (run_id, subjects),
        ).fetchall()
    )
    missing = [s for s in subjects if s not in rows]
    if missing:
        raise ValueError(f"sections not cached: {', '.join(missing)}")
    return [
        {"subject": s, "text": rows[s][0], "detail": rows[s][1] or {}}
        for s in subjects
    ]


def synthesize_sections(
    sections: list[dict], out_dir: Path, *, voices: list[str] | None = None,
    default_voice: str = "am_michael", engine_factory=None, on_progress=None,
) -> list[Path]:
    """write section-NN.wav per section (each optionally in its own voice)
    plus a combined narration.wav and timings.json of every spoken beat.

    `engine_factory` is injectable for tests. an engine may return a plain
    waveform (one beat spanning the section) or a list of (text, waveform)
    pairs — the kokoro engine speaks sentence by sentence and returns pairs,
    which is where the beat timestamps come from."""
    import json

    import numpy as np

    if not sections:
        raise ValueError("no sections to synthesize")
    factory = engine_factory or _kokoro_engine
    engines: dict[str, object] = {}
    out_dir = Path(out_dir)
    section_paths = [artifact_path(out_dir, ".", f"section-{i:02d}", ".wav")
                     for i in range(len(sections))]
    whole = artifact_path(out_dir, ".", "narration", ".wav")
    timings = artifact_path(out_dir, ".", "timings", ".json")
    out_dir.mkdir(parents=True, exist_ok=True)

    import soundfile as sf

    written: list[Path] = []
    combined: list = []
    timed_sections: list[dict] = []
    pause = np.zeros(int(SAMPLE_RATE * SECTION_PAUSE_SECONDS), dtype="float32")
    for i, section in enumerate(sections):
        voice = default_voice
        if voices and i < len(voices) and voices[i]:
            voice = voices[i]
        if voice not in engines:
            engines[voice] = factory(voice)
        title = section["detail"].get("title") or f"section {i + 1}"
        spoken = f"{title}. {section['text']}"
        result = engines[voice](spoken)
        if isinstance(result, np.ndarray):
            pieces = [(spoken, result)]
        else:
            pieces = [(text, np.asarray(wave_piece, dtype="float32"))
                      for text, wave_piece in result]
        beats: list[dict] = []
        cursor = 0.0
        for text, wave_piece in pieces:
            seconds = len(wave_piece) / SAMPLE_RATE
            beats.append({"text": text, "start": round(cursor, 3),
                          "end": round(cursor + seconds, 3)})
            cursor += seconds
        timed_sections.append({"index": i, "beats": beats})
        audio = (np.concatenate([p for _, p in pieces]).astype("float32")
                 if pieces else np.zeros(0, dtype="float32"))
        path = section_paths[i]
        sf.write(path, audio, SAMPLE_RATE)
        written.append(path)
        if combined:
            combined.append(pause)
        combined.append(audio)
        if on_progress:
            on_progress(i, title, len(audio) / SAMPLE_RATE, voice)

    sf.write(whole, np.concatenate(combined), SAMPLE_RATE)
    written.append(whole)
    timings.write_text(json.dumps(
        {"sample_rate": SAMPLE_RATE, "sections": timed_sections}, indent=1
    ))
    written.append(timings)
    return written


def synthesize_script(
    conn, run_id: int, from_year: int, to_year: int, out_dir: Path,
    *, voice: str = "am_michael", engine=None, on_progress=None,
) -> list[Path]:
    """write section-NN.wav per cached window section plus narration.wav.

    `engine` is injectable so tests never need the weights; the default is
    the local kokoro model.
    """
    sections = sections_for(conn, run_id, from_year, to_year)
    if not sections:
        raise ValueError(
            f"no documentary sections cached for years {from_year}–{to_year} — "
            "run `mores flavor documentary` first"
        )
    factory = (lambda _v: engine) if engine is not None else None
    progress = None
    if on_progress:
        progress = lambda i, title, seconds, _voice: on_progress(i, title, seconds)
    return synthesize_sections(
        sections, out_dir, default_voice=voice,
        engine_factory=factory, on_progress=progress,
    )
