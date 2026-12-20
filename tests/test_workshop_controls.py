"""Saved setup identity and cooperative, exact workshop run controls."""
from dataclasses import replace
import json
import os
from types import SimpleNamespace
import pytest

from mores import checkpoint, config, state
from mores.engine import Simulation
from .test_worldui import workshop


def fake_launch(monkeypatch):
    monkeypatch.setattr('mores.worldui.subprocess.Popen', lambda *args, **kwargs: SimpleNamespace(pid=os.getpid()))


def test_saved_setup_reopens_hidden_conditions_and_retains_them_after_edits(workshop):
    from mores.worldui import _patch_toml
    client, root, cfg, world = workshop
    saved = client.post('/api/workshop/save', json={'world': world, 'name': 'Custom conditions'}).json()
    path = root / 'config/worlds' / (saved['id'] + '.toml')
    path.write_text(_patch_toml(path.read_text(), {'culture.interactions_per_agent': 7.5, 'population.death_rate_base': .03}))
    opened = client.get(f"/api/workshop/configs/{saved['id']}/settings")
    assert opened.status_code == 200, opened.text
    draft = opened.json()
    assert draft['world'] == world and draft['config_id'] == saved['id']
    response = client.post('/api/workshop/save', json={
        'world': world, 'config_id': saved['id'], 'name': 'Edited conditions',
        'settings': {'weather.amplitude': .6},
    })
    assert response.status_code == 200, response.text
    edited = config.load(root / 'config/worlds' / (response.json()['id'] + '.toml'))
    assert edited.culture.interactions_per_agent == 7.5
    assert edited.population.death_rate_base == .03
    assert edited.weather.amplitude == .6
    library = client.get('/api/workshop/library').json()
    assert {item['id'] for item in library['configs']} >= {saved['id'], response.json()['id']}


def test_stop_checkpoints_and_resume_matches_uninterrupted_history(workshop, monkeypatch):
    from mores.worldui import run_job
    client, root, cfg, world = workshop
    fake_launch(monkeypatch)
    job = client.post('/api/workshop/run', json={'world': world, 'settings': {'run.years': 8}}).json()
    original_step = Simulation.step
    def stop_after_three(sim):
        events = original_step(sim)
        if sim.year == 3:
            response = client.post(f"/api/workshop/jobs/{job['id']}/stop", json={})
            assert response.status_code == 200, response.text
            assert response.json()['status'] == 'stopping'
        return events
    monkeypatch.setattr(Simulation, 'step', stop_after_three)
    assert run_job(root, job['id']) == 0
    paused = client.get(f"/api/workshop/jobs/{job['id']}").json()
    assert paused['status'] == 'paused' and paused['year'] == 3
    assert paused['capabilities']['resume'] and not paused['capabilities']['stop']
    folder = root / 'worlds/workshop-runs' / job['id']
    saved, _, _ = checkpoint.load(folder / 'checkpoint.mores')
    assert saved.year == 3
    monkeypatch.setattr(Simulation, 'step', original_step)
    response = client.post(f"/api/workshop/jobs/{job['id']}/resume", json={})
    assert response.status_code == 200, response.text
    assert run_job(root, job['id']) == 0
    finished = client.get(f"/api/workshop/jobs/{job['id']}").json()
    assert finished['status'] == 'complete' and finished['year'] == 8
    resumed, _, _ = checkpoint.load(folder / 'checkpoint.mores')
    uninterrupted = Simulation(resumed.cfg)
    uninterrupted.run(8)
    assert state.snapshot(resumed) == state.snapshot(uninterrupted)
    assert resumed.rng.bit_generator.state == uninterrupted.rng.bit_generator.state
    assert client.post(f"/api/workshop/jobs/{job['id']}/resume", json={}).status_code == 409
    years = [row['year'] for row in map(json.loads, (folder / 'events.jsonl').read_text().splitlines())]
    assert years == list(range(1, 9))


def test_continue_creates_child_without_replacing_parent_or_restarting_people(workshop, monkeypatch):
    from mores.worldui import run_job
    client, root, cfg, world = workshop
    fake_launch(monkeypatch)
    parent = client.post('/api/workshop/run', json={'world': world, 'settings': {'run.years': 3}}).json()
    assert run_job(root, parent['id']) == 0
    parent_folder = root / 'worlds/workshop-runs' / parent['id']
    preserved = {name: (parent_folder / name).read_bytes()
                 for name in ('checkpoint.mores', 'snapshot.json', 'events.jsonl', 'narrative.jsonl', 'config.toml')}
    response = client.post(f"/api/workshop/jobs/{parent['id']}/continue", json={'years': 4, 'name': 'The next age'})
    assert response.status_code == 200, response.text
    child = response.json()
    assert child['id'] != parent['id'] and child['parent_job_id'] == parent['id']
    assert child['start_year'] == child['year'] == 3 and child['target_year'] == 7
    assert run_job(root, child['id']) == 0
    child_folder = root / 'worlds/workshop-runs' / child['id']
    continued, _, _ = checkpoint.load(child_folder / 'checkpoint.mores')
    uninterrupted = Simulation(continued.cfg)
    uninterrupted.run(7)
    assert state.snapshot(continued) == state.snapshot(uninterrupted)
    assert continued.rng.bit_generator.state == uninterrupted.rng.bit_generator.state
    assert all((parent_folder / name).read_bytes() == original for name, original in preserved.items())
    opened = client.get(f"/api/workshop/configs/{child['config_id']}/settings")
    assert opened.status_code == 200, opened.text
    assert opened.json()['settings']['run.years'] == 7
    years = [row['year'] for row in map(json.loads, (child_folder / 'events.jsonl').read_text().splitlines())]
    assert years == [4, 5, 6, 7]


def test_library_lists_more_than_the_old_recent_run_limit(workshop):
    client, root, cfg, world = workshop
    directory = root / 'worlds/workshop-runs'
    for i in range(35):
        folder = directory / f'saved-history-{i}'
        folder.mkdir(parents=True)
        (folder / 'status.json').write_text(json.dumps({
            'id': folder.name, 'label': f'History {i}', 'status': 'complete',
            'year': 5, 'target_year': 5, 'world': world, 'created_at': str(i),
        }))
    response = client.get('/api/workshop/library')
    assert response.status_code == 200, response.text
    assert len(response.json()['jobs']) == 35


def test_control_requests_validate_state_identity_and_same_origin(workshop, monkeypatch):
    client, root, cfg, world = workshop
    fake_launch(monkeypatch)
    job = client.post('/api/workshop/run', json={'world': world, 'settings': {'run.years': 5}}).json()
    for action in ('stop', 'resume', 'continue'):
        response = client.post(f"/api/workshop/jobs/{job['id']}/{action}", json={}, headers={'Origin': 'https://outside.example'})
        assert response.status_code == 403
    assert client.post(f"/api/workshop/jobs/{job['id']}/resume", json={}).status_code == 409
    assert client.post(f"/api/workshop/jobs/{job['id']}/continue", json={'years': 3}).status_code == 409
    assert client.post('/api/workshop/run', json={'world': world, 'config_id': '../../other'}).status_code == 404


def test_retry_before_initial_checkpoint_does_not_duplicate_founding_events(workshop, monkeypatch):
    from mores.worldui import run_job
    client, root, cfg, world = workshop
    fake_launch(monkeypatch)
    job = client.post('/api/workshop/run', json={'world': world, 'settings': {'run.years': 3}}).json()
    save = checkpoint.save
    def fail(*args, **kwargs):
        raise OSError('Injected initial checkpoint failure')
    monkeypatch.setattr(checkpoint, 'save', fail)
    with pytest.raises(OSError):
        run_job(root, job['id'])
    monkeypatch.setattr(checkpoint, 'save', save)
    assert client.post(f"/api/workshop/jobs/{job['id']}/resume", json={}).status_code == 200
    assert run_job(root, job['id']) == 0
    folder = root / 'worlds/workshop-runs' / job['id']
    rows = [json.loads(line) for line in (folder / 'narrative.jsonl').read_text().splitlines()]
    initial = [row for row in rows if row['recorded_year'] == 0]
    assert initial and len(initial) == len({json.dumps(row, sort_keys=True) for row in initial})


@pytest.mark.parametrize('damage', ['missing', 'modified'])
def test_continuation_rejects_missing_or_changed_origin(workshop, monkeypatch, damage):
    from mores.worldui import run_job
    client, root, cfg, world = workshop
    fake_launch(monkeypatch)
    parent = client.post('/api/workshop/run', json={'world': world, 'settings': {'run.years': 2}}).json()
    run_job(root, parent['id'])
    child = client.post(f"/api/workshop/jobs/{parent['id']}/continue", json={'years': 2}).json()
    origin = root / 'worlds/workshop-runs' / child['id'] / 'origin.mores'
    if damage == 'missing':
        origin.unlink()
    else:
        sim, tracker, _ = checkpoint.load(origin)
        sim.rng.random()
        checkpoint.save(sim, origin, narrator=tracker)
    with pytest.raises(ValueError, match='origin'):
        run_job(root, child['id'])
    assert client.get(f"/api/workshop/jobs/{child['id']}").json()['status'] == 'failed'


def test_generated_geography_catalog_uses_its_given_name(workshop):
    client, root, cfg, world = workshop
    folder = root / 'reports/workshop-generations/generated-example'
    folder.mkdir(parents=True)
    (folder / 'status.json').write_text(json.dumps({
        'id': 'generated-example', 'status': 'complete', 'world': world,
        'label': 'The Inland Sea',
    }))
    assert client.get('/api/workshop').json()['worlds'][0]['label'] == 'The Inland Sea'


def test_fallback_toml_preserves_real_trait_value_effects(tmp_path):
    from mores.worldui import _config_text
    cfg = config.load('config/mores.toml')
    target = tmp_path / 'full-conditions.toml'
    target.write_text(_config_text(cfg))
    actual = config.load(target)
    assert replace(actual, source=cfg.source) == cfg


@pytest.mark.parametrize('trade,sampling', [('legacy', 'legacy'), ('per_pair_v1', 'independent_v1')])
def test_continue_preserves_complete_trait_effects_and_template(workshop, monkeypatch, trade, sampling):
    from mores.worldui import Workshop, run_job
    _, root, tiny, world = workshop
    cfg = replace(tiny, traits=config.load('config/mores.toml').traits,
                  settlements=replace(tiny.settlements, trade_accounting=trade),
                  history=replace(tiny.history, copy_sampling=sampling, agent_trait_sample=.5))
    service = Workshop(root, cfg)
    fake_launch(monkeypatch)
    parent = service.start({'world': world, 'settings': {'run.years': 2}})
    run_job(root, parent['id'])
    child = service.continue_job(parent['id'], {'years': 2})
    run_job(root, child['id'])
    continued, _, _ = checkpoint.load(root / 'worlds/workshop-runs' / child['id'] / 'checkpoint.mores')
    assert continued.cfg.traits == cfg.traits
    assert continued.cfg.settlements.trade_accounting == trade
    assert continued.cfg.history.copy_sampling == sampling
    uninterrupted = Simulation(continued.cfg)
    from dataclasses import asdict
    from mores.worldui import _json_default
    expected = [json.loads(json.dumps(asdict(uninterrupted.step()), default=_json_default)) for _ in range(4)]
    folder = root / 'worlds/workshop-runs' / child['id']
    assert [json.loads(line) for line in (folder / 'events.jsonl').read_text().splitlines()] == expected[2:]
    assert state.snapshot(continued) == state.snapshot(uninterrupted)
    assert continued.rng.bit_generator.state == uninterrupted.rng.bit_generator.state
