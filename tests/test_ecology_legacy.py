"""Fixed pre-ecology facts preserve the behavior of worlds with ecology off."""
from dataclasses import replace
import hashlib
import json
from pathlib import Path

from mores import checkpoint
from mores.engine import Simulation
from mores.narrative import NarrativeTracker
from .conftest import tiny_config

FIXTURE = Path(__file__).parent / 'fixtures/pre-ecology.json'


def legacy_facts(kind, fields=None):
    cfg = tiny_config(3, 4)
    cfg = replace(cfg, terrain=replace(cfg.terrain, generator=kind),
                  weather=replace(cfg.weather, enabled=True, regional=kind == 'elevation'))
    sim, tracker = Simulation(cfg), NarrativeTracker(cfg)
    tracker.initial(sim)
    for _ in range(40):
        tracker.observe(sim, sim.step())
    fields = fields or {'tracker': sorted(set(vars(tracker)) - {'cfg', 'n'}), 'events': sorted(vars(sim.events))}
    values = {'population': sim.pop, 'settlements': sim.st, 'variants': sim.variants,
              'rng': sim.rng, 'disease_rng': sim._disease_rng,
              'tracker': {key: vars(tracker)[key] for key in fields['tracker']},
              'events': {key: vars(sim.events)[key] for key in fields['events']}}
    encoded = json.dumps(checkpoint.encode(values), sort_keys=True, separators=(',', ':'), allow_nan=False)
    return {'sha256': hashlib.sha256(encoded.encode()).hexdigest(), 'year': sim.year,
            'population': int(sim.pop.living().size), 'settlements': int(sim.st.living().size), 'fields': fields}


def test_disabled_ecology_retains_pre_change_world_and_random_streams():
    expected = json.loads(FIXTURE.read_text())
    for kind, baseline in expected.items():
        assert legacy_facts(kind, baseline['fields']) == baseline
