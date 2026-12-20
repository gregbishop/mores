"""A remembered account is an interpretation, never a rewritten cause."""
from copy import deepcopy

import pytest

from mores.causality import explain
from .test_causality import event


def memory_event():
    source = event('memory_retold')
    source.update(trigger='community', detail={
        'key': 'community:5:2:memory_retold:0', 'account_id': 'account:2:conquest:1:0:2',
        'claim': {'epistemic_status': 'belief', 'text': 'Our remembered losses grew.', 'claimed_losses': 8.},
        'fact': {'type': 'settlement_conquered', 'year': 1, 'winner': 0, 'loser': 2, 'killed': 5},
        'references': [{'source_key': 'conquest:1:0:2', 'relationship': 'interprets',
                        'mechanism': 'This account interprets the earlier conquest.'}]})
    earlier = event('settlement_conquered')
    earlier.update(event_id=3, year=1, settlement=2, other=0,
                   detail={'key': 'conquest:1:0:2', 'killed': 5})
    return source, earlier


def test_why_separates_attributed_claim_from_unique_factual_reference():
    source, earlier = memory_event()
    original = deepcopy(source)
    result = explain(source, linked_events=[earlier])
    assert result['links'] == []
    assert result['references'][0]['relationship'] == 'interprets'
    assert result['references'][0]['event']['citation'] == {'run_id': 3, 'event_id': 3}
    account = result['accounts'][0]
    assert account['holder'] == 2 and account['recorded_year'] == 5
    assert account['claim']['claimed_losses'] == 8. and account['fact']['killed'] == 5
    assert account['source_event']['event_id'] == 3
    assert account['account_event']['event_id'] == 12
    assert any('belief' in note.lower() for note in result['evidence_notes'])
    assert source == original


@pytest.mark.parametrize('damage', ['foreign', 'future', 'duplicate', 'wrong_key'])
def test_unverified_account_source_never_becomes_a_fact_or_cause(damage):
    source, earlier = memory_event()
    if damage == 'foreign': earlier['run_id'] = 99
    elif damage == 'future': earlier['year'] = 6
    elif damage == 'wrong_key': earlier['detail']['key'] = 'unrelated'
    sources = [earlier, {**earlier, 'event_id': 4}] if damage == 'duplicate' else [earlier]
    result = explain(source, linked_events=sources)
    assert result['references'] == [] and result['links'] == []
    assert result['accounts'][0]['source_event'] is None


def test_interpretation_relationship_cannot_be_promoted_into_causal_links():
    source, earlier = memory_event()
    source['detail']['links'] = deepcopy(source['detail']['references'])
    result = explain(source, linked_events=[earlier])
    assert result['links'] == [] and len(result['references']) == 1


def test_memory_war_reports_global_directional_removal_without_false_base_claim():
    source = event('settlement_conquered')
    source.update(settlement=0, other=1, trigger='conquest', detail={
        'instigator': 0, 'intended_target': 1, 'base_rate': 0., 'augmented_rate': .1,
        'initiation_draw': .05, 'shortage_pressure': .1, 'memory_pressure': 0.,
        'shortage_contributed': False, 'memory_contributed': False,
        'without_food_rate': .09, 'without_memory_rate': .1})
    result = explain(source)
    assert result['conflict']['without_food_rate'] == .09
    notes = ' '.join(result['evidence_notes'])
    assert 'already passed the base' not in notes
    assert 'both possible instigators' in notes
    assert 'not necessary' in notes


def test_memory_driven_war_preserves_losing_attacker_and_exact_belief_source():
    source, earlier = memory_event()
    war = event('settlement_conquered')
    war.update(event_id=15, year=6, settlement=2, other=0, trigger='conquest', detail={
        'instigator': 2, 'intended_target': 0, 'base_rate': 0., 'augmented_rate': .03,
        'initiation_draw': .02, 'shortage_pressure': 0., 'memory_pressure': .03,
        'shortage_contributed': False, 'memory_contributed': True,
        'without_food_rate': .03, 'without_memory_rate': 0.,
        'links': [{'source_key': source['detail']['key'], 'relationship': 'contributed_to',
                   'mechanism': 'The recorded grievance raised initiation pressure.'}]})
    result = explain(war, linked_events=[source])
    assert result['conflict']['memory_contributed'] is True
    assert result['conflict']['instigator'] == result['conflict']['loser'] == 2
    assert result['links'][0]['event']['event_id'] == 12
    assert result['references'] == []
    assert any('Removing remembered' in note for note in result['evidence_notes'])
