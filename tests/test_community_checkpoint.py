"""Cultural state is optional for old saves and exact for enabled continuations."""
from dataclasses import replace

import pytest

from mores import checkpoint, community, state
from mores.engine import Simulation
from mores.narrative import NarrativeTracker
from mores.workshop_history import assert_equivalent
from .conftest import tiny_config
from .test_ecology_checkpoint import rewrite_checkpoint


def community_config(*, ecology=False):
    cfg = tiny_config(3, 4)
    return replace(cfg, community=replace(cfg.community, enabled=True),
        ecology=replace(cfg.ecology, enabled=ecology, grid_side=8,
                        society_enabled=ecology, biodiversity_enabled=ecology),
        terrain=replace(cfg.terrain, generator='elevation'))


def test_old_checkpoint_missing_community_fields_keeps_old_path():
    sim = Simulation(tiny_config(3))
    sim.run(3)
    def old(body):
        body['config'] = {key: value for key, value in body['config'].items() if not key.startswith('community.')}
        body['state']['items'] = [pair for pair in body['state']['items'] if pair[0] != 'community']
        for key, value in body['state']['items']:
            if key == 'events':
                value['values']['items'] = [pair for pair in value['values']['items'] if pair[0] != 'community']
    restored, _, _ = checkpoint.loads(rewrite_checkpoint(sim, old))
    assert restored.community is None and restored.events.community == []
    for _ in range(5):
        assert checkpoint.encode(sim.step()) == checkpoint.encode(restored.step())


@pytest.mark.parametrize('ecology', [False, True])
def test_community_resume_is_exact_including_narrator_and_sources(ecology):
    sim = Simulation(community_config(ecology=ecology))
    tracker = NarrativeTracker(sim.cfg)
    tracker.initial(sim)
    for _ in range(13):
        tracker.observe(sim, sim.step())
    resumed, narrator, _ = checkpoint.loads(checkpoint.dumps(sim, narrator=tracker))
    for _ in range(16):
        expected, actual = sim.step(), resumed.step()
        assert checkpoint.encode(expected) == checkpoint.encode(actual)
        assert checkpoint.encode(tracker.observe(sim, expected)) == checkpoint.encode(narrator.observe(resumed, actual))
    assert_equivalent(resumed, narrator, sim, tracker)
    assert state.snapshot(sim)['community'] == community.payload(sim)
    assert state.frame(sim, sim.events)['events']['community'] == sim.events.community


@pytest.mark.parametrize('damage', ['absent', 'sites', 'economy', 'year'])
def test_enabled_checkpoint_rejects_missing_or_malformed_community(damage):
    sim = Simulation(community_config())
    if damage == 'absent':
        def remove(body):
            body['state']['items'] = [pair for pair in body['state']['items'] if pair[0] != 'community']
        saved = rewrite_checkpoint(sim, remove)
    else:
        if damage == 'year': sim.community['year'] = 100
        else: sim.community.pop(damage)
        saved = checkpoint.dumps(sim)
    with pytest.raises(checkpoint.CheckpointError):
        checkpoint.loads(saved)


def test_explicit_branch_enable_starts_at_saved_year_without_invented_memories():
    sim = Simulation(tiny_config(3))
    sim.run(7)
    saved = checkpoint.dumps(sim)
    enabled = replace(sim.cfg, community=replace(sim.cfg.community, enabled=True))
    resumed, _, _ = checkpoint.loads(saved, config_override=enabled)
    assert resumed.year == resumed.community['year'] == 7
    assert all(not row['memories'] for row in resumed.community['settlements'].values())
    assert all(rite['source_key'] is None for row in resumed.community['settlements'].values() for rite in row['rituals'])
    assert resumed.rng.bit_generator.state == sim.rng.bit_generator.state
    assert checkpoint.dumps(sim) == saved
    disabled, _, _ = checkpoint.loads(checkpoint.dumps(resumed), config_override=sim.cfg)
    assert disabled.community is None
