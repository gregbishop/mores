"""the keyframe quality gate — pure logic, no model, no network.

the vision call lives in scripts/qc_keyframes.py; everything decidable
without an image is decided here and tested here.
"""

from __future__ import annotations

import pytest

from mores import qc


def test_the_check_prompt_carries_the_era_world_and_the_scene():
    system, user = qc.check_prompt(
        "a scribe's hand over a clay tablet",
        "a river-valley world in the age of steam — smokestacks — fresco",
    )
    assert "the age of steam" in system
    assert "anachronism" in system and "text" in system
    assert "a scribe's hand over a clay tablet" in user
    # calibration learned on the ninety-seven: 37 of 61 frames failed as
    # "photographic realism" when the medium was fine, and one mismatch
    # demanded ninety-seven countable figures — judge medium not detail,
    # subject not census
    assert "never the level of detail" in system
    assert "not a checklist" in system


def test_a_clean_pass_parses():
    assert qc.parse_verdict('{"verdict": "pass"}') == {
        "verdict": "pass", "problems": [],
    }


def test_a_fail_with_problems_parses_even_wrapped_in_prose():
    text = (
        'the frame has issues. {"verdict": "fail", "problems": '
        '[{"kind": "anachronism", "detail": "parked cars lower right"}, '
        '{"kind": "text", "detail": "latin letters on the stele"}]} hope that helps!'
    )
    verdict = qc.parse_verdict(text)
    assert verdict["verdict"] == "fail"
    assert [p["kind"] for p in verdict["problems"]] == ["anachronism", "text"]


@pytest.mark.parametrize(
    "text",
    [
        "looks fine to me!",                       # no json at all
        '{"verdict": "maybe"}',                    # not a verdict
        '{"verdict": "fail"}',                     # fail without a problem
        '{"verdict": "fail", "problems": [{"kind": "vibes", "detail": "?"}]}',
    ],
)
def test_unreadable_or_ambiguous_verdicts_raise_rather_than_guess(text):
    with pytest.raises(qc.QCError):
        qc.parse_verdict(text)


def test_failed_shots_reroll_until_the_budget_is_spent():
    shot: dict = {}
    for attempt in (1, 2, 3):
        qc.record_verdict(
            shot, {"verdict": "fail", "problems": [{"kind": "text", "detail": "x"}]}
        )
        assert shot["qc"]["attempts"] == attempt
        if attempt < 3:
            assert qc.may_reroll(shot, max_attempts=3)
            qc.bump_attempts(shot)
    assert not qc.may_reroll(shot, max_attempts=3), (
        "a shot that failed three renders is a human's problem now"
    )


def test_a_pass_never_rerolls():
    shot: dict = {}
    qc.record_verdict(shot, {"verdict": "pass", "problems": []})
    assert not qc.may_reroll(shot)


def test_style_failures_are_advisory_and_never_reroll():
    """measured on the ninety-seven: medium judgments flip-flopped on the
    film's painted-hybrid look, while text/anachronism/mismatch were
    precise. style is recorded for humans, never spends a render."""
    shot: dict = {}
    qc.record_verdict(
        shot, {"verdict": "fail", "problems": [{"kind": "style", "detail": "photo"}]}
    )
    assert not qc.may_reroll(shot)
    qc.record_verdict(
        shot,
        {"verdict": "fail", "problems": [
            {"kind": "style", "detail": "photo"},
            {"kind": "text", "detail": "letters on the stele"},
        ]},
    )
    assert qc.may_reroll(shot), "a real sin alongside the advisory still re-rolls"


def test_the_corrective_note_steers_in_positive_space_only():
    """image models draw the nouns they are given: a note that said
    'nothing modern (an airplane was drawn by mistake)' produced a fresh
    airplane in three consecutive renders. the note describes the wanted
    frame and never names the sin."""
    note = qc.corrective_note(
        [
            {"kind": "text", "detail": "latin letters on the stele"},
            {"kind": "anachronism", "detail": "a modern airplane in the sky"},
        ]
    )
    assert "airplane" not in note and "letters on the stele" not in note
    assert "worn beyond reading" in note
    assert "handmade" in note
    assert qc.corrective_note([{"kind": "style", "detail": "photo"}]) == ""


def test_each_attempt_shifts_the_render_seed():
    seeds = {qc.shot_seed(7, attempt) for attempt in range(4)}
    assert len(seeds) == 4
    assert qc.shot_seed(7, 0) == 7, "attempt zero must reproduce the original seed"


def test_the_narration_line_leads_the_mismatch_judgment():
    """the Ancient shipped frames that matched their scenes but not the
    words spoken over them — when a line exists, it is judged first."""
    _, user = qc.check_prompt(
        "Wide shot: the valley", "a river-valley world",
        line="Sixteen of the dead were carried to the river.",
    )
    assert "Sixteen of the dead" in user
    assert user.index("narration") < user.index("intended scene")
    _, bare = qc.check_prompt("Wide shot: the valley", "a river-valley world")
    assert "narration" not in bare
