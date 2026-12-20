"""Private facts, slow personal transmission and corrections have real consequences."""
from copy import deepcopy
from dataclasses import replace

import pytest

from mores import checkpoint, life, knowledge, relationships
from mores.config import ConfigError
from .test_relationships import world


def simulation(**settings):
    return world(knowledge_enabled=True, **settings)


def incident(sim):
    # Actual return decision, with the leader and affected resident as witnesses.
    key = life.emit(sim, 0, 'household_return_blocked',
        {'decision_maker':0, 'agents':[1], 'adults':[1], 'home':1, 'blocked_until':2})
    knowledge.observe(sim)
    return key


def test_only_identified_participants_know_a_private_action_and_capture_is_idempotent():
    sim=simulation(); before=checkpoint.encode(sim.rng); key=incident(sim)
    assert set(sim.life['knowledge']['beliefs']) == {0,1}
    assert knowledge.belief(sim,1,key)['subject']==0
    saved=deepcopy(sim.life['knowledge']);knowledge.observe(sim)
    assert sim.life['knowledge']==saved
    assert checkpoint.encode(sim.rng)==before
    assert knowledge.belief(sim,2,key) is None
    life.validate(sim)


def test_false_accusation_changes_a_ballot_and_witness_corrects_it(monkeypatch):
    sim=simulation(knowledge_distortion=1.,knowledge_influence=1.)
    key=incident(sim)
    sim.year=1;sim.life['year']=1;knowledge.begin_year(sim)
    monkeypatch.setattr(knowledge,'roll',lambda *args:0.)
    assert knowledge.transmit(sim,1,2,key)
    claim=knowledge.belief(sim,2,key)
    assert claim['subject']!=0 and claim['basis']=='hearsay'
    accused=claim['subject']
    challenger=next(p for p in range(3,10) if p!=accused)
    preferences={accused:.6,challenger:.5}
    ballot=relationships.ballot(sim,2,preferences)
    assert ballot['knowledge']['ordinary']==accused and ballot['chosen']==challenger
    assert ballot['knowledge']['sources'][0]['source_key']==claim['event_key']
    old=claim['event_key']
    sim.year=2;sim.life['year']=2;knowledge.begin_year(sim)
    assert knowledge.transmit(sim,0,2,key)
    corrected=knowledge.belief(sim,2,key)
    assert corrected['subject']==0 and corrected['basis']=='testimony'
    assert relationships.ballot(sim,2,preferences)['chosen']==accused
    revelation=next(e for e in reversed(sim.events.life) if e['type']=='knowledge_revealed')
    assert revelation['detail']['previous_subject']==accused
    assert any(r['source_key']==old for r in revelation['detail']['links'])


def test_no_same_year_relay_remote_telepathy_or_correction_by_hearsay(monkeypatch):
    sim=simulation(knowledge_distortion=0.);key=incident(sim)
    assert not knowledge.transmit(sim,1,2,key)
    sim.year=1;knowledge.begin_year(sim)
    assert knowledge.transmit(sim,1,2,key)
    assert not knowledge.transmit(sim,2,3,key)
    sim.year=2;knowledge.begin_year(sim)
    sim.pop.settlement[2]=1
    assert not knowledge.transmit(sim,2,3,key)
    sim.pop.settlement[3]=1
    assert knowledge.transmit(sim,2,3,key)
    assert knowledge.belief(sim,3,key)['basis']=='hearsay'
    assert knowledge.belief(sim,3,key)['hops']==2


def test_dead_people_do_not_send_or_receive_and_beliefs_expire():
    sim=simulation(knowledge_memory_years=1);key=incident(sim)
    sim.year=1;knowledge.begin_year(sim);sim.pop.alive[1]=False
    assert not knowledge.transmit(sim,1,2,key)
    sim.year=2;knowledge.begin_year(sim)
    assert not sim.life['knowledge']['beliefs']
    assert not sim.life['knowledge']['incidents']


@pytest.mark.parametrize('name,value',[('knowledge_enabled',1),('knowledge_capacity',0),
    ('knowledge_memory_years',0),('knowledge_sharing',float('nan')),
    ('knowledge_distortion',1.1),('knowledge_influence',-1.)])
def test_settings_are_strict(name,value):
    sim=world()
    with pytest.raises(ConfigError,match=r'\[life\]'):
        replace(sim.cfg,life=replace(sim.cfg.life,**{name:value})).validate()


def test_checkpoint_rejects_fabricated_witness_and_unknown_incident():
    sim=simulation();key=incident(sim)
    sim.life['knowledge']['beliefs'][1][key]['subject']=sim.pop.n+1
    with pytest.raises(checkpoint.CheckpointError):checkpoint.loads(checkpoint.dumps(sim))


def test_capacity_is_bounded_and_eviction_does_not_erase_the_event_journal():
    sim=simulation(knowledge_capacity=2)
    for _ in range(4):incident(sim)
    assert all(len(rows)<=2 for rows in sim.life['knowledge']['beliefs'].values())
    assert len([e for e in sim.events.life if e['type']=='private_knowledge'])==8
    life.validate(sim)


def test_affected_children_can_witness_but_cannot_spread_reports_before_adulthood():
    sim=simulation(knowledge_sharing=1.)
    sim.pop.age[1]=5
    key=life.emit(sim,0,'household_return_blocked',{'decision_maker':0,'agents':[0,1],'adults':[0]})
    knowledge.observe(sim)
    assert knowledge.belief(sim,1,key)['basis']=='witness'
    sim.year=1;knowledge.begin_year(sim)
    assert not knowledge.transmit(sim,1,2,key)
