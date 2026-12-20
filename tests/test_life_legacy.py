"""Freeze the shipped community-enabled world before adding personal lives."""
from dataclasses import replace
import hashlib
import json
from pathlib import Path

from mores import checkpoint, community, ecology
from mores.engine import Simulation
from mores.narrative import NarrativeTracker
from .conftest import assert_legacy_facts, tiny_config

FIXTURE = Path(__file__).parent / 'fixtures/living-cultures-v1.json'


def facts(fields=None):
    cfg = tiny_config(3, 4)
    cfg = replace(cfg, community=replace(cfg.community, enabled=True),
        ecology=replace(cfg.ecology, enabled=True, grid_side=16, society_enabled=True, biodiversity_enabled=True),
        trade=replace(cfg.trade, enabled=True), terrain=replace(cfg.terrain, generator='elevation'),
        weather=replace(cfg.weather, enabled=True, regional=True))
    sim, tracker = Simulation(cfg), NarrativeTracker(cfg)
    tracker.initial(sim)
    for _ in range(40):
        tracker.observe(sim, sim.step())
    fields = fields or {'events': sorted(vars(sim.events)),
                       'tracker': sorted(set(vars(tracker)) - {'cfg', 'n'})}
    record = {'population': sim.pop, 'settlements': sim.st, 'variants': sim.variants,
        'community': community.payload(sim), 'ecology': ecology.payload(sim),
        'rng': sim.rng, 'disease_rng': sim._disease_rng,
        'tracker': {key: vars(tracker)[key] for key in fields['tracker']},
        'events': {key: vars(sim.events)[key] for key in fields['events']}}
    raw = json.dumps(checkpoint.encode(record), sort_keys=True, separators=(',', ':'), allow_nan=False)
    return {'sha256': hashlib.sha256(raw.encode()).hexdigest(), 'record': json.loads(raw), 'fields': fields,
            'population': int(sim.pop.living().size), 'settlements': int(sim.st.living().size)}


def test_shipped_cultures_remain_exact_with_personal_lives_disabled():
    expected = json.loads(FIXTURE.read_text())
    assert_legacy_facts(facts(expected['fields']), expected)
