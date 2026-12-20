"""Enhanced history keeps source IDs, migration kinds, and branch ownership."""
from dataclasses import replace
from mores import continuation
from mores.engine import Simulation
from mores.history import PostgresSink
from .test_history import conn, DSN, pytestmark
from .test_subsistence_checkpoint import enhanced_config
from .test_subsistence_narrative import condition


def test_enhanced_event_sources_are_persisted_before_same_year_outcomes(conn):
    cfg = enhanced_config()
    cfg = replace(cfg, history=replace(cfg.history, enabled=True, census_every=1))
    sim, sink = Simulation(cfg), PostgresSink(DSN, cfg)
    try:
        sink.begin(sim)
        events = sim.step()
        events.biota = [condition('pest_outbreak', 'biota:1:0:pest_outbreak', 1)]
        events.subsistence = [condition('food_trade', 'subsistence:1:0:food_trade:1', 1, other=1)]
        events.ecology = [condition('harvest_failure', 'ecology:1:0:harvest_failure', 1, ['biota:1:0:pest_outbreak']),
                          condition('food_shortage', 'ecology:1:0:food_shortage', 1, ['ecology:1:0:harvest_failure'])]
        events.conquests = [{'year': 1, 'winner': 1, 'loser': 0, 'killed': 0, 'tribute': 0.,
            'detail': {'key': 'war:1:0:1', 'instigator': 0, 'intended_target': 1,
                       'shortage_contributed': True, 'base_rate': 0., 'augmented_rate': .1,
                       'initiation_draw': .05, 'food_loot': 0.,
                       'links': [{'source_key': 'ecology:1:0:food_shortage', 'relationship': 'contributed_to',
                                  'mechanism': 'The same draw crossed added shortage pressure.'}]}}]
        sink.record(sim, events)
        sink.finish(sim)
        rows = conn.execute("select id,type,detail from narrative_event where run_id=%s and detail ? 'key' order by id", (sink.run_id,)).fetchall()
        by_key = {detail['key']: (event_id, kind, detail) for event_id, kind, detail in rows}
        chain = ['biota:1:0:pest_outbreak', 'ecology:1:0:harvest_failure', 'ecology:1:0:food_shortage', 'war:1:0:1']
        assert [by_key[key][0] for key in chain] == sorted(by_key[key][0] for key in chain)
        war = by_key['war:1:0:1'][2]
        assert war['instigator'] == 0 and war['intended_target'] == 1 and war['shortage_contributed']
        structural = conn.execute("select kind,detail from settlement_event where run_id=%s and kind in ('pest_outbreak','food_trade','conquest') order by kind", (sink.run_id,)).fetchall()
        assert {row[0] for row in structural} == {'pest_outbreak', 'food_trade', 'conquest'}
        assert next(row[1] for row in structural if row[0] == 'conquest')['links'] == war['links']
        detail = conn.execute('select detail from ecology_snapshot where run_id=%s and year=1', (sink.run_id,)).fetchone()[0]
        assert detail['society']['model'] == 'subsistence-v1'
        assert detail['biodiversity']['year'] == 1
    finally:
        sink.close()


def test_explicit_enhanced_branch_preserves_parent_checkpoint_and_old_snapshots(conn, tmp_path):
    cfg = enhanced_config()
    cfg = replace(cfg, ecology=replace(cfg.ecology, society_enabled=False, biodiversity_enabled=False),
                  history=replace(cfg.history, enabled=True, census_every=1))
    sim, sink = Simulation(cfg), PostgresSink(DSN, cfg, keep=True)
    try:
        sink.begin(sim)
        for _ in range(2):
            sink.record(sim, sim.step())
        sink.finish(sim)
        parent = sink.run_id
    finally:
        sink.close()
    original_checkpoint = conn.execute('select payload from run_checkpoint where run_id=%s', (parent,)).fetchone()[0]
    original_rows = conn.execute('select year,detail from ecology_snapshot where run_id=%s order by year', (parent,)).fetchall()
    conn.commit()
    changes = tmp_path / 'enhance.toml'
    changes.write_text('[ecology]\nsociety_enabled = true\nbiodiversity_enabled = true\n')
    child = continuation.continue_run(DSN, parent, years=2, changes=changes)
    assert conn.execute('select payload from run_checkpoint where run_id=%s', (parent,)).fetchone()[0] == original_checkpoint
    assert conn.execute('select year,detail from public.ecology_snapshot where run_id=%s order by year', (parent,)).fetchall() == original_rows
    continuation.prepare_reads(conn, child)
    rows = conn.execute('select year,detail from ecology_snapshot where run_id=%s order by year', (child,)).fetchall()
    assert [year for year, _ in rows] == [0, 1, 2, 3, 4]
    assert all('society' not in detail for year, detail in rows if year < 2)
    assert all(detail['society']['year'] == year for year, detail in rows if year >= 2)
