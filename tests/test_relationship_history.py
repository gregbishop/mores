"""Relationship decisions survive narration, saving and an explicit branch."""
from dataclasses import replace

import pytest

from mores import checkpoint, life, relationships
from mores.engine import Simulation
from mores.narrative import NarrativeTracker
from mores.workshop_history import assert_equivalent
from .test_life_checkpoint import life_config


def config():
    cfg = life_config(True)
    return replace(cfg, life=replace(cfg.life, relationships_enabled=True,
                   relationship_formation=.8, relationship_romance_rate=1.))


def test_relationships_narrate_and_resume_exactly():
    sim = Simulation(config()); tracker = NarrativeTracker(sim.cfg)
    tracker.initial(sim)
    observed = []
    for _ in range(18):
        observed.extend(tracker.observe(sim, sim.step()))
        life.validate(sim)
    assert any(event.type == 'friendship_formed' for event in observed)
    resumed, narrator, _ = checkpoint.loads(checkpoint.dumps(sim, narrator=tracker))
    for _ in range(12):
        left, right = sim.step(), resumed.step()
        assert checkpoint.encode(left) == checkpoint.encode(right)
        assert checkpoint.encode(tracker.observe(sim, left)) == checkpoint.encode(narrator.observe(resumed, right))
        life.validate(resumed)
    assert_equivalent(resumed, narrator, sim, tracker)


def test_old_lives_only_begin_relationships_at_branch_year():
    sim = Simulation(life_config(True)); sim.run(6)
    active, _, _ = checkpoint.loads(checkpoint.dumps(sim), config_override=config())
    assert active.life['relationships']['activated_at'] == 6
    assert active.life['relationships']['ties'] == {}
    assert active.rng.bit_generator.state == sim.rng.bit_generator.state
    active.run(3); life.validate(active)
    off = replace(active.cfg, life=replace(active.cfg.life, relationships_enabled=False))
    disabled, _, _ = checkpoint.loads(checkpoint.dumps(active), config_override=off)
    assert 'relationships' not in disabled.life
    assert 'relationships' not in life.payload(disabled)['features']


def test_missing_relationships_rejected_even_when_branch_turns_them_off():
    sim = Simulation(config())
    del sim.life['relationships']
    off = replace(sim.cfg, life=replace(sim.cfg.life, relationships_enabled=False))
    with pytest.raises(checkpoint.CheckpointError, match='invalid checkpoint'):
        checkpoint.loads(checkpoint.dumps(sim), config_override=off)


def test_zero_influence_keeps_ordinary_population_and_random_stream():
    cfg=config(); cfg=replace(cfg,life=replace(cfg.life,relationship_influence=0.))
    active=Simulation(cfg)
    ordinary=Simulation(replace(cfg,life=replace(cfg.life,relationships_enabled=False)))
    for _ in range(25):
        active.step();ordinary.step()
        assert checkpoint.encode(active.pop)==checkpoint.encode(ordinary.pop)
        assert checkpoint.encode(active.rng)==checkpoint.encode(ordinary.rng)
