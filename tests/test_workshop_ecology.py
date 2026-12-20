"""Read-only saved-world ecology, with no fabricated historical state."""
from dataclasses import replace
import json

from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from mores import state
from mores.engine import Simulation
from mores.worldui import Workshop, _config_text
from .test_workshop_history import completed_job


def test_unkept_snapshot_only_answers_its_actual_year_and_old_worlds_are_explicit(tmp_path):
    from mores.workshop_ecology import saved_ecology
    ident, old, _ = completed_job(tmp_path)
    workshop = Workshop(tmp_path, old.cfg)
    result = saved_ecology(workshop, ident, year=2)
    assert result['available'] is False and result['recorded_year'] is None
    cfg = replace(old.cfg, ecology=replace(old.cfg.ecology, enabled=True))
    sim = Simulation(cfg)
    for _ in range(4):
        sim.step()
    directory = tmp_path / 'worlds/workshop-runs' / ident
    (directory / 'config.toml').write_text(_config_text(cfg))
    (directory / 'snapshot.json').write_text(json.dumps(state.snapshot(sim)))
    current = saved_ecology(workshop, ident, year=4)
    assert current['available'] and current['recorded_year'] == 4
    assert current['map']['ecology']['source'] == 'recorded'
    assert current['map']['ecology']['year'] == current['map']['settlement_year'] == 4
    assert current['map']['settlements']
    assert saved_ecology(workshop, ident, year=2)['available'] is False


def test_ecology_routes_require_trusted_host_and_bounded_year(tmp_path):
    from mores.workshop_ecology import install_routes
    ident, sim, _ = completed_job(tmp_path)
    router = APIRouter(prefix='/api/workshop')
    install_routes(router, Workshop(tmp_path, sim.cfg))
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        path = f'/api/workshop/jobs/{ident}/ecology'
        assert client.get(path, headers={'Host': 'outside.example'}).status_code == 403
        assert client.get(path + '?year=-1').status_code == 422
        assert client.get(path + '?year=100001').status_code == 422
        assert client.get('/api/workshop/jobs/missing/ecology').status_code == 404
        assert client.get(path).json()['available'] is False


def test_preview_is_initial_even_when_weather_year_changes_and_settings_are_saved(tmp_path):
    ident, sim, _ = completed_job(tmp_path)
    workshop = Workshop(tmp_path, sim.cfg)
    body = {'world': 'source/world.npz', 'year': 70,
            'settings': {'ecology.enabled': True, 'ecology.crop_area_per_person': .03}}
    preview = workshop.map(body, settlements=True)
    assert preview['weather']['year'] == 70
    assert preview['ecology']['year'] == 0 and preview['ecology']['source'] == 'starting'
    saved = workshop.save(body)
    assert workshop.saved_settings(saved['id'])['settings']['ecology.crop_area_per_person'] == .03
    assert workshop.describe()['capabilities']['ecology']
    assert workshop.describe()['capabilities']['explanations']


def test_life_principals_are_named_actual_participants_without_invented_standing_rank():
    from mores.place_names import PlaceNames
    from mores.workshop_ecology import principal_people
    names = PlaceNames(7, people={11: 'Mira Alder'})
    rows = [(0, 11, 1, 28, 0.0)]
    event = {'year': 8, 'trigger': 'life', 'detail': {}}
    people = principal_people(event, rows, names)
    assert people[0]['label'] == 'Mira Alder' and people[0]['role'] == 'Recorded participant'
    assert principal_people({**event, 'trigger': 'community', 'detail': {'model': 'life-v1'}}, rows, names)[0]['role'] == 'Recorded participant'
    cultural = principal_people({**event, 'trigger': 'conquest'}, rows, names)
    assert cultural[0]['label'] == 'Mira Alder' and cultural[0]['role'] == 'Recorded standing rank 1'
