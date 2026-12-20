"""Same-origin controls, durable plan discovery and owned worker controls."""
from fastapi import HTTPException

from .test_worldui import workshop
from .test_autopilot import spec


def test_autopilot_routes_are_local_and_validate_before_launch(workshop, monkeypatch):
    from mores.workshop_autopilot import Autopilots
    client, root, cfg, world = workshop
    monkeypatch.setattr(Autopilots, '_launch', lambda self, directory, progress: self.get(directory.name))
    body = spec(geography={'mode': 'saved', 'world': world})
    assert client.get('/api/workshop').json()['capabilities']['autopilot'] is True
    assert client.post('/api/workshop/autopilot', json=body, headers={'Origin': 'https://outside.example'}).status_code == 403
    assert not (root / 'reports/autopilot').exists()
    created = client.post('/api/workshop/autopilot', json=body)
    assert created.status_code == 200, created.text
    ident = created.json()['id']
    assert client.get('/api/workshop/autopilot').json()['autopilots'][0]['id'] == ident
    assert client.post('/api/workshop/autopilot', json=body).status_code == 409
    assert client.get(f'/api/workshop/autopilot/{ident}/report').status_code == 409
    assert client.post(f'/api/workshop/autopilot/{ident}/pause', json={}).status_code == 200
    assert client.get(f'/api/workshop/autopilot/{ident}').json()['status'] == 'pausing'
    assert client.post(f'/api/workshop/autopilot/{ident}/resume', json={}).status_code == 409


def test_manual_controls_cannot_bypass_owned_autopilot_budget(workshop, monkeypatch):
    from mores import workshop_autopilot as autopilot, worldui
    client, root, cfg, world = workshop
    monkeypatch.setattr(autopilot.Autopilots, '_launch', lambda self, directory, progress: self.get(directory.name))
    created = client.post('/api/workshop/autopilot', json=spec(geography={'mode': 'saved', 'world': world})).json()
    directory = root / 'reports/autopilot' / created['id']
    plan = autopilot._verified_plan(directory)
    target = autopilot._prepare_simulation(root, directory, plan, world)
    status = worldui._read_json(target / 'status.json')
    status['status'] = 'paused'
    worldui._write_json(target / 'status.json', status)
    assert client.post('/api/workshop/run', json={'world': world}).status_code == 409
    assert client.post(f'/api/workshop/jobs/{created["id"]}/resume', json={}).status_code == 409
    assert all(not value for value in client.get(f'/api/workshop/jobs/{created["id"]}').json()['capabilities'].values())
