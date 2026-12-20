"""the emitted state describes the world, not the drawing."""

from __future__ import annotations

import json

from mores.engine import Simulation
from mores.state import snapshot

from .conftest import tiny_config

VIEW_WORDS = {
    "color",
    "colour",
    "rgb",
    "hue",
    "px",
    "pixel",
    "radius_px",
    "palette",
    "zoom",
    "camera",
    "sprite",
    "canvas",
    "opacity",
    "stroke",
    "fill",
}


def _keys(obj, out=None):
    out = set() if out is None else out
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.add(k)
            _keys(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _keys(v, out)
    return out


def test_snapshot_contains_no_view_specific_fields():
    sim = Simulation(tiny_config(5, 6, 7))
    sim.run(120)
    keys = _keys(snapshot(sim))
    assert not (keys & VIEW_WORDS), sorted(keys & VIEW_WORDS)


def test_snapshot_carries_the_trait_schema_so_clients_need_no_prior_knowledge():
    sim = Simulation(tiny_config(5, 6, 7))
    sim.run(20)
    snap = snapshot(sim)
    dims = snap["schema"]["dimensions"]
    assert [len(d["values"]) for d in dims] == [5, 6, 7]
    assert snap["settlements"], "no settlements to check"
    for s in snap["settlements"]:
        assert len(s["traits"]) == len(dims)
        for value, dim in zip(s["traits"], dims):
            assert 0 <= value < len(dim["values"])


def test_snapshot_is_json_serialisable():
    sim = Simulation(tiny_config(4, 4, 4, 4))
    sim.run(50)
    text = json.dumps(snapshot(sim))
    assert json.loads(text)["year"] == sim.year


def test_snapshot_shows_the_age_earned_by_the_least_advanced_dominant_craft():
    from mores.config import EraCfg
    from .test_advancement import crafted_sim, raise_dominant_tier

    sim = crafted_sim(eras=(EraCfg("mudbrick age", "mudbrick"), EraCfg("age of kilns", "kilns")))
    tool = raise_dominant_tier(sim, settlement=0, dimension=0, tier=3)
    boat = raise_dominant_tier(sim, settlement=0, dimension=1, tier=1)
    sim._refresh_eras()
    snap = json.loads(json.dumps(snapshot(sim)))
    settlement = next(s for s in snap["settlements"] if s["id"] == 0)

    assert settlement["era"] == {
        "tier": 1,
        "name": "age of kilns",
        "crafts": [
            {"dimension": "toolcraft", "variant": tool, "tier": 3},
            {"dimension": "watercraft", "variant": boat, "tier": 1},
        ],
    }
    assert next(s for s in snap["settlements"] if s["id"] == 1)["era"]["name"] == "mudbrick age"


def test_snapshots_do_not_assign_an_age_when_advancement_is_disabled():
    from .test_advancement import crafted_sim

    assert all(s.get("era") is None for s in snapshot(crafted_sim(enabled=False))["settlements"])


def test_frames_explain_both_era_advancement_and_loss_without_changing_events():
    from copy import deepcopy
    from mores.config import EraCfg
    from mores.engine import YearEvents
    from mores.state import frame
    from .test_advancement import crafted_sim, raise_dominant_tier

    sim = crafted_sim(eras=(EraCfg("mudbrick age", "mudbrick"), EraCfg("age of kilns", "kilns")))
    sim._refresh_eras()
    sim.year = 12
    sim.events = YearEvents(year=12)
    for dimension in (0, 1):
        raise_dominant_tier(sim, settlement=0, dimension=dimension, tier=1)
    sim._refresh_eras()
    original = deepcopy(sim.events.eras)
    changes = frame(sim, sim.events)["events"]["eras"]
    assert changes[0]["year"] == 12
    assert (changes[0]["from_name"], changes[0]["to_name"]) == ("mudbrick age", "age of kilns")
    assert sim.events.eras == original

    sim.year = 24
    sim.events = YearEvents(year=24)
    raise_dominant_tier(sim, settlement=0, dimension=1, tier=0)
    sim._refresh_eras()
    loss = frame(sim, sim.events)["events"]["eras"][0]
    assert (loss["year"], loss["from"], loss["to"]) == (24, 1, 0)
    assert loss["to_name"] == "mudbrick age"
    assert loss["dimension"] == "watercraft"
