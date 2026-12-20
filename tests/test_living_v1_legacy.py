"""Freeze the shipped ecology model before adding societies and biodiversity."""
from dataclasses import replace
import hashlib
import json
from pathlib import Path

from mores import checkpoint, ecology
from mores.engine import Simulation
from mores.narrative import NarrativeTracker
from .conftest import assert_legacy_facts, tiny_config

FIXTURE = Path(__file__).parent / 'fixtures/living-v1.json'


def facts(fields=None):
    cfg = tiny_config(3, 4)
    cfg = replace(cfg, ecology=replace(cfg.ecology, enabled=True, grid_side=16),
                  terrain=replace(cfg.terrain, generator='elevation'),
                  weather=replace(cfg.weather, enabled=True, regional=True))
    sim, tracker = Simulation(cfg), NarrativeTracker(cfg)
    tracker.initial(sim)
    for _ in range(40):
        tracker.observe(sim, sim.step())
    fields = fields or {'events': sorted(vars(sim.events)), 'tracker': sorted(set(vars(tracker)) - {'cfg', 'n'})}
    record = {'population': sim.pop, 'settlements': sim.st, 'variants': sim.variants,
              'ecology': ecology.payload(sim), 'rng': sim.rng, 'disease_rng': sim._disease_rng,
              'tracker': {key: vars(tracker)[key] for key in fields['tracker']},
              'events': {key: vars(sim.events)[key] for key in fields['events']}}
    raw = json.dumps(checkpoint.encode(record), sort_keys=True, separators=(',', ':'), allow_nan=False)
    return {'sha256': hashlib.sha256(raw.encode()).hexdigest(), 'record': json.loads(raw), 'fields': fields,
            'population': int(sim.pop.living().size), 'settlements': int(sim.st.living().size)}


def test_shipped_living_v1_remains_exact_with_new_mechanisms_disabled():
    expected = json.loads(FIXTURE.read_text())
    assert_legacy_facts(facts(expected['fields']), {k: v for k, v in expected.items() if k != 'pre_society'})


def test_legacy_reference_accepts_only_floating_point_roundoff():
    """Preserve exact discrete state while allowing portable NumPy roundoff."""
    import copy
    import numpy as np
    from .conftest import assert_legacy_facts

    record = {'scalar': 2., 'array': checkpoint.encode(np.array([1., 2.])),
              'integer': checkpoint.encode(np.array([2], dtype=np.int64)),
              'rng': {'state': 12345}, 'label': 'recorded'}
    raw = json.dumps(record, sort_keys=True, separators=(',', ':'), allow_nan=False)
    baseline = {'record': record, 'sha256': hashlib.sha256(raw.encode()).hexdigest()}
    actual = copy.deepcopy(baseline)
    actual['record']['scalar'] += 1e-14
    actual['record']['array'] = checkpoint.encode(np.array([1. + 1e-14, 2.]))
    assert_legacy_facts(actual, baseline)


def test_legacy_reference_rejects_changed_state():
    import copy
    import numpy as np
    import pytest
    from .conftest import assert_legacy_facts

    record = {'scalar': 2., 'array': checkpoint.encode(np.array([1., 2.])),
              'integer': checkpoint.encode(np.array([2], dtype=np.int64)),
              'rng': {'state': 12345}, 'label': 'recorded'}
    raw = json.dumps(record, sort_keys=True, separators=(',', ':'), allow_nan=False)
    baseline = {'record': record, 'sha256': hashlib.sha256(raw.encode()).hexdigest()}
    changes = {'scalar': 2. + 1e-8, 'array': checkpoint.encode(np.array([1. + 1e-8, 2.])),
               'integer': checkpoint.encode(np.array([3], dtype=np.int64)),
               'rng': {'state': 12346}, 'label': 'changed'}
    for name, changed in changes.items():
        actual = copy.deepcopy(baseline)
        actual['record'][name] = changed
        with pytest.raises(AssertionError):
            assert_legacy_facts(actual, baseline)
    for mutate in (lambda value: value.pop('label'),
                   lambda value: value.update(array=checkpoint.encode(np.array([[1., 2.]])))):
        actual = copy.deepcopy(baseline)
        mutate(actual['record'])
        with pytest.raises(AssertionError):
            assert_legacy_facts(actual, baseline)
    altered_baseline = copy.deepcopy(baseline)
    altered_baseline['record']['scalar'] += 1e-14
    with pytest.raises(AssertionError, match='reference hash'):
        assert_legacy_facts(altered_baseline, altered_baseline)
