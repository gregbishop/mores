"""Durable geography generation through a fake local-container boundary."""
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient
import numpy as np
import pytest

from mores import worldgen, worldui, workshop_generation as generation
from .conftest import tiny_config
from .test_worldengine import bundle


PARAMS = {'name': 'Western shores', 'seed': 17, 'size': 128, 'plates': 10, 'km_per_cell': 10.0}


@pytest.fixture
def workshop(tmp_path, monkeypatch):
    service = generation.Generations(tmp_path)
    monkeypatch.setattr(generation, '_require_image', lambda: None)
    monkeypatch.setattr(generation, '_active_containers', lambda: [])
    calls = []
    def launch(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(pid=os.getpid())
    monkeypatch.setattr(generation.subprocess, 'Popen', launch)
    app = FastAPI()
    router = APIRouter(prefix='/api/workshop', dependencies=[Depends(worldui._trusted_host)])
    generation.install_routes(router, SimpleNamespace(root=tmp_path))
    app.include_router(router)
    with TestClient(app) as client:
        yield client, service, tmp_path, calls


def fake_world(out, parameters):
    path, _, _ = bundle(out)
    with np.load(path, allow_pickle=False) as source:
        metadata = json.loads(str(source['metadata'].item()))
        factor = parameters['size'] // 8
        arrays = {name: np.tile(source[name], (factor, factor)) for name in source.files if name != 'metadata'}
    native = b'synthetic native world'
    metadata.update(seed=parameters['seed'], width=parameters['size'], height=parameters['size'],
                    plates=parameters['plates'], km_per_cell=parameters['km_per_cell'],
                    revision=worldgen.REVISION,
                    source_world_sha256=hashlib.sha256(native).hexdigest())
    np.savez_compressed(path, metadata=np.array(json.dumps(metadata)), **arrays)
    (out / 'world.world').write_bytes(native)
    (out / 'manifest.json').write_text(json.dumps({**metadata, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}))


@pytest.mark.parametrize('changes', [
    {'seed': True}, {'seed': -1}, {'seed': 2**32}, {'size': 129}, {'size': True},
    {'plates': 0}, {'plates': 51}, {'km_per_cell': 0}, {'km_per_cell': '10'},
    {'name': ''}, {'name': 'x' * 81}, {'name': 'bad\nname'}, {'out': '/outside'},
])
def test_bad_generation_requests_create_no_worker_or_files(workshop, changes):
    client, service, root, calls = workshop
    response = client.post('/api/workshop/generate', json={**PARAMS, **changes})
    assert response.status_code == 422, response.text
    assert not calls
    assert not (root / 'reports').exists()


def test_generation_reuses_same_origin_body_guard(workshop):
    client, _, root, calls = workshop
    assert client.post('/api/workshop/generate', json=PARAMS,
                       headers={'Origin': 'https://outside.example'}).status_code == 403
    assert client.post('/api/workshop/generate', json=PARAMS,
                       headers={'Host': 'outside.example'}).status_code == 403
    assert client.post('/api/workshop/generate', content=' ' * 70000).status_code == 413
    assert client.post('/api/workshop/generate', content='{"seed":NaN}').status_code == 422
    assert not calls


def test_missing_image_returns_actionable_failure_without_building_or_spawning(workshop, monkeypatch):
    client, _, root, calls = workshop
    def missing():
        raise HTTPException(503, 'The pinned WorldEngine image is not installed.')
    monkeypatch.setattr(generation, '_require_image', missing)
    response = client.post('/api/workshop/generate', json=PARAMS)
    assert response.status_code == 503
    assert 'image' in response.json()['detail']
    assert not calls and not (root / 'reports').exists()


def test_start_is_detached_with_saved_parameters_and_single_generation(workshop):
    client, service, root, calls = workshop
    response = client.post('/api/workshop/generate', json=PARAMS)
    assert response.status_code == 200, response.text
    job = response.json()
    assert job['status'] == 'queued' and job['parameters'] == PARAMS
    assert '--run-job' in calls[0][0]
    assert calls[0][1]['start_new_session'] and calls[0][1]['close_fds']
    assert 'pid' not in job
    assert client.get('/api/workshop/generations/' + job['id']).json()['id'] == job['id']
    assert client.get('/api/workshop/generations').json()['generations'][0]['id'] == job['id']
    assert client.post('/api/workshop/generate', json=PARAMS).status_code == 409
    assert len(calls) == 1


def test_success_publishes_validated_world_and_keeps_completed_job_idempotent(workshop, monkeypatch):
    client, service, root, calls = workshop
    job = client.post('/api/workshop/generate', json=PARAMS).json()
    runs = []
    def container(parameters, output, name, log):
        runs.append(name)
        assert not list((root / 'worlds').glob('*/world.npz')) if (root / 'worlds').exists() else True
        fake_world(output, parameters)
    monkeypatch.setattr(generation, '_run_container', container)
    assert generation.run_job(root, job['id']) == 0
    done = client.get('/api/workshop/generations/' + job['id']).json()
    assert done['status'] == 'complete'
    published = root / 'worlds' / done['world']
    metadata, _ = worldgen.read_bundle(published)
    assert metadata['width'] == 128 and metadata['seed'] == 17
    original = published.read_bytes()
    assert generation.run_job(root, job['id']) == 0
    assert published.read_bytes() == original and len(runs) == 1
    assert done['world'] in worldui.Workshop(root, tiny_config())._registry()


def test_failed_container_retains_private_partial_output_and_retry_is_new_job(workshop, monkeypatch):
    client, service, root, calls = workshop
    job = client.post('/api/workshop/generate', json=PARAMS).json()
    def fail(parameters, output, name, log):
        (output / 'world.npz').write_bytes(b'incomplete')
        raise generation.GenerationError('WorldEngine container exited with code 137.')
    monkeypatch.setattr(generation, '_run_container', fail)
    assert generation.run_job(root, job['id']) == 1
    failed = service.job(job['id'])
    assert failed['status'] == 'failed' and '137' in failed['error']
    assert not list((root / 'worlds').glob('*/world.npz'))
    assert list((root / 'reports/workshop-generations' / job['id']).glob('attempt-*/world.npz'))
    retry = client.post('/api/workshop/generate', json=PARAMS).json()
    assert retry['id'] != job['id']


def test_invalid_complete_bundle_is_not_published(workshop, monkeypatch):
    client, service, root, calls = workshop
    job = client.post('/api/workshop/generate', json=PARAMS).json()
    def invalid(parameters, output, name, log):
        (output / 'world.npz').write_bytes(b'invalid complete output')
    monkeypatch.setattr(generation, '_run_container', invalid)
    assert generation.run_job(root, job['id']) == 1
    assert service.job(job['id'])['status'] == 'failed'
    assert not list((root / 'worlds').glob('*/world.npz'))


def test_duplicate_worker_cannot_modify_lock_owners_status(workshop):
    client, service, root, calls = workshop
    job = client.post('/api/workshop/generate', json=PARAMS).json()
    directory = root / 'reports/workshop-generations'
    status = directory / job['id'] / 'status.json'
    before = status.read_bytes()
    with worldui._lock(directory / '.worker.lock'):
        with pytest.raises(HTTPException) as error:
            generation.run_job(root, job['id'])
        assert error.value.status_code == 409
    assert status.read_bytes() == before


def test_container_boundary_never_pulls_or_exposes_network(workshop, monkeypatch, tmp_path):
    commands = []
    def execute(command, **kwargs):
        commands.append((command, kwargs))
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(generation.subprocess, 'run', execute)
    with (tmp_path / 'container.log').open('a') as log:
        generation._run_container(PARAMS, tmp_path, 'mores-generation-test', log)
    command, options = commands[0]
    assert command[:3] == ['docker', 'run', '--rm']
    for option in ('--pull=never', '--network=none', '--read-only', '--cap-drop=ALL', '--cpus=2', '--memory=2g'):
        assert option in command
    assert command[command.index('--name') + 1] == 'mores-generation-test'
    assert worldgen.IMAGE in command
    assert 'shell' not in options


def test_existing_published_geography_is_never_replaced(workshop, monkeypatch):
    client, service, root, calls = workshop
    job = client.post('/api/workshop/generate', json=PARAMS).json()
    destination = root / 'worlds' / job['id']
    destination.mkdir(parents=True)
    (destination / 'world.npz').write_bytes(b'prior world')
    monkeypatch.setattr(generation, '_run_container', lambda parameters, output, name, log: fake_world(output, parameters))
    assert generation.run_job(root, job['id']) == 1
    assert (destination / 'world.npz').read_bytes() == b'prior world'


def test_running_orphan_container_blocks_new_generation(workshop, monkeypatch):
    client, service, root, calls = workshop
    monkeypatch.setattr(generation, '_active_containers', lambda: ['mores-generation-active'])
    assert client.post('/api/workshop/generate', json=PARAMS).status_code == 409
    assert not calls


def test_stale_running_pid_cannot_impersonate_the_generation_lock(workshop):
    client, service, root, calls = workshop
    job = client.post('/api/workshop/generate', json=PARAMS).json()
    directory = root / 'reports/workshop-generations'
    path = directory / job['id'] / 'status.json'
    progress = json.loads(path.read_text())
    # This PID is alive, but it does not own the worker lock for the old job.
    worldui._write_json(path, {**progress, 'status': 'running', 'pid': os.getpid()})
    assert service.job(job['id'])['status'] == 'interrupted'
    with worldui._lock(directory / '.worker.lock'):
        (directory / '.worker.lock').write_text('another-generation')
        assert service.job(job['id'])['status'] == 'interrupted'


def test_generator_checks_only_installed_image_and_never_builds(monkeypatch):
    commands = []
    def missing(command, **kwargs):
        commands.append(command)
        return SimpleNamespace(returncode=1, stdout='')
    monkeypatch.setattr(generation.subprocess, 'run', missing)
    with pytest.raises(HTTPException) as error:
        generation._require_image()
    assert error.value.status_code == 503
    assert commands == [['docker', 'image', 'inspect', '--format={{.Id}}', worldgen.IMAGE]]
