"""Saved-world verification rejects broken stock ledgers and invented sources."""
from copy import deepcopy

import pytest

from mores import ecology
from mores.engine import Simulation
from scripts.verify_societies_evidence import (
    EvidenceError, replay_annual, validate_annual, validate_census, validate_events, validate_stories,
)
from .test_subsistence_checkpoint import enhanced_config


def test_census_checks_species_partition_population_and_crop_loss_accounting():
    sim = Simulation(enhanced_config())
    sim.step()
    detail = ecology.payload(sim)
    counts = dict(enumerate(sim.settlement_counts().tolist()))
    validate_census(detail, counts)
    for damage in ('species', 'population', 'crop_loss'):
        broken = deepcopy(detail)
        if damage == 'species': broken['biodiversity']['populations']['pine'][0] += .1
        elif damage == 'population': broken['settlements'][0]['population'] += 1
        else: broken['settlements'][0]['crop_loss'] += 1
        with pytest.raises(EvidenceError):
            validate_census(broken, counts)


def test_annual_food_ledger_accounts_for_reserves_consumption_trade_and_transfers():
    sim = Simulation(enhanced_config())
    previous = ecology.payload(sim)
    sim.step()
    validate_annual(sim, previous)
    sim.ecology.settlements[0]['food_received'] += 1
    with pytest.raises(EvidenceError, match='food'):
        validate_annual(sim, previous)


def test_optional_annual_replay_matches_elevation_censuses_and_narrator():
    from mores.narrative import NarrativeTracker
    cfg = enhanced_config()
    sim, tracker = Simulation(cfg), NarrativeTracker(cfg)
    tracker.initial(sim)
    censuses = {0: ecology.payload(sim)}
    for year in range(1, 5):
        tracker.observe(sim, sim.step())
        if year % 2 == 0:
            censuses[year] = ecology.payload(sim)
    assert replay_annual(sim, tracker, censuses) == 4


def source_events():
    return [
        {'event_id': 1, 'year': 1, 'type': 'food_shortage', 'settlement': 0, 'other': None,
         'detail': {'key': 'ecology:1:0:food_shortage'}},
        {'event_id': 2, 'year': 2, 'type': 'settlement_conquered', 'settlement': 0, 'other': 1,
         'detail': {'key': 'war:2:0:1', 'instigator': 0, 'intended_target': 1,
                    'base_rate': .02, 'augmented_rate': .08, 'initiation_draw': .05,
                    'shortage_contributed': True, 'food_loot': 3.,
                    'food_transfer': {'from': 0, 'to': 1, 'amount': 3., 'unit': 'person-years',
                                      'source_before': 5., 'source_after': 2.,
                                      'recipient_before': 1., 'recipient_after': 4.},
                    'links': [{'source_key': 'ecology:1:0:food_shortage',
                               'relationship': 'contributed_to', 'mechanism': 'The same draw crossed food pressure.'}]}}
    ]


def test_exact_sources_and_losing_war_instigator_are_verified():
    result = validate_events(source_events())
    assert result['shortage_wars'][0]['instigator'] == 0
    assert result['shortage_wars'][0]['winner'] == 1
    assert result['verified_links'][0]['source_event_id'] == 1


@pytest.mark.parametrize('damage', ['missing_source', 'duplicate_source', 'future_source',
                                  'baseline_war', 'wrong_instigator', 'created_loot'])
def test_invalid_sources_and_war_accounting_are_rejected(damage):
    events = source_events()
    detail = events[-1]['detail']
    if damage == 'missing_source': events.pop(0)
    elif damage == 'duplicate_source': events.insert(0, {**events[0], 'event_id': 3})
    elif damage == 'future_source': events[0]['year'] = 3
    elif damage == 'baseline_war': detail['initiation_draw'] = .01
    elif damage == 'wrong_instigator': detail['instigator'] = 1
    else: detail['food_transfer']['recipient_after'] += 1
    with pytest.raises(EvidenceError):
        validate_events(events)


def test_story_citations_must_identify_actual_included_events_and_links():
    events = source_events()
    report = {'candidates': [{'id': 'arc-test', 'events': [
        {**event, 'citation': {'run_id': 7, 'event_id': event['event_id']}} for event in events],
        'causal_links': [{'source_event_id': 1, 'event_id': 2,
                          'relationship': 'contributed_to', 'mechanism': 'The same draw crossed food pressure.'}]}]}
    validate_stories(report, events, 7)
    report['candidates'][0]['events'][0]['citation']['run_id'] = 8
    with pytest.raises(EvidenceError, match='citation'):
        validate_stories(report, events, 7)
