"""Civic affiliations and paid hereditary selection have physical consequences."""
from copy import deepcopy
from dataclasses import replace
import json

import numpy as np
import pytest

from mores import community_economy as economy, ecology
from mores.engine import Simulation
from .conftest import tiny_config


def world(**options):
    cfg = tiny_config(3, 4)
    cfg = replace(cfg, ecology=replace(cfg.ecology, enabled=True, society_enabled=True, grid_side=8),
                  community=replace(cfg.community, enabled=True, **options))
    sim = Simulation(cfg)
    sim.pop.age[:sim.pop.n] = 30
    if getattr(sim, 'community', None) is None:
        sim.community = {}
    sim.community['economy'] = economy.initialize(sim)
    return sim


def test_affiliations_are_real_adult_memberships_without_human_random_draws():
    sim = world()
    before = deepcopy(sim.rng.bit_generator.state)
    economy.refresh(sim)
    assert sim.rng.bit_generator.state == before
    for sid in sim.st.living():
        row = economy.settlement_details(sim, int(sid))
        assert sum(group['members'] for group in row['factions']) == 25
        assert all(group['speaker'] is None or sim.pop.settlement[group['speaker']] == sid for group in row['factions'])
        json.dumps(row, allow_nan=False)
    economy.validate(sim)


def test_actual_affiliations_change_a_feasible_vote_and_never_fund_the_impossible():
    sim = world()
    proposals = [
        {'id': 'irrigation', 'feasible': True, 'scores': {'agrarian': 3., 'trade': 0., 'ritual': 0.}},
        {'id': 'market', 'feasible': True, 'scores': {'agrarian': 0., 'trade': 3., 'ritual': 0.}},
        {'id': 'impossible', 'feasible': False, 'scores': dict.fromkeys(economy.GROUPS, 100.)},
    ]
    members = np.flatnonzero(sim.pop.settlement[:sim.pop.n] == 0)
    sim.community['economy']['memberships'][members] = 0
    assert economy.choose(sim, 0, proposals)['selected']['id'] == 'irrigation'
    sim.community['economy']['memberships'][members] = 1
    result = economy.choose(sim, 0, list(reversed(proposals)))
    assert result['selected']['id'] == 'market'
    assert result['vote']['eligible'] == 25
    assert result['vote']['counts'] == {'agrarian': 0, 'trade': 25, 'ritual': 0}
    assert sum(p['support'] for p in result['vote']['proposals']) == 25


def test_hardy_crop_has_a_measured_stress_benefit_and_peak_output_cost():
    sim = world()
    ids, shares = np.array([0]), np.ones((1, 2))
    climate = np.array([.6, .6])
    moisture = np.array([.2, .8])
    strain = sim.community['economy']['settlements'][0]['crops']['cereals']
    strain.update(thermal_shift=0., dry_tolerance=0.)
    ordinary = economy.crop_response(sim, ids, 0, climate, moisture, shares)
    strain['dry_tolerance'] = 1.
    hardy = economy.crop_response(sim, ids, 0, climate, moisture, shares)
    assert hardy[0] > ordinary[0]
    assert hardy[1] < ordinary[1]
    np.testing.assert_allclose(economy.crop_response(sim, ids, 0, climate, moisture, shares), hardy)


def test_hardy_herds_survive_limited_grazing_but_give_fewer_products_at_peak(monkeypatch):
    def production(wet, hardiness):
        sim = world(breeding_rate=0., factions_enabled=False)
        sim.year = 1
        for row in sim.community['economy']['settlements'].values():
            row['herd']['hardiness'] = hardiness
        sim.ecology.layers['grass'][:] = 0.
        monkeypatch.setattr(ecology, '_natural_quarter', lambda *args: None)
        monkeypatch.setattr(ecology, '_seasons', lambda *args: (np.full((64, 4), .6), np.full((64, 4), wet)))
        ecology.advance(sim)
        return sim.ecology.settlements[0]
    dry_plain, dry_hardy = production(.01, 0.), production(.01, 1.)
    assert dry_hardy['livestock'] > dry_plain['livestock']
    lush_plain, lush_hardy = production(.8, 0.), production(.8, 1.)
    assert lush_hardy['livestock_food'] < lush_plain['livestock_food']
    assert lush_hardy['livestock'] == pytest.approx(lush_plain['livestock'])


def test_selection_requires_actual_paid_production_and_affects_later_years(monkeypatch):
    sim = world()
    monkeypatch.setattr(economy, '_emit', lambda *args, **kwargs: 'community:1:0:breeding_selected')
    ids = sim.st.living()
    state = sim.ecology
    old = deepcopy(state.settlements)
    sim.st.wealth[ids] = 100.
    sim.year = 1
    before = deepcopy(sim.community['economy']['settlements'][0]['crops'])
    paid = economy.prepare(sim, state, ids, old, np.full((64, 4), .25), np.full((64, 4), .2))
    assert paid['cost'][0] > 0 and sim.st.wealth[0] < 100
    assert before == sim.community['economy']['settlements'][0]['crops']
    economy.finish(sim, ids, np.ones((len(ids), 4)), np.ones(len(ids)), np.ones(len(ids)) * 1.1)
    assert before != sim.community['economy']['settlements'][0]['crops']
    assert sim.community['economy']['settlements'][0]['herd']['generation'] == 1


def test_no_wealth_or_no_stock_cannot_create_breeding_success(monkeypatch):
    sim = world()
    monkeypatch.setattr(economy, '_emit', lambda *args, **kwargs: 'unused')
    ids = sim.st.living()
    sim.st.wealth[ids] = 0.
    old = deepcopy(sim.ecology.settlements)
    for row in old.values():
        row['livestock'] = 0.
        row['crop_area'] = 0.
    before = deepcopy(sim.community['economy']['settlements'][0]['crops'])
    paid = economy.prepare(sim, sim.ecology, ids, old, np.full((64, 4), .3), np.full((64, 4), .3))
    assert not paid['cost'].any()
    economy.finish(sim, ids, np.zeros((len(ids), 4)), np.zeros(len(ids)), np.zeros(len(ids)))
    assert before == sim.community['economy']['settlements'][0]['crops']
    assert sim.community['economy']['settlements'][0]['herd']['generation'] == 0


def test_founding_inherits_actual_varieties_without_aliasing_or_new_stocks():
    sim = world()
    parent = sim.community['economy']['settlements'][0]
    parent['crops']['roots']['dry_tolerance'] = .8
    parent['herd']['hardiness'] = .7
    child = sim.st.add(4., 4., parent=0, year=sim.year)
    agents = np.flatnonzero(sim.pop.settlement[:sim.pop.n] == 0)[:4]
    sim.pop.settlement[agents] = child
    ecology.settlement_founded(sim, child)
    economy.refresh(sim)  # End-census refresh may discover the colony first.
    before = sum(r['livestock'] for r in sim.ecology.settlements.values())
    economy.settlement_founded(sim, child, 0, agents)
    new = sim.community['economy']['settlements'][child]
    assert new['crops']['roots'] == parent['crops']['roots']
    assert new['herd'] == parent['herd']
    new['crops']['roots']['dry_tolerance'] = .2
    assert parent['crops']['roots']['dry_tolerance'] == .8
    assert sum(r['livestock'] for r in sim.ecology.settlements.values()) == before


def test_ecology_uses_varieties_and_paid_selection_without_creating_food(monkeypatch):
    sim = world(breeding_enabled=True)
    plain = world(breeding_enabled=False)
    for candidate in (sim, plain):
        candidate.year = 1
        candidate.st.wealth[:candidate.st.n] = 100.
        candidate.community['economy']['memberships'][:] = 0
    monkeypatch.setattr(ecology, '_seasons', lambda *args: (np.full((64, 4), .3), np.full((64, 4), .2)))
    old = deepcopy(sim.ecology.settlements)
    before_rng = deepcopy(sim.rng.bit_generator.state)
    ecology.advance(sim)
    ecology.advance(plain)
    assert sim.rng.bit_generator.state == before_rng
    assert sim.ecology.settlements[0]['harvest'] != plain.ecology.settlements[0]['harvest']
    selection = sim.community['economy']['settlements'][0]
    assert selection['selection_cost'] > 0
    assert sim.st.wealth[0] < plain.st.wealth[0]
    assert any(s['generation'] > 0 for s in selection['crops'].values())
    assert sim.ecology.settlements[0]['labor_penalty'] > plain.ecology.settlements[0]['labor_penalty']
    for sid, row in sim.ecology.settlements.items():
        assert old[sid]['food_reserves'] + row['food_produced'] + row['food_imports'] == pytest.approx(
            row['food_reserves'] + row['food_consumed'] + row['food_spoiled'] + row['food_exports'])
    economy.validate(sim)
    ecology.validate_state(sim)


def test_affiliations_change_which_real_subsistence_policy_gets_funded(monkeypatch):
    farmers, merchants = world(breeding_enabled=False), world(breeding_enabled=False)
    for sim, group in ((farmers, 0), (merchants, 1)):
        sim.year = 1
        sim.st.wealth[:sim.st.n] = 100.
        sim.community['economy']['memberships'][:] = group
        for sid, row in sim.ecology.settlements.items():
            row['food_support'] = .6
            row['woodland'] = sim.ecology.baselines[sid]['woodland'] * .1
            row['wildlife'] = sim.ecology.baselines[sid]['wildlife'] * .1
    monkeypatch.setattr(ecology, '_seasons', lambda *args: (np.full((64, 4), .25), np.full((64, 4), .3)))
    ecology.advance(farmers)
    ecology.advance(merchants)
    assert farmers.ecology.settlements[0]['policy']['choice'] != merchants.ecology.settlements[0]['policy']['choice']
    votes = [e for e in farmers.events.community if e['type'] == 'faction_decision']
    assert votes and votes[0]['detail']['vote']['counts']['agrarian'] == 25
    assert any(link['source_key'] == votes[0]['detail']['key']
               for event in farmers.events.subsistence for link in event['detail'].get('links', []))


@pytest.mark.parametrize('damage', ['member', 'origin', 'trait', 'missing_crop', 'faction_shape',
                                  'vote', 'speaker', 'founding', 'source'])
def test_invalid_affiliations_and_varieties_are_rejected(damage):
    sim = world()
    value = sim.community['economy']
    if damage == 'member': value['memberships'][0] = 4
    elif damage == 'origin': value['settlements'][0]['herd']['origin'] = sim.st.n + 1
    elif damage == 'trait': value['settlements'][0]['crops']['roots']['dry_tolerance'] = float('nan')
    elif damage == 'missing_crop': value['settlements'][0]['crops'].pop('roots')
    elif damage == 'faction_shape': value['settlements'][0]['factions']['agrarian'] = []
    elif damage == 'vote': value['settlements'][0]['last_decision'] = {'winner': 'fiction'}
    elif damage == 'speaker': value['settlements'][0]['factions']['agrarian']['speaker'] = None
    elif damage == 'founding': value['settlements'][0]['founding_inherited'] = 'invented'
    else: value['settlements'][0]['last_selection_key'] = 'unrecorded'
    with pytest.raises(ValueError):
        economy.validate(sim)


def test_affiliations_inherit_and_follow_real_people_but_can_be_disabled():
    sim = world(faction_inheritance=1.)
    state = sim.community['economy']
    state['memberships'][0] = 2
    child = sim.pop.add(sim.pop.traits[0:1].copy(), np.array([0]), np.array([0]),
                        np.array([0]), np.array([-1]), sim.year)[0]
    economy.refresh(sim)
    assert state['memberships'][child] == 2
    assert sum(f['members'] for f in economy.settlement_details(sim, 0)['factions']) == 25
    sim.pop.age[child] = 18
    sim.pop.settlement[child] = 1
    economy.refresh(sim)
    assert sum(f['members'] for f in economy.settlement_details(sim, 1)['factions']) == 26
    sim.cfg = replace(sim.cfg, community=replace(sim.cfg.community, factions_enabled=False))
    economy.refresh(sim)
    economy.validate(sim)
    assert 'factions' not in economy.settlement_details(sim, 1)
    assert np.all(state['memberships'] == -1)


def test_funded_selection_has_an_exact_source_link_and_zero_rate_has_no_cost():
    sim = world()
    sim.year = 1
    sim.st.wealth[:sim.st.n] = 100.
    sim.community['economy']['memberships'][:] = 0
    ecology.advance(sim)
    decisions = {e['detail']['key']: e for e in sim.events.community if e['type'] == 'faction_decision'}
    selections = [e for e in sim.events.community if e['type'] == 'breeding_selected']
    assert selections
    for selected in selections:
        source = selected['detail']['links'][0]['source_key']
        assert decisions[source]['detail']['choice'] == 'select_varieties'
        assert decisions[source]['settlement'] == selected['settlement']
    zero = world(breeding_rate=0.)
    zero.year = 1
    ecology.advance(zero)
    assert all(row['selection_cost'] == 0 for row in zero.community['economy']['settlements'].values())


def test_funded_selection_cannot_resume_without_its_exact_decision_source():
    sim = world()
    sim.year = 1
    sim.community['economy']['memberships'][:] = 0
    sim.st.wealth[:sim.st.n] = 100.
    ecology.advance(sim)
    row = sim.community['economy']['settlements'][0]
    assert row['selection_year'] == 1
    row['selection_decision_key'] = None
    with pytest.raises(ValueError):
        economy.validate(sim)


@pytest.mark.parametrize('feature', [None, 'factions_enabled', 'breeding_enabled'])
def test_thirty_years_keep_real_census_and_stock_ledgers_with_independent_features(feature):
    from mores import community
    options = {feature: False} if feature else {}
    sim = world(**options)
    sim.cfg = replace(sim.cfg, ecology=replace(sim.cfg.ecology, biodiversity_enabled=True))
    from mores import biota
    sim.ecology.biodiversity = biota.initialize(sim, sim.ecology)
    for _ in range(30):
        before = sum(row['food_reserves'] for row in sim.ecology.settlements.values())
        sim.step()
        ecology.validate_state(sim)
        community.validate(sim)
        rows = list(sim.ecology.settlements.values())
        assert before + sum(r['food_produced'] + r['food_imports'] for r in rows) == pytest.approx(
            sum(r['food_reserves'] + r['food_consumed'] + r['food_spoiled'] + r['food_exports']
                + r.get('festival_food_spent', 0.) for r in rows))
        assert sum(r['population'] for r in rows) == len(sim.pop.living())
        for sid in range(sim.st.n):
            public = economy.settlement_details(sim, sid)
            if feature != 'factions_enabled':
                living = sim.pop.living()
                adults = living[(sim.pop.settlement[living] == sid) & (sim.pop.age[living] >= sim.cfg.community.adult_age)]
                assert sum(f['members'] for f in public['factions']) == len(adults)
            json.dumps(public, allow_nan=False)
