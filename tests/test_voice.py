"""the voice stage. no weights, no network: a fake engine speaks in silence.

what these lock down: sections read back in order, one wav per section plus
the combined narration, the injectable engine boundary, and the helpful
errors when sections or weights are missing.
"""

from __future__ import annotations

import json
import os
import runpy
import sys
import wave
from pathlib import Path

import pytest

from mores import db
from mores.flavor import FlavorStore
from mores.voice import SAMPLE_RATE, sections_for, synthesize_script, synthesize_sections

from .test_flavor import TABLES, logged_run

DSN = os.environ.get("MORES_TEST_DATABASE_URL")


@pytest.fixture
def conn():
    if not DSN:
        pytest.skip("MORES_TEST_DATABASE_URL is not set")
    connection = db.connect(DSN)
    with connection.cursor() as cur:
        for table in TABLES:
            cur.execute(f"drop table if exists {table} cascade")
    connection.commit()
    db.migrate(connection)
    yield connection
    connection.close()


def _seed_sections(store: FlavorStore, run_id: int, count: int = 3) -> None:
    for index in range(count):
        store.save_text(
            run_id, "documentary_section", f"doc:0-199:{index:02d}",
            f"Narration for section {index}.",
            {"from_year": 0, "to_year": 199, "span_from": index * 67,
             "span_to": index * 67 + 66, "index": index,
             "title": f"Era {index}", "source": "model"},
            None, "fake-model", "",
        )


def _silence_engine(calls: list[str]):
    import numpy as np

    def speak(text: str):
        calls.append(text)
        return np.zeros(SAMPLE_RATE // 10, dtype="float32")  # 0.1s of quiet

    return speak


def test_sections_read_back_in_order(conn):
    _cfg, run_id = logged_run(conn, years=20)
    store = FlavorStore(conn)
    _seed_sections(store, run_id)

    sections = sections_for(conn, run_id, 0, 199)
    assert [s["detail"]["index"] for s in sections] == [0, 1, 2]
    assert sections_for(conn, run_id, 500, 600) == []


def test_synthesize_writes_one_wav_per_section_plus_the_whole(conn, tmp_path):
    _cfg, run_id = logged_run(conn, years=20)
    store = FlavorStore(conn)
    _seed_sections(store, run_id)

    calls: list[str] = []
    written = synthesize_script(
        conn, run_id, 0, 199, tmp_path / "audio",
        engine=_silence_engine(calls),
    )

    names = [p.name for p in written]
    assert names == ["section-00.wav", "section-01.wav", "section-02.wav",
                     "narration.wav", "timings.json"]
    assert all(p.is_file() for p in written)
    # the title leads each spoken section
    assert calls[0].startswith("Era 0. ")
    assert calls[2].startswith("Era 2. ")

    with wave.open(str(written[-2])) as whole:
        assert whole.getframerate() == SAMPLE_RATE
        # three 0.1s sections and two 0.6s pauses
        expected = int(SAMPLE_RATE * (0.3 + 1.2))
        assert abs(whole.getnframes() - expected) <= 2


def test_beat_timings_written_per_spoken_sentence(conn, tmp_path):
    """a sentence-splitting engine yields one timed beat per sentence."""
    import json

    import numpy as np

    _cfg, run_id = logged_run(conn, years=20)
    store = FlavorStore(conn)
    _seed_sections(store, run_id, count=1)

    def sentence_engine(text: str):
        import re

        from mores.voice import SENTENCE_SPLIT

        return [(piece, np.zeros(SAMPLE_RATE // 2, dtype="float32"))  # 0.5s
                for piece in re.split(SENTENCE_SPLIT, text) if piece]

    written = synthesize_script(
        conn, run_id, 0, 199, tmp_path / "audio", engine=sentence_engine,
    )
    timings = json.loads(written[-1].read_text())
    assert timings["sample_rate"] == SAMPLE_RATE
    beats = timings["sections"][0]["beats"]
    # "Era 0." + "Narration for section 0." = two spoken sentences
    assert [b["text"] for b in beats] == ["Era 0.", "Narration for section 0."]
    assert beats[0] == {"text": "Era 0.", "start": 0.0, "end": 0.5}
    assert beats[1]["start"] == 0.5 and beats[1]["end"] == 1.0
    # the section wav is exactly the beats laid end to end
    with wave.open(str(written[0])) as section:
        assert section.getnframes() == SAMPLE_RATE


def test_missing_sections_is_a_helpful_error(conn, tmp_path):
    _cfg, run_id = logged_run(conn, years=20)
    with pytest.raises(ValueError, match="flavor documentary"):
        synthesize_script(conn, run_id, 0, 199, tmp_path, engine=lambda t: None)


def test_missing_weights_is_a_helpful_error(conn, tmp_path):
    from mores.voice import MODEL_DIR

    if (MODEL_DIR / "kokoro-v1_0.pth").is_file():
        pytest.skip("kokoro weights are fetched on this machine")
    _cfg, run_id = logged_run(conn, years=20)
    store = FlavorStore(conn)
    _seed_sections(store, run_id)
    # no engine injected and no weights fetched on a test machine —
    # the failure must name the fetch script, and never try the network
    with pytest.raises(ValueError, match="fetch-kokoro"):
        synthesize_script(conn, run_id, 0, 199, tmp_path)


def _recording_factory(calls):
    import numpy as np

    def factory(voice):
        calls.append(("engine", voice))

        def speak(text):
            calls.append(("speak", text))
            return [(text, np.zeros(SAMPLE_RATE // 10, dtype="float32"))]

        return speak

    return factory


def _audio_cli(monkeypatch, script, args, calls):
    from mores import voice

    monkeypatch.setattr(voice, "_kokoro_engine", _recording_factory(calls))
    monkeypatch.setattr(sys, "argv", [script, *map(str, args)])
    namespace = runpy.run_path(str(Path(__file__).parents[1] / "scripts" / script))
    return namespace["main"]()


def _scene_args(tmp_path, audio_dir):
    film = tmp_path / "film.json"
    film.write_text(json.dumps({"voices": {"NARRATOR": "fixture"}}))
    lines = tmp_path / "lines.txt"
    lines.write_text("NARRATOR: A synthetic line.\n")
    return ["--film", film, "--audio-dir", audio_dir, "--lines", lines]


@pytest.mark.parametrize("name", [
    "section-00.wav", "section-01.wav", "narration.wav", "timings.json",
])
def test_synthesize_preflights_every_output_before_any_engine(tmp_path, name):
    audio_dir = tmp_path / "audio"
    audio_dir.mkdir()
    sentinel = tmp_path / "outside"
    sentinel.write_bytes(b"outside synthetic sentinel")
    (audio_dir / name).symlink_to(sentinel)
    calls = []
    with pytest.raises(ValueError, match="unsafe film artifact path"):
        synthesize_sections(
            [{"text": "A synthetic line.", "detail": {}}] * 2,
            audio_dir, engine_factory=_recording_factory(calls),
        )
    assert calls == []
    assert sentinel.read_bytes() == b"outside synthetic sentinel"
    assert list(audio_dir.iterdir()) == [audio_dir / name]


@pytest.mark.parametrize("name", [
    "section-00.wav", "narration.wav", "timings.json",
    "previous-section-00.wav", "previous-narration.wav", "previous-timings.json",
])
def test_voice_scene_preflights_outputs_and_backups_before_engine(
    tmp_path, monkeypatch, name,
):
    audio_dir = tmp_path / "audio"
    audio_dir.mkdir()
    originals = ("section-00.wav", "narration.wav", "timings.json")
    for original in originals:
        (audio_dir / original).write_bytes(b"previous synthetic take")
    sentinel = tmp_path / "outside"
    sentinel.write_bytes(b"outside synthetic sentinel")
    (audio_dir / name).unlink(missing_ok=True)
    (audio_dir / name).symlink_to(sentinel)
    before = {p.name: p.read_bytes() for p in audio_dir.iterdir()}
    calls = []
    with pytest.raises(ValueError, match="unsafe film artifact path"):
        _audio_cli(monkeypatch, "voice_scene.py", _scene_args(tmp_path, audio_dir), calls)
    assert calls == []
    assert sentinel.read_bytes() == b"outside synthetic sentinel"
    assert {p.name: p.read_bytes() for p in audio_dir.iterdir()} == before


def test_voice_scene_rejects_a_backup_directory_before_engine(tmp_path, monkeypatch):
    audio_dir = tmp_path / "audio"
    audio_dir.mkdir()
    original = audio_dir / "section-00.wav"
    original.write_bytes(b"previous synthetic take")
    backup_dir = audio_dir / "previous-section-00.wav"
    backup_dir.mkdir()
    sentinel = tmp_path / "outside"
    sentinel.write_bytes(b"outside synthetic sentinel")
    (backup_dir / original.name).symlink_to(sentinel)
    calls = []
    with pytest.raises(ValueError, match="unsafe film artifact path"):
        _audio_cli(monkeypatch, "voice_scene.py", _scene_args(tmp_path, audio_dir), calls)
    assert calls == []
    assert sentinel.read_bytes() == b"outside synthetic sentinel"
    assert original.read_bytes() == b"previous synthetic take"
    assert not (audio_dir / "narration.wav").exists()


@pytest.mark.parametrize("name", ["01-fixture.wav", "02-other.wav", "audition-reel.wav"])
def test_audition_preflights_every_take_and_reel_before_engine(tmp_path, monkeypatch, name):
    audio_dir = tmp_path / "audio"
    audio_dir.mkdir()
    sentinel = tmp_path / "outside"
    sentinel.write_bytes(b"outside synthetic sentinel")
    (audio_dir / name).symlink_to(sentinel)
    calls = []
    with pytest.raises(ValueError, match="unsafe film artifact path"):
        _audio_cli(monkeypatch, "audition_voices.py", [
            "--out", audio_dir, "--voices", "fixture", "other", "--line", "Synthetic.",
        ], calls)
    assert calls == []
    assert sentinel.read_bytes() == b"outside synthetic sentinel"
    assert list(audio_dir.iterdir()) == [audio_dir / name]


@pytest.mark.parametrize("voice", ["../../outside", "nested/voice", "nested\\voice", "bad\nvoice"])
def test_audition_rejects_path_and_control_names_before_engine(tmp_path, monkeypatch, voice):
    audio_dir = tmp_path / "audio"
    calls = []
    with pytest.raises(ValueError, match="unsafe film artifact name"):
        _audio_cli(monkeypatch, "audition_voices.py", [
            "--out", audio_dir, "--voices", "fixture", voice, "--line", "Synthetic.",
        ], calls)
    assert calls == []
    assert not audio_dir.exists()


@pytest.mark.parametrize("selected_root_is_link", [False, True])
@pytest.mark.parametrize("stage", ["sections", "scene", "audition"])
def test_audio_outputs_remain_real_wavs_and_timings_with_selected_roots(
    tmp_path, monkeypatch, selected_root_is_link, stage,
):
    audio_dir = tmp_path / "audio"
    audio_dir.mkdir()
    selected = audio_dir
    if selected_root_is_link:
        selected = tmp_path / "selected"
        selected.symlink_to(audio_dir, target_is_directory=True)
    calls = []
    if stage == "sections":
        written = synthesize_sections(
            [{"text": "First synthetic line.", "detail": {"title": "First"}},
             {"text": "Second synthetic line.", "detail": {"title": "Second"}}],
            selected, voices=["fixture", "other"], engine_factory=_recording_factory(calls),
        )
        assert [p.name for p in written] == [
            "section-00.wav", "section-01.wav", "narration.wav", "timings.json",
        ]
        expected_frames = int(SAMPLE_RATE * 0.8)
        expected_beats = ["First. First synthetic line.", "Second. Second synthetic line."]
    elif stage == "scene":
        for name in ("section-00.wav", "narration.wav", "timings.json"):
            (audio_dir / name).write_bytes(b"previous synthetic take")
        assert _audio_cli(monkeypatch, "voice_scene.py", _scene_args(tmp_path, selected), calls) == 0
        for name in ("section-00.wav", "narration.wav", "timings.json"):
            assert (audio_dir / f"previous-{name}").read_bytes() == b"previous synthetic take"
        expected_frames = int(SAMPLE_RATE * 0.8)
        expected_beats = ["NARRATOR: A synthetic line."]
    else:
        assert _audio_cli(monkeypatch, "audition_voices.py", [
            "--out", selected, "--voices", "fixture", "manual voice's take",
            "--line", "Synthetic.",
        ], calls) == 0
        assert (audio_dir / "02-manual voice's take.wav").is_file()
        expected_frames = int(SAMPLE_RATE * 4.2)
    whole = audio_dir / ("audition-reel.wav" if stage == "audition" else "narration.wav")
    with wave.open(str(whole)) as wav:
        assert wav.getframerate() == SAMPLE_RATE
        assert wav.getnframes() == expected_frames
    assert any(kind == "speak" for kind, _ in calls)
    if stage != "audition":
        timings = json.loads((audio_dir / "timings.json").read_text())
        assert timings["sample_rate"] == SAMPLE_RATE
        assert [b["text"] for s in timings["sections"] for b in s["beats"]] == expected_beats
