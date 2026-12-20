"""Real event migration, exact source ordering and personal census persistence."""
from dataclasses import replace

from mores import life
from mores.engine import Simulation
from mores.history import PostgresSink
from mores.workshop_life import _recorded_sources
from mores.place_names import from_database
from .test_history import conn, DSN, pytestmark
from .test_knowledge_history import knowledge_config


def test_knowledge_censuses_and_sources_survive_real_postgres(conn):
    cfg=knowledge_config();cfg=replace(cfg,history=replace(cfg.history,enabled=True,census_every=2))
    sim=Simulation(cfg);sink=PostgresSink(DSN,cfg,keep=True)
    try:
        sink.begin(sim)
        for _ in range(60):sink.record(sim,sim.step())
        sink.finish(sim);run_id=sink.run_id
    finally:sink.close()
    payload=conn.execute('select detail from life_snapshot where run_id=%s and year=60',(run_id,)).fetchone()[0]
    assert payload==life.payload(sim)
    records=conn.execute('select id,year,type,detail from narrative_event where run_id=%s order by id',(run_id,)).fetchall()
    keyed={d['key']:(i,y) for i,y,k,d in records if d.get('key')}
    observed=[e for e in records if e[3].get('knowledge_model')=='knowledge-v1']
    assert observed,'Study must exercise real knowledge events, not merely empty census storage'
    for ident,year,kind,detail in observed:
        for link in detail.get('links',[]):
            source=keyed[link['source_key']]
            assert source[0]<ident and source[1]<=year
    projected=_recorded_sources(conn,run_id,payload,60,from_database(conn,run_id))
    assert projected['features']['knowledge'] is True
