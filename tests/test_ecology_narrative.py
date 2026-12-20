"""Ecological explanations preserve measured drivers and exact episode identity."""
from copy import deepcopy

import pytest

from mores.engine import Simulation
from mores.narrative import NarrativeTracker, narrate
from .conftest import tiny_config


def ecological_events(year=1, settlement=0):
    harvest_key = f"ecology:{year}:{settlement}:harvest_failure"
    return [
        {"year": year, "type": "harvest_failure", "settlement": settlement, "other": None,
         "detail": {"key": harvest_key, "before": 1.0, "after": .35,
                    "drivers": [{"kind": "rainfall", "label": "Growing-season rainfall", "value": .2, "unit": "index"},
                                {"kind": "crop_area", "label": "Planted area", "value": 25.0, "unit": "world square units"}],
                    "links": []}},
        {"year": year, "type": "food_shortage", "settlement": settlement, "other": None,
         "detail": {"key": f"ecology:{year}:{settlement}:food_shortage", "before": 1.0, "after": .6,
                    "drivers": [{"kind": "crop_deficit", "label": "Missing harvest", "value": 4.0, "unit": "food"}],
                    "links": [{"source_key": harvest_key, "relationship": "contributed_to", "mechanism": "crop_deficit"}]}}
    ]


def test_threshold_events_keep_canonical_evidence_and_use_normal_people_pipeline():
    sim = Simulation(tiny_config(3, 3))
    tracker = NarrativeTracker(sim.cfg)
    tracker.initial(sim)
    events = sim.step()
    events.ecology = ecological_events(sim.year)
    original = deepcopy(events.ecology)
    records = {event.type: event for event in tracker.observe(sim, events) if event.type in {e['type'] for e in original}}
    assert set(records) == {"harvest_failure", "food_shortage"}
    for source in original:
        event = records[source['type']]
        for key, value in source['detail'].items():
            assert event.detail[key] == value
        assert event.trigger == 'ecology'
        assert event.participants == (0,)
        assert event.principals and all(p['settlement'] == 0 for p in event.principals)
        assert event.detail['cause_basis'] == 'recorded_driver_presence'
    # Different units are not summed into invented effect percentages.
    assert records['harvest_failure'].causes == {'rainfall': .5, 'crop_area': .5}
    assert events.ecology == original


@pytest.mark.parametrize('kind,words', [
    ('harvest_failure', 'harvest'), ('harvest_recovered', 'harvest'),
    ('food_shortage', 'food'), ('food_recovered', 'food'),
    ('livestock_loss', 'livestock'), ('livestock_recovered', 'livestock'),
    ('woodland_depletion', 'woodland'), ('woodland_recovered', 'woodland'),
    ('wildlife_depletion', 'wildlife'), ('wildlife_recovered', 'wildlife'),
])
def test_ecological_narration_names_the_recorded_outcome(kind, words):
    line = narrate(dict(year=7, type=kind, settlement=2, trigger='ecology',
                       detail={'before': 1.0, 'after': .4, 'drivers': []}))
    assert 'Year 7:' in line and 'settlement 2' in line.lower()
    assert words in line.lower() and kind not in line


def test_missing_ecological_drivers_remain_explicitly_unknown():
    sim = Simulation(tiny_config(3, 3))
    tracker = NarrativeTracker(sim.cfg)
    events = sim.step()
    events.ecology = ecological_events(sim.year)[:1]
    events.ecology[0]['detail']['drivers'] = []
    record = next(e for e in tracker.observe(sim, events) if e.type == 'harvest_failure')
    assert record.causes == {}
    assert record.detail['cause_basis'] == 'unrecorded'
