"""Optional society/biota state never silently regenerates a saved world."""
from dataclasses import replace

import pytest

from mores import checkpoint, state
from mores.engine import Simulation
from .test_ecology_checkpoint import ecological_config, rewrite_checkpoint


def enhanced_config():
    cfg = ecological_config()
    return replace(cfg, ecology=replace(cfg.ecology, society_enabled=True, biodiversity_enabled=True))


def test_legacy_living_checkpoint_defaults_new_features_off_without_changing_stocks():
    sim = Simulation(ecological_config())
    sim.run(3)
    def old(body):
        for name in ('society_enabled', 'biodiversity_enabled', 'food_conflict_pressure'):
            body['config'].pop('ecology.' + name, None)
        for key, value in body['state']['items']:
            if key == 'ecology':
                value['values']['items'] = [pair for pair in value['values']['items'] if pair[0] not in {'society', 'biodiversity'}]
            elif key == 'events':
                value['values']['items'] = [pair for pair in value['values']['items'] if pair[0] not in {'subsistence', 'biota'}]
    restored, _, _ = checkpoint.loads(rewrite_checkpoint(sim, old))
    assert restored.ecology.society is None and restored.ecology.biodiversity is None
    assert restored.events.subsistence == restored.events.biota == []
    for _ in range(5):
        assert checkpoint.encode(sim.step()) == checkpoint.encode(restored.step())
    assert checkpoint.encode(sim.ecology) == checkpoint.encode(restored.ecology)


@pytest.mark.parametrize('feature', ['society', 'biodiversity'])
def test_enabled_nested_feature_cannot_be_missing_from_checkpoint(feature):
    sim = Simulation(enhanced_config())
    def remove(body):
        for key, value in body['state']['items']:
            if key == 'ecology':
                value['values']['items'] = [pair for pair in value['values']['items'] if pair[0] != feature]
    with pytest.raises(checkpoint.CheckpointError):
        checkpoint.loads(rewrite_checkpoint(sim, remove))


def test_enhanced_checkpoint_resumes_exact_state_events_and_rng():
    sim = Simulation(enhanced_config())
    sim.run(4)
    restored, _, _ = checkpoint.loads(checkpoint.dumps(sim))
    for _ in range(8):
        assert checkpoint.encode(sim.step()) == checkpoint.encode(restored.step())
    assert checkpoint.encode(sim.ecology) == checkpoint.encode(restored.ecology)
    assert sim.rng.bit_generator.state == restored.rng.bit_generator.state
    frame = state.frame(sim, sim.events)
    assert frame['events']['subsistence'] == sim.events.subsistence
    assert frame['events']['biota'] == sim.events.biota


def test_explicit_branch_enables_nested_features_only_at_saved_year():
    sim = Simulation(ecological_config())
    sim.run(4)
    original = checkpoint.dumps(sim)
    cfg = replace(sim.cfg, ecology=replace(sim.cfg.ecology, society_enabled=True, biodiversity_enabled=True))
    child, _, _ = checkpoint.loads(original, config_override=cfg)
    assert child.ecology.society['year'] == child.ecology.biodiversity['year'] == 4
    assert sim.ecology.society is None and sim.ecology.biodiversity is None
    assert checkpoint.dumps(sim) == original
    stopped, _, _ = checkpoint.loads(checkpoint.dumps(child), config_override=sim.cfg)
    assert stopped.ecology.society is None and stopped.ecology.biodiversity is None
