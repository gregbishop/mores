"""Exercise new event kinds and sparse censuses against real Postgres."""
from dataclasses import replace

from mores import life, continuation
from mores.engine import Simulation
from mores.history import PostgresSink
from mores.workshop_life import _recorded_sources
from mores.place_names import from_database
from .test_history import conn, DSN, pytestmark
from .test_relationship_history import config


def test_relationships_persist_exact_censuses_sources_and_branch_history(conn):
    cfg = config(); cfg = replace(cfg, history=replace(cfg.history, enabled=True, census_every=2))
    sim = Simulation(cfg); sink = PostgresSink(DSN,cfg,keep=True)
    try:
        sink.begin(sim)
        for _ in range(20): sink.record(sim,sim.step())
        sink.finish(sim); parent = sink.run_id
    finally: sink.close()
    payload = conn.execute('select detail from life_snapshot where run_id=%s and year=20',(parent,)).fetchone()[0]
    assert payload == life.payload(sim)
    events = conn.execute('select id,year,type,detail from narrative_event where run_id=%s order by id',(parent,)).fetchall()
    keyed = {d['key']:(i,y) for i,y,k,d in events if d.get('key')}
    personal = [row for row in events if row[3].get('relationship_model') == 'relationships-v1']
    assert any(row[2]=='partnership_formed' for row in personal)
    for ident,year,kind,detail in personal:
        for link in detail.get('links',[]):
            assert keyed[link['source_key']][0] < ident
            assert keyed[link['source_key']][1] <= year
    adapted = _recorded_sources(conn,parent,payload,20,from_database(conn,parent))
    assert any(row['relationships'] for row in adapted['settlements'])
    conn.commit(); child = continuation.continue_run(DSN,parent,years=3)
    continuation.prepare_reads(conn,child)
    assert conn.execute('select detail from life_snapshot where run_id=%s and year=20',(child,)).fetchone()[0] == payload
    assert conn.execute('select detail from public.life_snapshot where run_id=%s and year=20',(parent,)).fetchone()[0] == payload


def test_routine_relationships_cannot_crowd_real_turning_points_out_of_the_scan(conn,monkeypatch):
    from mores import autopilot_stories
    from .test_autopilot_stories_database import seeded_history
    run_id,_,event_ids=seeded_history(conn)
    for kind in ('relationship_observed','friendship_formed','personal_memory'):
        conn.execute('''insert into narrative_event(run_id,year,type,settlement_id,trigger,detail)
                        values(%s,1,%s,0,'life','{}')''',(run_id,kind))
    conn.commit();monkeypatch.setattr(autopilot_stories,'EVENT_SCAN_CAP',2)
    result=autopilot_stories.build_report('story-world',dsn=DSN)
    assert {e['event_id'] for c in result['candidates'] for e in c['events']}==set(event_ids)
