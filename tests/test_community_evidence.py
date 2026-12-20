"""Independent verification accounts for the new sink and rejects altered facts."""
import pytest

from scripts.verify_community_evidence import annual_ledger, event_evidence
from scripts.verify_societies_evidence import EvidenceError


def test_festival_is_an_explicit_food_sink_in_annual_verification():
    before = {'settlements': [{'id': 0, 'food_reserves': 10.}]}
    after = {'year': 1, 'settlements': [{'id': 0, 'food_produced': 4., 'food_imports': 0.,
        'food_received': 0., 'food_reserves': 5., 'food_consumed': 7., 'food_spoiled': 1.,
        'food_exports': 0., 'food_sent': 0., 'festival_food_spent': 1.}]}
    annual_ledger(before, after)
    after['settlements'][0]['festival_food_spent'] = 0.
    with pytest.raises(EvidenceError): annual_ledger(before, after)


def test_attributed_losses_may_differ_but_recorded_losses_must_match_the_source():
    events = [
        {'event_id': 1, 'year': 1, 'type': 'settlement_conquered', 'settlement': 1, 'other': 0,
         'detail': {'key': 'conquest:1:0:1', 'killed': 3}},
        {'event_id': 2, 'year': 2, 'type': 'memory_retold', 'settlement': 1, 'other': 0,
         'detail': {'key': 'community:2:1:memory_retold:0',
            'references': [{'source_key': 'conquest:1:0:1', 'relationship': 'interprets'}],
            'claim': {'epistemic_status': 'belief', 'claimed_losses': 100, 'interpretation': 'unjust_defeat'},
            'fact': {'type': 'settlement_conquered', 'year': 1, 'winner': 0, 'loser': 1, 'killed': 3}}}]
    assert event_evidence(events)['attributed_accounts'] == 1
    events[1]['detail']['fact']['killed'] = 100
    with pytest.raises(EvidenceError): event_evidence(events)
