"""History promotion uses the real sink, database and guarded disposable lane."""
import json
from collections import Counter

import pytest

from mores import checkpoint
from .test_history import conn, DSN, pytestmark, logged_config, log_a_run
from .test_workshop_history import completed_job


@pytest.mark.parametrize('sampling', ['legacy', 'independent_v1'])
def test_kept_workshop_history_is_complete_verified_and_idempotent(conn, tmp_path, sampling):
    from mores.workshop_history import promote, history_summary
    from mores.oracle import gather, plan
    from mores.engine import Simulation
    ident, expected, tracker = completed_job(tmp_path, years=14,
        history={'copy_sampling': sampling, 'agent_trait_sample': .5})
    replay = Simulation(expected.cfg)
    expected_copies = Counter()
    for _ in range(14):
        for batch in replay.step().copied:
            for agent, settlement, dimension, old, new in zip(batch.agents, batch.settlement,
                    batch.dimension, batch.old_value, batch.new_value):
                expected_copies[(replay.year, int(agent), int(settlement), replay.schema.names[dimension],
                    replay.variants.label(dimension, int(old)), replay.variants.label(dimension, int(new)))] += 1
    assert expected_copies
    unrelated, _ = log_a_run(conn, logged_config(3, 3), years=2)
    before = conn.execute('select config,last_year,keep from run where id=%s', (unrelated,)).fetchone()
    conn.commit()
    source = tmp_path / 'worlds/workshop-runs' / ident / 'checkpoint.mores'
    original = source.read_bytes()
    result = promote(tmp_path, ident, dsn=DSN)
    assert result['status'] == 'verified'
    run_id = result['run_id']
    assert conn.execute('select keep,last_year,workshop_status from run where id=%s', (run_id,)).fetchone() == (True, 14, 'verified')
    assert conn.execute('select config,last_year,keep from run where id=%s', (unrelated,)).fetchone() == before
    rows = conn.execute('select count(*) from narrative_event where run_id=%s', (run_id,)).fetchone()[0]
    conn.commit()
    assert rows > 0
    copies = conn.execute("select year,subject_id,settlement_id,dimension,old_value,new_value from trait_change where run_id=%s and scope='agent'", (run_id,)).fetchall()
    assert Counter(copies) == expected_copies
    conn.commit()
    assert promote(tmp_path, ident, dsn=DSN)['run_id'] == run_id
    assert conn.execute('select count(*) from narrative_event where run_id=%s', (run_id,)).fetchone()[0] == rows
    assert source.read_bytes() == original
    assert Counter(conn.execute("select year,subject_id,settlement_id,dimension,old_value,new_value from trait_change where run_id=%s and scope='agent'", (run_id,)).fetchall()) == expected_copies
    conn.commit()
    summary = history_summary(tmp_path, ident, dsn=DSN)
    assert summary['year'] == 14
    assert summary['events'][0]['citation']['run_id'] == run_id
    first = history_summary(tmp_path, ident, dsn=DSN, limit=2)
    assert first['total_events'] == rows
    assert first['next_offset'] == 2
    second = history_summary(tmp_path, ident, dsn=DSN, offset=first['next_offset'], limit=2)
    assert {event['id'] for event in first['events']}.isdisjoint(event['id'] for event in second['events'])
    end = history_summary(tmp_path, ident, dsn=DSN, offset=rows, limit=2)
    assert end['next_offset'] is None and not end['events']
    assert gather(conn, run_id, plan('What happened?'), limit=5)


def test_failed_promotion_resumes_same_database_run_from_committed_checkpoint(conn, tmp_path, monkeypatch):
    from mores.workshop_history import promote
    from mores.engine import Simulation
    from mores.history import PostgresSink
    ident, _, _ = completed_job(tmp_path, years=14)
    record = PostgresSink.record
    def fail(sink, sim, events):
        record(sink, sim, events)
        if sim.year == 12:
            sink.flush()
            raise RuntimeError('interrupted during uncommitted batch')
    monkeypatch.setattr(PostgresSink, 'record', fail)
    with pytest.raises(RuntimeError, match='interrupted'):
        promote(tmp_path, ident, dsn=DSN)
    run_id, kept, progress = conn.execute('select id,keep,workshop_progress from run where workshop_job_id=%s', (ident,)).fetchone()
    assert not kept
    assert progress['year'] == 10
    assert conn.execute('select year from run_checkpoint where run_id=%s', (run_id,)).fetchone()[0] == 10
    # This fixture's census cadence is longer than the replay batch. The
    # checkpoint advances at ten; no annual rows may leak from years 11–12.
    assert conn.execute('select coalesce(max(year),0) from culture_snapshot where run_id=%s', (run_id,)).fetchone()[0] <= 10
    assert conn.execute('select coalesce(max(year),0) from narrative_event where run_id=%s', (run_id,)).fetchone()[0] <= 10
    conn.commit()
    # Ordinary scratch cleanup must retain the workshop's durable recovery
    # state even though it is deliberately not kept until verification.
    from mores import db
    scratch, _ = log_a_run(conn, logged_config(3, 3), years=2)
    conn.commit()
    doomed = db.prune(conn)
    assert scratch in {row[0] for row in doomed}
    assert run_id not in {row[0] for row in doomed}
    assert conn.execute('select year from run_checkpoint where run_id=%s', (run_id,)).fetchone() == (10,)
    conn.commit()
    monkeypatch.setattr(PostgresSink, 'record', record)
    advanced = []
    step = Simulation.step
    def record_step(sim):
        advanced.append(sim.year)
        return step(sim)
    monkeypatch.setattr(Simulation, 'step', record_step)
    assert promote(tmp_path, ident, dsn=DSN)['run_id'] == run_id
    assert advanced == [10, 11, 12, 13]
    assert conn.execute("select count(*) from narrative_event where run_id=%s and type='settlement_founded'", (run_id,)).fetchone()[0] == 4


def test_full_state_mismatch_never_marks_the_replayed_run_kept(conn, tmp_path):
    from mores.workshop_history import promote, HistoryError
    ident, expected, tracker = completed_job(tmp_path, years=4)
    expected.rng.random()
    path = tmp_path / 'worlds/workshop-runs' / ident / 'checkpoint.mores'
    checkpoint.save(expected, path, narrator=tracker)
    with pytest.raises(HistoryError, match='rng'):
        promote(tmp_path, ident, dsn=DSN)
    assert conn.execute('select keep,workshop_status from run where workshop_job_id=%s', (ident,)).fetchone() == (False, 'failed')


def test_child_promotion_replays_and_verifies_its_ancestry_without_source_bundle(conn, tmp_path):
    from mores.workshop_history import promote
    parent, sim, _ = completed_job(tmp_path, years=3)
    child, _, _ = completed_job(tmp_path, years=6, ident='continued-world', parent=(parent, 3))
    from pathlib import Path
    Path(sim.cfg.terrain.world_file).unlink()
    result = promote(tmp_path, child, dsn=DSN)
    assert result['year'] == 6
    assert conn.execute('select min(year),max(year) from culture_snapshot where run_id=%s', (result['run_id'],)).fetchone() == (0, 6)


def test_child_cannot_hide_a_changed_parent_checkpoint(conn, tmp_path):
    from mores.workshop_history import promote, HistoryError
    parent, sim, tracker = completed_job(tmp_path, years=3)
    child, _, _ = completed_job(tmp_path, years=6, ident='continued-world', parent=(parent, 3))
    sim.rng.random()
    checkpoint.save(sim, tmp_path / 'worlds/workshop-runs' / parent / 'checkpoint.mores', narrator=tracker)
    with pytest.raises(HistoryError, match='rng'):
        promote(tmp_path, child, dsn=DSN)
    assert conn.execute('select keep,workshop_status from run where workshop_job_id=%s', (child,)).fetchone() == (False, 'failed')
