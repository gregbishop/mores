"""phase 8 — monuments and ruins, the pure derivation.

no database: the derivation runs over plain event dicts, exactly the shape
the renderer feeds it. the db leg rides test_render.py's gated harness.
"""

from __future__ import annotations

import pytest

from mores import monuments
from mores.config import MonumentsCfg
from mores.render import _monument_line

CFG = MonumentsCfg()


def event(year, type_, settlement, other=None, **detail):
    return {
        "year": year,
        "type": type_,
        "settlement": settlement,
        "other": other,
        "detail": detail,
    }


def test_the_chronicle_leaves_the_roadmaps_things_standing():
    stands = monuments.derive(
        [
            event(0, "settlement_founded", 0, world_start=True, party=40),
            event(150, "settlement_founded", 1, other=0, party=20),
            event(200, "settlement_conquered", 0, other=9, killed=20),
            event(300, "flood", 1, killed=3),
            event(400, "settlement_seceded", 5, other=0, party=14),
        ],
        CFG,
    )
    kinds = {sid: [m["kind"] for m in ms] for sid, ms in stands.items()}
    assert kinds[0] == ["founding_shrine", "mass_grave", "parting_stone"]
    assert kinds[1] == ["founding_shrine", "high_water_mark"]
    assert kinds[9] == ["victory_stone"]
    assert kinds[5] == ["founding_shrine"]
    grave = stands[0][1]
    assert grave["killed"] == 20 and grave["victor"] == 9
    assert stands[9][0]["over"] == 0
    assert stands[5][0]["seceded"] is True


def test_a_light_conquest_raises_a_stone_but_digs_no_grave():
    stands = monuments.derive(
        [event(200, "settlement_conquered", 0, other=9, killed=CFG.mass_grave_killed - 1)],
        CFG,
    )
    assert [m["kind"] for m in stands.get(0, [])] == []
    assert [m["kind"] for m in stands[9]] == ["victory_stone"]


def test_civil_war_marks_both_sides():
    stands = monuments.derive(
        [event(600, "civil_war", 7, other=2, party=11, killed=14)],
        CFG,
    )
    parting = stands[2][0]
    assert parting["kind"] == "parting_stone" and parting["civil_war"] is True
    assert stands[7][0]["kind"] == "founding_shrine"


def test_crowded_victory_stones_collapse_into_one_entry():
    stones = [
        event(y, "settlement_conquered", loser, other=3, killed=0)
        for y, loser in ((100, 0), (200, 1), (300, 0), (400, 2), (500, 1))
    ]
    stands = monuments.derive(stones, CFG)
    shown, elided = monuments.summarize(stands[3], cap=8)
    assert elided == 0
    grouped = [m for m in shown if m["kind"] == "victory_stones"]
    assert len(grouped) == 1
    assert grouped[0]["count"] == 5
    assert grouped[0]["first"]["year"] == 100 and grouped[0]["latest"]["year"] == 500


def test_the_display_cap_counts_what_it_cannot_show():
    ms = [{"kind": "high_water_mark", "year": y, "killed": 0} for y in range(10)]
    shown, elided = monuments.summarize(ms, cap=4)
    assert len(shown) == 4 and elided == 6
    assert [m["year"] for m in shown] == [6, 7, 8, 9], "the recent ones stand"


def test_ruins_are_visible_only_within_sight():
    settlements = {
        0: {"x": 0.0, "y": 0.0, "extinct": None},
        1: {"x": 5.0, "y": 0.0, "extinct": 320},
        2: {"x": 50.0, "y": 50.0, "extinct": 400},
        3: {"x": 49.0, "y": 50.0, "extinct": None},
    }
    ruins = monuments.ruins_near(settlements, radius=12.0)
    assert [r["settlement"] for r in ruins[0]] == [1]
    assert ruins[0][0]["extinct"] == 320
    assert [r["settlement"] for r in ruins[3]] == [2]
    # the dead see nothing
    assert 1 not in ruins and 2 not in ruins


@pytest.mark.parametrize(
    "entry, fragment",
    [
        ({"kind": "founding_shrine", "year": 0, "world_start": True}, "first hearth"),
        ({"kind": "founding_shrine", "year": 150, "parent": 4}, "facing back toward"),
        ({"kind": "victory_stone", "year": 200, "over": 9, "killed": 5}, "5 fell"),
        ({"kind": "mass_grave", "year": 200, "killed": 20, "victor": 9}, "20 dead"),
        ({"kind": "high_water_mark", "year": 300, "killed": 3}, "river took 3"),
        (
            {"kind": "parting_stone", "year": 400, "seceded": 5, "civil_war": False},
            "walking-out",
        ),
        (
            {"kind": "parting_stone", "year": 400, "seceded": 5, "civil_war": True},
            "civil war",
        ),
    ],
)
def test_every_monument_reads_as_a_sentence(entry, fragment):
    line = _monument_line(entry, who=lambda sid: f"settlement {sid}")
    assert fragment in line
