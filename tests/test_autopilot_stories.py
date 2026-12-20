"""Factual, bounded report selection without models or database writes."""
from __future__ import annotations

import json
import subprocess
import sys

import pytest


def test_report_import_stays_outside_the_model_runtime_graph():
    result = subprocess.run([sys.executable, '-c', '''
import sys
from mores.autopilot_stories import build_report
assert callable(build_report)
assert 'mores.flavor' not in sys.modules
assert 'mores.providers' not in sys.modules
'''], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_existing_flavor_callers_reuse_the_same_pure_selection_functions():
    from mores import flavor, story_selection
    assert flavor.select_story_events is story_selection.select_story_events
    assert flavor._saga_event_weight is story_selection._saga_event_weight
    assert flavor._story_event_weight is story_selection._story_event_weight


def event(ident, year, kind, settlement=1, other=None, *, people=(), **detail):
    return {
        'event_id': ident, 'year': year, 'type': kind, 'settlement': settlement,
        'other': other, 'participants': [], 'dimension': None, 'from_value': None,
        'to_value': None, 'trigger': 'drift', 'magnitude': None, 'detail': detail,
        'causes': {}, 'principals': [
            {'agent': person, 'settlement': settlement, 'rank': index + 1,
             'standing': 1.0, 'age': 30} for index, person in enumerate(people)
        ],
    }


def evidence(events):
    return {
        'run_id': 17, 'workshop_job_id': 'test-world', 'label': 'Test world',
        'year': 1000,
        'initial': {'year': 0, 'population': 100, 'settlements': 4, 'weighted_cohesion': .5},
        'final': {'year': 1000, 'population': 180, 'settlements': 5, 'weighted_cohesion': .6},
        'founded': 2, 'abandoned': 1,
        'event_counts': {kind: sum(e['type'] == kind for e in events)
                         for kind in sorted({e['type'] for e in events})},
        'events': events, 'total_events': len(events), 'total_principals': 0,
        'scanned_principals': 0, 'principal_limit_reached': False,
    }


def report(monkeypatch, events, **kwargs):
    from mores import autopilot_stories
    monkeypatch.setattr(autopilot_stories, '_read_evidence', lambda *a, **kw: evidence(events))
    return autopilot_stories.build_report('test-world', **kwargs)


def test_shared_people_connect_places_and_facts_keep_both_settlement_roles(monkeypatch):
    result = report(monkeypatch, [
        event(1, 7, 'settlement_conquered', 2, 0, people=(42,), killed=12),
        event(2, 12, 'settlement_freed', 3, 4, people=(42,), years_held=5),
    ])
    arc = result['candidates'][0]
    assert arc['readiness'] == 'ready_for_preparation'
    assert arc['people'] == [42]
    assert arc['settlements'] == [0, 2, 3, 4]
    assert arc['events'][0]['text'] == 'Year 7: Settlement 0 conquered settlement 2, killing 12.'
    assert arc['events'][1]['text'] == 'Year 12: Settlement 3 threw off settlement 4 after 5 years under its rule.'
    assert arc['events'][0]['citation'] == {'run_id': 17, 'event_id': 1}
    assert arc['film_handoff']['event_ids'] == [1, 2]
    assert any(link['people'] == [42] for link in arc['connections'])
    assert result['changes']['population_delta'] == 80
    json.dumps(result, allow_nan=False)


def test_centuries_of_same_place_do_not_become_one_connected_arc(monkeypatch):
    result = report(monkeypatch, [
        event(1, 10, 'settlement_conquered', killed=5),
        event(2, 400, 'settlement_freed', years_held=390),
    ], window_years=50)
    assert all(c['readiness'] == 'insufficient_evidence' for c in result['candidates'])
    assert all(c['year_to'] - c['year_from'] <= 50 for c in result['candidates'])
    assert 'No connected' in result['summary']


def test_routine_changes_and_initial_foundings_do_not_promise_drama(monkeypatch):
    initial = event(1, 0, 'settlement_founded', party=25)
    initial['trigger'] = 'world_start'
    changes = [event(i, i, 'trait_majority_gained', peak_practitioners=1000000)
               for i in range(2, 30)]
    assert report(monkeypatch, [initial, *changes])['candidates'] == []


def test_recurring_weather_with_no_recorded_high_weight_consequence_is_not_ready(monkeypatch):
    result = report(monkeypatch, [event(1, 10, 'drought'),
                                  event(2, 12, 'drought_broke', years=2)])
    assert not any(c['readiness'] == 'ready_for_preparation' for c in result['candidates'])


def test_recorded_disease_deaths_rank_as_bodies_without_changing_source_detail(monkeypatch):
    result = report(monkeypatch, [event(1, 10, 'outbreak', cases=4),
                                  event(2, 12, 'disease_deaths', deaths=30)])
    arc = result['candidates'][0]
    assert arc['readiness'] == 'ready_for_preparation'
    assert arc['score'] == 300
    assert arc['events'][1]['detail'] == {'deaths': 30}
    assert '30 deaths' in arc['events'][1]['text']


def test_context_preserves_magnitude_weighted_causes_and_canonical_narration(monkeypatch):
    context = event(2, 12, 'trait_majority_gained', peak_practitioners=50000)
    context.update(dimension='ritual', from_value='old', to_value='new', magnitude=.7,
                   causes={'migration': .8, 'conquest': .2})
    result = report(monkeypatch, [
        event(1, 10, 'settlement_conquered', other=2, killed=1), context,
        event(3, 15, 'settlement_freed', other=2, years_held=5),
    ])
    arc = result['candidates'][0]
    recorded = next(e for e in arc['events'] if e['event_id'] == 2)
    assert recorded['magnitude'] == .7
    assert '70%' in recorded['text']
    assert recorded['causes'] == context['causes']
    assert recorded['role'] == 'context'


def test_connected_selection_stays_within_total_window_and_retains_bridge(monkeypatch):
    events = [event(1, 1, 'settlement_conquered', 0, 1, killed=20),
              event(2, 20, 'marriage_alliance', 1, 2),
              event(3, 39, 'settlement_freed', 2, 3, years_held=10),
              event(4, 58, 'alliance_broken', 3, 4, years_held=2)]
    result = report(monkeypatch, events, window_years=40)
    arc = result['candidates'][0]
    assert arc['year_to'] - arc['year_from'] <= 40
    assert {e['event_id'] for e in arc['events']} == {1, 2, 3}
    assert len(arc['connections']) == 2


def test_ranking_is_deterministic_unique_and_gives_violence_priority(monkeypatch):
    events = [event(1, 1, 'settlement_conquered', 1, 2, killed=50),
              event(2, 2, 'settlement_freed', 1, 2, years_held=1),
              event(3, 1, 'settlement_founded', 10, 11, party=1000000),
              event(4, 2, 'marriage_alliance', 10, 11)]
    first = report(monkeypatch, events, max_candidates=2)
    again = report(monkeypatch, list(reversed(events)), max_candidates=2)
    assert first['candidates'] == again['candidates']
    assert first['candidates'][0]['film_handoff']['event_ids'] == [1, 2]
    source_ids = [e['event_id'] for c in first['candidates'] for e in c['events'] if e['role'] == 'turning_point']
    assert len(source_ids) == len(set(source_ids))


def test_report_discloses_clipped_evidence_and_markdown_contains_exact_sources(monkeypatch):
    from mores import autopilot_stories
    data = evidence([event(1, 10, 'settlement_conquered', killed=5)])
    data.update(total_events=25000, total_principals=200000, scanned_principals=120000,
                principal_limit_reached=True)
    monkeypatch.setattr(autopilot_stories, '_read_evidence', lambda *a, **kw: data)
    result = autopilot_stories.build_report('test-world')
    assert result['evidence_scope']['scanned_events'] == 1
    assert result['evidence_scope']['total_events'] == 25000
    assert result['evidence_scope']['truncated']
    assert any('principal' in text.lower() for text in result['limitations'])
    rendered = autopilot_stories.markdown(result)
    assert 'run 17, event 1' in rendered
    assert '1 of 25,000' in rendered
    assert '180' in rendered


def test_guard_can_pause_before_opening_database(monkeypatch):
    from mores import autopilot_stories
    monkeypatch.setattr(autopilot_stories, '_read_evidence', lambda *a, **kw: pytest.fail('opened database'))
    with pytest.raises(autopilot_stories.ReportPaused):
        autopilot_stories.build_report('test-world', guard=lambda: False)


def test_subsistence_and_crop_threats_survive_as_recorded_story_turning_points(monkeypatch):
    result = report(monkeypatch, [
        event(1, 10, 'pest_outbreak', key='biota:10:1:pest_outbreak', after=.4),
        event(2, 11, 'harvest_failure', key='ecology:11:1:harvest_failure',
              links=[{'source_key': 'biota:10:1:pest_outbreak', 'relationship': 'contributed_to',
                      'mechanism': 'Recorded crop damage reduced the harvest.'}]),
        event(3, 12, 'rationing_started', after=.85),
        event(4, 13, 'food_trade', delivered=10),
    ])
    arc = result['candidates'][0]
    assert {e['event_id'] for e in arc['events'] if e['role'] == 'turning_point'} == {1, 2, 3, 4}
    assert arc['causal_links'] == [{'source_event_id': 1, 'event_id': 2,
        'relationship': 'contributed_to', 'mechanism': 'Recorded crop damage reduced the harvest.'}]


def test_story_causal_links_require_unique_earlier_recorded_source(monkeypatch):
    result = report(monkeypatch, [
        event(1, 10, 'harvest_failure', key='duplicate'),
        event(2, 10, 'harvest_failure', key='duplicate'),
        event(3, 11, 'food_shortage', links=[{'source_key': 'duplicate', 'relationship': 'contributed_to'}]),
        event(4, 12, 'food_recovered', key='future', links=[{'source_key': 'future', 'relationship': 'recovered_from'}]),
    ])
    assert result['candidates'][0]['causal_links'] == []


def test_guard_can_pause_during_selection(monkeypatch):
    from mores import autopilot_stories
    checks = iter([True, True, False])
    with pytest.raises(autopilot_stories.ReportPaused):
        report(monkeypatch, [event(1, 10, 'settlement_conquered', killed=5)],
               guard=lambda: next(checks, False))


def test_batched_source_reads_check_pause_before_fetching_another_batch():
    from mores import autopilot_stories
    class Cursor:
        fetched = 0
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def execute(self, *args):
            pass
        def fetchmany(self, size):
            assert size == autopilot_stories.READ_BATCH
            self.fetched += 1
            return [(1,), (2,)]
    cursor = Cursor()
    class Connection:
        def cursor(self, *, name):
            return cursor
    rows = autopilot_stories._rows(Connection(), 'sample', 'select', (), lambda: cursor.fetched == 0)
    assert next(rows) == (1,)
    assert next(rows) == (2,)
    with pytest.raises(autopilot_stories.ReportPaused):
        next(rows)
    assert cursor.fetched == 1


@pytest.mark.parametrize('kwargs', [{'max_candidates': True}, {'max_candidates': 0},
                                   {'max_candidates': 21}, {'window_years': 0},
                                   {'window_years': 201}, {'window_years': 1.5}])
def test_invalid_limits_do_not_touch_database(monkeypatch, kwargs):
    from mores import autopilot_stories
    monkeypatch.setattr(autopilot_stories, '_read_evidence', lambda *a, **kw: pytest.fail('opened database'))
    with pytest.raises(ValueError):
        autopilot_stories.build_report('test-world', **kwargs)
