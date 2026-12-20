"""Real report readers use the guarded disposable database lane only."""
from __future__ import annotations

import json

import pytest

from mores import db
from .test_history import conn, DSN, pytestmark, logged_config, log_a_run
from .test_workshop_history import completed_job


def seeded_history(conn):
    run_id, sim = log_a_run(conn, logged_config(3, 3), years=20)
    conn.execute('''update run set keep=true,workshop_job_id='story-world',
        workshop_status='verified',workshop_checkpoint_sha256=%s,
        workshop_ancestry_sha256=%s where id=%s''', ('a' * 64, 'b' * 64, run_id))
    conn.execute('delete from narrative_event where run_id=%s', (run_id,))
    events = []
    for year, kind, settlement, other, detail in (
        (4, 'settlement_conquered', 2, 0, {'killed': 12}),
        (9, 'settlement_freed', 3, 1, {'years_held': 5}),
    ):
        event_id = conn.execute('''insert into narrative_event
            (run_id,year,type,settlement_id,other_id,trigger,participants,detail)
            values (%s,%s,%s,%s,%s,'conquest',%s,%s) returning id''',
            (run_id, year, kind, settlement, other, [settlement, other], json.dumps(detail))).fetchone()[0]
        conn.execute('''insert into narrative_principal
            (run_id,event_id,settlement_id,agent_id,rank,standing,age)
            values (%s,%s,%s,42,1,5.5,30)''', (run_id, event_id, settlement))
        conn.execute('''insert into narrative_cause (run_id,event_id,cause,weight)
            values (%s,%s,'conquest',1.0)''', (run_id, event_id))
        events.append(event_id)
    conn.execute('''insert into flavor_text (run_id,kind,subject,text,model,prompt_sha)
        values (%s,'figure_name','agent:42','Existing name','fixture','fixture')''', (run_id,))
    conn.commit()
    return run_id, sim, events


def test_report_reads_exact_verified_workshop_population_and_sources(conn, tmp_path):
    from mores.autopilot_stories import build_report, markdown
    from mores.workshop_history import promote
    ident, sim, _ = completed_job(tmp_path, years=3)
    kept = promote(tmp_path, ident, dsn=DSN)
    result = build_report(ident, dsn=DSN)
    assert result['run_id'] == kept['run_id']
    assert result['changes']['final']['population'] == sim.pop.living().size
    assert result['changes']['final']['settlements'] == len(sim.st.living())
    assert result['changes']['initial']['population'] == sim.cfg.population.initial_settlements * sim.cfg.population.initial_agents_per_settlement
    assert result['evidence_scope']['total_events'] == conn.execute(
        'select count(*) from narrative_event where run_id=%s', (kept['run_id'],)).fetchone()[0]
    assert result['evidence_scope']['scanned_events'] == result['evidence_scope']['total_events']
    assert 'Verified kept history' in markdown(result)
    json.dumps(result, allow_nan=False)


def test_report_uses_repeatable_read_only_snapshot_and_preserves_flavor(conn, monkeypatch):
    from mores import autopilot_stories
    run_id, _, event_ids = seeded_history(conn)
    conn.execute('''insert into flavor_text (run_id,kind,subject,text,model,prompt_sha)
        values (%s,'settlement_name','settlement:0','Reed Harbor','fixture','fixture'),
               (%s,'settlement_name','settlement:2','Red Fen','fixture','fixture')''', (run_id, run_id))
    before = conn.execute('select * from flavor_text where run_id=%s', (run_id,)).fetchall()
    conn.commit()
    opened, checks = [], []
    original = db.connect
    def connect(dsn):
        result = original(dsn)
        opened.append(result)
        return result
    monkeypatch.setattr(db, 'connect', connect)
    def guard():
        if opened and not opened[-1].closed:
            current = opened[-1]
            checks.append(current.execute('show transaction_read_only').fetchone()[0])
            assert current.execute('show transaction_isolation').fetchone()[0] == 'repeatable read'
            assert current.execute('show statement_timeout').fetchone()[0] == '5s'
        return True
    result = autopilot_stories.build_report('story-world', dsn=DSN, guard=guard)
    assert checks and set(checks) == {'on'}
    arc = result['candidates'][0]
    assert arc['readiness'] == 'ready_for_preparation'
    assert arc['people'] == [42]
    assert [event['event_id'] for event in arc['events']] == event_ids
    assert arc['events'][0]['text'] == 'Year 4: Reed Harbor conquered Red Fen, killing 12.'
    assert arc['events'][0]['causes'] == {'conquest': 1.0}
    assert arc['events'][0]['principals'][0]['agent'] == 42
    assert conn.execute('select * from flavor_text where run_id=%s', (run_id,)).fetchall() == before


@pytest.mark.parametrize('status,kept', [('replaying', True), ('failed', True), ('verified', False)])
def test_only_verified_and_kept_history_can_be_reported(conn, status, kept):
    from mores.autopilot_stories import build_report, ReportError
    run_id, _, _ = seeded_history(conn)
    conn.execute('update run set workshop_status=%s,keep=%s where id=%s', (status, kept, run_id))
    conn.commit()
    with pytest.raises(ReportError, match='verified, kept'):
        build_report('story-world', dsn=DSN)


def test_clipped_event_and_principal_scans_are_explicit(conn, monkeypatch):
    from mores import autopilot_stories
    run_id, _, event_ids = seeded_history(conn)
    conn.execute('''insert into narrative_event (run_id,year,type,settlement_id,trigger,detail)
        values (%s,1,'trait_majority_gained',2,'drift','{"peak_practitioners":1000000}')''', (run_id,))
    conn.commit()
    monkeypatch.setattr(autopilot_stories, 'EVENT_SCAN_CAP', 2)
    monkeypatch.setattr(autopilot_stories, 'PRINCIPAL_SCAN_CAP', 1)
    monkeypatch.setattr(autopilot_stories, 'READ_BATCH', 1)
    result = autopilot_stories.build_report('story-world', dsn=DSN)
    scope = result['evidence_scope']
    assert scope['total_events'] == 3 and scope['scanned_events'] == 2
    assert scope['total_principals'] == 2 and scope['scanned_principals'] == 1
    assert scope['truncated']
    assert any('principal scan was capped' in value for value in result['limitations'])
    # The earlier huge routine custom cannot evict the recorded turning points.
    assert {event['event_id'] for candidate in result['candidates'] for event in candidate['events']} == set(event_ids)


def test_pause_during_database_reads_does_not_change_the_kept_run(conn):
    from mores.autopilot_stories import build_report, ReportPaused
    run_id, _, _ = seeded_history(conn)
    before = conn.execute('select config,last_year,keep,workshop_status from run where id=%s', (run_id,)).fetchone()
    conn.commit()
    calls = 0
    def guard():
        nonlocal calls
        calls += 1
        return calls < 5
    with pytest.raises(ReportPaused):
        build_report('story-world', dsn=DSN, guard=guard)
    assert conn.execute('select config,last_year,keep,workshop_status from run where id=%s', (run_id,)).fetchone() == before


def test_partial_cause_distribution_is_not_presented_as_complete_attribution(conn, monkeypatch):
    from mores import autopilot_stories
    run_id, _, _ = seeded_history(conn)
    context_id = conn.execute('''insert into narrative_event
        (run_id,year,type,settlement_id,trigger,dimension,from_value,to_value,magnitude)
        values (%s,6,'trait_majority_gained',2,'migration_wave','ritual','old','new',0.7)
        returning id''', (run_id,)).fetchone()[0]
    conn.execute('''insert into narrative_cause (run_id,event_id,cause,weight)
        values (%s,%s,'conquest',0.2),(%s,%s,'migration_wave',0.8)''',
        (run_id, context_id, run_id, context_id))
    conn.commit()
    monkeypatch.setattr(autopilot_stories, 'CAUSE_SCAN_CAP', 3)
    result = autopilot_stories.build_report('story-world', dsn=DSN)
    recorded = next(event for event in result['candidates'][0]['events']
                    if event['event_id'] == context_id)
    assert not recorded['causes_complete']
    assert recorded['causes'] == {}
    assert '70%' in recorded['text']
    assert result['evidence_scope']['truncated']
    assert any('cause scan was capped' in value for value in result['limitations'])
