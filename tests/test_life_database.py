"""Personal-life history survives extinction, branching and exact causal ordering."""
from dataclasses import replace
import json

from mores import life, continuation, governance
from mores.engine import Simulation
from mores.history import PostgresSink
from .test_life_checkpoint import life_config
from .test_history import conn, DSN, pytestmark


def logged():
    cfg=life_config(False)
    return replace(cfg, history=replace(cfg.history,enabled=True,census_every=2))


def test_lives_keep_initial_and_extinct_censuses_without_landscape(conn):
    cfg=logged(); sim=Simulation(cfg); sink=PostgresSink(DSN,cfg)
    try:
        sink.begin(sim); initial=life.payload(sim)
        for _ in range(2):sink.record(sim,sim.step())
        sim.pop.age[sim.pop.living()]=sim.cfg.population.max_age
        sink.record(sim,sim.step());sink.finish(sim)
        assert not sim.pop.living().size
        rows=conn.execute('select year,detail from life_snapshot where run_id=%s order by year',(sink.run_id,)).fetchall()
        assert [year for year,_ in rows]==[0,2,3]
        assert rows[0][1]==initial and rows[-1][1]==life.payload(sim)
        assert conn.execute('select count(*) from ecology_snapshot where run_id=%s',(sink.run_id,)).fetchone()==(0,)
    finally:sink.close()


def test_occupation_and_tribute_follow_actual_conquest_without_fake_causal_percentages(conn):
    cfg=logged();cfg=replace(cfg,life=replace(cfg.life,households_enabled=False))
    sim=Simulation(cfg);sink=PostgresSink(DSN,cfg)
    try:
        sink.begin(sim);sim.step();sim._resolve_conquest(0,1)
        life.finish_year(sim);sink.record(sim,sim.events)
        sim.st.wealth[1]=100.  # A finite occupied treasury for this controlled tribute fixture.
        sink.record(sim,sim.step());sink.finish(sim)
        rows=conn.execute('select id,year,type,detail from narrative_event where run_id=%s order by id',(sink.run_id,)).fetchall()
        keys={detail.get('key'):(ident,year,kind) for ident,year,kind,detail in rows if detail.get('key')}
        occupation=next(row for row in rows if row[2]=='occupation_started')
        assert occupation[3]['links'][0]['source_key']=='conquest:1:0:1'
        assert any(kind=='tribute_paid' for _,_,kind,_ in rows)
        for ident,year,kind,detail in rows:
            if detail.get('model')!='life-v1':continue
            for ref in detail.get('links',[]):
                source=keys[ref['source_key']]
                assert source[0]<ident and source[1]<=year
            assert conn.execute('select count(*) from narrative_cause where event_id=%s',(ident,)).fetchone()==(0,)
    finally:sink.close()


def test_child_retains_personal_history_and_excludes_later_parent_censuses(conn):
    cfg=logged();sim=Simulation(cfg);sink=PostgresSink(DSN,cfg,keep=True)
    try:
        sink.begin(sim)
        for _ in range(4):sink.record(sim,sim.step())
        sink.finish(sim);parent=sink.run_id
    finally:sink.close()
    original=conn.execute('select year,detail from public.life_snapshot where run_id=%s order by year',(parent,)).fetchall()
    saved=conn.execute('select payload from run_checkpoint where run_id=%s',(parent,)).fetchone()[0];conn.commit()
    child=continuation.continue_run(DSN,parent,years=3)
    continuation.prepare_reads(conn,child)
    assert [y for y, in conn.execute('select year from life_snapshot where run_id=%s order by year',(child,))]==[0,2,4,6,7]
    assert conn.execute('select year,detail from public.life_snapshot where run_id=%s order by year',(parent,)).fetchall()==original
    assert conn.execute('select payload from run_checkpoint where run_id=%s',(parent,)).fetchone()[0]==saved
    conn.execute('insert into public.life_snapshot values (%s,5,%s)',(parent,json.dumps({'sentinel':True})))
    assert conn.execute('select count(*) from life_snapshot where run_id=%s and year=5',(child,)).fetchone()==(0,)


def test_enabling_life_in_a_branch_records_new_officeholders_at_activation_year(conn,tmp_path):
    cfg=logged();cfg=replace(cfg,life=replace(cfg.life,enabled=False))
    sim=Simulation(cfg);sink=PostgresSink(DSN,cfg,keep=True)
    try:
        sink.begin(sim)
        for _ in range(3):sink.record(sim,sim.step())
        sink.finish(sim);parent=sink.run_id
    finally:sink.close()
    conn.commit(); changes=tmp_path/'life.toml';changes.write_text('[life]\nenabled=true\n')
    child=continuation.continue_run(DSN,parent,years=1,changes=changes)
    initial=conn.execute('select detail from public.life_snapshot where run_id=%s and year=3',(child,)).fetchone()[0]
    keys={row['governance']['event_key'] for row in initial['settlements'] if row['governance']['event_key']}
    recorded=conn.execute("select detail->>'key' from public.narrative_event where run_id=%s and year=3",(child,)).fetchall()
    assert keys and keys<={key for key, in recorded}
    assert conn.execute('select count(*) from public.life_snapshot where run_id=%s',(parent,)).fetchone()==(0,)
    conn.commit()
    grandchild=continuation.continue_run(DSN,child,years=1)
    assert conn.execute('select count(*) from public.narrative_event where run_id=%s and year=4',(grandchild,)).fetchone()==(0,)
