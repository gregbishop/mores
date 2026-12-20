"""Competing intentions must change real choices without inventing resources or kin."""
from copy import deepcopy
from dataclasses import replace

import numpy as np
import pytest

from mores import checkpoint, homecoming, households, life
from mores.config import ConfigError
from mores.engine import Simulation, YearEvents
from .test_homecoming_goals import displaced, goal


def competing(*, patience=20):
    sim, party = displaced(patience=patience)
    sim.cfg = replace(sim.cfg, life=replace(sim.cfg.life, competing_goals_enabled=True))
    life.reconcile(sim)
    sim.pop.age[party] = 30
    return sim, party


def choose(sim, party, year=3, *, home_food=.85, host_food=1.2):
    sim.year = sim.life['year'] = year
    sim.events = YearEvents(year=year)
    for sid, row in sim.ecology.settlements.items():
        row['food_population'] = int(np.sum(sim.pop.alive & (sim.pop.settlement == sid)))
        row['food_support'] = home_food if sid == 0 else host_food
    homecoming.prepare(sim)
    held = homecoming.pursue(sim, 0, party, 1, {})
    households.finish_year(sim)
    return held


def test_food_can_delay_a_feasible_return_without_consumption_or_randomness():
    sim, party = competing()
    stores = lambda: (float(sim.st.wealth.sum()), sum(r['food_reserves'] for r in sim.ecology.settlements.values()),
                      sum(r['livestock'] for r in sim.ecology.settlements.values()))
    before, rng = stores(), deepcopy(sim.rng.bit_generator.state)
    choose(sim, party)
    assert np.all(sim.pop.settlement[party] == 1)
    decision = goal(sim)['decisions'][-1]
    assert decision['reason'] == 'food_priority'
    assert decision['tradeoff']['without_competing'] == 'return'
    assert decision['tradeoff']['changed'] is True
    assert decision['tradeoff']['costs']
    assert stores() == before
    assert sim.rng.bit_generator.state == rng
    homecoming.validate(sim)


def test_children_can_change_the_choice_in_the_same_food_conditions():
    adult, party = competing()
    child, children = competing()
    child.pop.age[children] = 8
    # Adequacy at home after arrival is 0.9; all adults prefer home, children tip food priority.
    current = np.sum(adult.pop.alive & (adult.pop.settlement == 0))
    support = .9 * (current + len(party)) / current
    choose(adult, party, home_food=support)
    choose(child, children, home_food=support)
    assert goal(adult)['decisions'][-1]['choice'] == 'return'
    assert goal(child)['decisions'][-1]['choice'] == 'wait'
    assert goal(child)['decisions'][-1]['tradeoff']['children'] == len(children)


def test_actual_parent_ties_can_favor_staying_and_then_accepting_a_new_home():
    sim, party = competing(patience=4)
    outsider = next(int(pid) for pid in sim.pop.living() if sim.pop.settlement[pid] == 1 and pid not in party)
    sim.pop.mother[party[0]] = outsider
    choose(sim, party, 5, home_food=1.6)
    decision = goal(sim)['decisions'][-1]
    assert decision['choice'] == 'settle'
    assert decision['reason'] == 'connection_priority'
    assert decision['tradeoff']['contacts'][0]['basis'] == 'parent'
    assert goal(sim)['status'] == 'settled'
    assert not goal(sim)['returned']
    assert np.all(sim.life['households']['refuge_origin'][party] == -1)
    homecoming.validate(sim)


def test_co_residence_does_not_invent_connection_evidence():
    sim, party = competing()
    choose(sim, party, home_food=1.6)
    assert goal(sim)['decisions'][-1]['tradeoff']['contacts'] == []
    assert np.all(sim.pop.settlement[party] == 0)


def test_unsafe_host_cannot_win_or_prevent_emergency_refuge():
    sim, party = competing(patience=2)
    held = choose(sim, party, 5, home_food=.2, host_food=.2)
    assert held == set()
    assert goal(sim)['status'] == 'active'
    assert goal(sim)['decisions'][-1]['choice'] == 'wait'


def test_off_keeps_old_behavior_and_branch_activation_is_current():
    sim, party = displaced()
    choose(sim, party)
    assert np.all(sim.pop.settlement[party] == 0)
    assert 'tradeoff' not in goal(sim)['decisions'][-1]
    active, party = competing()
    assert goal(active)['competing']['activated_at'] == 1
    choose(active, party)
    natural = Simulation(active.cfg)
    natural.run(10)
    restored, _, _ = checkpoint.loads(checkpoint.dumps(natural))
    assert checkpoint.encode(natural.step()) == checkpoint.encode(restored.step())
    active.cfg = replace(active.cfg, life=replace(active.cfg.life, competing_goals_enabled=False))
    life.reconcile(active)
    assert 'competing' not in goal(active)
    homecoming.validate(active)


@pytest.mark.parametrize('field,value', [('competing_goals_enabled', 1), ('goal_food_weight', float('nan')),
                                       ('goal_home_weight', -1), ('goal_connection_weight', 6)])
def test_goal_configuration_is_bounded(field, value):
    sim, _ = displaced()
    with pytest.raises(ConfigError):
        replace(sim.cfg, life=replace(sim.cfg.life, **{field:value})).validate()


def test_corrupt_comparison_is_rejected():
    sim, party = competing()
    choose(sim, party)
    goal(sim)['decisions'][-1]['tradeoff']['changed'] = False
    with pytest.raises(ValueError, match='competing'):
        homecoming.validate(sim)


def test_a_recorded_positive_tie_has_an_exact_source_and_dead_contacts_are_excluded():
    from mores import relationships
    sim, party = competing()
    sim.cfg = replace(sim.cfg, life=replace(sim.cfg.life, relationships_enabled=True))
    relationships.reconcile(sim)
    outsider = next(int(pid) for pid in sim.pop.living() if sim.pop.settlement[pid] == 1 and pid not in party)
    person = int(party[0])
    relationships.contact(sim, person, outsider)
    row = relationships.tie(sim, person, outsider)
    row['trust'] = row['affection'] = 1.
    source = row['event_key']
    choose(sim, party, home_food=1.6)
    step = goal(sim)['decisions'][-1]
    assert step['reason'] == 'connection_priority'
    assert step['tradeoff']['contacts'][0]['source_key'] == source
    event = next(e for e in sim.events.life if e['type'] == 'homecoming_decision')
    assert any(link['source_key'] == source for link in event['detail']['links'])
    homecoming.validate(sim)
    sim.pop.alive[outsider] = False
    choose(sim, party, 4, home_food=1.6)
    assert goal(sim)['decisions'][-1]['tradeoff']['contacts'] == []
    assert np.all(sim.pop.settlement[party] == 0)


def test_funded_work_delays_a_preferred_return_for_only_the_existing_bound(monkeypatch):
    sim, party = competing()
    monkeypatch.setattr(households, '_departure_restriction', lambda *args: {
        'source_key': 'life:2:1:project_started:0', 'reason': 'unfinished_project',
        'remaining_years': 2, 'labor_fraction': .12})
    for year in (3, 4):
        choose(sim, party, year, home_food=1.6)
        step = goal(sim)['decisions'][-1]
        assert step['choice'] == 'wait' and step['reason'] == 'funded_work'
        assert step['tradeoff']['preferred'] == 'return'
        assert step['tradeoff']['chosen'] == 'wait'
        assert not step['tradeoff']['changed']
    choose(sim, party, 5, home_food=1.6)
    assert np.all(sim.pop.settlement[party] == 0)


def test_recovery_wait_cannot_be_outvoted_and_food_unknown_is_explicit():
    sim, party = competing()
    choose(sim, party, 2, home_food=1.6)
    assert goal(sim)['decisions'][-1]['choice'] == 'wait'
    assert not goal(sim)['decisions'][-1]['tradeoff']['options'][0]['feasible']
    sim.ecology = None
    sim.year = 3
    from mores.competing_goals import evaluate
    choice, _, evidence = evaluate(sim, goal(sim), party, 1, 2, True)
    assert choice == 'return'
    assert all(not row['food']['observed'] for row in evidence['options'])


@pytest.mark.parametrize('corruption', ['score', 'food', 'parent', 'marker'])
def test_fabricated_measurements_or_missing_state_are_rejected(corruption):
    sim, party = competing()
    choose(sim, party)
    data = goal(sim)['decisions'][-1]['tradeoff']
    if corruption == 'score': data['options'][0]['score'] += 1
    elif corruption == 'food': data['options'][0]['food']['adequacy'] = float('nan')
    elif corruption == 'parent':
        data['contacts'] = [{'person':int(party[0]), 'other_person':25, 'settlement':1, 'basis':'parent', 'strength':1.}]
    else: del goal(sim)['competing']
    with pytest.raises(ValueError, match='competing'):
        homecoming.validate(sim)


def test_observing_changed_contacts_cannot_add_an_identical_wait_event():
    sim, party = competing()
    choose(sim, party, 3, home_food=.2)
    first = goal(sim)['decisions'][-1]['event_key']
    outsider = next(int(pid) for pid in sim.pop.living() if sim.pop.settlement[pid] == 1 and pid not in party)
    sim.pop.mother[party[0]] = outsider
    choose(sim, party, 4, home_food=.2)
    assert goal(sim)['decisions'][-1]['event_key'] == first
    assert not any(e['type'] == 'homecoming_decision' for e in sim.events.life)
