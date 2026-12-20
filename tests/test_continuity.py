"""callback continuity (plan 024) — pure logic, no images, no model.

the storyboard declares that a shot returns to an earlier one; this module
decides whether that callback is honourable and how. image io lives in the
keyframe script.
"""

from __future__ import annotations

import pytest

from mores import continuity


def board(*shots):
    return {"acts": [{"index": 0, "shots": list(shots)}]}


def shot(name, scene, callback=None):
    out = {"name": name, "scene": scene, "motion": "Dust drifts. Cinematic."}
    if callback:
        out["callback"] = callback
    return out


def test_coverage_reads_the_scene_lead_like_the_cutting_rhythm_does():
    assert continuity.coverage("Close-up: a hand carving") == "close"
    assert continuity.coverage("Medium shot: sixteen markers") == "medium"
    assert continuity.coverage("Wide shot: the valley at dawn") == "wide"
    assert continuity.coverage("A vast plain under storm") == "wide"


def test_a_reframe_resolves_to_a_centered_crop_of_its_source():
    b = board(
        shot("a0-wide-stele", "Wide shot: the stele in the courtyard"),
        shot("a0-close-stele", "Close-up: the same stele's carvings",
             callback={"of": "a0-wide-stele", "kind": "reframe"}),
    )
    plans = continuity.resolve(b)
    assert len(plans) == 1
    plan = plans[0]
    assert plan.shot["name"] == "a0-close-stele"
    assert plan.source["name"] == "a0-wide-stele"
    assert plan.kind == "reframe"
    w, h, x, y = plan.crop
    assert 0 < w < 1 and 0 < h < 1
    assert x == pytest.approx((1 - w) / 2) and y == pytest.approx((1 - h) / 2)


def test_tighter_coverage_means_a_tighter_crop():
    tight = continuity.reframe_crop("wide", "close")[0]
    loose = continuity.reframe_crop("wide", "medium")[0]
    assert tight < loose < 1.0


def test_a_reframe_cannot_widen_beyond_its_source():
    b = board(
        shot("a0-close-face", "Close-up: the elder's face"),
        shot("a0-wide-face", "Wide shot: the elder on the rampart",
             callback={"of": "a0-close-face", "kind": "reframe"}),
    )
    plans, problems = continuity.resolve(b), continuity.problems(b)
    assert plans == []
    assert any("outside the source frame" in p for p in problems)


def test_a_later_callback_carries_no_crop_and_keeps_its_own_scene():
    b = board(
        shot("a0-field", "Wide shot: the barley field in summer"),
        shot("a0-field-burnt", "Wide shot: the same field, burnt and bare",
             callback={"of": "a0-field", "kind": "later"}),
    )
    plan = continuity.resolve(b)[0]
    assert plan.kind == "later"
    assert plan.crop is None


def test_callbacks_to_missing_or_future_shots_are_refused():
    b = board(
        shot("a0-first", "Wide shot: the valley",
             callback={"of": "a0-second", "kind": "reframe"}),
        shot("a0-second", "Close-up: a doorway"),
    )
    assert continuity.resolve(b) == []
    assert any("earlier shot" in p for p in continuity.problems(b))
    b2 = board(shot("a0-x", "Wide shot: the valley",
                    callback={"of": "nope", "kind": "later"}))
    assert any("earlier shot" in p for p in continuity.problems(b2))


def test_unknown_callback_kinds_are_refused_loudly():
    b = board(
        shot("a0-a", "Wide shot: the valley"),
        shot("a0-b", "Wide shot: the valley again",
             callback={"of": "a0-a", "kind": "remix"}),
    )
    assert any("kind" in p for p in continuity.problems(b))


def test_inline_callback_prose_is_lifted_into_the_field():
    """gemma wrote 'Callback: {"of": 4, "kind": "reframe"} A closer view…'
    into 31 scene strings instead of the schema field — and FLUX painted
    the metadata. the lifter parses it out, cleans the scene, renames the
    shot from the clean scene, and installs a real callback."""
    b = board(
        shot("a0-shot00-stone-tablet", "Wide shot: the stone tablet"),
        shot("a0-shot01-callback-1-kind",
             'Callback: {"of": 1, "kind": "reframe"} A closer view of the '
             "stone tablet. The notches catch the light."),
    )
    lifted = continuity.lift_inline_callbacks(b)
    assert lifted == 1
    fixed = b["acts"][0]["shots"][1]
    assert fixed["callback"] == {"of": "a0-shot00-stone-tablet", "kind": "reframe"}
    assert fixed["scene"].startswith("A closer view")
    assert "callback" not in fixed["name"]
    plans = continuity.resolve(b)
    assert plans and plans[0].kind == "reframe"


def test_inline_callbacks_with_bad_targets_lift_the_scene_but_drop_the_callback():
    b = board(
        shot("a0-shot00-callback-9-kind",
             'Callback: {"of": 9, "kind": "later"} The tablets are covered '
             "in marks now."),
    )
    lifted = continuity.lift_inline_callbacks(b)
    assert lifted == 0
    fixed = b["acts"][0]["shots"][0]
    assert "callback" not in fixed
    assert fixed["scene"].startswith("The tablets are covered")


def test_a_callback_chain_resolves_through_to_a_real_keyframe_source():
    """a reframe of a reframe must trace back to the shot that actually has
    a rendered keyframe of its own."""
    b = board(
        shot("a0-wide", "Wide shot: the gate"),
        shot("a0-med", "Medium shot: the same gate",
             callback={"of": "a0-wide", "kind": "reframe"}),
        shot("a0-close", "Close-up: the same gate's hinge",
             callback={"of": "a0-med", "kind": "reframe"}),
    )
    plans = continuity.resolve(b)
    close = next(p for p in plans if p.shot["name"] == "a0-close")
    assert close.root["name"] == "a0-wide", (
        "the crop must come from the frame that exists on disk"
    )
