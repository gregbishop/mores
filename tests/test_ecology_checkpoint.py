"""Living stocks survive saves; old worlds retain their original behavior."""
from dataclasses import replace
import gzip
import hashlib
import json

import pytest

from mores import checkpoint, config
from mores.engine import Simulation
from mores.narrative import NarrativeTracker
from .conftest import tiny_config


def ecological_config():
    cfg = tiny_config(3, 3)
    return replace(cfg, ecology=config.EcologyCfg(enabled=True, grid_side=8),
                   terrain=replace(cfg.terrain, generator='elevation'))


def rewrite_checkpoint(sim, edit):
    envelope = json.loads(gzip.decompress(checkpoint.dumps(sim)))
    body = json.loads(envelope['body'])
    edit(body)
    raw = json.dumps(body, separators=(',', ':')).encode()
    return gzip.compress(json.dumps({'sha256': hashlib.sha256(raw).hexdigest(), 'body': raw.decode()}).encode())


def test_legacy_checkpoint_with_no_ecology_fields_stays_disabled():
    sim = Simulation(tiny_config(3, 3))
    sim.run(4)
    def legacy(body):
        body['config'] = {k: v for k, v in body['config'].items() if not k.startswith('ecology.')}
        body['state']['items'] = [pair for pair in body['state']['items'] if pair[0] != 'ecology']
        for key, value in body['state']['items']:
            if key == 'events':
                value['values']['items'] = [pair for pair in value['values']['items'] if pair[0] != 'ecology']
    resumed, _, _ = checkpoint.loads(rewrite_checkpoint(sim, legacy))
    assert resumed.cfg.ecology.enabled is False
    assert resumed.ecology is None and resumed.events.ecology == []
    for _ in range(8):
        assert checkpoint.encode(sim.step()) == checkpoint.encode(resumed.step())
    assert sim.rng.bit_generator.state == resumed.rng.bit_generator.state


def test_enabled_checkpoint_resumes_stocks_narrator_and_human_rng_exactly():
    sim = Simulation(ecological_config())
    tracker = NarrativeTracker(sim.cfg)
    tracker.initial(sim)
    for _ in range(7):
        tracker.observe(sim, sim.step())
    resumed, restored, _ = checkpoint.loads(checkpoint.dumps(sim, narrator=tracker))
    for _ in range(12):
        before, after = sim.step(), resumed.step()
        assert checkpoint.encode(before) == checkpoint.encode(after)
        assert checkpoint.encode(tracker.observe(sim, before)) == checkpoint.encode(restored.observe(resumed, after))
    assert checkpoint.encode(sim.ecology) == checkpoint.encode(resumed.ecology)
    assert sim.rng.bit_generator.state == resumed.rng.bit_generator.state


def test_enabled_checkpoint_cannot_silently_replace_missing_state():
    sim = Simulation(ecological_config())
    def remove(body):
        body['state']['items'] = [pair for pair in body['state']['items'] if pair[0] != 'ecology']
    with pytest.raises(checkpoint.CheckpointError, match='ecology'):
        checkpoint.loads(rewrite_checkpoint(sim, remove))


@pytest.mark.parametrize('damage', ['negative', 'wrong_shape', 'year', 'extra_layer',
                                    'missing_baseline', 'negative_baseline', 'missing_food',
                                    'string_food', 'integer_stock', 'wrong_config_grid'])
def test_malformed_ecological_state_is_rejected(damage):
    sim = Simulation(ecological_config())
    if damage == 'negative':
        sim.ecology.layers['trees'][0] = -1
    elif damage == 'wrong_shape':
        sim.ecology.layers['trees'] = sim.ecology.layers['trees'][:-1]
    elif damage == 'year':
        sim.ecology.year += 1
    elif damage == 'extra_layer':
        sim.ecology.layers['invented'] = sim.ecology.layers['trees'].copy()
    elif damage == 'missing_baseline':
        sim.ecology.baselines.pop(0)
    elif damage == 'negative_baseline':
        sim.ecology.baselines[0]['woodland'] = -1
    elif damage == 'missing_food':
        sim.ecology.settlements[0].pop('food_reserves')
    elif damage == 'string_food':
        sim.ecology.settlements[0]['food_reserves'] = 'invalid'
    elif damage == 'integer_stock':
        sim.ecology.layers['trees'] = sim.ecology.layers['trees'].astype(int)
    else:
        sim.cfg = replace(sim.cfg, ecology=replace(sim.cfg.ecology, grid_side=16))
    with pytest.raises(checkpoint.CheckpointError):
        checkpoint.loads(checkpoint.dumps(sim))


def test_enabling_ecology_on_a_branch_starts_at_its_saved_year():
    sim = Simulation(tiny_config(3, 3))
    sim.run(9)
    changed = replace(sim.cfg, ecology=config.EcologyCfg(enabled=True, grid_side=8))
    resumed, _, _ = checkpoint.loads(checkpoint.dumps(sim), config_override=changed)
    assert resumed.ecology.year == resumed.year == 9
    assert resumed.rng.bit_generator.state == sim.rng.bit_generator.state
    disabled = replace(changed, ecology=replace(changed.ecology, enabled=False))
    stopped, _, _ = checkpoint.loads(checkpoint.dumps(resumed), config_override=disabled)
    assert stopped.ecology is None


def test_a_continuation_cannot_resample_its_ecology_grid():
    sim = Simulation(ecological_config())
    changed = replace(sim.cfg, ecology=replace(sim.cfg.ecology, grid_side=16))
    with pytest.raises(checkpoint.CheckpointError, match='grid'):
        checkpoint.loads(checkpoint.dumps(sim), config_override=changed)


def test_live_snapshots_and_frames_expose_recorded_ecological_state():
    from mores import ecology, state
    sim = Simulation(ecological_config())
    events = sim.step()
    snap, frame = state.snapshot(sim), state.frame(sim, events)
    assert snap['ecology'] == frame['ecology'] == ecology.payload(sim)
    assert frame['events']['ecology'] == events.ecology
    for settlement in snap['settlements']:
        assert settlement['ecology'] == ecology.settlement_details(sim, settlement['id'])
    disabled = Simulation(tiny_config(3, 3))
    assert 'ecology' not in state.snapshot(disabled)


def test_keep_verification_checks_living_stocks_even_when_humans_match():
    from mores.workshop_history import assert_equivalent, HistoryError
    sim = Simulation(ecological_config())
    tracker = NarrativeTracker(sim.cfg)
    tracker.initial(sim)
    tracker.observe(sim, sim.step())
    actual, restored, _ = checkpoint.loads(checkpoint.dumps(sim, narrator=tracker))
    assert_equivalent(actual, restored, sim, tracker)
    actual.ecology.layers['trees'] *= .5
    with pytest.raises(HistoryError, match='ecology.layers.trees'):
        assert_equivalent(actual, restored, sim, tracker)
