import json
from dataclasses import replace

from mores import continuation, queries
from mores.engine import Simulation
from mores.history import PostgresSink
from .test_history import conn, DSN, pytestmark, logged_config, log_a_run


def test_child_run_preserves_parent_history_names_and_checkpoint(conn):
    cfg = logged_config(4, 4, 4)
    parent, sim = log_a_run(conn, cfg, years=35)
    with conn.cursor() as cur:
        cur.execute("update run set keep=true where id=%s", (parent,))
        cur.execute("insert into flavor_text (run_id,kind,subject,text,model,prompt_sha) values (%s,'endonym','settlement:0','Testhaven','fake','test')", (parent,))
    conn.commit()
    child = continuation.continue_run(DSN, parent, years=10)
    with conn.cursor() as cur:
        cur.execute("select parent_run_id,start_year,last_year,keep from run where id=%s", (child,))
        assert cur.fetchone() == (parent, 35, 45, True)
        cur.execute("select last_year from run where id=%s", (parent,))
        assert cur.fetchone()[0] == 35
        cur.execute("select text from flavor_text where run_id=%s and subject='settlement:0'", (child,))
        assert cur.fetchone()[0] == "Testhaven"
        cur.execute("select count(*) from narrative_event where run_id=%s and year <=35", (parent,))
        inherited = cur.fetchone()[0]
    continuation.prepare_reads(conn, child)
    with conn.cursor() as cur:
        cur.execute("select count(*) from narrative_event where run_id=%s and year<=35", (child,))
        assert cur.fetchone()[0] == inherited
        cur.execute("select count(*) from culture_snapshot where run_id=%s and year=35", (child,))
        assert cur.fetchone()[0] == len(sim.st.living())


def test_legacy_reconstruction_is_verified_against_the_record(conn):
    cfg = logged_config(4, 4, 4)
    parent, sim = log_a_run(conn, cfg, years=25)
    with conn.cursor() as cur:
        cur.execute("delete from run_checkpoint where run_id=%s", (parent,))
    conn.commit()
    restored, narrator = continuation.reconstruct(conn, parent)
    assert restored.rng.bit_generator.state == sim.rng.bit_generator.state
    assert restored.year == 25
    with conn.cursor() as cur:
        cur.execute("update culture_snapshot set population=population+1 where run_id=%s and year=25", (parent,))
    conn.commit()
    import pytest
    with pytest.raises(continuation.ContinuationError, match="does not match"):
        continuation.reconstruct(conn, parent)


def test_nested_children_keep_labels_and_recover_read_views_after_rollback(conn):
    cfg=logged_config(3,3,3)
    parent,_=log_a_run(conn,cfg,years=15)
    conn.execute('update public.run set keep=true where id=%s',(parent,))
    conn.execute("update public.trait_variant set label='Original custom' where run_id=%s and dimension='dim0' and variant_id=0",(parent,))
    conn.commit()
    child=continuation.continue_run(DSN,parent,years=5)
    grandchild=continuation.continue_run(DSN,child,years=5)
    continuation.prepare_reads(conn,grandchild)
    assert conn.execute("select label from trait_variant where run_id=%s and dimension='dim0' and variant_id=0",(grandchild,)).fetchone()[0]=='Original custom'
    count=conn.execute('select count(*) from narrative_event where run_id=%s',(grandchild,)).fetchone()[0]
    conn.rollback()
    continuation.prepare_reads(conn,grandchild)
    assert conn.execute('select count(*) from narrative_event where run_id=%s',(grandchild,)).fetchone()[0]==count
    continuation.prepare_reads(conn,parent)
    assert conn.execute('select max(year) from culture_snapshot where run_id=%s',(parent,)).fetchone()[0]==15


def test_trade_and_disease_are_recorded_and_oracle_reads_are_bounded(conn):
    from mores.config import TradeCfg,DiseaseCfg
    from mores.oracle import gather,plan
    cfg=logged_config(3,3,3)
    cfg=replace(cfg,trade=TradeCfg(enabled=True,range=40),disease=DiseaseCfg(enabled=True,initial_cases=15,mortality=1,transmission=1))
    run_id,sim=log_a_run(conn,cfg,years=20)
    kinds={r[0] for r in conn.execute('select distinct kind from settlement_event where run_id=%s',(run_id,)).fetchall()}
    assert {'outbreak','disease_deaths','epidemic_ended'}<=kinds
    evidence=gather(conn,run_id,plan('What happened?'),limit=3)
    assert len(evidence)<=12
    assert any(row['id'].startswith('event:') for row in evidence)
    assert conn.execute('show transaction_read_only').fetchone()[0]=='off'


def test_registering_a_verified_legacy_checkpoint_avoids_reconstruction(conn,monkeypatch):
    from mores import checkpoint
    run_id,original=log_a_run(conn,logged_config(3,3),years=20)
    conn.execute('delete from run_checkpoint where run_id=%s',(run_id,));conn.commit()
    sim,narrator=continuation.reconstruct(conn,run_id)
    continuation.register_checkpoint(conn,run_id,sim,narrator)
    monkeypatch.setattr(continuation,'reconstruct',lambda *a,**kw: (_ for _ in ()).throw(AssertionError('should use registered checkpoint')))
    restored,_=continuation.restore_run(conn,run_id)
    assert checkpoint.encode(restored.pop)==checkpoint.encode(original.pop)
    assert restored.rng.bit_generator.state==original.rng.bit_generator.state


def test_oracle_deadline_reports_a_limit_and_recovers_the_transaction(conn, monkeypatch):
    import pytest
    from mores.oracle import gather, plan, OracleError
    run_id, _ = log_a_run(conn, logged_config(3, 3), years=1)
    monkeypatch.setattr(queries, 'load', lambda name: 'select pg_sleep(6)')
    with pytest.raises(OracleError, match='deadline'):
        gather(conn, run_id, plan('What happened?'))
    assert conn.execute('select 1').fetchone() == (1,)


def test_child_keeps_extinctions_confirmed_late_but_dated_before_its_boundary(conn):
    parent, _ = log_a_run(conn, logged_config(3, 3), years=20)
    conn.execute('update public.run set keep=true where id=%s', (parent,))
    conn.commit()
    child = continuation.continue_run(DSN, parent, years=1)
    event = conn.execute("""insert into public.narrative_event
        (run_id,year,type,trigger,dimension,from_value,participants,detail)
        values (%s,15,'trait_extinct','extinction','dim0','dim0#0','{}','{"confirmed_in":21}') returning id""", (child,)).fetchone()[0]
    conn.execute("insert into public.narrative_cause (run_id,event_id,cause,weight) values (%s,%s,'drift',1)", (child,event))
    conn.commit()
    continuation.prepare_reads(conn, child)
    assert conn.execute('select year from narrative_event where run_id=%s and id=%s', (child,event)).fetchone() == (15,)
    assert conn.execute('select cause from narrative_cause where run_id=%s and event_id=%s', (child,event)).fetchone() == ('drift',)
