"""Independent community censuses preserve branches and exact account sources."""
from dataclasses import replace
import json

from mores import community, continuation
from mores.engine import Simulation
from mores.history import PostgresSink
from .test_community_checkpoint import community_config
from .test_history import conn, DSN, pytestmark


def logged_community(*, enabled=True):
    cfg = community_config()
    return replace(cfg, community=replace(cfg.community, enabled=enabled),
        history=replace(cfg.history, enabled=True, census_every=2))


def test_community_records_initial_census_and_extinct_final_independently_of_ecology(conn):
    cfg = logged_community()
    sim, sink = Simulation(cfg), PostgresSink(DSN, cfg)
    try:
        sink.begin(sim)
        initial = community.payload(sim)
        for _ in range(2): sink.record(sim, sim.step())
        sim.pop.age[sim.pop.living()] = sim.cfg.population.max_age
        sink.record(sim, sim.step())
        assert sim.pop.living().size == 0
        sink.finish(sim)
        rows = conn.execute('select year,detail from community_snapshot where run_id=%s order by year', (sink.run_id,)).fetchall()
        assert [year for year, _ in rows] == [0, 2, 3]
        assert rows[0][1] == initial and rows[-1][1] == community.payload(sim)
        assert conn.execute('select count(*) from ecology_snapshot where run_id=%s', (sink.run_id,)).fetchone() == (0,)
    finally:
        sink.close()


def test_accounts_follow_exact_facts_and_keep_interpretation_out_of_causal_weights(conn):
    cfg = logged_community()
    sim, sink = Simulation(cfg), PostgresSink(DSN, cfg)
    try:
        sink.begin(sim)
        sim.step()
        sim._resolve_conquest(0, 1)
        community.finish_year(sim)
        sink.record(sim, sim.events)
        sink.finish(sim)
        rows = conn.execute("select id,type,detail from narrative_event where run_id=%s and (detail->>'key'=%s or type='memory_formed') order by id", (sink.run_id, 'conquest:1:0:1')).fetchall()
        conquest = next(row for row in rows if row[1] == 'settlement_conquered')
        accounts = [row for row in rows if row[1] == 'memory_formed' and row[2]['references'][0]['source_key'] == conquest[2]['key']]
        assert len(accounts) == 2
        for ident, _, detail in accounts:
            assert ident > conquest[0] and detail['claim']['epistemic_status'] == 'belief'
            assert detail['fact']['killed'] == conquest[2]['killed']
            assert conn.execute('select count(*) from narrative_cause where event_id=%s', (ident,)).fetchone() == (0,)
            assert conn.execute('select count(*) from narrative_principal where event_id=%s', (ident,)).fetchone()[0] > 0
        structural = conn.execute("select detail from settlement_event where run_id=%s and kind='memory_formed'", (sink.run_id,)).fetchall()
        assert any(detail['references'][0]['source_key'] == conquest[2]['key'] for detail, in structural)
    finally:
        sink.close()


def test_branch_censuses_preserve_parent_rows_and_enforce_ancestor_cutoff(conn):
    cfg = logged_community()
    sim, sink = Simulation(cfg), PostgresSink(DSN, cfg, keep=True)
    try:
        sink.begin(sim)
        for _ in range(4): sink.record(sim, sim.step())
        sink.finish(sim)
        parent = sink.run_id
    finally:
        sink.close()
    saved = conn.execute('select payload from run_checkpoint where run_id=%s', (parent,)).fetchone()[0]
    original = conn.execute('select year,detail from public.community_snapshot where run_id=%s order by year', (parent,)).fetchall()
    conn.commit()
    child = continuation.continue_run(DSN, parent, years=3)
    continuation.prepare_reads(conn, child)
    assert [year for year, in conn.execute('select year from community_snapshot where run_id=%s order by year', (child,)).fetchall()] == [0, 2, 4, 6, 7]
    assert conn.execute('select year,detail from public.community_snapshot where run_id=%s order by year', (parent,)).fetchall() == original
    assert conn.execute('select payload from run_checkpoint where run_id=%s', (parent,)).fetchone()[0] == saved
    conn.execute('insert into public.community_snapshot values (%s,5,%s)', (parent, json.dumps({'year': 5, 'sentinel': True})))
    assert conn.execute('select count(*) from community_snapshot where run_id=%s and year=5', (child,)).fetchone() == (0,)


def test_explicit_enable_branch_creates_no_earlier_cultural_memory(conn, tmp_path):
    cfg = logged_community(enabled=False)
    sim, sink = Simulation(cfg), PostgresSink(DSN, cfg, keep=True)
    try:
        sink.begin(sim)
        for _ in range(3): sink.record(sim, sim.step())
        sink.finish(sim)
        parent = sink.run_id
    finally:
        sink.close()
    saved = conn.execute('select payload from run_checkpoint where run_id=%s', (parent,)).fetchone()[0]
    conn.commit()
    changes = tmp_path / 'community.toml'
    changes.write_text('[community]\nenabled = true\n')
    child = continuation.continue_run(DSN, parent, years=2, changes=changes)
    rows = conn.execute('select year,detail from public.community_snapshot where run_id=%s order by year', (child,)).fetchall()
    assert [year for year, _ in rows] == [3, 4, 5]
    assert all(not row['memories'] for row in rows[0][1]['settlements'])
    assert conn.execute('select count(*) from public.community_snapshot where run_id=%s', (parent,)).fetchone() == (0,)
    assert conn.execute('select payload from run_checkpoint where run_id=%s', (parent,)).fetchone()[0] == saved
