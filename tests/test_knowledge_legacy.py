"""Freeze released relationships before adding personal knowledge."""
from dataclasses import replace
import hashlib
import json
from pathlib import Path

from mores import checkpoint, community, ecology, life
from mores.engine import Simulation
from mores.narrative import NarrativeTracker
from .conftest import assert_legacy_facts, tiny_config

FIXTURE = Path(__file__).parent / 'fixtures/personal-relationships-v1.json'


def facts():
    cfg = tiny_config(3, 4)
    cfg = replace(cfg, life=replace(cfg.life, enabled=True, relationships_enabled=True),
        community=replace(cfg.community, enabled=True),
        ecology=replace(cfg.ecology, enabled=True, grid_side=16, society_enabled=True, biodiversity_enabled=True),
        trade=replace(cfg.trade, enabled=True), terrain=replace(cfg.terrain, generator='elevation'),
        weather=replace(cfg.weather, enabled=True, regional=True))
    sim, tracker = Simulation(cfg), NarrativeTracker(cfg)
    tracker.initial(sim)
    for _ in range(40):
        tracker.observe(sim, sim.step())
    record = {'population': sim.pop, 'settlements': sim.st, 'variants': sim.variants,
        'community': community.payload(sim), 'ecology': ecology.payload(sim),
        'life': life.payload(sim), 'life_state': sim.life,
        'rng': sim.rng, 'disease_rng': sim._disease_rng,
        'tracker': {key: value for key, value in vars(tracker).items() if key not in {'cfg', 'n'}},
        'events': vars(sim.events)}
    raw = json.dumps(checkpoint.encode(record), sort_keys=True, separators=(',', ':'), allow_nan=False)
    return {'sha256': hashlib.sha256(raw.encode()).hexdigest(), 'record': json.loads(raw),
            'population': int(sim.pop.living().size), 'settlements': int(sim.st.living().size)}


def test_shipped_relationships_remain_exact_with_knowledge_disabled():
    assert_legacy_facts(facts(), json.loads(FIXTURE.read_text()))
