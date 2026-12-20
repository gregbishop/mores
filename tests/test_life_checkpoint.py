"""The new lives round-trip and cannot be silently reconstructed from bad saves."""
from dataclasses import replace
import pytest

from mores import checkpoint, life, state
from mores.engine import Simulation
from mores.narrative import NarrativeTracker
from mores.workshop_history import assert_equivalent
from .conftest import tiny_config
from .test_ecology_checkpoint import rewrite_checkpoint


def life_config(ecology=True):
    cfg=tiny_config(3,4)
    return replace(cfg, life=replace(cfg.life, enabled=True), community=replace(cfg.community, enabled=True),
        ecology=replace(cfg.ecology, enabled=ecology, grid_side=8, society_enabled=ecology),
        terrain=replace(cfg.terrain, generator='elevation'))


@pytest.mark.parametrize('ecology', [False,True])
def test_lives_resume_exactly_with_narration_and_optional_landscape(ecology):
    sim=Simulation(life_config(ecology)); tracker=NarrativeTracker(sim.cfg)
    tracker.initial(sim)
    assert sim.life is not None
    for _ in range(8): tracker.observe(sim,sim.step())
    resumed,narrator,_=checkpoint.loads(checkpoint.dumps(sim,narrator=tracker))
    for _ in range(8):
        expected,actual=sim.step(),resumed.step()
        assert checkpoint.encode(expected)==checkpoint.encode(actual)
        assert checkpoint.encode(tracker.observe(sim,expected))==checkpoint.encode(narrator.observe(resumed,actual))
    assert_equivalent(resumed,narrator,sim,tracker)
    assert state.snapshot(sim)['life']==life.payload(sim)


def test_missing_enabled_life_state_is_rejected_before_a_disabling_branch():
    sim=Simulation(life_config(False))
    def remove(body):
        body['state']['items']=[pair for pair in body['state']['items'] if pair[0]!='life']
    saved=rewrite_checkpoint(sim,remove)
    with pytest.raises(checkpoint.CheckpointError,match='life'):
        checkpoint.loads(saved,config_override=replace(sim.cfg,life=replace(sim.cfg.life,enabled=False)))


def test_old_checkpoint_without_life_stays_exact_and_explicit_branch_starts_now():
    sim=Simulation(tiny_config(3));sim.run(5)
    def old(body):
        body['config']={k:v for k,v in body['config'].items() if not k.startswith('life.')}
        body['state']['items']=[pair for pair in body['state']['items'] if pair[0]!='life']
    saved=rewrite_checkpoint(sim,old)
    restored,_,_=checkpoint.loads(saved)
    assert restored.life is None
    active,_,_=checkpoint.loads(saved,config_override=replace(sim.cfg,life=replace(sim.cfg.life,enabled=True)))
    assert active.year==active.life['year']==5
    assert active.rng.bit_generator.state==sim.rng.bit_generator.state
    life.validate(active)


@pytest.mark.parametrize('feature', life.FEATURES)
def test_features_toggle_independently_on_a_recorded_branch(feature):
    sim=Simulation(life_config(True)); sim.run(4)
    cfg=replace(sim.cfg,life=replace(sim.cfg.life,**{feature+'_enabled':False}))
    off,_,_=checkpoint.loads(checkpoint.dumps(sim),config_override=cfg)
    life.validate(off); off.step(); life.validate(off)
    resumed,_,_=checkpoint.loads(checkpoint.dumps(off),config_override=sim.cfg)
    life.validate(resumed); resumed.step(); life.validate(resumed)
    assert life.payload(resumed)['features'][feature]
