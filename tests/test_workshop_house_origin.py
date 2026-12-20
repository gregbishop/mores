"""The configured house URL works without weakening cross-site protection."""
from .test_worldui import workshop


def test_configured_https_origin_accepts_its_own_requests_behind_the_local_proxy(workshop, monkeypatch):
    client, root, cfg, world = workshop
    monkeypatch.setenv('MORES_WORKSHOP_ORIGIN', 'https://mores.example.test')
    headers = {'Host':'mores.example.test', 'Origin':'https://mores.example.test'}
    assert client.get('/api/workshop', headers=headers).status_code == 200
    body = {'world':world, 'settings':{}}
    assert client.post('/api/workshop/preview', headers=headers, json=body).status_code == 200
    for origin in ('https://outside.example', 'http://mores.example.test'):
        assert client.post('/api/workshop/preview', headers={**headers, 'Origin':origin}, json=body).status_code == 403
    assert client.post('/api/workshop/preview', headers={**headers,'Sec-Fetch-Site':'cross-site'}, json=body).status_code == 403
    assert not (root/'config/worlds').exists()


def test_house_host_is_not_implicitly_trusted(workshop, monkeypatch):
    client, *_ = workshop
    monkeypatch.delenv('MORES_WORKSHOP_ORIGIN', raising=False)
    assert client.get('/api/workshop', headers={'Host':'mores.example.test'}).status_code == 403
