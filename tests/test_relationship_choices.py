"""A personal tie must change an actual feasible choice, with finite costs."""
from copy import deepcopy
from dataclasses import replace

import numpy as np
import pytest

from mores import governance, households, life, relationships as rel
from .test_relationships import world


def affection(sim,a,b):
    source=life.emit(sim,int(sim.pop.settlement[a]),'relationship_observed',{'agents':[a,b]})
    rel.remember(sim,a,b,'help',source,trust=1.,affection=1.)


def test_ration_help_is_given_by_a_real_friend_and_conserves_consumed_food():
    sim=world(relationship_influence=1.);affection(sim,0,1)
    state=sim.life['households'];state['nutrition'][0]=.9;state['nutrition'][1]=.2
    before=deepcopy(sim.ecology)
    amounts=rel.redistribute_rations(sim,0,np.array([0,1]),.8)
    assert amounts.tolist()==pytest.approx([.7,.9])
    assert amounts.sum()==pytest.approx(1.6)
    assert sim.ecology==before
    event=next(e for e in sim.events.life if e['type']=='personal_aid')
    assert event['detail']['person']==0 and event['detail']['other_person']==1
    assert event['detail']['amount']==pytest.approx(.1)
    assert event['detail']['source_after']+event['detail']['recipient_after']==pytest.approx(1.6)


def test_zero_relationship_influence_cannot_divert_rations_or_bypass_duty():
    sim=world(relationship_influence=0.);affection(sim,0,1)
    sim.life['households']['nutrition'][:2]=[.9,.2]
    assert rel.redistribute_rations(sim,0,np.array([0,1]),.8).tolist()==[.8,.8]
    sim.pop.age[:2]=30
    sim.life['governance']['settlements'][0]['leader']=0
    work=life.emit(sim,0,'project_progressed',{'kind':'granary'})
    decision=rel.consider_release(sim,7,np.array([1]),0,1,{'event_key':work,'labor_fraction':.12})
    assert not decision['release']


def test_refuge_choice_uses_known_people_at_feasible_destinations():
    sim=world(relationship_influence=1.)
    sim.pop.age[0]=30
    target=int(sim.pop.living()[sim.pop.settlement[sim.pop.living()]==2][0])
    affection(sim,0,target)
    choice,key=rel.choose_refuge(sim,np.array([0]),[1,2],lambda sid:(sid==1,))
    assert choice==2 and key
    fact=next(e['detail'] for e in sim.events.life if e['detail']['key']==key)
    assert fact['ordinary_destination']==1 and fact['destination']==2 and fact['changed']
    choice,key=rel.choose_refuge(sim,np.array([0]),[1],lambda sid:(1,))
    assert choice==1 and key is None
    sim.pop.alive[target]=False
    choice,key=rel.choose_refuge(sim,np.array([0]),[1,2],lambda sid:(sid==1,))
    assert choice==1 and key is None


def test_personal_loyalty_changes_recorded_ballots_using_same_base_preferences():
    sim=world(relationship_influence=1.)
    adults=sim.pop.living()[sim.pop.settlement[sim.pop.living()]==0]
    sim.pop.age[adults]=30
    for raw in adults:
        person=int(raw)
        if person!=2:affection(sim,person,2)
    row=sim.life['governance']['settlements'][0];row['leader']=None
    governance._elect(sim,0,row,reason='test observation',phase='end')
    event=next(e for e in reversed(sim.events.life) if e['type']=='leader_chosen')
    ballots=event['detail']['relationship_ballots']
    assert len(ballots)==len(adults) and len({b['person'] for b in ballots})==len(adults)
    assert any(b['ordinary']!=b['chosen'] for b in ballots)
    assert row['leader']==2
    assert sum(c['support'] for c in row['claims'])==len(adults)
    for ballot in ballots:
        assert max(ballot['options'],key=lambda x:(x['base'],-x['person']))['person']==ballot['ordinary']
        assert max(ballot['options'],key=lambda x:(x['total'],-x['person']))['person']==ballot['chosen']


def test_leader_can_release_a_friend_at_the_expense_of_funded_public_work():
    sim=world(relationship_influence=1.)
    sim.pop.age[:2]=30;sim.life['governance']['settlements'][0]['leader']=0
    affection(sim,0,1)
    work=life.emit(sim,0,'project_progressed',{'kind':'granary'})
    result=rel.consider_release(sim,7,np.array([1]),0,1,{'event_key':work,'labor_fraction':.12})
    assert result['release'] and result['decision_maker']==0
    event=next(e for e in sim.events.life if e['detail']['key']==result['event_key'])
    assert event['detail']['ordinary']=='retain' and event['detail']['chosen']=='release'
    assert any(link['source_key']==work for link in event['detail']['links'])
    assert rel.release_source(sim,7,1)==result['event_key']
    rel.advance(sim)
    assert rel.tie(sim,1,0)['memories'][-1]['kind']=='protection'


def test_personal_loyalty_can_change_occupation_response_but_not_its_base_draw():
    sim=world(relationship_influence=1.)
    ruler=int(sim.pop.living()[sim.pop.settlement[sim.pop.living()]==1][0])
    sim.life['governance']['settlements'][1]['leader']=ruler
    affection(sim,0,ruler)
    choice=rel.loyalty_preference(sim,0,ruler,.35,.3)
    assert choice['ordinary']=='resist' and choice['chosen']=='neutral'
    assert choice['draw']==.3


def test_actual_occupation_loyalties_read_personal_ties_and_record_changed_responses():
    sim=world(relationship_influence=1.)
    ids=sim.pop.living();residents=ids[sim.pop.settlement[ids]==0]
    ruler=int(ids[sim.pop.settlement[ids]==1][0]);sim.pop.age[ids]=30
    sim.life['governance']['settlements'][1]['leader']=ruler
    for person in residents:affection(sim,int(person),ruler)
    source=life.emit(sim,0,'occupation_started',{'occupier':1},other=1)
    occupation={'occupier':1,'event_key':source}
    governance._loyalties(sim,0,occupation)
    assert any(c['ordinary']!=c['chosen'] for c in occupation['relationship_choices'])
    assert occupation['resisters']==[c['person'] for c in occupation['relationship_choices'] if c['chosen']=='resist']
    assert any(e['type']=='loyalty_choice' and e['detail'].get('decision')=='occupation' for e in sim.events.life)
    assert all(e['detail']['relationship_model']=='relationships-v1' for e in sim.events.life if e['type']=='loyalty_choice')


def test_actual_household_rations_conserve_food_and_update_individual_nutrition():
    from mores.engine import Simulation
    from .test_relationship_history import config
    cfg=config();sim=Simulation(replace(cfg,life=replace(cfg.life,relationship_influence=1.)))
    sim.pop.age[:2]=30;affection(sim,0,1)
    homes=sim.life['households'];homes['nutrition'][:2]=[.9,.2]
    agents=sim.pop.living()[sim.pop.settlement[sim.pop.living()]==0]
    eco=sim.ecology.settlements[0]
    eco['food_population']=len(agents);eco['food_consumed']=.8*len(agents)
    before=deepcopy(eco)
    households.after_harvest(sim)
    allocation=homes['allocations'][0]
    by_person={r['person']:r['food'] for r in allocation['personal_allocations']}
    assert by_person[0]==pytest.approx(.7) and by_person[1]==pytest.approx(.9)
    assert sum(by_person.values())==pytest.approx(eco['food_consumed'])
    assert homes['nutrition'][0]==pytest.approx(.9-.3*cfg.life.nutrition_decline)
    assert homes['nutrition'][1]==pytest.approx(.2-.1*cfg.life.nutrition_decline)
    assert eco==before
    life.validate(sim)
    allocation['personal_allocations'][0]['food'] += .01
    with pytest.raises(ValueError,match='personal food'):
        life.validate(sim)


def test_conquest_memory_uses_the_observed_ruler_and_survivors_even_after_a_move():
    sim=world();ids=sim.pop.living();survivor=int(ids[sim.pop.settlement[ids]==1][0])
    ruler=rel.leader(sim,0);sim._resolve_conquest(0,1)
    recorded=sim.events.conquests[-1]['detail']
    assert recorded['observed_winner_leader']==ruler
    living_survivors=recorded['observed_residents'];assert living_survivors
    survivor=living_survivors[0];sim.pop.settlement[survivor]=2
    rel.advance(sim)
    memory=next(m for m in rel.tie(sim,survivor,ruler)['memories'] if m['kind']=='conquest_association')
    assert memory['source_key']==recorded['key']
    assert 'unproven' in memory['basis']


def test_partnership_guides_coparenting_and_does_not_create_a_remote_parent():
    sim=world(relationship_romance_rate=1.)
    sim.pop.age[:3]=30;affection(sim,0,1);affection(sim,1,0);rel.advance(sim)
    assert rel.partner(sim,0)==1
    actual=rel.coparents(sim,np.array([0]),np.array([2]),np.array([0,1,2]))
    assert actual.tolist()==[1]
    sim.pop.settlement[1]=1
    assert rel.coparents(sim,np.array([0]),np.array([2]),np.array([0,1,2])).tolist()==[-1]
