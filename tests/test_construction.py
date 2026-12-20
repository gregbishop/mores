"""Public works consume finite funds/materials and change useful effects."""
from copy import deepcopy

import numpy as np
import pytest

from mores import construction
from .test_obligations import world, emitter


def building_world(*, ecology=False):
    sim=world()
    sim.cfg.life.construction_enabled=True
    sim.cfg.life.project_years=3
    sim.cfg.life.construction_labor=.12
    sim.cfg.life.maintenance=.005
    sim.cfg.life.adult_age=16
    sim.st.wealth=np.full(3,100.)
    sim.life['construction']=construction.initialize(sim)
    sim.ecology=None
    if ecology:
        from types import SimpleNamespace
        sim.ecology=SimpleNamespace(settlements={sid:{'food_support':1.,'food_reserves':1.} for sid in range(3)})
    return sim


def test_projects_pay_multiple_years_and_only_completed_works_improve_routes(monkeypatch):
    sim=building_world(); monkeypatch.setattr(construction,'_emit',emitter)
    before=sim.st.wealth.copy()
    for year in range(1,4):
        sim.year=year; construction.begin_year(sim)
        assert np.all(sim.st.wealth<before)
        if year<3:
            assert construction.route_effects(sim,0,1)['cost_multiplier']==1.
        before=sim.st.wealth.copy()
    effect=construction.route_effects(sim,0,1)
    assert effect['cost_multiplier']<1 and effect['loss_multiplier']<1
    assert any(e['type']=='project_completed' for e in sim.events.life)
    construction.validate(sim)


def test_real_harvest_materials_are_diverted_once_and_never_invented(monkeypatch):
    sim=building_world(ecology=True); monkeypatch.setattr(construction,'_emit',emitter)
    sim.year=1
    construction.begin_year(sim)
    assert all(row['project'] is None for row in sim.life['construction']['settlements'].values())
    wood=np.array([.1,.2,0.])
    diverted=construction.receive_materials(sim,np.arange(3),wood)
    assert np.all(diverted<=wood*.5)
    assert sum(r['materials'] for r in sim.life['construction']['settlements'].values())==pytest.approx(diverted.sum())
    np.testing.assert_array_equal(construction.receive_materials(sim,np.arange(3),wood),np.zeros(3))
    sim.year=2; construction.begin_year(sim)
    assert sim.life['construction']['settlements'][0]['project']['stages']>0
    assert sim.life['construction']['settlements'][2]['project'] is None


def test_unfunded_completed_structure_decays_and_loses_effect(monkeypatch):
    sim=building_world(); monkeypatch.setattr(construction,'_emit',emitter)
    for year in range(1,4): sim.year=year; construction.begin_year(sim)
    before=construction.route_effects(sim,0,1)['cost_multiplier']
    sim.st.wealth[:]=0
    for year in range(4,15): sim.year=year; construction.begin_year(sim)
    assert construction.route_effects(sim,0,1)['cost_multiplier']>before
    assert any(e['type']=='structure_decayed' for e in sim.events.life)


def test_debt_default_withholds_actual_road_benefit_and_restores_on_forgiveness(monkeypatch):
    sim=building_world(); monkeypatch.setattr(construction,'_emit',emitter)
    for year in range(1,4): sim.year=year; construction.begin_year(sim)
    original=construction.route_effects(sim,0,1)['cost_multiplier']
    sim.life['obligations']['debts']=[{'id':0,'creditor':0,'debtor':1,'status':'defaulted',
                                      'event_key':'life:3:1:debt_defaulted:0'}]
    sim.year=4; construction.begin_year(sim)
    assert construction.route_effects(sim,0,1)['cost_multiplier']>original
    restriction=next(e for e in sim.events.life if e['type']=='access_restricted')
    assert restriction['detail']['links'][0]['source_key']=='life:3:1:debt_defaulted:0'
    sim.life['obligations']['debts'][0]['status']='forgiven'
    sim.year=5; construction.begin_year(sim)
    assert any(e['type']=='access_restored' for e in sim.events.life)
    assert construction.route_effects(sim,0,1)['cost_multiplier']<1


def test_malformed_materials_and_pure_projection(monkeypatch):
    sim=building_world(); monkeypatch.setattr(construction,'_emit',emitter)
    before=deepcopy(sim.life['construction'])
    construction.settlement_details(sim,0)
    construction.effects(sim,np.arange(3))
    assert sim.life['construction']==before
    sim.life['construction']['settlements'][0]['materials']=-1.
    with pytest.raises(ValueError): construction.validate(sim)


def test_shrinking_population_pays_full_labor_for_its_fractional_stage(monkeypatch):
    sim=building_world(); monkeypatch.setattr(construction,'_emit',emitter)
    sim.year=1; construction.begin_year(sim)
    project=sim.life['construction']['settlements'][0]['project']
    before=project['labor_spent']
    sim.settlement_counts=lambda:np.array([5,10,10])
    sim.year=2; construction.begin_year(sim)
    assert project['stages']==pytest.approx(1.5)
    assert project['labor_spent']-before==pytest.approx(5*.12)
    assert construction.effects(sim,np.array([0]))['labor_penalty'][0]==pytest.approx(.12)


def test_departure_restriction_has_stable_project_identity_and_no_extra_cost(monkeypatch):
    from types import SimpleNamespace
    sim=building_world(); monkeypatch.setattr(construction,'_emit',emitter)
    sim.pop=SimpleNamespace(n=3,alive=np.array([True,True,False]),
        settlement=np.array([0,0,0]),age=np.array([30,12,40]))
    sim.year=1; construction.begin_year(sim)
    before=deepcopy(sim.life['construction'])
    restriction=construction.departure_restriction(sim,0,np.arange(3))
    assert sim.life['construction']==before
    assert restriction['people']==1 and restriction['remaining_years']<=2
    sim.year=2; construction.begin_year(sim)
    next_year=construction.departure_restriction(sim,0,np.arange(3))
    assert next_year['project_key']==restriction['project_key']
    assert next_year['source_key']!=restriction['source_key']
    sim.st.wealth[:]=0; sim.year=3; construction.begin_year(sim)
    assert construction.departure_restriction(sim,0,np.arange(3)) is None


@pytest.mark.parametrize('field,value', [('source_key','life:1:1:project_started:0'),
    ('event_key','life:99:0:project_progressed:0'),('funded_year',None),('materials_spent',0.)])
def test_funded_project_checkpoint_requires_actual_costs_and_sources(monkeypatch,field,value):
    sim=building_world(); monkeypatch.setattr(construction,'_emit',emitter)
    sim.year=1; construction.begin_year(sim)
    sim.life['construction']['settlements'][0]['project'][field]=value
    with pytest.raises(ValueError): construction.validate(sim)


@pytest.mark.parametrize('ids', [[0,0],[-1],[3]])
def test_material_delivery_rejects_ambiguous_or_unknown_owners(ids):
    sim=building_world()
    with pytest.raises(ValueError): construction.receive_materials(sim,np.array(ids),np.ones(len(ids)))


@pytest.mark.parametrize('ecological,society',[(False,False),(True,False),(True,True)])
def test_normal_life_years_preserve_accounts_and_resume_across_ecology_modes(ecological,society):
    from dataclasses import replace
    from mores import checkpoint, life
    from mores.engine import Simulation
    from .conftest import tiny_config
    cfg=tiny_config(3,4)
    cfg=replace(cfg,life=replace(cfg.life,enabled=True,project_years=3),
        ecology=replace(cfg.ecology,enabled=ecological,society_enabled=society,grid_side=8),
        terrain=replace(cfg.terrain,generator='elevation'))
    sim=Simulation(cfg)
    for _ in range(12):
        sim.step()
        life.validate(sim)
        if ecological:
            for row in sim.ecology.settlements.values():
                if row['year']!=sim.year: continue
                assert 0<=row['construction_timber']<=row['wood_harvest']*.5+1e-10
                assert row['food_reserves']<=row['storage_capacity']+1e-10
    restored,_,_=checkpoint.loads(checkpoint.dumps(sim))
    assert checkpoint.encode(sim.step())==checkpoint.encode(restored.step())
    assert checkpoint.encode(sim.life)==checkpoint.encode(restored.life)


def test_completed_roads_change_actual_food_trade_with_exact_project_sources(monkeypatch):
    from types import SimpleNamespace
    from mores import subsistence
    sim=building_world(); monkeypatch.setattr(construction,'_emit',emitter)
    for year in range(1,4): sim.year=year; construction.begin_year(sim)
    sim.cfg.trade.enabled=True; sim.cfg.trade.range=16.
    sim.cfg.ecology=SimpleNamespace(food_trade_capacity=.18,food_trade_price=.06)
    sim._trade_routes=[{'a':0,'b':1,'cost':8.}]
    sim.events.subsistence=[]
    baseline=deepcopy(sim); baseline.cfg.life.construction_enabled=False
    state=SimpleNamespace(episodes={})
    food,population=np.array([40.,0.]),np.array([10.,10.])
    plain=subsistence.exchange(baseline,state,np.array([0,1]),food,population)
    roads=subsistence.exchange(sim,state,np.array([0,1]),food,population)
    assert roads['imports'][1]>plain['imports'][1]
    assert roads['losses'][1]/roads['exports'][0]<plain['losses'][1]/plain['exports'][0]
    assert roads['trades'][1][0]['cost']<plain['trades'][1][0]['cost']
    assert sim._trade_routes==[{'a':0,'b':1,'cost':8.}]
    project_keys={sim.life['construction']['settlements'][sid]['structures']['road']['event_key'] for sid in (0,1)}
    assert project_keys<={link['source_key'] for link in sim.events.subsistence[-1]['detail']['links']}
    assert food.sum()==pytest.approx(roads['available'].sum()+roads['losses'].sum())


def test_completed_target_defenses_change_bounded_war_odds_with_same_draw_count():
    from dataclasses import replace
    from mores.engine import Simulation,YearEvents
    from .conftest import tiny_config
    from .test_food_conflict import Draws
    cfg=tiny_config(3,4)
    cfg=replace(cfg,life=replace(cfg.life,enabled=True,project_years=2),
        war=replace(cfg.war,rate=1.,losses=0.))
    sim=Simulation(cfg); sim.st.wealth[:]=100.
    for year in range(1,5): sim.year=year; construction.begin_year(sim)
    base=deepcopy(sim)
    for row in base.life['construction']['settlements'].values(): row['structures']['defenses']['condition']=0.
    for model in (sim,base):
        model.year=5; model.events=YearEvents(year=5)
        model._war_pairs=(np.array([0]),np.array([1])); model._agg[:]=1.
        model.rng=Draws(.01,.48); model._war()
    assert sim.events.conquests[0]['winner']==1
    assert base.events.conquests[0]['winner']==0
    assert sim.rng.calls==base.rng.calls==[1,None]
    detail=sim.events.conquests[0]['detail']
    assert detail['defense']['settlement']==1
    assert 1<detail['defense']['multiplier']<=1.2
    assert detail['defense']['outcome_draw']==.48
    key=sim.life['construction']['settlements'][1]['structures']['defenses']['event_key']
    assert detail['defense']['source_key']==key
    assert any(link['source_key']==key for link in detail['links'])


def test_ruined_road_does_not_claim_to_restore_benefits_during_default(monkeypatch):
    sim=building_world();monkeypatch.setattr(construction,'_emit',emitter)
    for year in range(1,4):sim.year=year;construction.begin_year(sim)
    sim.life['obligations']['debts']=[{'id':0,'creditor':0,'debtor':1,'status':'defaulted',
        'event_key':'life:3:1:debt_defaulted:0'}]
    sim.year=4;construction.begin_year(sim)
    sim.life['construction']['settlements'][0]['structures']['road']['condition']=0.
    sim.st.wealth[:]=0.;sim.year=5;construction.begin_year(sim)
    assert sim.life['construction']['restrictions']
    assert not any(e['type']=='access_restored' for e in sim.events.life)
