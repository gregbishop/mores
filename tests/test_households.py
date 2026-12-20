"""Households follow actual people and spend only existing food and stores."""
from copy import deepcopy
from dataclasses import replace
import json

import numpy as np
import pytest

from mores import households
from mores.engine import Simulation, YearEvents
from .conftest import tiny_config


def world(monkeypatch, **options):
    cfg = tiny_config(3, 4)
    cfg = replace(cfg, ecology=replace(cfg.ecology, enabled=True, grid_side=8),
                  migration=replace(cfg.migration, rate=0., range=24.))
    sim = Simulation(cfg)
    sim.cfg = replace(cfg, life=replace(cfg.life, enabled=True, **options))
    sim.life = {}
    sim.life['households'] = households.initialize(sim)
    sim.st.x[:4], sim.st.y[:4] = [0., 6., 12., 31.], [0., 0., 0., 31.]
    sim._refresh_geometry()

    def emit(sim, sid, kind, detail, *, other=None, phase='end'):
        if not hasattr(sim.events, 'life'):
            sim.events.life = []
        key = f'life:{sim.year}:{sid}:{kind}:{len(sim.events.life)}'
        sim.events.life.append({'type': kind, 'settlement': sid, 'other': other,
                               'year': sim.year, 'phase': phase,
                               'detail': {**deepcopy(detail), 'key': key}})
        return key
    monkeypatch.setattr(households, '_emit', emit)
    return sim


def feed(sim, year, ratio):
    sim.year = year
    sim.events = YearEvents(year=year)
    counts = sim.settlement_counts()
    for sid, row in sim.ecology.settlements.items():
        actual = ratio.get(sid, 1.) if isinstance(ratio, dict) else ratio
        row.update(year=year, food_population=int(counts[sid]),
                   food_consumed=float(counts[sid]) * actual, food_support=actual)
    households.after_harvest(sim)


def test_initial_households_are_honest_co_residents_and_birth_follows_real_mother(monkeypatch):
    sim = world(monkeypatch)
    state = sim.life['households']
    assert all(group['formation'] == 'co_resident' for group in state['groups'].values())
    assert np.all(sim.pop.mother[:sim.pop.n] == -1)
    assert np.all(sim.pop.father[:sim.pop.n] == -1)
    before_rng = deepcopy(sim.rng.bit_generator.state)
    mother, father = 1, 5
    child = sim.pop.add(sim.pop.traits[[mother]], np.array([0]), np.array([0]),
                        np.array([mother]), np.array([father]), sim.year)[0]
    households.finish_year(sim)
    assert state['membership'][child] == state['membership'][mother]
    assert state['membership'][mother] != state['membership'][father]
    assert sim.rng.bit_generator.state == before_rng
    households.validate(sim)


def test_actual_consumption_is_allocated_once_and_sustained_deprivation_kills_recorded_people(monkeypatch):
    sim = world(monkeypatch, starvation_risk=1.)
    before_rng = deepcopy(sim.rng.bit_generator.state)
    before_reserves = [row['food_reserves'] for row in sim.ecology.settlements.values()]
    feed(sim, 1, 0.)
    state = sim.life['households']
    np.testing.assert_allclose(state['nutrition'], .88)
    assert sim.events.deaths == 0
    assert all(row['food_allocated'] == 0. for row in state['allocations'].values())
    households.after_harvest(sim)
    np.testing.assert_allclose(state['nutrition'], .88)
    death_events = []
    for year in range(2, 11):
        feed(sim, year, 0.)
        death_events.extend(event for event in getattr(sim.events, 'life', []) if event['type'] == 'starvation_deaths')
        households.finish_year(sim)
    assert sim.pop.living().size < sim.pop.n
    dead = np.flatnonzero(~sim.pop.alive[:sim.pop.n])
    assert np.all(sim.pop.died[dead] >= 7)
    assert death_events
    assert set(pid for event in death_events for pid in event['detail']['agents']) == set(dead)
    assert sim.rng.bit_generator.state == before_rng
    assert before_reserves == [row['food_reserves'] for row in sim.ecology.settlements.values()]
    households.validate(sim)


def test_food_recovery_restores_personal_nutrition_and_closes_the_exact_hunger_episode(monkeypatch):
    sim = world(monkeypatch, starvation_risk=0.)
    for year in range(1, 6):
        feed(sim, year, 0.)
    state = sim.life['households']
    episode = state['groups'][0]['hunger_keys'][0]
    assert np.all(households.fertility_multiplier(sim, sim.pop.living()) < 1.)
    recovery_events = []
    for year in range(6, 15):
        feed(sim, year, 1.)
        recovery_events.extend(event for event in getattr(sim.events, 'life', []) if event['type'] == 'household_recovered')
    assert np.all(state['nutrition'] == 1.)
    assert np.all(households.nutrition_multiplier(sim, sim.st.living()) == 1.)
    assert any(link['source_key'] == episode for event in recovery_events for link in event['detail']['links'])
    assert sum(row['food_allocated'] for row in state['allocations'].values()) == sim.pop.living().size
    households.validate(sim)


def test_household_flight_and_return_move_actual_people_and_conserve_all_stocks(monkeypatch):
    sim = world(monkeypatch, starvation_risk=0., return_years=2)
    state = sim.life['households']
    family = np.flatnonzero(state['membership'] == 0)
    for year in range(1, 6):
        feed(sim, year, {0: 0., 1: 1., 2: 1., 3: 1.})
    # Only this actual household is in sustained danger; healthy neighbors stay.
    state['nutrition'][:] = 1.
    state['deficit_years'][:] = 0
    state['nutrition'][family] = .4
    state['deficit_years'][family] = 5
    sim.st.wealth[:4] = [100., 80., 50., 10.]
    sums = lambda: (float(sim.st.wealth.sum()),
        sum(row['food_reserves'] for row in sim.ecology.settlements.values()),
        sum(row['livestock'] for row in sim.ecology.settlements.values()))
    before, rng = sums(), deepcopy(sim.rng.bit_generator.state)
    households.movement(sim)
    assert len(set(sim.pop.settlement[family])) == 1
    destination = int(sim.pop.settlement[family[0]])
    assert destination in {1, 2}
    assert np.all(state['refuge_origin'][family] == 0)
    fled = next(event for event in sim.events.life if event['type'] == 'household_fled')
    assert set(fled['detail']['agents']) == set(family)
    assert fled['detail']['transfers']['food']['amount'] > 0
    assert sums() == pytest.approx(before)
    assert sim.events.migrations == len(family)
    assert sim.rng.bit_generator.state == rng
    for year in (6, 7):
        feed(sim, year, 1.)
        households.movement(sim)
        households.finish_year(sim)
    assert np.all(sim.pop.settlement[family] == 0)
    assert np.all(state['refuge_origin'][family] == -1)
    assert any(event['type'] == 'household_returned' for event in sim.events.life)
    assert sums() == pytest.approx(before)
    households.validate(sim)


def test_external_founding_separates_a_real_household_and_reunion_does_not_revive_abandoned_ids(monkeypatch):
    sim = world(monkeypatch)
    state = sim.life['households']
    family = np.flatnonzero(state['membership'] == 0)
    sim.pop.settlement[family[0]] = 1
    households.finish_year(sim)
    separated = next(event for event in sim.events.life if event['type'] == 'household_separated')
    assert separated['detail']['household'] == 0
    assert set(separated['detail']['locations']) == {0, 1}
    sim.pop.settlement[family[0]] = 0
    households.finish_year(sim)
    reunited = next(event for event in sim.events.life if event['type'] == 'household_reunited')
    assert reunited['detail']['links'][0]['source_key'] == separated['detail']['key']
    # A dead destination is never a legal return, even with a saved family origin.
    state['refuge_origin'][family] = 1
    state['displaced_since'][family] = 0
    sim.pop.alive[:sim.pop.n] &= sim.pop.settlement[:sim.pop.n] != 1
    sim._cull_empty_settlements()
    sim.year = 20
    households.movement(sim)
    assert not sim.st.alive[1]
    assert np.all(sim.pop.settlement[family] == 0)


def test_separated_household_can_reunite_after_a_real_wait_at_an_occupied_home(monkeypatch):
    sim = world(monkeypatch, return_years=2)
    state = sim.life['households']
    family = np.flatnonzero(state['membership'] == 0)
    sim.year = 1
    sim.pop.settlement[family[0]] = 1
    households.finish_year(sim)
    key = state['groups'][0]['separation_key']
    sim.year = 2
    households.movement(sim)
    assert sim.pop.settlement[family[0]] == 1
    sim.year = 3
    households.movement(sim)
    assert np.all(sim.pop.settlement[family] == 0)
    reunited = next(event for event in sim.events.life if event['type'] == 'household_reunited')
    assert reunited['detail']['links'][0]['source_key'] == key


def test_recovered_homecoming_is_blocked_by_an_actual_project_for_at_most_two_years(monkeypatch):
    sim = world(monkeypatch, return_years=1)
    state = sim.life['households']
    family = np.flatnonzero(state['membership'] == 0)
    sim.year = 1
    sim.pop.settlement[family] = 1
    state['refuge_origin'][family] = 0
    state['displaced_since'][family] = 1
    state['groups'][0]['flight_keys'][0] = 'life:1:0:household_fled:0'
    households.finish_year(sim)
    before_rng = deepcopy(sim.rng.bit_generator.state)
    sim.cfg = replace(sim.cfg, migration=replace(sim.cfg.migration, rate=.5))
    monkeypatch.setattr(households, '_draw', lambda sim, purpose, hid, *rest: 0. if hid == 0 else 1.)
    monkeypatch.setattr(households, '_departure_restriction', lambda sim, origin, agents: {
        'source_key': 'life:1:1:project_started:1', 'reason': 'unfinished_project',
        'remaining_years': 2, 'labor_fraction': .12, 'people': len(agents),
        'adults': agents.tolist()})
    sim.year = 2
    households.movement(sim)
    blocked = next(event for event in sim.events.life if event['type'] == 'household_return_blocked')
    assert blocked['detail']['blocked_until'] == 4
    assert blocked['detail']['links'][0]['source_key'] == 'life:1:1:project_started:1'
    assert np.all(sim.pop.settlement[family] == 1)
    for year in (3, 4):
        sim.year = year
        households.movement(sim)
    assert np.all(sim.pop.settlement[family] == 0)
    assert sum(event['type'] == 'household_return_blocked' for event in sim.events.life) == 1
    assert sim.rng.bit_generator.state == before_rng
    households.validate(sim)


def test_occupation_flight_cites_an_observed_occupation_without_inventing_a_conquest_year(monkeypatch):
    sim = world(monkeypatch)
    sim.year = 12
    sim.st.conqueror[0] = 3
    sim.st.subjugated_until[0] = 20
    source = 'life:12:0:occupation_observed:0'
    sim.life['governance'] = {'settlements': {0: {'occupation': {
        'occupier': 3, 'since': None, 'observed_year': 12, 'event_key': source, 'source_key': None}}}}
    households.movement(sim)
    events = [event for event in sim.events.life if event['type'] == 'household_fled']
    assert events and all(event['detail']['reason'] == 'occupation' for event in events)
    assert all(event['detail']['links'][0]['source_key'] == source for event in events)


def test_branch_activation_records_current_co_residence_without_prior_hunger_or_displacement(monkeypatch):
    sim = world(monkeypatch)
    sim.year = 30
    sim.life['households'] = None
    households.reconcile(sim)
    state = sim.life['households']
    assert state['activated_at'] == 30
    assert np.all(state['nutrition'] == 1.)
    assert np.all(state['refuge_origin'] == -1)
    assert all(group['formed_year'] == 30 for group in state['groups'].values())
    households.validate(sim)
    sim.cfg = replace(sim.cfg, life=replace(sim.cfg.life, households_enabled=False))
    households.reconcile(sim)
    assert sim.life['households'] is None
    np.testing.assert_array_equal(households.fertility_multiplier(sim, sim.pop.living()), 1.)
    households.validate(sim)


@pytest.mark.parametrize('damage', [
    lambda state: state.pop('membership'),
    lambda state: state['membership'].__setitem__(0, -1),
    lambda state: state['nutrition'].__setitem__(0, np.nan),
    lambda state: state['nutrition'].__setitem__(0, 1.1),
    lambda state: state['deficit_years'].__setitem__(0, 100),
    lambda state: state['groups'][0].pop('separation_key'),
    lambda state: state['groups'][0]['hunger_keys'].update({0: 'life:200:0:household_hunger:1'}),
    lambda state: state['groups'][0].update(home=True),
    lambda state: state['groups'][0].update(blocked_returns={0: {'blocked_until': 1000}}),
])
def test_malformed_household_checkpoint_is_rejected_without_repair(monkeypatch, damage):
    sim = world(monkeypatch)
    damage(sim.life['households'])
    with pytest.raises(ValueError):
        households.validate(sim)


def test_food_allocation_audit_detects_extra_consumption_and_duplicate_people(monkeypatch):
    sim = world(monkeypatch)
    feed(sim, 1, .5)
    state = sim.life['households']
    assert sum(row['food_allocated'] for row in state['allocations'].values()) == 50.
    state['allocations'][0]['food_allocated'] += 1.
    with pytest.raises(ValueError, match='food'):
        households.validate(sim)


def test_first_bad_harvest_does_not_immediately_add_chronic_health_penalties(monkeypatch):
    sim = world(monkeypatch, nutrition_decline=1., starvation_risk=1.)
    feed(sim, 1, 0.)
    assert np.all(sim.life['households']['nutrition'] == 0.)
    assert np.all(households.fertility_multiplier(sim, sim.pop.living()) == 1.)
    assert sim.events.deaths == 0
    feed(sim, 2, 1.)
    assert np.all(households.fertility_multiplier(sim, sim.pop.living()) == 1.)


def test_public_group_keeps_actual_move_and_return_source_keys(monkeypatch):
    sim = world(monkeypatch, return_years=1)
    state = sim.life['households']
    family = np.flatnonzero(state['membership'] == 0)
    for year in range(1, 6):
        feed(sim, year, {0: 0.})
    state['nutrition'][4:] = 1.
    state['deficit_years'][4:] = 0
    households.movement(sim)
    destination = int(sim.pop.settlement[family[0]])
    group = next(group for group in households.settlement_details(sim, destination)['groups'] if group['id'] == 0)
    assert group['last_move_key'] == group['flight_keys']['0']
    feed(sim, 6, 1.)
    households.movement(sim)
    group = next(group for group in households.settlement_details(sim, 0)['groups'] if group['id'] == 0)
    event = next(event for event in sim.events.life if event['type'] == 'household_returned')
    assert group['last_return_key'] == event['detail']['key']
    assert group['last_move']['agents'] == family.tolist()


def test_actual_paid_project_delays_return_without_double_charging_and_releases_when_stalled(monkeypatch):
    from mores import construction
    sim = world(monkeypatch, return_years=1)
    state = sim.life['households']
    family = np.flatnonzero(state['membership'] == 0)
    sim.year = 1
    sim.pop.settlement[family] = 1
    state['refuge_origin'][family] = 0
    state['displaced_since'][family] = 1
    state['groups'][0]['flight_keys'][0] = 'life:1:0:household_fled:0'
    households.finish_year(sim)
    sim.life['construction'] = construction.initialize(sim)
    for row in sim.life['construction']['settlements'].values():
        row['materials'] = 1.
    sim.st.wealth[:4] = 100.
    sim.year = 2
    construction.begin_year(sim)
    project = sim.life['construction']['settlements'][1]['project']
    assert project['funded_year'] == 2
    before = deepcopy(project)
    households.movement(sim)
    assert np.all(sim.pop.settlement[family] == 1)
    assert project == before  # movement charges neither extra stages nor labor
    public = households.payload(sim)
    assert json.loads(json.dumps(public, allow_nan=False)) == public
    households.validate(sim)
    sim.year = 3
    sim.st.wealth[:] = 0.
    construction.begin_year(sim)
    assert project['status'] == 'stalled'
    households.movement(sim)
    assert np.all(sim.pop.settlement[family] == 0)
    households.validate(sim)


def test_founding_move_has_its_own_household_record_linked_to_the_actual_foundation(monkeypatch):
    sim = world(monkeypatch)
    state = sim.life['households']
    family = np.flatnonzero(state['membership'] == 0)
    sim.year = 1
    sim.pop.settlement[family[:2]] = 1
    source = 'founding:1:1'
    sim.events.foundings.append({'settlement': 1, 'parent': 0, 'detail': {'key': source}})
    before = sum(row['food_reserves'] for row in sim.ecology.settlements.values())
    households.finish_year(sim)
    moved = next(event for event in sim.events.life if event['type'] == 'household_moved')
    assert moved['detail']['agents'] == family[:2].tolist()
    assert moved['detail']['links'][0]['source_key'] == source
    assert state['groups'][0]['last_move_key'] == moved['detail']['key']
    assert before == sum(row['food_reserves'] for row in sim.ecology.settlements.values())
    households.validate(sim)


@pytest.mark.parametrize('field,value', [('last_move_key', 'life:900:0:household_moved:0'),
    ('last_move', {'year': 0}), ('last_return_key', 42), ('last_reunion_key', 'anything')])
def test_required_recent_evidence_is_strictly_validated(monkeypatch, field, value):
    sim = world(monkeypatch)
    sim.life['households']['groups'][0][field] = value
    with pytest.raises(ValueError):
        households.validate(sim)


def test_base_conquest_still_allows_flight_when_optional_occupation_records_are_disabled(monkeypatch):
    sim = world(monkeypatch, occupation_enabled=False)
    sim.year = 1
    sim.st.conqueror[0] = 3
    sim.life['governance'] = {'settlements': {0: {'occupation': None}}}
    households.movement(sim)
    assert all(event['detail']['links'] == [] for event in sim.events.life if event['type'] == 'household_fled')
    households.validate(sim)


def test_migrants_can_use_actual_completed_granary_room_without_creating_food(monkeypatch):
    from mores import construction
    sim = world(monkeypatch)
    sim.life['construction'] = construction.initialize(sim)
    sim.life['construction']['settlements'][1]['structures']['granary'].update(
        condition=1., capacity=100., completed=0, event_key='life:0:1:project_completed:0')
    source, target = sim.ecology.settlements[0], sim.ecology.settlements[1]
    source['food_reserves'] = 25.
    target['food_reserves'] = (25 + 4) * sim.cfg.ecology.storage_years
    before = source['food_reserves'] + target['food_reserves']
    transfer = households._transfer(sim, 0, 1, 4, 25)
    assert transfer['food']['amount'] == pytest.approx(4.)
    assert source['food_reserves'] + target['food_reserves'] == pytest.approx(before)


def test_actual_conquest_leaves_residents_and_fugitives_without_a_forced_survivor_quota():
    from mores import life
    from .test_life_checkpoint import life_config
    cfg = life_config(False)
    cfg = replace(cfg, population=replace(cfg.population, birth_rate=0., death_rate_base=0.),
        migration=replace(cfg.migration, rate=0.), war=replace(cfg.war, rate=0.),
        settlements=replace(cfg.settlements, founding_rate=0.))
    sim = Simulation(cfg)
    sim.st.x[:4], sim.st.y[:4] = [0., 5., 10., 15.], [0., 0., 0., 0.]
    sim._refresh_geometry()
    sim.step()
    sim._resolve_conquest(0, 1)
    life.finish_year(sim)
    survived = int(sim.settlement_counts()[1])
    sim.step()
    remained = int(sim.settlement_counts()[1])
    assert 0 < remained < survived
    assert sim.st.alive[1] and sim.st.conqueror[1] == 0
    assert any(event['type'] == 'tribute_paid' and event['settlement'] == 1 for event in sim.events.life)
    flight = [event for event in sim.events.life if event['type'] == 'household_fled' and event['settlement'] == 1]
    assert flight
    for event in flight:
        decision = event['detail']['occupation_decision']
        assert decision['draw'] < decision['probability'] < 1.
        assert decision['source_key'] == event['detail']['links'][0]['source_key']
    sim.step()
    assert sim.settlement_counts()[1] == remained  # unchanged conditions, same episode decision
    households.validate(sim)
