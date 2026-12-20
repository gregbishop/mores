"""Guarded stages pause their own work without changing manual workers."""
import json
import os
from types import SimpleNamespace

import pytest

from mores import checkpoint, worldgen, worldui, workshop_generation as generation, workshop_history as history
from .test_workshop_generation import PARAMS, fake_world
from .test_workshop_history import completed_job


def generation_job(root):
    directory = root / generation.JOB_ROOT / 'owned-world'
    directory.mkdir(parents=True)
    worldui._write_json(directory / 'status.json', {'id': 'owned-world', 'status': 'queued',
        'parameters': PARAMS, 'pid': os.getpid(), 'created_at': worldui._now()})
    return directory


def test_generation_pauses_before_starting_container(tmp_path, monkeypatch):
    directory = generation_job(tmp_path)
    monkeypatch.setattr(generation, '_require_image', lambda: pytest.fail('Paused work must not inspect Docker'))
    assert generation.run_job(tmp_path, 'owned-world', guard=lambda: False) == 2
    assert json.loads((directory / 'status.json').read_text())['status'] == 'paused'
    assert not (tmp_path / 'worlds/owned-world').exists()


def test_completed_attempt_is_reused_after_pause_before_publication(tmp_path, monkeypatch):
    directory = generation_job(tmp_path)
    monkeypatch.setattr(generation, '_require_image', lambda: None)
    monkeypatch.setattr(generation, '_active_containers', lambda: [])
    calls, allow = [], [True]
    def container(parameters, output, name, log, *, guard=None):
        calls.append(name)
        fake_world(output, parameters)
        allow[0] = False
    monkeypatch.setattr(generation, '_run_container', container)
    assert generation.run_job(tmp_path, 'owned-world', guard=lambda: allow[0]) == 2
    assert json.loads((directory / 'status.json').read_text())['status'] == 'paused'
    assert len(list(directory.glob('attempt-*/world.npz'))) == 1
    allow[0] = True
    assert generation.run_job(tmp_path, 'owned-world', guard=lambda: allow[0]) == 0
    assert calls == ['mores-generation-owned-world']
    assert (tmp_path / 'worlds/owned-world/world.npz').is_file()


def test_generation_guard_stops_only_the_exact_owned_container(tmp_path, monkeypatch):
    commands = []
    class Process:
        returncode = None
        def poll(self):
            return self.returncode
        def wait(self, timeout=None):
            self.returncode = 143
            return self.returncode
    process = Process()
    monkeypatch.setattr(generation.subprocess, 'Popen', lambda command, **kwargs: commands.append(command) or process)
    def execute(command, **kwargs):
        commands.append(command)
        if command[:2] == ['docker', 'inspect']:
            return SimpleNamespace(returncode=0, stdout=json.dumps({'Id': 'a' * 64,
                'Name': '/mores-generation-owned-world', 'Config': {'Image': worldgen.IMAGE,
                    'Labels': {generation.CONTAINER_LABEL: ''}},
                'Mounts': [{'Type': 'bind', 'Source': str(tmp_path), 'Destination': '/output', 'RW': True}]}))
        return SimpleNamespace(returncode=0, stdout='')
    monkeypatch.setattr(generation.subprocess, 'run', execute)
    monkeypatch.setattr(generation.time, 'sleep', lambda _: None)
    with (tmp_path / 'generator.log').open('w') as log:
        with pytest.raises(generation.GenerationPaused):
            generation._run_container(PARAMS, tmp_path, 'mores-generation-owned-world', log, guard=lambda: False)
    assert ['docker', 'stop', '--time', '10', 'a' * 64] in commands
    assert not any(command[:2] == ['docker', 'kill'] for command in commands)


def test_container_identity_mismatch_is_never_stopped(tmp_path, monkeypatch):
    commands = []
    process = SimpleNamespace(poll=lambda: None)
    monkeypatch.setattr(generation.subprocess, 'Popen', lambda *args, **kwargs: process)
    def execute(command, **kwargs):
        commands.append(command)
        return SimpleNamespace(returncode=0, stdout=json.dumps({'Id': 'b' * 64,
            'Name': '/mores-generation-owned-world', 'Config': {'Image': 'someone-elses-image',
                'Labels': {generation.CONTAINER_LABEL: ''}}}))
    monkeypatch.setattr(generation.subprocess, 'run', execute)
    monkeypatch.setattr(generation.time, 'sleep', lambda _: None)
    with (tmp_path / 'generator.log').open('w') as log:
        with pytest.raises(generation.GenerationError, match='identity'):
            generation._run_container(PARAMS, tmp_path, 'mores-generation-owned-world', log, guard=lambda: False)
    assert not any(command[:2] == ['docker', 'stop'] for command in commands)


def test_history_pause_before_replay_retains_saved_identity(tmp_path, monkeypatch):
    ident, _, _ = completed_job(tmp_path)
    directory = tmp_path / 'worlds/workshop-runs' / ident
    worldui._write_json(directory / 'history-status.json', {'status': 'replaying', 'year': 2,
                                                          'target_year': 4, 'run_id': 17})
    monkeypatch.setattr(history, 'PostgresSink', lambda *args, **kwargs: pytest.fail('Paused work must not open the database'))
    result = history.promote(tmp_path, ident, guard=lambda: False)
    assert (result['status'], result['year'], result['run_id']) == ('paused', 2, 17)


def test_history_guard_commits_current_year_and_checkpoint_without_keeping(tmp_path, monkeypatch):
    ident, _, _ = completed_job(tmp_path, years=5)
    published, callbacks = [], []
    state = {'year': 0}
    class Connection:
        def execute(self, query, params=None):
            return SimpleNamespace(fetchone=lambda: (True,) if 'pg_try_advisory_lock' in query else None)
    class Sink:
        def __init__(self, *args, narrator, **kwargs):
            self.conn, self.run_id, self._narrator = Connection(), None, narrator
        def begin(self, sim):
            self.run_id = 19
            self._narrator.initial(sim)
        def record(self, sim, events):
            self._narrator.observe(sim, events)
            state['year'] = sim.year
        def close(self):
            pass
    monkeypatch.setattr(history, 'PostgresSink', Sink)
    monkeypatch.setattr(history.db, 'resolve_dsn', lambda _: 'fake')
    def publish(sink, sim, *args, verified=False):
        published.append((sim.year, verified, checkpoint.dumps(sim, narrator=sink._narrator)))
    monkeypatch.setattr(history, '_publish', publish)
    result = history.promote(tmp_path, ident, guard=lambda: state['year'] < 3,
                             on_progress=callbacks.append)
    assert (result['status'], result['year'], result['run_id']) == ('paused', 3, 19)
    assert [(year, kept) for year, kept, _ in published] == [(0, False), (3, False)]
    restored, _, _ = checkpoint.loads(published[-1][2])
    assert restored.year == 3
    assert callbacks[-1]['year'] == 3


def test_container_failure_during_wait_is_reported_as_failure_even_if_guard_expires(tmp_path, monkeypatch):
    class Process:
        returncode = None
        def poll(self):
            return self.returncode
    process = Process()
    monkeypatch.setattr(generation.subprocess, 'Popen', lambda *args, **kwargs: process)
    monkeypatch.setattr(generation.time, 'sleep', lambda _: setattr(process, 'returncode', 137))
    monkeypatch.setattr(generation, '_stop_owned_container', lambda *args: pytest.fail('Already failed container must not be stopped'))
    with (tmp_path / 'generator.log').open('w') as log:
        with pytest.raises(generation.GenerationError, match='137'):
            generation._run_container(PARAMS, tmp_path, 'mores-generation-owned-world', log, guard=lambda: False)


def test_guarded_resume_finishes_interrupted_exclusive_publication(tmp_path, monkeypatch):
    directory = generation_job(tmp_path)
    output = directory / 'attempt-finished'
    output.mkdir()
    fake_world(output, PARAMS)
    metadata = generation._validate_output(output, PARAMS)
    status = json.loads((directory / 'status.json').read_text())
    worldui._write_json(directory / 'status.json', {**status, 'verified_sha256': metadata['sha256']})
    destination = tmp_path / 'worlds/owned-world'
    destination.mkdir(parents=True)
    os.link(output / 'world.world', destination / 'world.world')
    before = (destination / 'world.world').read_bytes()
    monkeypatch.setattr(generation, '_require_image', lambda: pytest.fail('Completed artifact must be reused'))
    assert generation.run_job(tmp_path, 'owned-world', guard=lambda: True) == 0
    assert (destination / 'world.world').read_bytes() == before
    assert generation._validate_output(destination, PARAMS)['sha256'] == metadata['sha256']


def test_manual_history_keep_cannot_bypass_owned_pipeline_limits(tmp_path, monkeypatch):
    from fastapi import HTTPException
    from mores import workshop_autopilot
    ident, _, _ = completed_job(tmp_path)
    directory = tmp_path / 'worlds/workshop-runs' / ident
    status = json.loads((directory / 'status.json').read_text())
    worldui._write_json(directory / 'status.json', {**status, 'autopilot_id': 'owned-plan'})
    monkeypatch.setattr(workshop_autopilot, 'controls_owned', lambda root, autopilot_id: autopilot_id == 'owned-plan')
    monkeypatch.setattr(history.subprocess, 'Popen', lambda *args, **kwargs: SimpleNamespace(pid=os.getpid()))
    with pytest.raises(HTTPException) as error:
        history.start(tmp_path, ident)
    assert error.value.status_code == 409
    assert 'Autopilot' in error.value.detail
    assert not (directory / 'history-status.json').exists()


def test_manual_generation_cannot_bypass_active_pipeline(tmp_path, monkeypatch):
    from fastapi import HTTPException
    from mores import workshop_autopilot
    monkeypatch.setattr(workshop_autopilot, 'active_pipeline', lambda _: {'id': 'owned-plan'})
    monkeypatch.setattr(generation, '_require_image', lambda: pytest.fail('Ownership is checked before Docker'))
    with pytest.raises(HTTPException) as error:
        generation.Generations(tmp_path).start(PARAMS)
    assert error.value.status_code == 409
    assert 'Autopilot' in error.value.detail


def test_resume_waits_for_orphan_then_reuses_its_completed_attempt(tmp_path, monkeypatch):
    directory = generation_job(tmp_path)
    attempt = directory / 'attempt-surviving'
    attempt.mkdir()
    (attempt / 'world.npz').write_bytes(b'partial output')
    active = ['mores-generation-owned-world']
    waits = []
    monkeypatch.setattr(generation, '_require_image', lambda: None)
    monkeypatch.setattr(generation, '_active_containers', lambda: active.copy())
    monkeypatch.setattr(generation, '_run_container', lambda *args, **kwargs: pytest.fail('Surviving generation must not be duplicated'))
    def finish(_):
        waits.append(json.loads((directory / 'status.json').read_text())['stage'])
        fake_world(attempt, PARAMS)
        active.clear()
    monkeypatch.setattr(generation.time, 'sleep', finish)
    assert generation.run_job(tmp_path, 'owned-world', guard=lambda: True) == 0
    assert waits and 'existing' in waits[0].lower()
    assert list(directory.glob('attempt-*')) == [attempt]
    assert generation._validate_output(tmp_path / 'worlds/owned-world', PARAMS)


@pytest.mark.parametrize('guard_starts_paused', [False, True])
def test_recovery_pause_stops_only_owned_orphan_with_pinned_output_mount(tmp_path, monkeypatch, guard_starts_paused):
    directory = generation_job(tmp_path)
    attempt = directory / 'attempt-surviving'
    attempt.mkdir()
    (attempt / 'world.npz').write_bytes(b'partial output')
    monkeypatch.setattr(generation, '_require_image', lambda: None)
    monkeypatch.setattr(generation, '_active_containers', lambda: ['mores-generation-owned-world'])
    monkeypatch.setattr(generation.time, 'sleep', lambda _: None)
    commands, checks = [], []
    def execute(command, **kwargs):
        commands.append(command)
        if command[:2] == ['docker', 'inspect']:
            return SimpleNamespace(returncode=0, stdout=json.dumps({'Id': 'a' * 64,
                'Name': '/mores-generation-owned-world', 'Config': {'Image': worldgen.IMAGE,
                    'Labels': {generation.CONTAINER_LABEL: ''}},
                'Mounts': [{'Type': 'bind', 'Source': str(attempt), 'Destination': '/output', 'RW': True}]}))
        return SimpleNamespace(returncode=0, stdout='')
    def guard():
        checks.append(True)
        return not guard_starts_paused and len(checks) < 4
    monkeypatch.setattr(generation.subprocess, 'run', execute)
    assert generation.run_job(tmp_path, 'owned-world', guard=guard) == 2
    assert ['docker', 'stop', '--time', '10', 'a' * 64] in commands
    assert (attempt / 'world.npz').read_bytes() == b'partial output'
    assert json.loads((directory / 'status.json').read_text())['status'] == 'paused'


@pytest.mark.parametrize('same_name', [False, True])
def test_recovery_pause_never_stops_foreign_generator_or_wrong_output_mount(tmp_path, monkeypatch, same_name):
    directory = generation_job(tmp_path)
    attempt = directory / 'attempt-surviving'
    attempt.mkdir()
    active = 'mores-generation-owned-world' if same_name else 'foreign-generator'
    monkeypatch.setattr(generation, '_require_image', lambda: None)
    monkeypatch.setattr(generation, '_active_containers', lambda: [active])
    monkeypatch.setattr(generation.time, 'sleep', lambda _: None)
    checks, commands = [], []
    def execute(command, **kwargs):
        commands.append(command)
        return SimpleNamespace(returncode=0, stdout=json.dumps({'Id': 'b' * 64,
            'Name': '/' + active, 'Config': {'Image': worldgen.IMAGE,
                'Labels': {generation.CONTAINER_LABEL: ''}},
            'Mounts': [{'Type': 'bind', 'Source': str(tmp_path / 'unrelated'), 'Destination': '/output', 'RW': True}]}))
    def guard():
        checks.append(True)
        return len(checks) < 4
    monkeypatch.setattr(generation.subprocess, 'run', execute)
    assert generation.run_job(tmp_path, 'owned-world', guard=guard) == 2
    assert not any(command[:2] == ['docker', 'stop'] for command in commands)


def test_ordinary_generation_worker_still_fails_promptly_when_generator_is_busy(tmp_path, monkeypatch):
    directory = generation_job(tmp_path)
    monkeypatch.setattr(generation, '_require_image', lambda: None)
    monkeypatch.setattr(generation, '_active_containers', lambda: ['foreign-generator'])
    monkeypatch.setattr(generation.time, 'sleep', lambda _: pytest.fail('Manual generation must not acquire an unattended wait loop'))
    assert generation.run_job(tmp_path, 'owned-world') == 1
    result = json.loads((directory / 'status.json').read_text())
    assert result['status'] == 'failed'
    assert 'still running' in result['error']


def test_owned_orphan_disappearing_during_pause_is_already_stopped(tmp_path, monkeypatch):
    directory = generation_job(tmp_path)
    (directory / 'attempt-finished').mkdir()
    commands = []
    def execute(command, **kwargs):
        commands.append(command)
        return SimpleNamespace(returncode=1, stdout='', stderr='Error: No such object: mores-generation-owned-world')
    monkeypatch.setattr(generation.subprocess, 'run', execute)
    assert generation.run_job(tmp_path, 'owned-world', guard=lambda: False) == 2
    assert not any(command[:2] == ['docker', 'stop'] for command in commands)
