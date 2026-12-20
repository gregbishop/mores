from copy import deepcopy

import pytest

from mores import governance, knowledge, relationships
from .test_knowledge import simulation, incident


def test_real_election_keeps_the_information_counterfactual_and_exact_sources(monkeypatch):
    sim=simulation(knowledge_distortion=1.,knowledge_influence=1.)
    sim.pop.age[:]=20;sim.pop.age[[0,3,4]]=[70,69,68]
    sim.pop.mother[:]=-1;sim.pop.father[:]=-1
    source=incident(sim);sim.year=1;sim.life['year']=1;knowledge.begin_year(sim)
    monkeypatch.setattr(knowledge,'roll',lambda *args:0.)
    assert knowledge.transmit(sim,1,2,source)
    assert knowledge.belief(sim,2,source)['subject']==3
    monkeypatch.setattr(governance,'roll',lambda sim,kind,sid,voter,candidate: .6 if candidate==3 else .5 if candidate==4 else .1)
    row=sim.life['governance']['settlements'][0]
    governance._elect(sim,0,row,reason='test succession',phase='end')
    election=next(e for e in reversed(sim.events.life) if e['type'] in {'leader_chosen','leader_succeeded'})
    assert election['detail']['knowledge_ballots_changed']==1
    assert not election['detail']['knowledge_changed_result']
    vote=next(v for v in election['detail']['relationship_ballots'] if v['person']==2)
    assert vote['knowledge']['ordinary']==3 and vote['chosen']==4
    assert any(link['source_key']==knowledge.belief(sim,2,source)['event_key'] for link in election['detail']['links'])


def test_occupation_response_compares_the_same_draw_without_the_false_belief(monkeypatch):
    sim=simulation(knowledge_distortion=1.,knowledge_influence=1.)
    sim.pop.age[:]=25
    source=incident(sim);sim.year=1;knowledge.begin_year(sim)
    monkeypatch.setattr(knowledge,'roll',lambda *args:0.)
    knowledge.transmit(sim,1,2,source)
    accused=knowledge.belief(sim,2,source)['subject']
    value=relationships.loyalty_preference(sim,2,accused,.25,.3)
    assert value['ordinary']=='neutral' and value['knowledge']['ordinary']=='neutral'
    assert value['chosen']=='resist' and value['draw']==.3
    assert value['knowledge']['sources'][0]['source_key']==knowledge.belief(sim,2,source)['event_key']


def test_repeated_hearsay_cannot_reinforce_a_belief_or_replace_testimony():
    sim=simulation(knowledge_distortion=0.)
    source=incident(sim);sim.year=1;knowledge.begin_year(sim)
    knowledge.transmit(sim,1,2,source)
    prior=deepcopy(knowledge.belief(sim,2,source))
    sim.year=2;knowledge.begin_year(sim)
    knowledge.transmit(sim,2,3,source)
    sim.year=3;knowledge.begin_year(sim)
    assert not knowledge.transmit(sim,3,2,source)

    assert knowledge.belief(sim,2,source)==prior
    assert knowledge.transmit(sim,0,2,source)
    assert knowledge.belief(sim,2,source)['basis']=='testimony'
    assert not knowledge.transmit(sim,3,2,source)


def test_information_can_counter_a_personal_tie_while_restoring_the_base_choice(monkeypatch):
    from mores import life
    from mores.story_selection import life_turning
    sim=simulation(knowledge_distortion=0.,knowledge_influence=1.)
    source=life.emit(sim,0,'personal_aid',{'person':0,'other_person':1,'agents':[0,1]})
    knowledge.observe(sim);sim.year=1;knowledge.begin_year(sim)
    knowledge.transmit(sim,1,2,source)
    relationships.contact(sim,2,0);relationships.tie(sim,2,0)['trust']=-.6
    choice=relationships.loyalty_preference(sim,2,0,.25,.83)
    assert choice['ordinary']==choice['chosen']=='collaborate'
    assert choice['knowledge']['ordinary']=='neutral' and choice['knowledge']['changed']
    assert life_turning({'type':'loyalty_choice','detail':{'agents':[2,0],'changed':False,**choice}})
