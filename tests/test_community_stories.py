"""Story evidence keeps remembered claims apart from their factual sources."""
from copy import deepcopy

import pytest

from mores import autopilot_stories as stories
from .test_autopilot_stories import event, report


def account(ident=3, year=80, kind='memory_retold'):
    value = event(ident, year, kind, settlement=2, other=0,
        key=f'community:{year}:2:{kind}:0', account_id='account:2:conquest:1:0:2',
        claim={'epistemic_status': 'belief', 'text': 'Our remembered losses grew.', 'claimed_losses': 50000},
        fact={'type': 'settlement_conquered', 'year': 1, 'winner': 0, 'loser': 2, 'killed': 5},
        references=[{'source_key': 'conquest:1:0:2', 'relationship': 'interprets',
                     'mechanism': 'The later account interprets this factual conquest.'}])
    value['trigger'] = 'community'
    return value


def test_paid_selection_returns_and_accounts_are_meaningful_turning_points(monkeypatch):
    values = [account(kind='memory_formed', year=3),
        event(4, 4, 'faction_decision', 2, choice='select_varieties', cost=1., labor=.03),
        event(5, 5, 'breeding_selected', 2, changes=[{'stock': 'cereals', 'before': {}, 'after': {}}]),
        event(6, 6, 'ritual_held', 2, food_spent=.1, labor_penalty=.02),
        event(7, 7, 'settlement_resettled', 2, party=8, former_settlement=1)]
    result = report(monkeypatch, values)
    candidate = result['candidates'][0]
    assert {item['event_id'] for item in candidate['events'] if item['role'] == 'turning_point'} == {3, 4, 5, 6, 7}
    assert stories._weight(values[0]) < stories._weight(event(9, 9, 'settlement_conquered', killed=5))
    assert not stories._turning(event(8, 8, 'ritual_deferred'))


def test_centuries_old_source_is_background_reference_not_an_expanded_story_span():
    conquest = event(1, 1, 'settlement_conquered', 2, 0, killed=5, key='conquest:1:0:2')
    memory = account()
    returning = event(4, 84, 'settlement_resettled', 2, 0, party=8, former_settlement=1)
    original = deepcopy(memory)
    candidate = stories._candidate(17, [memory, returning], [conquest, memory, returning])
    assert candidate['year_from'] == 80 and candidate['year_to'] == 84
    assert candidate['film_handoff']['event_ids'] == [3, 4]
    reference = candidate['references'][0]
    assert reference['source_event_id'] == 1 and reference['event_id'] == 3
    assert reference['source_outside_window'] is True
    assert reference['event']['citation'] == {'run_id': 17, 'event_id': 1}
    assert 'killing 5' in reference['event']['text']
    assert candidate['causal_links'] == []
    remembered = candidate['events'][0]
    assert remembered['evidence_kind'] == 'attributed_account'
    assert remembered['detail']['claim']['claimed_losses'] == 50000
    assert remembered['detail']['fact']['killed'] == 5
    assert 'recorded belief' in remembered['text']
    assert memory == original


def test_candidate_references_reject_ambiguous_future_and_foreign_sources():
    memory = account()
    next_event = event(4, 84, 'settlement_resettled', 2, 0, party=8)
    source = event(1, 1, 'settlement_conquered', 2, 0, key='conquest:1:0:2')
    for sources in ([source, {**source, 'event_id': 2}],
                    [{**source, 'year': 90}], [{**source, 'run_id': 99}]):
        candidate = stories._candidate(17, [memory, next_event], [memory, next_event, *sources])
        assert candidate['references'] == []
        assert any('unresolved' in note.lower() for note in candidate['evidence_notes'])


def test_report_markdown_labels_accounts_and_historical_references(monkeypatch):
    values = [event(1, 1, 'settlement_conquered', 2, 0, killed=5, key='conquest:1:0:2'),
              account(3, 3, 'memory_formed'), event(4, 5, 'ritual_held', 2, food_spent=.3)]
    result = report(monkeypatch, values)
    text = stories.markdown(result)
    assert 'attributed account' in text.lower()
    assert 'Historical reference' in text
    assert 'run 17, event 1' in text
    assert 'interprets' in text


@pytest.mark.parametrize('kind,detail', [
    ('breeding_selected', {'changes': [{'stock': 'cereals', 'before': {}, 'after': {}}]}),
    ('ritual_held', {'food_spent': .3}),
    ('faction_decision', {'choice': 'select_varieties', 'cost': 1.}),
])
def test_routine_community_investment_alone_does_not_promise_drama(monkeypatch, kind, detail):
    values = [event(i, i, kind, **deepcopy(detail)) for i in range(1, 5)]
    result = report(monkeypatch, values)
    assert result['candidates'], 'Keep the recorded sequence available as background'
    assert all(c['readiness'] == 'insufficient_evidence' for c in result['candidates'])
    assert all(c['film_handoff']['status'] == 'insufficient_evidence' for c in result['candidates'])
    assert 'Routine community investment' in result['candidates'][0]['reasons'][-1]
    assert 'Ready for film preparation.' not in stories.markdown(result)


def test_routine_investment_can_support_a_recorded_conflict(monkeypatch):
    values = [event(1, 1, 'breeding_selected', changes=[{'stock': 'cereals'}]),
              event(2, 2, 'settlement_conquered', other=2, killed=5),
              event(3, 3, 'breeding_selected', changes=[{'stock': 'cereals'}])]
    result = report(monkeypatch, values)
    assert result['candidates'][0]['readiness'] == 'ready_for_preparation'
    assert result['candidates'][0]['film_handoff']['event_ids'] == [1, 2, 3]
    assert 'breeding' not in result['candidates'][0]['title'].lower()
    assert 'Settlement conquered' in result['candidates'][0]['title']
    assert result['candidates'][0]['summary'] == 'Year 2: Settlement 2 conquered settlement 1, killing 5.'
