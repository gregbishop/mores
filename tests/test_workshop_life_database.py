"""Life censuses stay independent and read only within one verified kept run."""
from dataclasses import replace
import json

from psycopg.types.json import Jsonb

from mores.engine import Simulation
from mores.history import PostgresSink
from mores.worldui import Workshop, _config_text
from mores.workshop_life import saved_life
from .test_history import conn, DSN, pytestmark
from .test_workshop_history import completed_job
from .test_workshop_community_database import add_event


def kept_world(root, conn, ident='life-test', *, enabled=True):
    _, old, _ = completed_job(root, years=3, ident=ident)
    cfg = replace(old.cfg, life=replace(old.cfg.life, enabled=enabled),
                  ecology=replace(old.cfg.ecology, enabled=False),
                  history=replace(old.cfg.history, enabled=True, census_every=2))
    directory = root / 'worlds/workshop-runs' / ident
    (directory / 'config.toml').write_text(_config_text(cfg))
    sim, sink = Simulation(cfg), PostgresSink(DSN, cfg, keep=True)
    try:
        sink.begin(sim)
        for _ in range(3):
            sink.record(sim, sim.step())
        sink.finish(sim)
        run_id = sink.run_id
    finally:
        sink.close()
    conn.execute("update run set workshop_job_id=%s,workshop_status='verified' where id=%s", (ident, run_id))
    conn.commit()
    (directory / 'history-status.json').write_text(json.dumps({'status': 'verified', 'run_id': run_id}))
    return Workshop(root, cfg), ident, run_id


def test_saved_life_floors_to_its_own_census_with_temporal_names_and_preserves_snapshot(conn, tmp_path):
    workshop, ident, run_id = kept_world(tmp_path, conn)
    conn.execute("insert into flavor_text(run_id,kind,subject,text,model,prompt_sha) values(%s,'settlement_name','settlement:0@3','Later Quay','fixture','fixture')", (run_id,))
    conn.commit()
    before = conn.execute('select detail from life_snapshot where run_id=%s and year=2', (run_id,)).fetchone()[0]
    early = saved_life(workshop, ident, year=1, dsn=DSN)
    assert early['recorded_year'] == 0 and early['requested_year'] == 1
    assert early['years'] == [0, 2, 3]
    assert 'Later Quay' not in json.dumps(early)
    result = saved_life(workshop, ident, year=2, dsn=DSN)
    assert 'ecology' not in result['map'] and 'community' not in result['map']
    assert result['map']['life']['settlements'][0]['households']
    assert result['map']['life']['settlements'][0]['leader']['label']
    assert conn.execute('select detail from life_snapshot where run_id=%s and year=2', (run_id,)).fetchone()[0] == before
    assert saved_life(workshop, ident, year=99, dsn=DSN)['map']['life']['settlements'][0]['name'] == 'Later Quay'


def test_life_sources_require_unique_same_run_keys_before_census_and_legacy_stays_empty(conn, tmp_path):
    workshop, ident, run_id = kept_world(tmp_path, conn)
    other, old_ident, other_run = kept_world(tmp_path, conn, 'old-life-test', enabled=False)
    payload = conn.execute('select detail from life_snapshot where run_id=%s and year=2', (run_id,)).fetchone()[0]
    group = payload['settlements'][0]['households']['groups'][0]
    group['hunger_key'] = 'fixture-hunger'
    source = add_event(conn, run_id, 1, 'household_hunger', 'fixture-hunger')
    add_event(conn, other_run, 1, 'household_hunger', 'fixture-hunger')
    add_event(conn, run_id, 3, 'household_hunger', 'fixture-hunger')
    conn.execute('update life_snapshot set detail=%s where run_id=%s and year=2', (Jsonb(payload), run_id))
    conn.commit()
    result = saved_life(workshop, ident, year=2, dsn=DSN)
    household = result['map']['life']['settlements'][0]['households'][0]
    assert {'run_id': run_id, 'event_id': source} in [event['citation'] for event in [household['event'], *household['related_events']] if event]
    add_event(conn, run_id, 1, 'household_hunger', 'fixture-hunger'); conn.commit()
    ambiguous = saved_life(workshop, ident, year=2, dsn=DSN)
    household = ambiguous['map']['life']['settlements'][0]['households'][0]
    assert source not in [event['event_id'] for event in [household['event'], *household['related_events']] if event]
    assert conn.execute('select detail from life_snapshot where run_id=%s and year=2', (run_id,)).fetchone()[0] == payload
    old = saved_life(other, old_ident, dsn=DSN)
    assert not old['available'] and old['years'] == [] and 'map' not in old
