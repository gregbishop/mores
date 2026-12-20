"""Actual Postgres boundaries for historical landscape and explanation reads."""
from dataclasses import replace
import json

from fastapi import HTTPException
import pytest

from mores.engine import Simulation
from mores.history import PostgresSink
from mores.worldui import Workshop, _config_text
from mores.workshop_ecology import saved_ecology, event_why
from .test_history import conn, DSN, pytestmark
from .test_workshop_history import completed_job
from .test_ecology_narrative import ecological_events


def kept_world(root, conn, ident='living-test', *, enabled=True):
    _, old, _ = completed_job(root, years=5, ident=ident)
    cfg = replace(old.cfg, ecology=replace(old.cfg.ecology, enabled=enabled),
                  history=replace(old.cfg.history, enabled=True, census_every=2))
    directory = root / 'worlds/workshop-runs' / ident
    (directory / 'config.toml').write_text(_config_text(cfg))
    sim, sink = Simulation(cfg), PostgresSink(DSN, cfg, keep=True)
    try:
        sink.begin(sim)
        for _ in range(5):
            events = sim.step()
            if sim.year == 3:
                events.ecology = ecological_events(3)
            sink.record(sim, events)
        sink.finish(sim)
        run_id = sink.run_id
    finally:
        sink.close()
    conn.execute("update run set workshop_job_id=%s,workshop_status='verified' where id=%s", (ident, run_id))
    conn.commit()
    (directory / 'history-status.json').write_text(json.dumps({'status': 'verified', 'run_id': run_id}))
    return Workshop(root, cfg), ident, run_id


def test_recorded_landscape_uses_census_floor_without_invented_future(conn, tmp_path):
    workshop, ident, run_id = kept_world(tmp_path, conn)
    result = saved_ecology(workshop, ident, year=3, dsn=DSN)
    assert result['years'] == [0, 2, 4, 5]
    assert result['requested_year'] == 3 and result['recorded_year'] == 2
    assert result['map']['ecology']['year'] == 2
    census = conn.execute('select detail from ecology_snapshot where run_id=%s and year=2', (run_id,)).fetchone()[0]
    assert result['map']['ecology'] == {**census, 'source': 'recorded'}
    future = saved_ecology(workshop, ident, year=90, dsn=DSN)
    assert future['recorded_year'] == future['latest_year'] == 5


def test_why_resolves_exact_same_run_source_and_scopes_event_ids(conn, tmp_path):
    workshop, ident, run_id = kept_world(tmp_path, conn)
    rows = conn.execute("select id,type from narrative_event where run_id=%s and year=3 and type in ('harvest_failure','food_shortage') order by id", (run_id,)).fetchall()
    event_id = next(event_id for event_id, kind in rows if kind == 'food_shortage')
    result = event_why(workshop, ident, event_id, dsn=DSN)
    assert result['event']['citation'] == {'run_id': run_id, 'event_id': event_id}
    assert result['links'][0]['event']['type'] == 'harvest_failure'
    assert result['people'] and result['places']
    assert all(place['year'] <= 3 for place in result['places'])
    assert all('weight' not in row for row in result['contributions'])
    other, other_id, other_run = kept_world(tmp_path, conn, 'second-world')
    with pytest.raises(HTTPException) as failure:
        event_why(other, other_id, event_id, dsn=DSN)
    assert failure.value.status_code == 404
    conn.execute('update run set keep=false where id=%s', (run_id,))
    conn.commit()
    with pytest.raises(HTTPException) as failure:
        event_why(workshop, ident, event_id, dsn=DSN)
    assert failure.value.status_code == 409


def test_legacy_kept_world_has_explanations_without_fabricated_ecology(conn, tmp_path):
    workshop, ident, run_id = kept_world(tmp_path, conn, enabled=False)
    result = saved_ecology(workshop, ident, dsn=DSN)
    assert not result['available'] and result['years'] == []
    event_id = conn.execute("select id from narrative_event where run_id=%s and type='settlement_founded' order by id limit 1", (run_id,)).fetchone()[0]
    why = event_why(workshop, ident, event_id, dsn=DSN)
    assert why['event']['type'] == 'settlement_founded'
    assert why['links'] == []
    assert why['contributions'][0]['kind'] == 'recorded_category'
    assert 'ecology' not in why['map']


def test_landscape_shows_recorded_population_and_embedded_terrain_survives_missing_import(conn, tmp_path):
    workshop, ident, run_id = kept_world(tmp_path, conn)
    conn.execute('update settlement set extinct=4 where run_id=%s and id=0', (run_id,))
    conn.execute("update ecology_snapshot set detail=jsonb_set(detail,'{settlements,0,population}','0') where run_id=%s and year=5", (run_id,))
    conn.commit()
    (tmp_path / 'worlds/source/world.npz').unlink()
    result = saved_ecology(workshop, ident, year=5, dsn=DSN)
    assert result['available'] and result['map']['settlements'][0]['population'] == 0
    assert result['map']['geography_url'].startswith(f'/api/workshop/jobs/{ident}/geography?')
    from fastapi import APIRouter, FastAPI
    from fastapi.testclient import TestClient
    from mores.workshop_ecology import install_routes
    router = APIRouter(prefix='/api/workshop')
    install_routes(router, workshop)
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        response = client.get(result['map']['geography_url'])
        assert response.status_code == 200
        assert len(response.content) == result['map']['geography_byte_length']
        assert client.get(f'/api/workshop/jobs/{ident}/geography?sha256=wrong').status_code == 409
