"""Relationships are recorded between real people and affect bounded decisions."""
from copy import deepcopy
from dataclasses import replace

import numpy as np
import pytest

from mores import checkpoint, life
from mores.config import ConfigError, from_record
from mores.engine import Simulation
from .conftest import tiny_config


def world(*, seed=7, **settings):
    cfg=tiny_config(3, seed)
    cfg=replace(cfg,life=replace(cfg.life,enabled=True,relationships_enabled=True,**settings))
    return Simulation(cfg)


def test_old_worlds_do_not_silently_acquire_relationships():
    cfg=tiny_config(3)
    old={k:v for k,v in cfg.describe().items() if 'relationship' not in k and 'romance' not in k}
    assert not from_record(old).life.relationships_enabled
    sim=Simulation(replace(cfg,life=replace(cfg.life,enabled=True)))
    assert 'relationships' not in sim.life and 'relationships' not in life.payload(sim)['features']


@pytest.mark.parametrize('field,value',[('relationships_enabled',1),('romance_enabled','yes'),
    ('relationship_capacity',1),('relationship_memory_years',0),('relationship_formation',float('nan')),
    ('relationship_decay',1.1),('relationship_influence',float('inf')),('relationship_romance_rate',-.1)])
def test_relationship_settings_are_strict(field,value):
    cfg=tiny_config(3)
    with pytest.raises(ConfigError,match=r'\[life\]'):
        replace(cfg,life=replace(cfg.life,**{field:value})).validate()


def test_memories_keep_actual_sources_and_asymmetric_feelings_without_rng_draws():
    from mores import relationships as rel
    sim=world();before=checkpoint.encode(sim.rng)
    origin=life.emit(sim,0,'personal_aid',{'person':0,'other_person':1,'agents':[0,1],
        'amount':.1,'unit':'person-years'})
    rel.remember(sim,1,0,'help',origin,trust=.3,affection=.1)
    tie=rel.tie(sim,1,0)
    assert tie['trust']==pytest.approx(.3) and tie['affection']==pytest.approx(.1)
    assert tie['memories'][0]['source_key']==origin
    assert rel.tie(sim,0,1) is None
    assert checkpoint.encode(sim.rng)==before
    assert life.payload(sim)['settlements'][0]['relationships']['people']
    life.validate(sim)


def test_duplicate_memory_is_not_reinforced_twice():
    from mores import relationships as rel
    sim=world();source=life.emit(sim,0,'household_return_blocked',{'agents':[1],'decision_maker':0})
    rel.remember(sim,1,0,'harm',source,trust=-.4,grievance=.4)
    before=deepcopy(sim.life['relationships'])
    rel.remember(sim,1,0,'harm',source,trust=-.4,grievance=.4)
    assert sim.life['relationships']==before


def test_memory_capacity_does_not_create_people_or_unbounded_graph():
    from mores import relationships as rel
    sim=world(relationship_capacity=3)
    for other in range(1,10):
        source=life.emit(sim,0,'personal_aid',{'agents':[other,0]})
        rel.remember(sim,0,other,'help',source,trust=.1)
    assert len([t for t in sim.life['relationships']['ties'].values() if t['person']==0])<=3
    life.validate(sim)
    with pytest.raises(ValueError):rel.remember(sim,0,sim.pop.n,'help','life:0:0:personal_aid:0',trust=.1)


def test_partnerships_require_unrelated_adults_and_actual_mutual_affection():
    from mores import relationships as rel
    sim=world(relationship_romance_rate=1.)
    sim.pop.age[:6]=25
    for a,b in [(0,1),(2,3),(4,5)]:
        rel.contact(sim,a,b)
        rel.tie(sim,a,b).update(trust=.9,affection=.9)
        rel.tie(sim,b,a).update(trust=.9,affection=.9)
    sim.pop.age[1]=17
    sim.pop.mother[3]=2
    rel.advance(sim)
    partners=sim.life['relationships']['partners']
    assert 0 not in partners and 1 not in partners and 2 not in partners and 3 not in partners
    assert partners[4]==5 and partners[5]==4
    before=deepcopy(sim.life['relationships']); rel.advance(sim)
    assert sim.life['relationships']==before
    life.validate(sim)


def test_partnership_survives_distance_and_records_death_without_reviving_partner():
    from mores import relationships as rel
    sim=world(relationship_romance_rate=1.)
    sim.pop.age[:2]=25;rel.contact(sim,0,1)
    for a,b in [(0,1),(1,0)]:rel.tie(sim,a,b).update(trust=.9,affection=.9)
    rel.advance(sim);assert rel.partner(sim,0)==1
    sim.year+=1;sim.pop.settlement[1]=1;rel.begin_year(sim);rel.advance(sim)
    assert rel.partner(sim,0)==1
    sim.year+=1;sim._record_deaths(np.array([1]));rel.begin_year(sim);rel.advance(sim)
    assert rel.partner(sim,0) is None
    assert rel.tie(sim,0,1)['memories'][-1]['kind']=='loss'
    assert not sim.pop.alive[1]


def test_corrupt_relationship_state_cannot_be_saved():
    from mores import relationships as rel
    sim=world();rel.contact(sim,0,1)
    rel.tie(sim,0,1)['trust']=float('nan')
    with pytest.raises(ValueError,match='relationship'):life.validate(sim)
