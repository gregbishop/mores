"""Life starts only in new drafts, and climate previews never simulate its future."""
from mores import config
from mores.worldui import _config_text
from .test_worldui import workshop


def test_new_drafts_enable_life_but_loaded_old_conditions_remain_disabled(workshop):
    client, root, cfg, world = workshop
    catalog = client.get('/api/workshop').json()
    assert catalog['capabilities']['life'] is True
    assert catalog['settings']['life.enabled'] is True
    assert cfg.life.enabled is False
    assert {field['key'] for field in catalog['fields'] if field['group'] == 'People & obligations'} >= {'life.enabled', 'life.households_enabled', 'life.obligations_enabled', 'life.leadership_enabled', 'life.construction_enabled', 'life.occupation_enabled'}
    directory = root / 'config/worlds'; directory.mkdir(parents=True)
    old = directory / 'old-conditions.toml'; old.write_text(_config_text(cfg))
    before = old.read_bytes()
    loaded = client.get('/api/workshop/configs/old-conditions/settings').json()
    assert loaded['settings']['life.enabled'] is False
    response = client.post('/api/workshop/preview', json={'world': world, 'config_id': 'old-conditions', 'year': 100})
    assert response.status_code == 200 and 'life' not in response.json()
    saved = client.post('/api/workshop/save', json={'world': world, 'config_id': 'old-conditions', 'name': 'Still old', 'settings': {}}).json()
    assert config.load(root / 'config/worlds' / (saved['id'] + '.toml')).life.enabled is False
    assert old.read_bytes() == before


def test_life_preview_is_starting_year_zero_and_cache_respects_independent_feature_switches(workshop, monkeypatch):
    from mores import worldui
    client, root, cfg, world = workshop
    calls = []
    simulation = worldui.Simulation
    def create(*args, **kwargs):
        calls.append(1)
        return simulation(*args, **kwargs)
    monkeypatch.setattr(worldui, 'Simulation', create)
    body = {'world': world, 'settings': {'ecology.enabled': False, 'community.enabled': False}}
    first = client.post('/api/workshop/preview', json={**body, 'year': 0}).json()
    later = client.post('/api/workshop/preview', json={**body, 'year': 80}).json()
    assert first['life'] == later['life']
    assert later['life']['year'] == 0 and later['life']['source'] == 'starting'
    assert later['life']['settlements'][0]['name']
    assert len(calls) == 1
    disabled = client.post('/api/workshop/preview', json={**body, 'year': 80, 'settings': {**body['settings'], 'life.households_enabled': False}}).json()
    assert disabled['life']['features']['households'] is False and disabled['life']['features']['leadership'] is True
    assert len(calls) == 2
    assert client.get('/api/workshop/jobs/missing/life').status_code == 404


def test_common_historical_map_cannot_leak_starting_life_payload():
    from types import SimpleNamespace
    from mores.workshop_ecology import _map
    workshop = SimpleNamespace(map=lambda body: {'life': {'year': 0}, 'ecology': {'year': 0}, 'community': {'year': 0}})
    result = _map(workshop, 'saved', {'world': 'recorded'}, 80, None, [])
    assert not ({'life', 'community', 'ecology'} & result.keys())
    assert result['settlement_year'] == 80
