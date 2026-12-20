"""Source identities are unique across the run, including outside scan caps."""
import json

from mores import autopilot_stories
from .test_autopilot_stories_database import seeded_history
from .test_history import conn, DSN, pytestmark


def insert(conn, run_id, year, kind, detail, trigger='community'):
    return conn.execute('''insert into narrative_event
        (run_id,year,type,settlement_id,trigger,participants,detail)
        values (%s,%s,%s,2,%s,'{2}',%s) returning id''',
        (run_id, year, kind, trigger, json.dumps(detail))).fetchone()[0]


def test_sources_outside_candidate_scan_resolve_and_hidden_duplicates_are_rejected(conn, monkeypatch):
    run_id, _, _ = seeded_history(conn)
    conn.execute('delete from narrative_event where run_id=%s', (run_id,))
    source = insert(conn, run_id, 0, 'settlement_founded', {'key': 'founding:0:2', 'party': 25}, 'world_start')
    for year in (4, 5):
        insert(conn, run_id, year, 'ritual_held', {'food_spent': .2, 'wealth_spent': .1,
            'references': [{'source_key': 'founding:0:2', 'relationship': 'commemorates',
                            'mechanism': 'The observance commemorated the founding.'}]})
    conn.commit()
    monkeypatch.setattr(autopilot_stories, 'EVENT_SCAN_CAP', 2)
    report = autopilot_stories.build_report('story-world', dsn=DSN)
    candidate = report['candidates'][0]
    assert source not in candidate['film_handoff']['event_ids']
    assert len(candidate['references']) == 2
    assert all(ref['event']['citation'] == {'run_id': run_id, 'event_id': source} for ref in candidate['references'])
    assert all(ref['source_outside_window'] for ref in candidate['references'])
    assert report['evidence_scope']['resolved_source_events'] == 1
    # Neither initial founding fits the turning-point scan. Full-run key counts
    # must still see the second identity and refuse to pick one arbitrarily.
    insert(conn, run_id, 0, 'settlement_founded', {'key': 'founding:0:2', 'party': 25}, 'world_start')
    conn.commit()
    ambiguous = autopilot_stories.build_report('story-world', dsn=DSN)
    assert ambiguous['candidates'][0]['references'] == []
    assert any('unresolved' in note for note in ambiguous['candidates'][0]['evidence_notes'])
