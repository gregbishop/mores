"""Regional weather keeps its location and climate evidence in the chronicle."""

import pytest

from mores.engine import Simulation, YearEvents
from mores.narrative import (
    DROUGHT,
    DROUGHT_BROKE,
    FLOOD,
    WEATHER,
    NarrativeEvent,
    NarrativeTracker,
    narrate,
)

from .conftest import tiny_config


@pytest.mark.parametrize(
    ("kind", "extra"),
    [(DROUGHT, {}), (DROUGHT_BROKE, {"years": 9}), (FLOOD, {"killed": 4})],
)
def test_regional_events_keep_settlement_and_complete_weather_evidence(kind, extra):
    sim = Simulation(tiny_config(3, 3))
    tracker = NarrativeTracker(sim.cfg)
    tracker.initial(sim)
    sim.year = 10
    conditions = {
        "year": 10,
        "model": "regional",
        "temperature_index": 0.6,
        "precipitation_index": 0.2,
        "moisture": 0.3,
        "water_balance_index": -0.7,
        "flood_index": 0.1,
        "capacity_multiplier": 0.65,
        "riverine": True,
        "seasons": [{"season": season, "temperature_index": 0.6} for season in range(4)],
    }
    episode = {
        "type": kind,
        "year": 10,
        "settlement": 1,
        "region_id": 7,
        "index": -0.7,
        "weather": conditions,
        **extra,
    }
    events = YearEvents(year=10, weather=[episode])

    recorded = next(event for event in tracker.observe(sim, events) if event.type == kind)

    assert recorded.trigger == WEATHER
    assert recorded.settlement == 1
    assert recorded.participants == (1,)
    assert recorded.detail == {
        "region_id": 7,
        "index": -0.7,
        "weather": conditions,
        **extra,
    }


@pytest.mark.parametrize(
    ("kind", "detail", "expected"),
    [
        (
            DROUGHT,
            {"index": -0.7},
            "Year 10: The rains failed, and a drought settled over the land.",
        ),
        (
            DROUGHT_BROKE,
            {"index": -0.2, "years": 9},
            "Year 10: The drought broke after 9 years, and the land remembered how to be green.",
        ),
    ],
)
def test_legacy_global_droughts_keep_global_scope_and_wording(kind, detail, expected):
    sim = Simulation(tiny_config(3, 3))
    tracker = NarrativeTracker(sim.cfg)
    tracker.initial(sim)
    sim.year = 10
    events = YearEvents(year=10, weather=[{"type": kind, "year": 10, **detail}])

    recorded = next(event for event in tracker.observe(sim, events) if event.type == kind)

    assert recorded.settlement is None
    assert recorded.participants == ()
    assert recorded.detail == detail
    assert narrate(recorded) == expected


@pytest.mark.parametrize("kind", [DROUGHT, DROUGHT_BROKE])
def test_regional_drought_sentences_name_only_the_affected_settlement(kind):
    event = NarrativeEvent(year=10, type=kind, settlement=1, detail={"years": 9})

    sentence = narrate(event)

    assert "settlement 1" in sentence
    assert "the land" not in sentence
    if kind == DROUGHT_BROKE:
        assert "after 9 years" in sentence


def test_regional_flood_keeps_existing_local_sentence():
    event = NarrativeEvent(
        year=10,
        type=FLOOD,
        settlement=1,
        detail={"killed": 4, "region_id": 7, "weather": {"flood_index": 0.9}},
    )

    assert narrate(event) == "Year 10: The river rose over its banks at settlement 1, taking 4 people with it."
