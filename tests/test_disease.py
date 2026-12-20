from dataclasses import replace
import numpy as np
from mores.config import DiseaseCfg
from mores.engine import Simulation
from mores.checkpoint import dumps, loads
from .conftest import tiny_config


def quiet(**options):
    cfg=tiny_config(3,3)
    return replace(cfg, disease=DiseaseCfg(enabled=True, initial_cases=0, spillover_rate=0, **options),
                   population=replace(cfg.population, birth_rate=0,death_rate_base=0,death_rate_old=0,infant_mortality=0,crowding_mortality=0),
                   migration=replace(cfg.migration,rate=0),war=replace(cfg.war,rate=0))


def test_isolation_blocks_infection_and_new_cases_wait_until_next_year():
    sim=Simulation(quiet(transmission=100,foreign_transmission=0,duration=3))
    patient=int(sim.pop.living()[0]);home=int(sim.pop.settlement[patient])
    sim._infections[patient]=3
    sim.step()
    assert len(sim._infections)>1
    assert all(sim.pop.settlement[i]==home for i in sim._infections)
    assert sim.events.disease[0]['type']=='outbreak'


def test_fatal_cases_are_recorded_as_deaths_and_recoveries_confer_immunity():
    for mortality in (0,1):
        sim=Simulation(quiet(transmission=0,foreign_transmission=0,duration=1,mortality=mortality,immunity_years=10))
        patient=int(sim.pop.living()[0]);sim._infections[patient]=1
        sim.step()
        assert patient not in sim._infections
        assert bool(sim.pop.alive[patient]) is (mortality==0)
        assert sim.events.deaths==mortality
        if not mortality: assert sim._immunity[patient]==11


def test_checkpoint_preserves_infections_immunity_and_disease_rng():
    sim=Simulation(quiet(transmission=3,foreign_transmission=1))
    sim._infections[0]=4;sim.step()
    resumed,_,_=loads(dumps(sim));sim.run(20);resumed.run(20)
    assert sim._infections==resumed._infections
    assert sim._immunity==resumed._immunity
    assert np.array_equal(sim.pop.alive,resumed.pop.alive)
    assert sim._disease_rng.bit_generator.state==resumed._disease_rng.bit_generator.state


def test_disabled_disease_does_not_consume_the_world_random_stream():
    cfg=tiny_config(3,3);a=Simulation(cfg);b=Simulation(replace(cfg,disease=DiseaseCfg(enabled=False,initial_cases=100)))
    a.run(50);b.run(50)
    assert a.rng.bit_generator.state==b.rng.bit_generator.state
    assert np.array_equal(a.pop.traits,b.pop.traits)


def test_outbreak_record_closes_when_its_last_hosts_die_of_other_causes():
    sim=Simulation(quiet(transmission=0,foreign_transmission=0))
    sim._infections[0]=20;sim.step()
    assert sim._outbreaks
    sim.pop.alive[:]=False;sim._cull_empty_settlements();sim.step()
    assert not sim._infections and not sim._outbreaks
    assert any(e['type']=='epidemic_ended' for e in sim.events.disease)


def test_disease_and_trade_have_readable_model_free_narration():
    from mores.narrative import NarrativeEvent,narrate
    text=narrate(NarrativeEvent(year=12,type='epidemic_ended',settlement=2,
                detail={'cases':25,'deaths':3,'since':9}))
    assert '25 cases' in text and '3 deaths' in text and 'epidemic_ended' not in text
    text=narrate(NarrativeEvent(year=4,type='trade_route_opened',settlement=2,other=3))
    assert 'trade route' in text and 'settlement 3' in text


def test_foreign_infections_follow_reachable_terrain_routes():
    from mores.config import TradeCfg
    cfg=quiet(transmission=0,foreign_transmission=100,duration=20)
    isolated=Simulation(replace(cfg,trade=TradeCfg(enabled=True,range=0.01)))
    connected=Simulation(replace(cfg,trade=TradeCfg(enabled=True,range=100)))
    for sim in (isolated,connected):sim._infections[0]=20;sim.step()
    assert len(isolated._infections)==1
    assert len(connected._infections)>1
    assert any(connected.pop.settlement[i]!=connected.pop.settlement[0] for i in connected._infections)
