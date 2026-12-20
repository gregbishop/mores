"""Workshop integration and viewer lifecycle preserve the world they expose."""
import asyncio
from dataclasses import replace
import threading

from mores.engine import YearEvents
from mores.server import create_app
from .conftest import tiny_config


def test_multiyear_frames_preserve_all_local_weather_events(monkeypatch):
    cfg = tiny_config(3, 3)
    cfg = replace(cfg, terrain=replace(cfg.terrain, generator='elevation'),
                  weather=replace(cfg.weather, enabled=True, regional=True))
    runner = create_app(cfg).state.runner
    records = [dict(type='drought', year=2, settlement=0, index=-.8),
               dict(type='drought_broke', year=3, settlement=0, index=0, years=1)]
    sequence = iter([YearEvents(year=1), YearEvents(year=2, weather=records[:1]),
                     YearEvents(year=3, weather=records[1:])])
    monkeypatch.setattr(runner.sim, 'step', lambda: next(sequence))
    assert runner._frame(runner._advance(3))['events']['weather'] == records


def test_paused_start_does_not_advance_the_world():
    from fastapi.testclient import TestClient
    app = create_app(tiny_config(3, 3), start_paused=True)
    with TestClient(app) as client, client.websocket_connect('/ws') as ws:
        assert ws.receive_json()['paused'] is True
        assert app.state.runner.sim.year == 0


def test_workshop_is_served_by_the_existing_application(tmp_path):
    from fastapi.testclient import TestClient
    from .test_worldengine import imported_cfg
    directory = tmp_path / 'worlds' / 'example'
    directory.mkdir(parents=True)
    cfg, _, _ = imported_cfg(directory)
    with TestClient(create_app(cfg, start_paused=True, workshop_root=tmp_path)) as client:
        assert client.get('/world.html').status_code == 200
        stories = client.get('/stories.html')
        assert stories.status_code == 200
        assert 'Stories' in stories.text and 'story-timeline' in stories.text
        for asset in ('stories.js', 'stories.css'):
            assert client.get('/' + asset).status_code == 200
        assert 'World workshop' in client.get('/').text
        catalog = client.get('/api/workshop')
        assert catalog.status_code == 200
        assert catalog.json()['default_world'] == 'example/world.npz'


def test_shutdown_finishes_only_after_inflight_tick_has_completed(monkeypatch):
    runner = create_app(tiny_config(3, 3)).state.runner
    began, release = threading.Event(), threading.Event()
    finished = []
    original = runner._advance

    def slow_advance(years):
        began.set()
        assert release.wait(3), 'test did not release its controlled tick'
        return original(years)

    monkeypatch.setattr(runner, '_advance', slow_advance)
    monkeypatch.setattr(runner.sink, 'finish', lambda sim: finished.append(sim.year))

    async def exercise():
        runner.start()
        assert await asyncio.to_thread(began.wait, 3)
        stopping = asyncio.create_task(runner.stop())
        await asyncio.sleep(.02)
        try:
            assert not finished, 'history closed while its tick was still running'
        finally:
            release.set()
            await stopping
        assert finished == [1]

    asyncio.run(exercise())
