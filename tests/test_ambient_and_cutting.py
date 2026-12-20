"""the film's supporting mathematics: the ambient bed and the cut rhythm."""

from __future__ import annotations

import numpy as np

from mores.ambient import SAMPLE_RATE, drone
from mores.cutting import CLIP_MAX, MIN_SHOT, beat_spans, shot_seconds


def test_drone_shape_and_headroom():
    bed = drone(3.0, seed=7)
    assert bed.dtype == np.float32
    assert len(bed) == 3 * SAMPLE_RATE
    assert float(np.max(np.abs(bed))) <= 0.85 + 1e-6
    assert float(np.max(np.abs(bed))) > 0.1, "a bed, not silence"


def test_drone_is_deterministic_and_fades():
    a, b = drone(2.0, seed=3), drone(2.0, seed=3)
    assert np.array_equal(a, b)
    assert abs(float(a[0])) < 1e-3 and abs(float(a[-1])) < 1e-3
    assert not np.array_equal(a, drone(2.0, seed=4))


def test_shot_seconds_fill_the_act_exactly():
    scenes = ["Wide: a valley", "Medium: a granary", "Close-up: hands",
              "Wide: a river", "Close-up: embers"]
    seconds = shot_seconds(scenes, 20.0)
    assert abs(sum(seconds) - 20.0) < 1e-3
    assert all(s <= CLIP_MAX + 1e-9 for s in seconds)


def test_close_ups_cut_faster_than_wides():
    seconds = shot_seconds(["Wide: a valley", "Close-up: hands"], 8.0)
    wide, close = seconds
    assert close < wide


def test_degenerate_inputs():
    assert shot_seconds([], 10.0) == []
    lone = shot_seconds(["Medium: one shot"], 4.0)
    assert len(lone) == 1 and lone[0] <= CLIP_MAX


def _beat(text: str, start: float, end: float) -> dict:
    return {"text": text, "start": start, "end": end}


def test_beat_spans_one_shot_per_sentence():
    beats = [_beat("First.", 0.0, 3.0), _beat("Second.", 3.0, 7.5)]
    spans = beat_spans(beats)
    assert [s["text"] for s in spans] == ["First.", "Second."]
    assert [s["start"] for s in spans] == [0.0, 3.0]
    assert abs(sum(s["seconds"] for s in spans) - 7.5) < 1e-9


def test_beat_spans_merge_short_beats_forward():
    # a title too short to cut on rides into the sentence that follows
    beats = [_beat("Era One.", 0.0, 1.1), _beat("The river rose.", 1.1, 5.0)]
    spans = beat_spans(beats)
    assert len(spans) == 1
    assert spans[0]["text"] == "Era One. The river rose."
    assert spans[0]["start"] == 0.0 and abs(spans[0]["seconds"] - 5.0) < 1e-9


def test_beat_spans_short_tail_extends_the_last_span():
    beats = [_beat("A long line.", 0.0, 4.0), _beat("So.", 4.0, 4.8)]
    spans = beat_spans(beats)
    assert len(spans) == 1
    assert spans[0]["text"] == "A long line. So."
    assert abs(spans[0]["seconds"] - 4.8) < 1e-9


def test_beat_spans_split_long_beats_into_parts():
    beats = [_beat("An epic sentence.", 0.0, 12.0)]
    spans = beat_spans(beats)
    assert len(spans) == 3
    assert all(s["text"] == "An epic sentence." for s in spans)
    assert [s["part"] for s in spans] == [1, 2, 3]
    assert all(s["parts"] == 3 for s in spans)
    assert all(MIN_SHOT <= s["seconds"] <= CLIP_MAX + 1e-9 for s in spans)
    assert abs(sum(s["seconds"] for s in spans) - 12.0) < 1e-9
    assert abs(spans[1]["start"] - 4.0) < 1e-9


def test_beat_spans_partition_the_narration_exactly():
    beats = [_beat(f"Line {i}.", i * 3.3, (i + 1) * 3.3) for i in range(9)]
    spans = beat_spans(beats)
    assert abs(sum(s["seconds"] for s in spans) - 9 * 3.3) < 1e-6
    cursor = 0.0
    for span in spans:
        assert abs(span["start"] - cursor) < 1e-6
        cursor += span["seconds"]
    assert beat_spans([]) == []


def test_war_drums_render_deterministically_and_stay_in_range():
    from mores.ambient import war_drums

    a = war_drums(6.0, seed=65)
    b = war_drums(6.0, seed=65)
    assert (a == b).all(), "the score must be deterministic per seed"
    assert abs(a).max() <= 0.851
    assert a.dtype.name == "float32"
    quiet = war_drums(6.0, seed=66)
    assert not (a == quiet).all(), "different seeds, different score"
