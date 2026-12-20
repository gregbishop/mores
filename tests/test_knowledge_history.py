from dataclasses import replace

import pytest

from mores import checkpoint, life
from mores.engine import Simulation
from mores.narrative import NarrativeTracker
from mores.workshop_history import assert_equivalent
from .test_relationship_history import config


def knowledge_config():
    cfg=config()
    return replace(cfg,life=replace(cfg.life,knowledge_enabled=True,knowledge_sharing=1.))


def test_knowledge_survives_narration_and_exact_resume():
    sim=Simulation(knowledge_config());tracker=NarrativeTracker(sim.cfg);tracker.initial(sim)
    for _ in range(20):
        tracker.observe(sim,sim.step());life.validate(sim)
    other,narrator,_=checkpoint.loads(checkpoint.dumps(sim,narrator=tracker))
    for _ in range(20):
        tracker.observe(sim,sim.step());narrator.observe(other,other.step())
        life.validate(sim);life.validate(other)
    assert_equivalent(other,narrator,sim,tracker)


def test_old_checkpoint_begins_with_no_retroactive_knowledge():
    sim=Simulation(config());sim.run(6)
    active,_,_=checkpoint.loads(checkpoint.dumps(sim),config_override=knowledge_config())
    assert active.life['knowledge']['activated_at']==6
    assert not active.life['knowledge']['beliefs']
    active.run(3);life.validate(active)
    del active.life['knowledge']
    with pytest.raises(checkpoint.CheckpointError):
        checkpoint.loads(checkpoint.dumps(active),config_override=config())


def test_zero_information_influence_preserves_population_and_rng():
    cfg=knowledge_config();cfg=replace(cfg,life=replace(cfg.life,knowledge_influence=0.))
    observed=Simulation(cfg)
    ordinary=Simulation(replace(cfg,life=replace(cfg.life,knowledge_enabled=False)))
    for _ in range(40):
        observed.step();ordinary.step()
        assert checkpoint.encode(observed.pop)==checkpoint.encode(ordinary.pop)
        assert checkpoint.encode(observed.rng)==checkpoint.encode(ordinary.rng)
