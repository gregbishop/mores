"""World workshop HTTP boundary and durable, model-free job outputs."""
from dataclasses import replace
import json
import os
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import numpy as np
import pytest

from mores import checkpoint, config, state
from mores.engine import Simulation
from .test_worldengine import imported_cfg


@pytest.fixture
def workshop(tmp_path):
    from mores.worldui import create_router
    directory = tmp_path / 'worlds' / 'test-world'
    directory.mkdir(parents=True)
    cfg, bundle, _ = imported_cfg(directory)
    cfg = replace(cfg, weather=replace(cfg.weather, enabled=True, regional=True))
    app = FastAPI()
    app.include_router(create_router(tmp_path, cfg))
    with TestClient(app) as client:
        yield client, tmp_path, cfg, 'test-world/world.npz'


def test_library_and_map_use_saved_geography_without_starting_a_simulation(workshop):
    client, root, cfg, world = workshop
    library = client.get('/api/workshop').json()
    assert library['default_world'] == world
    assert library['worlds'][0]['seed'] == 17
    assert library['settings']['weather.regional'] is True
    assert library['jobs'] == []
    result = client.get('/api/workshop/map', params={'world': world}).json()
    assert (result['width'], result['height']) == (8, 8)
    assert result['source']['sha256'] == cfg.terrain.world_sha256
    assert result['layers']['sea'][4 * 8 + 4] is True
    assert result['layers']['river'][2 * 8 + 3] is True
    assert len(result['layers']['elevation']) == 64
    assert result['source']['biome_names'][1] == 'cool temperate moist forest'
    assert not (root / 'config' / 'worlds').exists()


def test_shipped_numeric_defaults_fit_the_advertised_html_input_steps():
    from decimal import Decimal
    from mores.worldui import FIELDS
    settings = config.load('config/worldengine-detailed.toml').describe()
    for field in FIELDS:
        if field['type'] not in {'number', 'integer'} or field.get('step') is None:
            continue
        value = Decimal(str(settings[field['key']]))
        base = Decimal(str(field.get('min', 0)))
        assert (value - base) % Decimal(str(field['step'])) == 0, field['key']


def test_preview_applies_conditions_and_uses_matching_world_coordinates(workshop):
    client, root, cfg, world = workshop
    payload = {'world': world, 'year': 40, 'settings': {'weather.amplitude': .8, 'world.width': 80.0}}
    response = client.post('/api/workshop/preview', json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['world_width'] == 80
    assert result['weather']['year'] == 40
    assert len(result['weather']['layers']['capacity']) == 64
    assert len(result['settlements']) == cfg.population.initial_settlements
    field = Simulation(replace(cfg, world=replace(cfg.world, width=80))).field
    assert all(not field.sea[field.cell_of(s['x'], s['y'])] for s in result['settlements'])
    unchanged = client.get('/api/workshop').json()['settings']
    assert unchanged['weather.amplitude'] == cfg.weather.amplitude
    assert unchanged['world.width'] == cfg.world.width
    assert client.post('/api/workshop/preview', json=payload).json() == result


@pytest.mark.parametrize('settings', [
    {'history.enabled': True}, {'terrain.world_file': '/private/data'},
    {'world.width': 0}, {'run.seed': True}, {'run.years': 1.2},
    {'weather.enabled': 'false'}, {'weather.spatial_scale': 0},
    {'run.seed': 10**1000},
    {'population.initial_agents_per_settlement': 1000000},
    {'weather.enabled': False, 'weather.regional': True},
])
def test_bad_settings_are_rejected_without_creating_files(workshop, settings):
    client, root, cfg, world = workshop
    response = client.post('/api/workshop/save', json={'world': world, 'settings': settings, 'name': 'trial'})
    assert response.status_code == 422, response.text
    assert not (root / 'config' / 'worlds').exists()


def test_nonfinite_values_large_requests_and_cross_origin_mutations_are_rejected(workshop):
    client, root, cfg, world = workshop
    body = json.dumps({'world': world, 'settings': {'world.width': float('nan')}})
    assert client.post('/api/workshop/preview', content=body).status_code == 422
    assert client.post('/api/workshop/preview', content=' ' * 70000).status_code == 413
    payload = {'world': world, 'settings': {}}
    assert client.post('/api/workshop/preview', json=payload,
                       headers={'Origin': 'https://outside.example'}).status_code == 403
    assert client.post('/api/workshop/save', json=payload,
                       headers={'Sec-Fetch-Site': 'cross-site'}).status_code == 403
    assert client.post('/api/workshop/preview', json=payload,
                       headers={'Origin': 'http://testserver'}).status_code == 200
    assert client.post('/api/workshop/save', json=payload,
                       headers={'Host': 'outside.example', 'Origin': 'http://outside.example'}).status_code == 403


def test_library_does_not_follow_external_bundles_or_accept_arbitrary_paths(workshop, tmp_path):
    client, root, cfg, world = workshop
    outside = root / 'outside'
    outside.mkdir()
    _, source, _ = imported_cfg(outside)
    (root / 'worlds' / 'escape').symlink_to(outside, target_is_directory=True)
    assert len(client.get('/api/workshop').json()['worlds']) == 1
    for value in ('../outside/world.npz', str(source), 'escape/world.npz'):
        assert client.get('/api/workshop/map', params={'world': value}).status_code == 404


def test_save_roundtrips_complete_configuration_and_never_replaces_prior_output(workshop):
    client, root, cfg, world = workshop
    body = {'world': world, 'settings': {'weather.amplitude': .7, 'run.years': 12}, 'name': 'Rain study'}
    first = client.post('/api/workshop/save', json=body)
    assert first.status_code == 200, first.text
    saved = first.json()
    download = client.get(saved['download_url'])
    assert download.status_code == 200
    target = root / 'config' / 'worlds' / (saved['id'] + '.toml')
    assert download.content == target.read_bytes()
    loaded = config.load(target)
    assert loaded.traits == cfg.traits
    assert loaded.structures == cfg.structures
    assert loaded.weather.amplitude == .7
    assert loaded.run.years == 12
    assert loaded.terrain.world_sha256 == cfg.terrain.world_sha256
    assert loaded.history.enabled is False
    before = target.read_bytes()
    second = client.post('/api/workshop/save', json=body).json()
    assert second['id'] != saved['id']
    assert target.read_bytes() == before
    assert client.get('/api/workshop/configs/../outside').status_code == 404


def test_saved_template_preserves_comments_and_complete_trait_effects(tmp_path):
    from mores.worldui import create_router
    directory = tmp_path / 'worlds' / 'test-world'
    directory.mkdir(parents=True)
    cfg, source, _ = imported_cfg(directory)
    templates = tmp_path / 'config'
    templates.mkdir()
    body = Path('config/mores.toml').read_text()
    (templates / 'worldengine.toml').write_text(body + '\n# keep this hand-edited note\n')
    base = config.load(templates / 'worldengine.toml')
    app = FastAPI()
    app.include_router(create_router(tmp_path, cfg))
    with TestClient(app) as client:
        response = client.post('/api/workshop/save', json={'world': 'test-world/world.npz', 'settings': {}})
        assert response.status_code == 200, response.text
        saved = templates / 'worlds' / (response.json()['id'] + '.toml')
        assert '# keep this hand-edited note' in saved.read_text()
        actual = config.load(saved)
        assert actual.traits == base.traits
        assert actual.advancement == base.advancement
        assert actual.disposition == base.disposition
        assert actual.settlements.trade_accounting == 'per_pair_v1'
        assert actual.history.copy_sampling == 'independent_v1'


def test_run_launch_is_detached_and_duplicate_launch_is_refused(workshop, monkeypatch):
    from mores import worldui
    client, root, cfg, world = workshop
    calls = []
    def spawn(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(pid=os.getpid())
    monkeypatch.setattr(worldui.subprocess, 'Popen', spawn)
    response = client.post('/api/workshop/run', json={'world': world, 'settings': {'run.years': 3}})
    assert response.status_code == 200, response.text
    job = response.json()
    assert job['status'] == 'queued'
    assert job['target_year'] == 3
    assert calls[0][1]['start_new_session'] is True
    assert '--run-job' in calls[0][0]
    assert client.get('/api/workshop/jobs/' + job['id']).json()['id'] == job['id']
    conflict = client.post('/api/workshop/run', json={'world': world, 'settings': {}})
    assert conflict.status_code == 409, conflict.text
    assert len(calls) == 1


def test_real_worker_writes_resumable_matching_state_and_narrative(workshop, monkeypatch):
    from mores import worldui
    client, root, cfg, world = workshop
    monkeypatch.setattr(worldui.subprocess, 'Popen', lambda *a, **k: SimpleNamespace(pid=os.getpid()))
    response = client.post('/api/workshop/run', json={'world': world, 'settings': {'run.years': 4}, 'name': 'four years'})
    job = response.json()
    assert worldui.run_job(root, job['id']) == 0
    status = client.get('/api/workshop/jobs/' + job['id']).json()
    assert status['status'] == 'complete'
    assert status['year'] == 4
    directory = root / 'worlds' / 'workshop-runs' / job['id']
    sim, narrator, _ = checkpoint.load(directory / 'checkpoint.mores')
    fresh = Simulation(config.load(directory / 'config.toml'))
    fresh.run(4)
    assert state.snapshot(sim) == state.snapshot(fresh)
    from mores.place_names import for_sim
    named = json.loads(json.dumps(for_sim(fresh).project(state.snapshot(fresh), fresh.year)))
    assert client.get(status['snapshot_url']).json() == named
    assert narrator is not None
    assert (directory / 'narrative.jsonl').read_text().strip()
    events = [json.loads(line) for line in (directory / 'events.jsonl').read_text().splitlines()]
    assert [record['year'] for record in events] == [1, 2, 3, 4]
    # A completed worker is idempotent, so accidentally replaying its command
    # cannot duplicate events or replace the final world with a fresh run.
    before = (directory / 'events.jsonl').read_bytes()
    assert worldui.run_job(root, job['id']) == 0
    assert (directory / 'events.jsonl').read_bytes() == before


def test_interrupted_worker_resumes_last_checkpoint_and_discards_partial_journal_line(workshop, monkeypatch):
    from mores import worldui
    client, root, cfg, world = workshop
    monkeypatch.setattr(worldui.subprocess, 'Popen', lambda *a, **k: SimpleNamespace(pid=os.getpid()))
    job = client.post('/api/workshop/run', json={'world': world, 'settings': {'run.years': 14}}).json()
    directory = root / 'worlds/workshop-runs' / job['id']
    path = directory / 'config.toml'
    path.write_text(worldui._patch_toml(path.read_text(), {
        'settlements.trade_accounting': 'per_pair_v1', 'history.copy_sampling': 'independent_v1',
        'history.agent_trait_sample': .5, 'culture.interactions_per_agent': 2.5,
    }))
    step = Simulation.step
    def interrupted(sim):
        if sim.year == 12:
            raise RuntimeError('simulated interruption')
        return step(sim)
    monkeypatch.setattr(Simulation, 'step', interrupted)
    with pytest.raises(RuntimeError, match='simulated interruption'):
        worldui.run_job(root, job['id'])
    assert checkpoint.load(directory / 'checkpoint.mores')[0].year == 10
    with (directory / 'events.jsonl').open('a') as stream:
        stream.write('{"year":13,"births":')
    monkeypatch.setattr(Simulation, 'step', step)
    assert worldui.run_job(root, job['id']) == 0
    events = [json.loads(line) for line in (directory / 'events.jsonl').read_text().splitlines()]
    assert [record['year'] for record in events] == list(range(1, 15))
    sim, tracker, _ = checkpoint.load(directory / 'checkpoint.mores')
    fresh = Simulation(config.load(directory / 'config.toml'))
    expected = []
    from dataclasses import asdict
    for _ in range(14):
        expected.append(json.loads(json.dumps(asdict(fresh.step()), default=worldui._json_default)))
    assert events == expected
    assert any(row['copied'] for row in events)
    assert state.snapshot(sim) == state.snapshot(fresh)
    assert sim.rng.bit_generator.state == fresh.rng.bit_generator.state


def test_saved_modes_survive_fallback_custom_templates_and_updated_sources(workshop):
    from mores import worldui
    _, root, cfg, world = workshop
    fallback = worldui.Workshop(root, cfg)
    assert fallback.cfg.settlements.trade_accounting == 'legacy'
    assert fallback.cfg.history.copy_sampling == 'legacy'
    source = root / 'custom.toml'
    source.write_text(worldui._config_text(cfg))
    historical = config.load(source)
    historical, _, _ = checkpoint.loads(checkpoint.dumps(Simulation(historical)))
    corrected = replace(cfg, settlements=replace(cfg.settlements, trade_accounting='per_pair_v1'),
                        history=replace(cfg.history, copy_sampling='independent_v1'))
    preferred = root / 'config'
    preferred.mkdir(exist_ok=True)
    (preferred / 'worldengine.toml').write_text(worldui._config_text(corrected))
    explicit = worldui.Workshop(root, historical.cfg)
    assert explicit.cfg.settlements.trade_accounting == 'legacy'
    saved = explicit.save({'world': world, 'settings': {}})
    source.write_text(worldui._config_text(corrected))
    target = root / 'restored.toml'
    target.write_text(worldui._effective_template(historical.cfg))
    restored = config.load(target)
    assert restored.settlements.trade_accounting == 'legacy'
    assert restored.history.copy_sampling == 'legacy'
    fresh = worldui.Workshop(root, corrected)
    assert fresh.cfg.history.copy_sampling == 'independent_v1'
    reopened = fresh.save({'world': world, 'config_id': saved['id'], 'settings': {}})
    reopened_cfg = config.load(fresh.config_path(reopened['id']))
    assert reopened_cfg.settlements.trade_accounting == 'legacy'
    assert reopened_cfg.history.copy_sampling == 'legacy'


def test_duplicate_worker_cannot_change_another_workers_progress(workshop, monkeypatch):
    from mores import worldui
    client, root, cfg, world = workshop
    monkeypatch.setattr(worldui.subprocess, 'Popen', lambda *a, **k: SimpleNamespace(pid=os.getpid()))
    job = client.post('/api/workshop/run', json={'world': world, 'settings': {'run.years': 4}}).json()
    directory = root / 'worlds/workshop-runs'
    status = directory / job['id'] / 'status.json'
    before = status.read_bytes()
    with worldui._lock(directory / '.worker.lock'):
        from fastapi import HTTPException
        with pytest.raises(HTTPException) as error:
            worldui.run_job(root, job['id'])
        assert error.value.status_code == 409
    assert status.read_bytes() == before


@pytest.fixture
def detailed_workshop(workshop):
    client, root, cfg, world = workshop
    path = Path(cfg.terrain.world_file)
    with np.load(path, allow_pickle=False) as source:
        metadata = json.loads(str(source['metadata'].item()))
        layers = {name: np.tile(source[name], (24, 20)) for name in source.files if name != 'metadata'}
    metadata.update(width=160, height=192)
    layers['sea_depth'] = np.where(layers['ocean'], np.linspace(0, 10, 160)[None, :], 0)
    layers['river_map'][2, 3] = 9
    np.savez_compressed(path, metadata=np.array(json.dumps(metadata)), **layers)
    return workshop, layers


def _binary_layer(manifest, content, name):
    spec = manifest['layers'][name]
    dtypes = {'float32': '<f4', 'uint8': 'u1', 'uint16': '<u2', 'int32': '<i4'}
    return np.frombuffer(content, dtype=dtypes[spec['dtype']], count=spec['length'], offset=spec['offset'])


def test_native_geography_binary_retains_single_cell_features_and_source_depth(detailed_workshop):
    (client, root, cfg, world), original = detailed_workshop
    response = client.get('/api/workshop/map', params={'world': world})
    assert response.status_code == 200, response.text
    result = response.json()
    assert (result['width'], result['height']) == (160, 192)
    assert result['geography_sha256'] == result['source']['sha256']
    assert result['layers']['river']['encoding'] == 'binary'
    packed = client.get(result['geography_url'])
    assert packed.status_code == 200
    for name, raw in [('sea', original['ocean'] | (original['lake_map'] > 0)),
                      ('biome', original['biome']), ('river', original['river_map'] > 0)]:
        np.testing.assert_array_equal(_binary_layer(result, packed.content, name), raw.ravel())
    strength = _binary_layer(result, packed.content, 'river_strength')
    assert strength[2 * 160 + 3] == 1
    depth = _binary_layer(result, packed.content, 'sea_depth')
    assert depth.max() == 1
    assert depth[3] == 0  # dry land
    assert result['weather']['width'] == 128
    assert result['weather']['height'] == 128
    assert len(result['weather']['layers']['temperature']) == 128 * 128
    # Native floats travel as typed bytes; only the independently bounded
    # weather grid remains numeric JSON.
    assert len(json.dumps(result['layers'])) < 4096
    assert len(response.content) < 3_000_000
    assert packed.headers['etag']
    assert client.get(result['geography_url'], headers={'If-None-Match': packed.headers['etag']}).status_code == 304


def test_preview_reuses_native_geography_and_resamples_weather_at_changed_extent(detailed_workshop, monkeypatch):
    from mores import worldui
    (client, root, cfg, world), _ = detailed_workshop
    first = client.post('/api/workshop/preview', json={'world': world, 'settings': {}}).json()
    assert first['width'] == 160
    def rebuilt(*args, **kwargs):
        raise AssertionError('preview rebuilt immutable terrain')
    monkeypatch.setattr(worldui.terrain, 'build_field', rebuilt)
    monkeypatch.setattr(worldui.worldgen, 'read_bundle', rebuilt)
    body = {'world': world, 'geography_sha256': first['geography_sha256'], 'year': 40,
            'settings': {'weather.amplitude': .8, 'world.width': 80.0}}
    response = client.post('/api/workshop/preview', json=body)
    assert response.status_code == 200, response.text
    result = response.json()
    assert 'layers' not in result
    assert 'geography_url' not in result
    assert result['world_width'] == 80
    assert result['width'] == 160
    assert result['weather']['year'] == 40
    assert result['weather']['layers']['temperature'] != first['weather']['layers']['temperature']
    assert all(0 <= settlement['x'] <= 80 for settlement in result['settlements'])


def test_binary_lookup_rejects_wrong_digest_and_arbitrary_paths(detailed_workshop):
    (client, root, cfg, world), _ = detailed_workshop
    result = client.get('/api/workshop/map', params={'world': world}).json()
    assert client.get('/api/workshop/geography', params={'world': world, 'sha256': 'a' * 64}).status_code == 409
    assert client.get('/api/workshop/geography', params={'world': '../elsewhere/world.npz',
                      'sha256': result['geography_sha256']}).status_code == 404


def test_small_geography_remains_flat_and_matching_previews_omit_unchanged_layers(workshop):
    client, root, cfg, world = workshop
    first = client.get('/api/workshop/map', params={'world': world}).json()
    assert isinstance(first['layers']['elevation'], list)
    assert first['weather']['width'] == 8
    second = client.post('/api/workshop/preview', json={'world': world, 'settings': {},
                         'geography_sha256': first['geography_sha256'], 'year': 10}).json()
    assert 'layers' not in second
    assert second['geography_sha256'] == first['geography_sha256']


def test_explicit_worldengine_config_is_the_workshop_default(workshop):
    from mores import worldui
    client, root, cfg, world = workshop
    configs = root / 'config'
    configs.mkdir()
    (configs / 'worldengine.toml').write_text(worldui._config_text(cfg))
    explicit_path = configs / 'detailed.toml'
    explicit_path.write_text(worldui._config_text(replace(cfg, run=replace(cfg.run, seed=99))))
    explicit = config.load(explicit_path)
    app = FastAPI()
    app.include_router(worldui.create_router(root, explicit))
    with TestClient(app) as second:
        assert second.get('/api/workshop').json()['settings']['run.seed'] == 99
        saved = second.post('/api/workshop/save', json={'world': world, 'settings': {}}).json()
        assert config.load(configs / 'worlds' / (saved['id'] + '.toml')).run.seed == 99


def test_geography_cache_invalidates_when_saved_bundle_identity_changes(detailed_workshop):
    (client, root, cfg, world), _ = detailed_workshop
    first = client.get('/api/workshop/map', params={'world': world}).json()
    source = Path(cfg.terrain.world_file)
    # A legal ZIP trailing comment changes file identity without changing its
    # numeric arrays. The previously pinned binary URL must still be refused.
    with source.open('ab') as stream:
        stream.write(b'new bundle identity')
    assert client.get(first['geography_url']).status_code == 409
    second = client.post('/api/workshop/preview', json={'world': world, 'settings': {},
                         'geography_sha256': first['geography_sha256']}).json()
    assert second['geography_sha256'] != first['geography_sha256']
    assert 'layers' in second
    assert client.get(second['geography_url']).status_code == 200


def test_save_preserves_effective_overrides_outside_workshop_controls(workshop):
    from mores import worldui
    client, root, cfg, world = workshop
    source = root / 'explicit.toml'
    source.write_text(worldui._config_text(cfg) + '\n# Keep the template note.\n')
    loaded = config.load(source)
    effective = replace(loaded,
        stream=replace(loaded.stream, host='localhost', port=8766, years_per_second=12.5),
        run=replace(loaded.run, seed=99, report_every=7),
        population=replace(loaded.population, fertile_age=(18, 40)),
        culture=replace(loaded.culture, prestige_weight=.3))
    app = FastAPI()
    app.include_router(worldui.create_router(root, effective))
    with TestClient(app) as second:
        response = second.post('/api/workshop/save', json={'world': world, 'settings': {}, 'name': 'effective'})
        assert response.status_code == 200, response.text
        saved = root / 'config/worlds' / (response.json()['id'] + '.toml')
        actual = config.load(saved)
        assert actual.stream == effective.stream
        assert actual.population.fertile_age == (18, 40)
        assert actual.run.seed == 99
        assert actual.run.report_every == 7
        assert actual.culture.prestige_weight == .3
        assert '# Keep the template note.' in saved.read_text()
        assert source.read_text().endswith('# Keep the template note.\n')


def test_programmatic_structured_overrides_also_survive_saved_configuration(workshop):
    from mores import worldui
    client, root, cfg, world = workshop
    source = root / 'explicit.toml'
    source.write_text(worldui._config_text(cfg))
    loaded = config.load(source)
    effective = replace(loaded, structures=(config.StructureRule('meeting_hall', per_people=4),))
    app = FastAPI()
    app.include_router(worldui.create_router(root, effective))
    with TestClient(app) as second:
        response = second.post('/api/workshop/save', json={'world': world, 'settings': {}})
        assert response.status_code == 200, response.text
        actual = config.load(root / 'config/worlds' / (response.json()['id'] + '.toml'))
        assert actual.structures == effective.structures
        assert actual.traits == effective.traits
