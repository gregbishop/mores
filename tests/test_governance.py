"""Leaders and occupation refer to real people and conserve actual tribute."""
from dataclasses import replace
from copy import deepcopy
import numpy as np
import pytest

from mores import governance
from mores.engine import Simulation, YearEvents
from .conftest import tiny_config


def world():
    sim = Simulation(tiny_config(3, 3))
    sim.cfg = replace(sim.cfg, life=replace(sim.cfg.life, enabled=True))
    sim.life = {'model':'life-v1', 'year':0, 'households':None,
                'obligations':{'debts':[]}, 'construction':None, 'governance':None}
    sim.events.life = []
    sim.life['governance'] = governance.initialize(sim)
    return sim


def advance(sim):
    sim.year += 1; sim.life['year'] = sim.year
    sim.events = YearEvents(year=sim.year); sim.events.life = []
    governance.begin_year(sim)


def test_initial_leaders_are_actual_living_adults_with_real_ballots():
    sim = world()
    for sid, row in sim.life['governance']['settlements'].items():
        leader = row['leader']
        assert sim.pop.alive[leader] and sim.pop.settlement[leader] == sid
        assert sim.pop.age[leader] >= sim.cfg.life.adult_age
        assert sum(c['support'] for c in row['claims']) == row['eligible']
    governance.validate(sim)


def test_leader_death_triggers_succession_and_preserves_debt():
    sim = world(); row = sim.life['governance']['settlements'][0]
    previous = row['leader']
    debt = {'id':'grain:1','debtor':0,'creditor':1,'outstanding':5.,'status':'active'}
    sim.life['obligations']['debts'].append(debt)
    saved = deepcopy(debt)
    advance(sim)
    sim._record_deaths(np.array([previous], dtype=np.int64))
    governance.finish_year(sim)
    assert row['leader'] != previous and sim.pop.alive[row['leader']]
    assert row['predecessor'] == previous
    assert sim.life['obligations']['debts'] == [saved]
    change = next(e for e in sim.events.life if e['type'] == 'leader_succeeded' and e['settlement'] == 0)
    assert change['detail']['predecessor'] == previous
    assert change['detail']['obligations'] == ['grain:1']
    governance.validate(sim)


def test_occupation_tribute_moves_wealth_once_and_tracks_real_loyalties():
    sim = world(); sim.st.wealth[:3] = [100., 40., 30.]
    sim.st.conqueror[0] = 1; sim.st.subjugated_until[0] = 40
    advance(sim)
    before = sim.st.wealth.copy()
    governance.after_economy(sim)
    np.testing.assert_allclose(sim.st.wealth[:3], [96., 44., 30.])
    assert sim.st.wealth.sum() == pytest.approx(before.sum())
    governance.after_economy(sim)
    np.testing.assert_allclose(sim.st.wealth[:3], [96., 44., 30.])
    occupation = sim.life['governance']['settlements'][0]['occupation']
    ids = occupation['collaborators'] + occupation['resisters']
    assert len(ids) == len(set(ids))
    assert all(sim.pop.alive[p] and sim.pop.settlement[p] == 0 for p in ids)
    assert any(e['type'] == 'tribute_paid' for e in sim.events.life)


def test_departed_leader_is_replaced_and_a_dead_occupier_cannot_collect():
    sim = world(); previous=sim.life['governance']['settlements'][0]['leader']
    sim.pop.settlement[previous] = 2
    sim.st.conqueror[0] = 1; sim.st.subjugated_until[0] = 40
    sim.st.alive[1] = False
    advance(sim); governance.finish_year(sim)
    assert sim.life['governance']['settlements'][0]['leader'] != previous
    before = sim.st.wealth.copy(); governance.after_economy(sim)
    np.testing.assert_equal(sim.st.wealth, before)
    assert sim.life['governance']['settlements'][0]['occupation'] is None


def test_malformed_leader_and_nonfinite_occupation_are_rejected():
    sim = world(); row=sim.life['governance']['settlements'][0]
    previous=row['leader'];row['leader']=sim.pop.n
    with pytest.raises(ValueError): governance.validate(sim)
    row['leader']=previous
    sim.st.conqueror[0]=1;sim.st.subjugated_until[0]=40;advance(sim)
    row['occupation']['tribute']=float('nan')
    with pytest.raises(ValueError): governance.validate(sim)


def test_disputed_succession_has_bounded_cost_and_exact_ballot_source():
    sim=world(); row=sim.life['governance']['settlements'][0]
    # Real adult ballots, across successive officeholder deaths, produce the rival claim.
    for _ in range(10):
        previous=row['leader']
        if previous is None: break
        sim._record_deaths(np.array([previous],dtype=np.int64)); advance(sim)
        if row['dispute']: break
    assert row['dispute']
    assert governance.labor_penalty(sim,[0])[0]==.03
    dispute=next(e for e in sim.events.life if e['type']=='succession_disputed')
    assert dispute['detail']['links'][0]['source_key']==row['event_key']
    assert dispute['detail']['until']==sim.year+5
    sim.year+=5;sim.life['year']=sim.year;governance.finish_year(sim)
    assert row['dispute'] is None
    assert governance.labor_penalty(sim,[0])[0]==0


def test_resistance_shortens_real_occupation_and_changes_actual_contact(monkeypatch):
    sim=world(); sim.st.conqueror[0]=1;sim.st.subjugated_until[0]=40
    advance(sim)
    occupation=sim.life['governance']['settlements'][0]['occupation']
    assert occupation['resisters']
    multipliers=governance.contact_multiplier(sim,np.array(occupation['resisters']))
    assert (multipliers==.5).all()
    original=governance.roll
    monkeypatch.setattr(governance,'roll',lambda sim,*parts:0. if parts[0]=='resistance' else original(sim,*parts))
    governance.after_economy(sim)
    assert sim.st.subjugated_until[0]==39
    event=next(e for e in sim.events.life if e['type']=='occupation_resistance')
    assert event['detail']['links'][0]['source_key']==occupation['event_key']
    assert set(event['detail']['people'])==set(occupation['resisters'])


@pytest.mark.parametrize('damage', ['duplicate_ballot','future_source','invalid_dispute','false_occupier','bool_year'])
def test_governance_rejects_corrupted_claims_sources_and_occupation(damage):
    sim=world();sim.st.conqueror[0]=1;sim.st.subjugated_until[0]=40;advance(sim)
    row=sim.life['governance']['settlements'][0]
    if damage=='duplicate_ballot':row['claims'][1]['person']=row['claims'][0]['person']
    if damage=='future_source':row['event_key']='life:900:0:leader_chosen:0'
    if damage=='invalid_dispute':row['dispute']={'challenger':sim.pop.n,'since':sim.year,'until':sim.year+5,'event_key':row['event_key']}
    if damage=='false_occupier':row['occupation']['occupier']=2
    if damage=='bool_year':sim.life['governance']['year']=True
    with pytest.raises(ValueError):governance.validate(sim)


def test_active_control_cannot_lose_its_recorded_occupation():
    sim=world();sim.st.conqueror[0]=1;sim.st.subjugated_until[0]=40;advance(sim)
    row=sim.life['governance']['settlements'][0]
    for missing in (None,{}):
        row['occupation']=missing
        with pytest.raises(ValueError):governance.validate(sim)


def test_reciprocal_tribute_records_complete_batch_balances():
    sim=world();sim.st.wealth[:2]=[100.,100.]
    sim.st.conqueror[:2]=[1,0];sim.st.subjugated_until[:2]=40;advance(sim)
    governance.after_economy(sim)
    np.testing.assert_allclose(sim.st.wealth[:2],[100.,100.])
    for event in sim.events.life:
        if event['type']!='tribute_paid':continue
        detail=event['detail']
        assert detail['source_after']==sim.st.wealth[event['settlement']]
        assert detail['source_after']==detail['source_before']-detail['source_outgoing']+detail['source_incoming']
        assert detail['recipient_after']==sim.st.wealth[event['other']]
