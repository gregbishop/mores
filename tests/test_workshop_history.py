"""Completed workshop worlds become story inputs only after exact verification."""
from dataclasses import replace
import json
import os
from types import SimpleNamespace

from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
import pytest

from mores import checkpoint
from mores.engine import Simulation
from mores.narrative import NarrativeTracker
from .test_worldengine import imported_cfg


def completed_job(root, *, years=4, ident='sample-world', parent=None, history=None):
    from mores.worldui import _config_text
    bundle_dir = root / 'worlds/source'
    bundle_dir.mkdir(parents=True, exist_ok=True)
    cfg, _, _ = imported_cfg(bundle_dir)
    cfg = replace(cfg, weather=replace(cfg.weather, enabled=True, regional=True))
    if history:
        cfg = replace(cfg, history=replace(cfg.history, **history))
    sim, tracker = Simulation(cfg), NarrativeTracker(cfg)
    tracker.initial(sim)
    for _ in range(years):
        tracker.observe(sim, sim.step())
    directory = root / 'worlds/workshop-runs' / ident
    directory.mkdir(parents=True)
    (directory / 'config.toml').write_text(_config_text(cfg))
    checkpoint.save(sim, directory / 'checkpoint.mores', narrator=tracker)
    status = dict(id=ident, status='complete', year=years, target_year=years,
                  label='Saved world', start_year=0, world='source/world.npz')
    if parent:
        status.update(parent_job_id=parent[0], start_year=parent[1])
    (directory / 'status.json').write_text(json.dumps(status))
    return ident, sim, tracker


def test_full_verification_detects_rng_drift_even_when_population_matches(tmp_path):
    from mores.workshop_history import assert_equivalent, HistoryError
    ident, expected, tracker = completed_job(tmp_path)
    actual, narrator, _ = checkpoint.loads(checkpoint.dumps(expected, narrator=tracker))
    assert_equivalent(actual, narrator, expected, tracker)
    actual.rng.random()
    with pytest.raises(HistoryError, match='rng'):
        assert_equivalent(actual, narrator, expected, tracker)


def test_verification_ignores_only_presentation_and_logging_metadata(tmp_path):
    from mores.workshop_history import assert_equivalent, HistoryError
    _, expected, tracker = completed_job(tmp_path)
    actual, narrator, _ = checkpoint.loads(checkpoint.dumps(expected, narrator=tracker))
    actual.cfg = replace(actual.cfg, source='another.toml',
                         run=replace(actual.cfg.run, label='kept', years=99),
                         history=replace(actual.cfg.history, enabled=True))
    assert_equivalent(actual, narrator, expected, tracker)
    actual.cfg = replace(actual.cfg, weather=replace(actual.cfg.weather, amplitude=.8))
    with pytest.raises(HistoryError, match='configuration'):
        assert_equivalent(actual, narrator, expected, tracker)


@pytest.mark.parametrize('section,field,value', [
    ('history', 'copy_sampling', 'independent_v1'),
    ('history', 'agent_trait_sample', .5),
    ('settlements', 'trade_accounting', 'per_pair_v1'),
])
def test_replay_requires_the_same_recorded_behavior_and_observations(tmp_path, section, field, value):
    from mores.workshop_history import assert_equivalent, HistoryError
    _, expected, tracker = completed_job(tmp_path)
    actual, narrator, _ = checkpoint.loads(checkpoint.dumps(expected, narrator=tracker))
    actual.cfg = replace(actual.cfg, **{section: replace(getattr(actual.cfg, section), **{field: value})})
    with pytest.raises(HistoryError, match='configuration'):
        assert_equivalent(actual, narrator, expected, tracker)


def test_source_checks_completed_ancestry_and_rejects_cycles(tmp_path):
    from mores.workshop_history import source_chain, HistoryError
    parent, _, _ = completed_job(tmp_path, years=3)
    child, _, _ = completed_job(tmp_path, years=5, ident='child-world', parent=(parent, 3))
    chain = source_chain(tmp_path, child)
    assert [node['year'] for node in chain] == [3, 5]
    status = tmp_path / 'worlds/workshop-runs' / parent / 'status.json'
    record = json.loads(status.read_text())
    status.write_text(json.dumps({**record, 'parent_job_id': child, 'start_year': 5}))
    with pytest.raises(HistoryError, match='ancestry'):
        source_chain(tmp_path, child)


def test_keep_route_is_detached_idempotent_and_same_origin(tmp_path, monkeypatch):
    from mores import workshop_history
    from mores.worldui import Workshop
    ident, sim, _ = completed_job(tmp_path)
    calls = []
    def spawn(command, **options):
        calls.append((command, options))
        return SimpleNamespace(pid=os.getpid())
    monkeypatch.setattr(workshop_history.subprocess, 'Popen', spawn)
    router = APIRouter(prefix='/api/workshop')
    workshop_history.install_routes(router, Workshop(tmp_path, sim.cfg))
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        endpoint = f'/api/workshop/jobs/{ident}/keep'
        assert client.get(f'/api/workshop/jobs/{ident}/history-status').json()['status'] == 'not_kept'
        assert client.post(endpoint, json={}, headers={'Origin': 'https://outside.example'}).status_code == 403
        response = client.post(endpoint, json={})
        assert response.status_code == 200, response.text
        assert response.json()['status'] == 'queued'
        assert calls[0][1]['start_new_session'] is True
        assert 'mores.workshop_history' in calls[0][0]
        assert client.post(endpoint, json={}).json()['status'] == 'queued'
        assert len(calls) == 1


def test_unfinished_job_cannot_be_kept(tmp_path):
    from mores.workshop_history import source_chain, HistoryError
    ident, _, _ = completed_job(tmp_path)
    path = tmp_path / 'worlds/workshop-runs' / ident / 'status.json'
    path.write_text(json.dumps({'id': ident, 'status': 'paused', 'year': 4, 'target_year': 10}))
    with pytest.raises(HistoryError, match='completed'):
        source_chain(tmp_path, ident)


def test_invalid_source_becomes_a_retryable_failure_before_database_access(tmp_path, monkeypatch):
    from mores import workshop_history
    ident, _, _ = completed_job(tmp_path)
    path = tmp_path / 'worlds/workshop-runs' / ident / 'status.json'
    record = json.loads(path.read_text())
    path.write_text(json.dumps({**record, 'year': record['year'] + 1}))
    def database_forbidden(*args, **kwargs):
        pytest.fail('Invalid source must be rejected before database access')
    monkeypatch.setattr(workshop_history, 'PostgresSink', database_forbidden)
    with pytest.raises(workshop_history.HistoryError, match='checkpoint year'):
        workshop_history.promote(tmp_path, ident)
    status = workshop_history.history_status(tmp_path, ident)
    assert status['status'] == 'failed'
    assert 'checkpoint year' in status['error']


def test_full_verification_detects_narrative_memory_drift(tmp_path):
    from mores.workshop_history import assert_equivalent, HistoryError
    _, expected, tracker = completed_job(tmp_path)
    actual, narrator, _ = checkpoint.loads(checkpoint.dumps(expected, narrator=tracker))
    narrator._similarity[0, 0] = .99
    with pytest.raises(HistoryError, match='narrator._similarity'):
        assert_equivalent(actual, narrator, expected, tracker)


def test_continuation_origin_must_match_its_pinned_parent(tmp_path):
    from mores.workshop_history import source_chain, HistoryError, _digest
    parent, _, _ = completed_job(tmp_path, years=3)
    child, _, _ = completed_job(tmp_path, years=5, ident='child-world', parent=(parent, 3))
    directory = tmp_path / 'worlds/workshop-runs' / child
    parent_checkpoint = directory.parent / parent / 'checkpoint.mores'
    (directory / 'origin.mores').write_bytes(parent_checkpoint.read_bytes())
    status = json.loads((directory / 'status.json').read_text())
    status['parent_checkpoint_sha256'] = _digest(parent_checkpoint)
    (directory / 'status.json').write_text(json.dumps(status))
    assert len(source_chain(tmp_path, child)) == 2
    status['parent_checkpoint_sha256'] = '0' * 64
    (directory / 'status.json').write_text(json.dumps(status))
    with pytest.raises(HistoryError, match='origin'):
        source_chain(tmp_path, child)


@pytest.mark.parametrize('name', ['status.json', 'history-status.json'])
def test_history_status_route_rejects_outside_json_symlinks(tmp_path, name):
    from mores import workshop_history
    directory = tmp_path / 'worlds/workshop-runs/sample'
    directory.mkdir(parents=True)
    status = {'id': 'sample', 'status': 'complete', 'year': 0, 'target_year': 0}
    (directory / 'status.json').write_text(json.dumps(status))
    outside = tmp_path / 'outside.json'
    outside.write_text(json.dumps({**status, 'unrelated_record': 'synthetic outside marker'}))
    (directory / name).unlink(missing_ok=True)
    (directory / name).symlink_to(outside)
    original = outside.read_bytes()
    router = APIRouter(prefix='/api/workshop')
    workshop_history.install_routes(router, SimpleNamespace(root=tmp_path))
    app = FastAPI(); app.include_router(router)
    with TestClient(app) as client:
        response = client.get('/api/workshop/jobs/sample/history-status')
    assert response.status_code == 404
    assert 'synthetic outside marker' not in response.text
    assert outside.read_bytes() == original


@pytest.mark.parametrize('action,name', [
    *[('start', name) for name in ('status.json', 'history-status.json',
        'history-worker.log', '.history-launch.lock', '.history-worker.lock')],
    *[('promote', name) for name in ('status.json', 'history-status.json',
        '.history-launch.lock', '.history-worker.lock')],
    ('progress', 'history-status.json'),
])
def test_history_preflights_derived_paths_before_any_effect(tmp_path, monkeypatch, action, name):
    from fastapi import HTTPException
    from mores import workshop_history
    directory = tmp_path / 'worlds/workshop-runs/sample'
    directory.mkdir(parents=True)
    status = {'id': 'sample', 'status': 'complete', 'year': 0, 'target_year': 0}
    (directory / 'status.json').write_text(json.dumps(status))
    outside = tmp_path / 'outside.json'
    outside.write_text(json.dumps(status))
    (directory / name).unlink(missing_ok=True)
    (directory / name).symlink_to(outside)
    original = outside.read_bytes()
    before = {p.name: p.read_bytes() for p in directory.iterdir()}
    spawned = []
    def fake_worker(command, **options):
        spawned.append(command)
        options['stdout'].write('synthetic worker output\n')
        options['stdout'].flush()
        return SimpleNamespace(pid=os.getpid())
    monkeypatch.setattr(workshop_history.subprocess, 'Popen', fake_worker)
    monkeypatch.setattr(workshop_history, 'PostgresSink', lambda *a, **k: pytest.fail('unsafe path reached DB'))
    with pytest.raises(HTTPException) as rejected:
        if action == 'start':
            workshop_history.start(tmp_path, 'sample')
        elif action == 'promote':
            workshop_history.promote(tmp_path, 'sample', guard=lambda: False)
        else:
            workshop_history._progress(directory, {'status': 'paused'})
    assert rejected.value.status_code == 404
    assert spawned == []
    assert outside.read_bytes() == original
    assert {p.name: p.read_bytes() for p in directory.iterdir()} == before
    assert (directory / name).is_symlink()


@pytest.mark.parametrize('action', ['start', 'promote'])
def test_history_normal_paths_write_local_log_and_atomic_progress(tmp_path, monkeypatch, action):
    from mores import workshop_history
    directory = tmp_path / 'worlds/workshop-runs/sample'
    directory.mkdir(parents=True)
    (directory / 'status.json').write_text(json.dumps(
        {'id': 'sample', 'status': 'complete', 'year': 0, 'target_year': 0}))
    def fake_worker(command, **options):
        options['stdout'].write('synthetic worker output\n')
        options['stdout'].flush()
        return SimpleNamespace(pid=os.getpid())
    monkeypatch.setattr(workshop_history.subprocess, 'Popen', fake_worker)
    monkeypatch.setattr(workshop_history, 'PostgresSink', lambda *a, **k: pytest.fail('paused before DB'))
    if action == 'start':
        result = workshop_history.start(tmp_path, 'sample')
        assert result['status'] == 'queued'
        assert (directory / 'history-worker.log').read_text() == 'synthetic worker output\n'
    else:
        result = workshop_history.promote(tmp_path, 'sample', guard=lambda: False)
        assert result['status'] == 'paused'
    assert json.loads((directory / 'history-status.json').read_text())['status'] == result['status']
    assert workshop_history.history_status(tmp_path, 'sample') == result
    assert not list(directory.glob('.progress-*'))
