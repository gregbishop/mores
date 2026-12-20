from copy import deepcopy
from dataclasses import replace

import numpy as np
import pytest

from mores import checkpoint, life
from mores.causality import _life_mechanisms
from mores.place_names import PlaceNames
from mores.story_selection import life_turning
from mores.workshop_life import project_life
from .test_competing_goals import competing, choose


def history(*, children=False, home_adequacy=None, host_connection=False):
    sim, party = competing()
    if children:
        sim.pop.age[party] = 8
    if host_connection:
        sim.cfg = replace(sim.cfg, life=replace(sim.cfg.life, goal_connection_weight=.4))
        sim.pop.mother[party[0]] = next(int(pid) for pid in sim.pop.living()
                                      if sim.pop.settlement[pid] == 1 and pid not in party)
    current = int(np.sum(sim.pop.alive & (sim.pop.settlement == 0)))
    food = .85 if home_adequacy is None else home_adequacy * (current + len(party)) / current
    events = list(sim.events.life)
    choose(sim, party, home_food=food)
    events += sim.events.life
    records = [{**event, 'event_id':i+1, 'run_id':7, 'trigger':'life', 'participants':[],
                'principals':[], 'causes':{}} for i,event in enumerate(events)]
    return sim, party, records


def test_choices_carry_alternatives_and_costs_into_why_census_and_story_selection():
    sim, _, events = history()
    decision = next(e for e in events if e['type'] == 'homecoming_decision')
    assert decision['detail']['changed'] is False  # ordinary eight-year timer also waits
    assert life_turning(decision)  # competing priorities changed the persistent-goal return
    descriptions = [r.get('description', '') for r in _life_mechanisms(decision)]
    assert any('Return home' in line for line in descriptions)
    assert any('not a harvest forecast' in line for line in descriptions)
    assert any('postponed' in line for line in descriptions)
    named = project_life(life.payload(sim), events, PlaceNames(7), 7, sim.year)
    step = named['settlements'][0]['homecoming'][0]['connections'][0]
    assert step['event']['citation']['event_id'] == decision['event_id']
    assert any('Return home' in line for line in step['notes'])
    assert any('postponed' in line for line in step['notes'])
    assert any('Food changed the preference' in line for line in step['notes'])
    assert any('Food changed the preference' in line for line in descriptions)


def test_food_effect_reaches_story_prose_without_changing_saved_evidence_or_state():
    from mores.autopilot_stories import _candidate
    from mores.competing_goals import preference_effects

    sim, party, events = history()
    decision = next(e for e in events if e['type'] == 'homecoming_decision')
    evidence = decision['detail']['tradeoff']
    before, state = deepcopy(events), checkpoint.dumps(sim)
    effects = preference_effects(evidence, party_size=len(party))
    assert effects['food_changed'] is True
    assert effects['children_changed'] is False
    assert effects['without_food'] == 'return'
    assert effects['preferred'] == 'stay'
    story = _candidate(7, events, events)
    displayed = next(e for e in story['events'] if e['type'] == 'homecoming_decision')
    assert 'Food changed the preference toward remaining here' in displayed['text']
    assert 'last annual supply' in displayed['text']
    for option in evidence['options']:
        assert f"{option['food']['adequacy']:.0%}" in displayed['text']
    assert displayed['citation'] == {'run_id': 7, 'event_id': decision['event_id']}
    assert events == before
    assert checkpoint.dumps(sim) == state


def test_strongest_food_advantage_is_not_mistaken_for_food_changing_the_preference():
    from mores.competing_goals import preference_effects

    _, party, events = history(host_connection=True)
    decision = next(e for e in events if e['type'] == 'homecoming_decision')
    assert decision['detail']['reason'] == 'food_priority'
    effects = preference_effects(decision['detail']['tradeoff'], party_size=len(party))
    assert effects['food_changed'] is False
    assert effects['without_food'] == effects['preferred'] == 'stay'
    assert any('even without the food priority' in note for note in effects['notes'])
    assert not any('Food changed the preference' in note for note in effects['notes'])


@pytest.mark.parametrize('children', [False, True])
def test_child_priority_explanation_distinguishes_a_tipped_choice(children):
    from mores.competing_goals import preference_effects
    from mores.narrative import narrate

    _, party, events = history(children=children, home_adequacy=.9)
    decision = next(e for e in events if e['type'] == 'homecoming_decision')
    effects = preference_effects(decision['detail']['tradeoff'], party_size=len(party))
    assert effects['children_changed'] is children
    assert effects['without_child_priority'] == 'return'
    assert effects['preferred'] == ('stay' if children else 'return')
    text = narrate(decision)
    assert ('additional food priority' in text) is children
    if children:
        assert f"{len(party)} children" in text
        assert 'changed the preference toward remaining here' in text


@pytest.mark.parametrize('boundary', ['unavailable_home', 'unsafe_host', 'unknown_food', 'funded_work'])
def test_ineligible_comparisons_do_not_claim_food_or_children_changed_the_choice(boundary):
    from mores.competing_goals import preference_effects
    from mores.narrative import narrate

    _, party, events = history(children=True, home_adequacy=.9)
    decision = next(e for e in events if e['type'] == 'homecoming_decision')
    evidence = decision['detail']['tradeoff']
    if boundary == 'unavailable_home':
        evidence['options'][0]['feasible'] = False
    elif boundary == 'unsafe_host':
        evidence['options'][1]['feasible'] = False
    elif boundary == 'unknown_food':
        evidence['options'][0]['food']['observed'] = False
    else:
        evidence.update(constraint='funded_work', preferred='return', chosen='wait')
        decision['detail']['reason'] = 'funded_work'
    assert preference_effects(evidence, party_size=len(party)) is None
    assert 'changed the preference' not in narrate(decision)


def test_missing_party_size_does_not_invent_a_child_comparison():
    from mores.competing_goals import preference_effects

    _, _, events = history(children=True, home_adequacy=.9)
    evidence = next(e['detail']['tradeoff'] for e in events if e['type'] == 'homecoming_decision')
    effects = preference_effects(evidence)
    assert effects['food_changed'] is True
    assert effects['children_changed'] is None
    assert effects['without_child_priority'] is None


@pytest.mark.parametrize('settings,food_changed,children_changed', [
    ({}, True, False),
    ({'host_connection': True}, False, False),
    ({'children': True, 'home_adequacy': .9}, True, True),
])
def test_study_counts_preference_effects_and_preserves_the_exact_source(settings, food_changed, children_changed):
    from scripts.verify_competing_goals_study import evidence

    _, _, events = history(**settings)
    before = deepcopy(events)
    result = evidence(events)['priority_effects']
    decision = next(e for e in events if e['type'] == 'homecoming_decision')
    assert result['eligible_comparisons'] == 1
    assert result['food_changed'] == int(food_changed)
    assert result['children_changed'] == int(children_changed)
    assert len(result['comparisons']) == 1
    assert result['comparisons'][0]['event_key'] == decision['detail']['key']
    assert result['comparisons'][0]['year'] == decision['year']
    assert events == before
