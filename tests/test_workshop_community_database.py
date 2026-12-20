"""Community history is independent of ecology and scoped to one kept run."""
from copy import deepcopy
from dataclasses import replace
import json

from fastapi import HTTPException
import pytest
from psycopg.types.json import Jsonb

from mores.engine import Simulation
from mores.history import PostgresSink
from mores.worldui import Workshop, _config_text
from mores.workshop_community import saved_community
from .test_history import conn, DSN, pytestmark
from .test_workshop_history import completed_job
from .test_workshop_community import memory_payload


def kept_world(root, conn, ident='community-test', *, enabled=True):
    _, old, _ = completed_job(root, years=5, ident=ident)
    cfg = replace(old.cfg, community=replace(old.cfg.community, enabled=enabled),
        ecology=replace(old.cfg.ecology, enabled=False),
        history=replace(old.cfg.history, enabled=True, census_every=2))
    directory = root / 'worlds/workshop-runs' / ident
    (directory / 'config.toml').write_text(_config_text(cfg))
    sim, sink = Simulation(cfg), PostgresSink(DSN, cfg, keep=True)
    try:
        sink.begin(sim)
        for _ in range(5):
            sink.record(sim, sim.step())
        sink.finish(sim)
        run_id = sink.run_id
    finally:
        sink.close()
    conn.execute("update run set workshop_job_id=%s,workshop_status='verified' where id=%s", (ident, run_id))
    conn.commit()
    (directory / 'history-status.json').write_text(json.dumps({'status': 'verified', 'run_id': run_id}))
    return Workshop(root, cfg), ident, run_id


def add_event(conn, run_id, year, kind, key, sid=0, detail=None):
    return conn.execute('''insert into narrative_event(run_id,year,type,settlement_id,trigger,participants,magnitude,detail)
        values(%s,%s,%s,%s,'community','{}',1,%s) returning id''',
        (run_id, year, kind, sid, Jsonb({'key': key, **(detail or {})}))).fetchone()[0]


def test_census_floor_and_future_renames_with_ecology_disabled(conn, tmp_path):
    workshop, ident, run_id = kept_world(tmp_path, conn)
    conn.execute("insert into flavor_text(run_id,kind,subject,text,model,prompt_sha) values(%s,'settlement_name','settlement:0@4','Future name','fixture','fixture')", (run_id,))
    conn.commit()
    before = conn.execute('select detail from community_snapshot where run_id=%s and year=2', (run_id,)).fetchone()[0]
    result = saved_community(workshop, ident, year=3, dsn=DSN)
    assert result['years'] == [0, 2, 4, 5]
    assert result['recorded_year'] == 2 and result['requested_year'] == 3
    assert result['map']['community']['year'] == 2
    assert 'ecology' not in result['map']
    assert 'Future name' not in json.dumps(result)
    future = saved_community(workshop, ident, year=99, dsn=DSN)
    assert future['latest_year'] == future['recorded_year'] == 5
    assert future['map']['community']['settlements'][0]['name'] == 'Future name'
    assert conn.execute('select detail from community_snapshot where run_id=%s and year=2', (run_id,)).fetchone()[0] == before


def test_competing_accounts_resolve_only_unique_same_run_preceding_records(conn, tmp_path):
    workshop, ident, run_id = kept_world(tmp_path, conn)
    other, other_ident, other_run = kept_world(tmp_path, conn, 'other-community')
    payload = conn.execute('select detail from community_snapshot where run_id=%s and year=4', (run_id,)).fetchone()[0]
    accounts = memory_payload()['settlements']
    for row, account in zip(payload['settlements'], accounts):
        row['memories'] = deepcopy(account['memories'])
    source = add_event(conn, run_id, 2, 'food_shortage', 'fact')
    account_ids = []
    for sid in (0, 1):
        account_ids.append(add_event(conn, run_id, 3, 'memory_formed', f'account-{sid}', sid,
            {'account_id': f'account:{sid}:fact', 'references': [{'source_key': 'fact'}]}))
    add_event(conn, other_run, 2, 'food_shortage', 'fact')
    add_event(conn, run_id, 5, 'food_shortage', 'fact')  # Beyond the selected census.
    conn.execute('update community_snapshot set detail=%s where run_id=%s and year=4', (Jsonb(payload), run_id))
    conn.commit()
    result = saved_community(workshop, ident, year=4, dsn=DSN)
    for sid in (0, 1):
        memory = result['map']['community']['settlements'][sid]['memories'][0]
        assert memory['source_event']['citation'] == {'run_id': run_id, 'event_id': source}
        assert memory['account_event']['event_id'] == account_ids[sid]
    assert conn.execute('select detail from community_snapshot where run_id=%s and year=4', (run_id,)).fetchone()[0] == payload
    add_event(conn, run_id, 2, 'food_shortage', 'fact')
    conn.commit()
    ambiguous = saved_community(workshop, ident, year=4, dsn=DSN)
    assert 'source_event' not in ambiguous['map']['community']['settlements'][0]['memories'][0]
    conn.execute('update run set keep=false where id=%s', (run_id,)); conn.commit()
    with pytest.raises(HTTPException) as failure:
        saved_community(workshop, ident, year=4, dsn=DSN)
    assert failure.value.status_code == 409


def test_prior_kept_world_has_no_invented_community(conn, tmp_path):
    workshop, ident, run_id = kept_world(tmp_path, conn, enabled=False)
    result = saved_community(workshop, ident, year=5, dsn=DSN)
    assert not result['available'] and result['years'] == []
    assert result['recorded_year'] is None and 'map' not in result
