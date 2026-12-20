"""Durable local world → verified history → factual story preparation reports.

The editable input is a JSON specification. Starting freezes its full rules;
Resume may increase budgets but cannot silently change the world being built.
"""
from __future__ import annotations

import argparse
from dataclasses import replace
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from fastapi import HTTPException, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from . import config, place_names, worldgen, worldui as ui
from .workshop_limits import Budget

ROOT = 'reports/autopilot'
ACTIVE = {'queued', 'running', 'waiting', 'pausing'}
DEFAULT_LIMITS = {'max_minutes': 480, 'max_storage_mb': 4096}
DEFAULT_STORIES = {'max_candidates': 5, 'window_years': 50}


def _digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _fingerprint(plan):
    return hashlib.sha256(json.dumps({key: value for key, value in plan.items()
        if key not in {'limits', 'fingerprint'}}, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _limits(values, previous=None):
    if not isinstance(values, dict) or set(values) - DEFAULT_LIMITS.keys():
        raise HTTPException(422, 'Use time and saved-data limits only')
    result = {**(previous or DEFAULT_LIMITS), **values}
    for key, maximum in (('max_minutes', 10080), ('max_storage_mb', 1048576)):
        value = result[key]
        if type(value) not in (int, float) or not math.isfinite(value) or not 1 <= value <= maximum:
            raise HTTPException(422, f'Invalid {key}: use a number between 1 and {maximum:,}')
        if previous and value < previous[key]:
            raise HTTPException(422, 'Resume can increase limits; completed work and spent budget are retained')
    return result


def _held(path):
    if not path.exists():
        return False
    try:
        with ui._lock(path):
            return False
    except HTTPException:
        return True


def _state(directory):
    value = ui._read_json(directory / 'status.json')
    if value.get('status') in ACTIVE:
        alive = ui._pid_alive(value.get('pid'))
        owns = value['status'] == 'queued' or _held(directory / '.worker.lock')
        if not alive or not owns:
            value.update(status='interrupted', reason='worker_interrupted',
                         error='The worker stopped. Resume will reuse its saved stages and checkpoints.')
        elif (directory / 'pause.request').exists():
            value['status'] = 'pausing'
    return value


def active_pipeline(root):
    directory = ui._inside(root, Path(root) / ROOT)
    if not directory.is_dir():
        return False
    for path in directory.iterdir():
        if not path.is_dir() or not ui.ID_PATTERN.fullmatch(path.name):
            continue
        try:
            if _state(ui._inside(directory, path))['status'] in ACTIVE:
                return True
        except (OSError, ValueError, HTTPException):
            continue
    return False


def controls_owned(root, ident):
    try:
        directory = ui._artifact(Path(root), ROOT, ident)
        return _state(directory)['status'] != 'complete'
    except (OSError, ValueError, HTTPException):
        return False


def _verified_plan(directory):
    plan = ui._read_json(ui._inside(directory, directory / 'plan.json'))
    if (plan.get('id') != directory.name or plan.get('job_id') != directory.name
            or plan.get('generation_id') not in (None, directory.name)
            or plan.get('fingerprint') != _fingerprint(plan)
            or plan.get('config_sha256') != _digest(ui._inside(directory, directory / 'config.toml'))):
        raise HTTPException(409, 'The frozen Autopilot plan changed. Start a new plan to use different world rules.')
    _limits(plan['limits'])
    return plan


class Autopilots:
    def __init__(self, workshop):
        self.workshop = workshop
        self.root = workshop.root

    def get(self, ident):
        directory = ui._artifact(self.root, ROOT, ident)
        try:
            value = _state(directory)
        except (OSError, ValueError):
            raise HTTPException(404, 'No such Autopilot run') from None
        value['capabilities'] = {'pause': value['status'] in {'queued', 'running', 'waiting'},
                                 'resume': value['status'] in {'paused', 'interrupted', 'failed'}}
        if (directory / 'report.json').is_file() and value['status'] == 'complete':
            value.update(report_url=f'/api/workshop/autopilot/{ident}/report',
                         report_download_url=f'/api/workshop/autopilot/{ident}/report.md')
        value['limits_note'] = 'Owned files and database column data; indexes, row/filesystem metadata and backups are additional. The 10-second database sampling window and final checkpoint can exceed the data limit.'
        return {key: item for key, item in value.items() if key != 'pid'}

    def jobs(self):
        directory = ui._inside(self.root, self.root / ROOT)
        result = []
        if directory.is_dir():
            for path in directory.iterdir():
                if path.is_dir() and ui.ID_PATTERN.fullmatch(path.name):
                    try:
                        result.append(self.get(path.name))
                    except HTTPException:
                        continue
        return sorted(result, key=lambda value: value.get('created_at', ''), reverse=True)

    def start(self, body):
        from . import workshop_generation as generation
        if not isinstance(body, dict) or set(body) - {'name', 'draft', 'geography', 'limits', 'stories'}:
            raise HTTPException(422, 'Unknown Autopilot fields')
        draft, geography = body.get('draft', {}), body.get('geography', {})
        if not isinstance(draft, dict) or not isinstance(geography, dict):
            raise HTTPException(422, 'Use world rules and geography objects')
        name = body.get('name', 'Autopilot world')
        limits = _limits(body.get('limits', {}))
        stories = body.get('stories', {})
        if not isinstance(stories, dict) or set(stories) - DEFAULT_STORIES.keys():
            raise HTTPException(422, 'Unknown story settings')
        stories = {**DEFAULT_STORIES, **stories}
        for key, maximum in (('max_candidates', 20), ('window_years', 200)):
            if type(stories[key]) is not int or not 1 <= stories[key] <= maximum:
                raise HTTPException(422, f'Use 1–{maximum} for {key}')
        if geography.get('mode') == 'generate':
            values = generation.parameters({**{key: value for key, value in geography.items() if key != 'mode'}, 'name': name})
            geography = {'mode': 'generate', **{key: value for key, value in values.items() if key != 'name'}}
            cfg = self.workshop.draft({**draft, 'name': name}, world_required=False)
            generation._require_image()
        elif geography.get('mode') == 'saved' and not set(geography) - {'mode', 'world'}:
            cfg = self.workshop.draft({**draft, 'world': geography.get('world'), 'name': name})
            geography = {**geography, 'sha256': cfg.terrain.world_sha256}
        else:
            raise HTTPException(422, 'Choose generated geography or a saved world')
        frozen = ui._patch_toml(ui._effective_template(cfg), {'terrain.world_file': cfg.terrain.world_file})
        directory = ui._directory(self.root, ROOT)
        with ui._lock(directory / '.launch.lock'):
            if active_pipeline(self.root):
                raise HTTPException(409, 'An Autopilot run is already active. Pause it before starting another.')
            ident = ui._unique(cfg.run.label)
            target = directory / ident
            target.mkdir(mode=0o700)
            (target / 'config.toml').write_text(frozen)
            if replace(config.load(target / 'config.toml'), source=cfg.source) != cfg:
                raise HTTPException(422, 'The full world rules could not be preserved')
            plan = {'schema_version': 1, 'id': ident, 'label': cfg.run.label,
                    'created_at': ui._now(), 'job_id': ident,
                    'generation_id': ident if geography['mode'] == 'generate' else None,
                    'geography': geography, 'limits': limits, 'stories': stories,
                    'target_year': cfg.run.years, 'config_sha256': _digest(target / 'config.toml')}
            plan['fingerprint'] = _fingerprint(plan)
            ui._write_json(target / 'plan.json', plan)
            progress = {key: plan[key] for key in ('id', 'label', 'created_at', 'job_id', 'generation_id', 'limits', 'target_year')}
            progress.update(status='queued', stage='generation' if plan['generation_id'] else 'simulation',
                            year=0, elapsed_seconds=0, storage_bytes=0, updated_at=ui._now(), pid=os.getpid())
            ui._write_json(target / 'status.json', progress)
            return self._launch(target, progress)

    def _launch(self, directory, progress):
        command = [sys.executable, '-m', 'mores.workshop_autopilot', '--root', str(self.root), '--run-job', directory.name]
        if sys.platform == 'darwin' and shutil.which('caffeinate'):
            command = [shutil.which('caffeinate'), '-i', *command]
        environment = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parent.parent), 'PYTHONUNBUFFERED': '1'}
        try:
            with (directory / 'worker.log').open('a') as log:
                process = subprocess.Popen(command, cwd=self.root, env=environment, stdin=subprocess.DEVNULL,
                    stdout=log, stderr=subprocess.STDOUT, start_new_session=True, close_fds=True)
            ui._write_json(directory / 'status.json', {**progress, 'pid': process.pid})
        except OSError:
            ui._write_json(directory / 'status.json', {**progress, 'status': 'failed', 'error': 'Could not start the Autopilot worker.'})
            raise HTTPException(500, 'Could not start the Autopilot worker') from None
        return self.get(directory.name)

    def pause(self, ident, body):
        if body:
            raise HTTPException(422, 'Pause does not accept settings')
        directory = ui._artifact(self.root, ROOT, ident)
        with ui._lock(directory.parent / '.launch.lock'):
            value = self.get(ident)
            if value['status'] == 'pausing':
                return value
            if not value['capabilities']['pause']:
                raise HTTPException(409, 'This Autopilot run is not active')
            ui._write_json(directory / 'pause.request', {'requested_at': ui._now()})
            return self.get(ident)

    def resume(self, ident, body):
        if not isinstance(body, dict) or set(body) - {'limits'}:
            raise HTTPException(422, 'Resume accepts increased limits only; the saved world rules are retained')
        directory = ui._artifact(self.root, ROOT, ident)
        with ui._lock(directory.parent / '.launch.lock'):
            value = self.get(ident)
            if not value['capabilities']['resume'] or _held(directory / '.worker.lock'):
                raise HTTPException(409, 'This Autopilot run is not available to resume')
            if active_pipeline(self.root):
                raise HTTPException(409, 'Another Autopilot run is already active')
            plan = _verified_plan(directory)
            limits = _limits(body.get('limits', {}), plan['limits'])
            if value['elapsed_seconds'] >= limits['max_minutes'] * 60:
                raise HTTPException(409, 'Increase the time limit to resume; time already used is retained')
            if value['storage_bytes'] >= limits['max_storage_mb'] * 1024**2:
                raise HTTPException(409, 'Increase the saved-data limit to resume')
            plan['limits'] = limits
            ui._write_json(directory / 'plan.json', plan)
            progress = ui._read_json(directory / 'status.json')
            progress.update(status='queued', pid=os.getpid(), limits=limits, updated_at=ui._now())
            for key in ('reason', 'error'):
                progress.pop(key, None)
            (directory / 'pause.request').unlink(missing_ok=True)
            ui._write_json(directory / 'status.json', progress)
            return self._launch(directory, progress)

    def report(self, ident):
        directory = ui._artifact(self.root, ROOT, ident)
        if self.get(ident)['status'] != 'complete':
            raise HTTPException(409, 'The report is not ready; saved progress is retained')
        report = ui._read_json(ui._inside(directory, directory / 'report.json'))
        job_id = report.get('workshop_job_id')
        if job_id:
            names = place_names.for_job(self.workshop, job_id)
            return place_names.project_report(report, names)
        return report


def _prepare_generation(root, directory, plan):
    target = ui._directory(root, 'reports/workshop-generations') / plan['generation_id']
    if not target.exists():
        target.mkdir(mode=0o700)
    if not (target / 'status.json').exists():
        ui._write_json(target / 'status.json', {'id': target.name, 'autopilot_id': plan['id'],
            'label': plan['label'], 'status': 'queued', 'stage': 'Waiting for the local generator',
            'parameters': {'name': plan['label'], **{key: value for key, value in plan['geography'].items() if key != 'mode'}},
            'pid': os.getpid(), 'created_at': plan['created_at'], 'updated_at': ui._now()})
    value = ui._read_json(target / 'status.json')
    if value.get('autopilot_id') != plan['id']:
        raise ValueError('Generation ownership does not match this plan')
    expected = {'name': plan['label'], **{key: value for key, value in plan['geography'].items() if key != 'mode'}}
    if value.get('parameters') != expected:
        raise ValueError('Saved generation parameters differ from the frozen plan')
    return target


def _prepare_simulation(root, directory, plan, world):
    target = ui._directory(root, 'worlds/workshop-runs') / plan['job_id']
    path = ui._inside(root / 'worlds', root / 'worlds' / world)
    metadata, _ = worldgen.read_bundle(path)
    if plan['geography']['mode'] == 'saved' and metadata['sha256'] != plan['geography']['sha256']:
        raise ValueError('Saved terrain differs from the geography captured by this plan')
    if not target.exists():
        target.mkdir(mode=0o700)
    text = ui._patch_toml((directory / 'config.toml').read_text(), {
        'terrain.generator': 'worldengine', 'terrain.world_file': os.path.relpath(path, target),
        'terrain.world_sha256': metadata['sha256'], 'history.enabled': False})
    saved = target / 'config.toml'
    if saved.exists() and saved.read_text() != text:
        raise ValueError('Saved simulation conditions differ from this plan')
    if not saved.exists():
        saved.write_text(text)
    cfg = config.load(saved)
    if not (target / 'status.json').exists():
        ui._write_json(target / 'status.json', {'id': target.name, 'autopilot_id': plan['id'],
            'label': plan['label'], 'status': 'queued', 'year': 0, 'target_year': plan['target_year'],
            'world': world, 'pid': os.getpid(), 'control_version': 1,
            'settings': {key: cfg.describe()[key] for key in ui.FIELD_MAP},
            'created_at': plan['created_at'], 'updated_at': ui._now()})
    status = ui._read_json(target / 'status.json')
    if (status.get('autopilot_id') != plan['id'] or status.get('id') != plan['job_id']
            or status.get('target_year') != plan['target_year'] or status.get('world') != world):
        raise ValueError('Simulation ownership does not match this plan')
    _validate_checkpoint(target, cfg, complete=status.get('status') == 'complete')
    return target


def _validate_checkpoint(target, cfg, *, complete=False):
    from . import checkpoint
    saved = ui._inside(target, target / 'checkpoint.mores')
    if not saved.exists():
        if complete:
            raise ValueError('The completed simulation checkpoint is missing')
        return
    sim, tracker, _ = checkpoint.load(saved)
    if (replace(sim.cfg, source=cfg.source) != cfg or tracker is None
            or sim.field.source.get('sha256') != cfg.terrain.world_sha256
            or not 0 <= sim.year <= cfg.run.years or (complete and sim.year != cfg.run.years)):
        raise ValueError('The saved checkpoint differs from the frozen world rules or endpoint')


class _Paused(Exception):
    pass


def run_job(root, ident, *, dsn=None):
    from . import autopilot_stories, workshop_generation, workshop_history
    root = Path(root).resolve()
    directory = ui._artifact(root, ROOT, ident)
    # Never publish failed/interrupted state from a duplicate worker.
    with ui._lock(directory / '.worker.lock'):
        with ui._lock(directory.parent / '.launch.lock', blocking=True):
            progress = ui._read_json(directory / 'status.json')
            if progress['status'] == 'complete':
                return 0
            plan = _verified_plan(directory)
            progress.update(status='running', pid=os.getpid(), updated_at=ui._now())
            ui._write_json(directory / 'status.json', progress)
        budget = Budget(root, directory, plan, progress, dsn=dsn)

        def publish(**values):
            progress.update(**values, updated_at=ui._now())
            ui._write_json(directory / 'status.json', progress)

        def guard():
            return budget.check()

        def require():
            if not budget.check(force=True):
                raise _Paused

        def observe(value):
            for key in ('year', 'population', 'settlements', 'run_id'):
                if value.get(key) is not None:
                    progress[key] = value[key]
            budget.check(force=True)

        def invoke(operation):
            while True:
                require()
                try:
                    publish(status='running')
                    return operation()
                except HTTPException as exc:
                    if exc.status_code != 409:
                        raise
                    publish(status='waiting', reason='stage_busy')
                    time.sleep(1)

        try:
            world = plan['geography'].get('world')
            if plan['generation_id']:
                publish(stage='generation')
                require()
                target = _prepare_generation(root, directory, plan)
                result = invoke(lambda: workshop_generation.run_job(root, plan['generation_id'], guard=guard))
                if result == 2:
                    raise _Paused
                value = ui._read_json(target / 'status.json')
                if result or value['status'] != 'complete':
                    raise ValueError(value.get('error', 'Geography generation did not complete'))
                metadata = workshop_generation._validate_output(root / 'worlds' / plan['generation_id'], value['parameters'])
                if (metadata['sha256'] != value.get('verified_sha256')
                        or progress.get('geography_sha256', metadata['sha256']) != metadata['sha256']):
                    raise ValueError('Completed geography differs from its pinned source')
                world = plan['generation_id'] + '/world.npz'
                publish(geography_sha256=metadata['sha256'])
            publish(stage='simulation', world=world)
            require()
            target = _prepare_simulation(root, directory, plan, world)
            invoke(lambda: ui.run_job(root, plan['job_id'], guard=guard, on_progress=observe))
            simulation = ui._read_json(target / 'status.json')
            observe(simulation)
            if simulation['status'] == 'paused':
                raise _Paused
            if simulation['status'] != 'complete':
                raise ValueError('The simulation did not complete')
            _validate_checkpoint(target, config.load(target / 'config.toml'), complete=True)
            publish(stage='history', year=0)
            history = invoke(lambda: workshop_history.promote(root, plan['job_id'], dsn=dsn, guard=guard, on_progress=observe))
            observe(history)
            if history['status'] == 'paused':
                raise _Paused
            if history['status'] not in {'verified', 'complete'}:
                raise ValueError('History was not verified and kept')
            publish(stage='stories', run_id=history['run_id'], year=simulation['year'])
            require()
            report = autopilot_stories.build_report(plan['job_id'], dsn=dsn, **plan['stories'], guard=guard)
            require()
            ui._write_json(directory / 'report.json', report)
            temporary = directory / '.report.md.tmp'
            with temporary.open('w') as stream:
                stream.write(autopilot_stories.markdown(report))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, directory / 'report.md')
            if not budget.check(force=True, refresh_database=True):
                raise _Paused
            progress.pop('reason', None)
            progress.pop('error', None)
            publish(status='complete', stage='complete')
            return 0
        except (_Paused, autopilot_stories.ReportPaused):
            publish(status='paused', reason=budget.reason or 'user_pause')
            return 2
        except Exception as exc:
            # Expected stage errors are actionable; arbitrary exception text can
            # contain connection strings, so only its type reaches the browser.
            message = str(exc) if isinstance(exc, (ValueError, worldgen.WorldError)) else (
                str(exc.detail) if isinstance(exc, HTTPException) else f'Autopilot stopped ({type(exc).__name__}); saved progress is retained.')
            publish(status='failed', error=message)
            return 1


def install_routes(router, workshop):
    service = Autopilots(workshop)

    @router.get('/autopilot')
    def jobs():
        return {'autopilots': service.jobs()}

    @router.post('/autopilot')
    async def start(request: Request):
        return await run_in_threadpool(service.start, await ui._body(request))

    @router.get('/autopilot/{ident}')
    def get(ident: str):
        return service.get(ident)

    @router.post('/autopilot/{ident}/pause')
    async def pause(ident: str, request: Request):
        return await run_in_threadpool(service.pause, ident, await ui._body(request))

    @router.post('/autopilot/{ident}/resume')
    async def resume(ident: str, request: Request):
        return await run_in_threadpool(service.resume, ident, await ui._body(request))

    @router.get('/autopilot/{ident}/report')
    def report(ident: str):
        return service.report(ident)

    @router.get('/autopilot/{ident}/report.md')
    def download(ident: str):
        from .autopilot_stories import markdown
        return Response(markdown(service.report(ident)), media_type='text/markdown',
                        headers={'Content-Disposition': f'attachment; filename="{ident}-report.md"'})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-job', required=True)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parent.parent)
    arguments = parser.parse_args()
    raise SystemExit(run_job(arguments.root, arguments.run_job))
