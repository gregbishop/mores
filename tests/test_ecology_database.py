"""Real Postgres ecology history: initial/final, canonical causes and branches."""
from dataclasses import replace
import json

import pytest

from mores import checkpoint, continuation, ecology
from mores.engine import Simulation
from mores.history import PostgresSink
from mores.narrative import NarrativeTracker
from .test_ecology_checkpoint import ecological_config
from .test_ecology_narrative import ecological_events
from .test_history import conn, DSN, pytestmark


def logged_ecology(**options):
    cfg = ecological_config()
    return replace(cfg, history=replace(cfg.history, enabled=True, census_every=2, **options))


def test_ecology_records_initial_census_final_once_and_survives_human_extinction(conn):
    cfg = logged_ecology()
    sim, sink = Simulation(cfg), PostgresSink(DSN, cfg)
    try:
        sink.begin(sim)
        initial = ecology.payload(sim)
        for _ in range(2):
            sink.record(sim, sim.step())
        sim.pop.alive[:] = False
        sim.st.alive[:] = False
        sink.record(sim, sim.step())
        final = ecology.payload(sim)
        sink.finish(sim)
        rows = conn.execute('select year,detail from ecology_snapshot where run_id=%s order by year', (sink.run_id,)).fetchall()
        assert [year for year, _ in rows] == [0, 2, 3]
        assert rows[0][1] == initial and rows[-1][1] == final
        assert rows[-1][1]['year'] == 3
    finally:
        sink.close()


def test_census_final_duplicate_and_disabled_world_do_not_add_ecology_rows(conn):
    cfg = logged_ecology()
    for enabled, expected in [(True, 2), (False, 0)]:
        current = replace(cfg, ecology=replace(cfg.ecology, enabled=enabled))
        sim, sink = Simulation(current), PostgresSink(DSN, current)
        try:
            sink.begin(sim)
            for _ in range(2):
                sink.record(sim, sim.step())
            sink.finish(sim)
            assert conn.execute('select count(*) from ecology_snapshot where run_id=%s', (sink.run_id,)).fetchone() == (expected,)
        finally:
            sink.close()


def test_canonical_drivers_exact_links_and_people_are_persisted(conn):
    cfg = logged_ecology()
    sim, sink = Simulation(cfg), PostgresSink(DSN, cfg)
    try:
        sink.begin(sim)
        events = sim.step()
        events.ecology = ecological_events(sim.year)
        sink.record(sim, events)
        sink.finish(sim)
        records = conn.execute("select id,type,detail,participants from narrative_event where run_id=%s and type in ('harvest_failure','food_shortage') order by id", (sink.run_id,)).fetchall()
        assert len(records) == 2
        for row, source in zip(records, events.ecology):
            event_id, kind, detail, participants = row
            assert kind == source['type'] and participants == [0]
            for key, value in source['detail'].items():
                assert detail[key] == value
            assert detail['cause_basis'] == 'recorded_driver_presence'
            assert conn.execute('select count(*) from narrative_principal where run_id=%s and event_id=%s', (sink.run_id, event_id)).fetchone()[0] > 0
        causes = conn.execute('select cause,weight from narrative_cause where run_id=%s and event_id=%s order by cause', (sink.run_id, records[0][0])).fetchall()
        assert causes == [('crop_area', .5), ('rainfall', .5)]
        structural = conn.execute("select detail from settlement_event where run_id=%s and kind='food_shortage'", (sink.run_id,)).fetchone()[0]
        assert structural == events.ecology[1]['detail']
    finally:
        sink.close()


def test_branch_ecology_keeps_parent_ownership_and_scopes_snapshot_cutoffs(conn):
    cfg = logged_ecology()
    sim, parent = Simulation(cfg), PostgresSink(DSN, cfg, keep=True)
    parent.begin(sim)
    for _ in range(4):
        parent.record(sim, sim.step())
    parent.finish(sim)
    parent_id = parent.run_id
    saved = conn.execute('select payload from run_checkpoint where run_id=%s', (parent_id,)).fetchone()[0]
    original_rows = conn.execute('select year,detail from public.ecology_snapshot where run_id=%s order by year', (parent_id,)).fetchall()
    parent.close()
    conn.commit()
    child_id = continuation.continue_run(DSN, parent_id, years=3)
    continuation.prepare_reads(conn, child_id)
    rows = conn.execute('select year,detail from ecology_snapshot where run_id=%s order by year', (child_id,)).fetchall()
    assert [year for year, _ in rows] == [0, 2, 4, 6, 7]
    assert conn.execute('select year,detail from public.ecology_snapshot where run_id=%s order by year', (parent_id,)).fetchall() == original_rows
    assert conn.execute('select payload from run_checkpoint where run_id=%s', (parent_id,)).fetchone()[0] == saved
    assert conn.execute('select min(year),max(year) from public.ecology_snapshot where run_id=%s', (child_id,)).fetchone() == (4, 7)
    # Even a later parent census must not leak across the established fork.
    conn.execute('insert into public.ecology_snapshot(run_id,year,detail) values(%s,5,%s)', (parent_id, json.dumps({'year': 5, 'sentinel': True})))
    assert conn.execute('select count(*) from ecology_snapshot where run_id=%s and year=5', (child_id,)).fetchone() == (0,)


def test_explicit_enable_on_branch_records_only_the_fork_and_future(conn, tmp_path):
    cfg = logged_ecology()
    cfg = replace(cfg, ecology=replace(cfg.ecology, enabled=False))
    sim, sink = Simulation(cfg), PostgresSink(DSN, cfg, keep=True)
    try:
        sink.begin(sim)
        for _ in range(3):
            sink.record(sim, sim.step())
        sink.finish(sim)
        parent_id = sink.run_id
    finally:
        sink.close()
    original = conn.execute('select payload from run_checkpoint where run_id=%s', (parent_id,)).fetchone()[0]
    conn.commit()
    changes = tmp_path / 'enable.toml'
    changes.write_text('[ecology]\nenabled = true\n')
    child_id = continuation.continue_run(DSN, parent_id, years=2, changes=changes)
    child, _ = continuation.restore_run(conn, child_id)
    assert child.ecology.year == 5
    assert conn.execute('select count(*) from public.ecology_snapshot where run_id=%s', (parent_id,)).fetchone() == (0,)
    assert conn.execute('select payload from run_checkpoint where run_id=%s', (parent_id,)).fetchone()[0] == original
    continuation.prepare_reads(conn, child_id)
    assert conn.execute('select min(year),max(year) from ecology_snapshot where run_id=%s', (child_id,)).fetchone() == (3, 5)


def test_registering_checkpoint_rejects_ecology_that_disagrees_with_its_history(conn):
    cfg = logged_ecology()
    sim, sink = Simulation(cfg), PostgresSink(DSN, cfg, keep=True)
    try:
        sink.begin(sim)
        sink.record(sim, sim.step())
        sink.finish(sim)
        run_id = sink.run_id
    finally:
        sink.close()
    sim.ecology.layers['trees'] *= .5
    with pytest.raises(continuation.ContinuationError, match='ecology'):
        continuation.register_checkpoint(conn, run_id, sim)


def ecological_job(root, years=14):
    from .test_workshop_history import completed_job
    from mores.worldui import _config_text
    ident, original, _ = completed_job(root, years=0)
    cfg = replace(original.cfg, ecology=ecological_config().ecology,
                  history=replace(original.cfg.history, census_every=2))
    sim, tracker = Simulation(cfg), NarrativeTracker(cfg)
    tracker.initial(sim)
    for _ in range(years):
        tracker.observe(sim, sim.step())
    directory = root / 'worlds/workshop-runs' / ident
    (directory / 'config.toml').write_text(_config_text(cfg))
    checkpoint.save(sim, directory / 'checkpoint.mores', narrator=tracker)
    status = json.loads((directory / 'status.json').read_text())
    status.update(year=years, target_year=years)
    (directory / 'status.json').write_text(json.dumps(status))
    return ident, sim


@pytest.mark.parametrize('legacy_sink', [False, True])
def test_kept_ecology_replay_resumes_without_duplicate_snapshots(conn, tmp_path, monkeypatch, legacy_sink):
    from mores.workshop_history import promote
    ident, expected = ecological_job(tmp_path)
    record = PostgresSink.record
    def interrupt(sink, sim, events):
        record(sink, sim, events)
        if sim.year == 12:
            sink.flush()
            raise RuntimeError('interrupted ecological replay')
    monkeypatch.setattr(PostgresSink, 'record', interrupt)
    with pytest.raises(RuntimeError, match='interrupted ecological replay'):
        promote(tmp_path, ident, dsn=DSN)
    run_id, progress = conn.execute('select id,workshop_progress from run where workshop_job_id=%s', (ident,)).fetchone()
    assert progress['year'] == 10
    state = checkpoint.decode(progress['sink'])
    assert state['_ecology_snapshotted'] == {0, 2, 4, 6, 8, 10}
    assert conn.execute('select max(year) from ecology_snapshot where run_id=%s', (run_id,)).fetchone() == (10,)
    if legacy_sink:
        state.pop('_ecology_snapshotted')
        progress['sink'] = checkpoint.encode(state)
        conn.execute('update run set workshop_progress=%s where id=%s', (json.dumps(progress), run_id))
    conn.commit()
    monkeypatch.setattr(PostgresSink, 'record', record)
    result = promote(tmp_path, ident, dsn=DSN)
    assert result['run_id'] == run_id and result['status'] == 'verified'
    rows = conn.execute('select year,detail from ecology_snapshot where run_id=%s order by year', (run_id,)).fetchall()
    assert [year for year, _ in rows] == list(range(0, 15, 2))
    assert rows[-1][1] == ecology.payload(expected)
    count = len(rows)
    conn.commit()
    promote(tmp_path, ident, dsn=DSN)
    assert conn.execute('select count(*) from ecology_snapshot where run_id=%s', (run_id,)).fetchone() == (count,)
