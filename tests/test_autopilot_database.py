"""The complete coordinator uses one real kept history, including recovery."""
import json

from .test_history import conn, DSN, pytestmark
from .test_autopilot import pilot, spec


def test_pipeline_report_matches_one_kept_run_and_recovery_reuses_it(conn, pilot, monkeypatch):
    from mores import autopilot_stories, workshop_autopilot as autopilot, worldui
    service, root, _ = pilot
    result = service.start(spec())
    original = autopilot_stories.build_report
    monkeypatch.setattr(autopilot_stories, 'build_report', lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError('simulated interruption')))
    code = autopilot.run_job(root, result['id'], dsn=DSN)
    assert code == 1
    failed = service.get(result['id'])
    assert failed['stage'] == 'stories' and failed['status'] == 'failed'
    row = conn.execute('select id,keep,workshop_status from run where workshop_job_id=%s', (result['id'],)).fetchone()
    assert row[1:] == (True, 'verified')
    checkpoint = conn.execute('select payload from run_checkpoint where run_id=%s', (row[0],)).fetchone()[0]
    conn.commit()
    service.resume(result['id'], {})
    monkeypatch.setattr(autopilot_stories, 'build_report', original)
    code = autopilot.run_job(root, result['id'], dsn=DSN)
    assert code == 0
    current = service.get(result['id'])
    report = service.report(result['id'])
    assert current['status'] == 'complete' and current['run_id'] == row[0]
    assert current['database_storage_bytes'] > 0
    payload_size = conn.execute('select pg_column_size(payload) from run_checkpoint where run_id=%s', (row[0],)).fetchone()[0]
    assert current['database_storage_bytes'] >= payload_size
    assert report['run_id'] == row[0]
    assert report['changes']['final']['population'] == current['population']
    assert conn.execute('select count(*) from run where workshop_job_id=%s', (result['id'],)).fetchone()[0] == 1
    assert conn.execute('select payload from run_checkpoint where run_id=%s', (row[0],)).fetchone()[0] == checkpoint


def test_guarded_history_pause_commits_partial_batch_and_resumes_same_run(conn, tmp_path, monkeypatch):
    from mores import checkpoint, workshop_history
    from .test_workshop_history import completed_job
    ident, _, _ = completed_job(tmp_path, years=5)
    recorded = []
    original = workshop_history.PostgresSink.record
    def record(sink, sim, events):
        original(sink, sim, events)
        recorded.append(sim.year)
    monkeypatch.setattr(workshop_history.PostgresSink, 'record', record)
    paused = workshop_history.promote(tmp_path, ident, dsn=DSN, guard=lambda: len(recorded) < 3)
    assert paused['status'] == 'paused' and paused['year'] == 3
    run_id = paused['run_id']
    assert conn.execute('select keep from run where id=%s', (run_id,)).fetchone() == (False,)
    payload = conn.execute('select payload from run_checkpoint where run_id=%s', (run_id,)).fetchone()[0]
    sim, _, metadata = checkpoint.loads(bytes(payload))
    assert sim.year == 3 and metadata['run_id'] == run_id
    conn.commit()
    monkeypatch.setattr(workshop_history.PostgresSink, 'record', original)
    complete = workshop_history.promote(tmp_path, ident, dsn=DSN, guard=lambda: True)
    assert complete['status'] == 'verified' and complete['run_id'] == run_id
    assert conn.execute('select count(*) from run where workshop_job_id=%s', (ident,)).fetchone()[0] == 1
