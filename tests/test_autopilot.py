"""The durable coordinator owns one world, history and report across retries."""
from dataclasses import replace
import json
import os

from fastapi import HTTPException
import pytest

from mores import config, worldui
from .test_worldengine import imported_cfg


@pytest.fixture
def pilot(tmp_path, monkeypatch):
    from mores.workshop_autopilot import Autopilots
    directory = tmp_path / 'worlds/test-world'
    directory.mkdir(parents=True)
    cfg, _, _ = imported_cfg(directory)
    cfg = replace(cfg, run=replace(cfg.run, years=3))
    service = Autopilots(worldui.Workshop(tmp_path, cfg))
    monkeypatch.setattr(service, '_launch', lambda directory, progress: service.get(directory.name))
    return service, tmp_path, cfg


def spec(**changes):
    return {'name': 'Autopilot trial', 'draft': {'settings': {'run.years': 3}},
            'geography': {'mode': 'saved', 'world': 'test-world/world.npz'},
            'limits': {'max_minutes': 480, 'max_storage_mb': 4096}, **changes}


@pytest.mark.parametrize('change', [
    {'limits': {'max_minutes': True}}, {'limits': {'max_storage_mb': -1}},
    {'limits': {'max_minutes': float('inf')}}, {'unknown': True},
    {'stories': {'window_years': 201}}, {'stories': {'max_candidates': 0}},
    {'geography': {'mode': 'saved', 'world': '../outside.npz'}},
    {'draft': {'settings': {'history.enabled': True}}},
])
def test_invalid_plan_has_no_artifacts(pilot, change):
    service, root, _ = pilot
    with pytest.raises(HTTPException):
        service.start(spec(**change))
    assert not (root / 'reports/autopilot').exists()


def test_plan_captures_complete_rules_and_immutable_source(pilot):
    service, root, cfg = pilot
    result = service.start(spec())
    directory = root / 'reports/autopilot' / result['id']
    plan = json.loads((directory / 'plan.json').read_text())
    frozen = config.load(directory / 'config.toml')
    assert frozen.disease == cfg.disease
    assert frozen.traits == cfg.traits
    assert plan['job_id'] == result['id']
    assert plan['geography']['sha256'] == cfg.terrain.world_sha256
    assert frozen.run.label == 'Autopilot trial'
    assert plan['config_sha256']
    with pytest.raises(HTTPException) as failure:
        service.resume(result['id'], {'draft': {'settings': {'run.seed': 3}}})
    assert failure.value.status_code == 422


def test_generated_plan_does_not_require_existing_terrain(pilot, monkeypatch):
    from mores import workshop_generation
    service, root, cfg = pilot
    service.workshop.cfg = replace(cfg, terrain=replace(cfg.terrain, generator='painter', world_file='', world_sha256=''))
    monkeypatch.setattr(service.workshop, 'world', lambda *_: pytest.fail('must not need a saved world'))
    monkeypatch.setattr(workshop_generation, '_require_image', lambda: None)
    result = service.start(spec(geography={'mode': 'generate', 'size': 128, 'seed': 42, 'plates': 10, 'km_per_cell': 1.25}))
    assert result['generation_id'] == result['id']
    assert result['stage'] == 'generation'


def fake_finish(monkeypatch):
    from mores import workshop_history, autopilot_stories
    calls = []
    def promote(root, ident, **kwargs):
        calls.append(ident)
        return {'status': 'complete', 'run_id': 27, 'year': 3}
    monkeypatch.setattr(workshop_history, 'promote', promote)
    monkeypatch.setattr(autopilot_stories, 'build_report', lambda ident, **kwargs: {
        'schema_version': 1, 'workshop_job_id': ident, 'run_id': 27, 'year': 3,
        'summary': 'A quiet world.', 'candidates': []})
    monkeypatch.setattr(autopilot_stories, 'markdown', lambda report: '# A quiet world\n')
    return calls


def test_coordinator_reuses_completed_simulation_and_report(pilot, monkeypatch):
    from mores import workshop_autopilot as autopilot
    service, root, _ = pilot
    calls = fake_finish(monkeypatch)
    monkeypatch.setattr(autopilot, 'Budget', OpenBudget)
    result = service.start(spec())
    assert autopilot.run_job(root, result['id']) == 0
    current = service.get(result['id'])
    assert current['status'] == 'complete'
    assert current['year'] == 3 and current['run_id'] == 27
    checkpoint = root / 'worlds/workshop-runs' / result['id'] / 'checkpoint.mores'
    before = checkpoint.read_bytes()
    assert autopilot.run_job(root, result['id']) == 0
    assert checkpoint.read_bytes() == before
    assert calls == [result['id']]
    assert service.report(result['id'])['candidates'] == []


class OpenBudget:
    def __init__(self, root, directory, plan, progress, **kwargs):
        self.directory = directory
        self.reason = None
    def check(self, **kwargs):
        if (self.directory / 'pause.request').exists():
            self.reason = 'user_pause'
            return False
        return True


def test_pause_before_first_stage_then_resume_keeps_identity(pilot, monkeypatch):
    from mores import workshop_autopilot as autopilot
    service, root, _ = pilot
    fake_finish(monkeypatch)
    monkeypatch.setattr(autopilot, 'Budget', OpenBudget)
    result = service.start(spec())
    service.pause(result['id'], {})
    assert autopilot.run_job(root, result['id']) == 2
    paused = service.get(result['id'])
    assert paused['status'] == 'paused' and paused['reason'] == 'user_pause'
    assert not (root / 'worlds/workshop-runs' / result['id']).exists()
    resumed = service.resume(result['id'], {'limits': {'max_minutes': 600}})
    assert resumed['id'] == result['id']
    assert autopilot.run_job(root, result['id']) == 0
    assert service.get(result['id'])['status'] == 'complete'


def test_edited_frozen_conditions_cannot_silently_resume(pilot):
    service, root, _ = pilot
    result = service.start(spec())
    directory = root / 'reports/autopilot' / result['id']
    progress = json.loads((directory / 'status.json').read_text())
    progress.update(status='paused', elapsed_seconds=123)
    worldui._write_json(directory / 'status.json', progress)
    with (directory / 'config.toml').open('a') as stream:
        stream.write('\n# modified\n')
    with pytest.raises(HTTPException) as failure:
        service.resume(result['id'], {})
    assert failure.value.status_code == 409


def test_time_spent_is_retained_when_budget_increases(pilot):
    service, root, _ = pilot
    result = service.start(spec())
    directory = root / 'reports/autopilot' / result['id']
    progress = json.loads((directory / 'status.json').read_text())
    progress.update(status='paused', elapsed_seconds=480 * 60, reason='time_limit')
    worldui._write_json(directory / 'status.json', progress)
    with pytest.raises(HTTPException) as failure:
        service.resume(result['id'], {})
    assert failure.value.status_code == 409
    resumed = service.resume(result['id'], {'limits': {'max_minutes': 600}})
    assert resumed['elapsed_seconds'] == 480 * 60
    assert resumed['limits']['max_minutes'] == 600


def test_misplaced_checkpoint_cannot_change_frozen_world_rules(pilot, monkeypatch):
    from mores import checkpoint, workshop_autopilot as autopilot
    from mores.engine import Simulation
    from mores.narrative import NarrativeTracker
    service, root, _ = pilot
    calls = fake_finish(monkeypatch)
    monkeypatch.setattr(autopilot, 'Budget', OpenBudget)
    created = service.start(spec())
    directory = root / 'reports/autopilot' / created['id']
    plan = autopilot._verified_plan(directory)
    target = autopilot._prepare_simulation(root, directory, plan, plan['geography']['world'])
    cfg = config.load(target / 'config.toml')
    wrong = replace(cfg, run=replace(cfg.run, seed=cfg.run.seed + 1))
    sim, tracker = Simulation(wrong), NarrativeTracker(wrong)
    tracker.initial(sim)
    checkpoint.save(sim, target / 'checkpoint.mores', narrator=tracker)
    assert autopilot.run_job(root, created['id']) == 1
    assert service.get(created['id'])['status'] == 'failed'
    assert not calls


def test_generation_stage_parameters_cannot_drift_from_plan(pilot, monkeypatch):
    from mores import workshop_autopilot as autopilot, workshop_generation
    service, root, _ = pilot
    monkeypatch.setattr(workshop_generation, '_require_image', lambda: None)
    created = service.start(spec(geography={'mode': 'generate', 'seed': 42, 'size': 128}))
    directory = root / 'reports/autopilot' / created['id']
    plan = autopilot._verified_plan(directory)
    target = autopilot._prepare_generation(root, directory, plan)
    status = worldui._read_json(target / 'status.json')
    status['parameters']['seed'] = 43
    worldui._write_json(target / 'status.json', status)
    with pytest.raises(ValueError, match='parameters'):
        autopilot._prepare_generation(root, directory, plan)
