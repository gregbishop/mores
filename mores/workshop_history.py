"""Verified replay of a completed workshop world into the existing story history.

The file journals omit annual census state, so they are never treated as a full
database import. The original simulation is replayed, including ancestor checks.
History rows, replay checkpoint and sink state commit together every ten years.
Only exact final simulation/RNG/narrator agreement makes the run kept and ready.
"""
from __future__ import annotations

import argparse
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from fastapi import HTTPException, Query, Request
import numpy as np
from starlette.concurrency import run_in_threadpool

from . import checkpoint, db
from .engine import Simulation
from .history import PostgresSink
from .narrative import NarrativeTracker, narrate

BATCH_YEARS = 10
_SINK_STATE = ('_previous', '_known_settlements', '_snapshotted', '_ecology_snapshotted', '_community_snapshotted', '_life_snapshotted')


class HistoryError(ValueError):
    pass


def _ui():
    # The UI installs this router, so import its shared path/origin boundary
    # lazily. The detached worker does not create an app or a live simulation.
    from . import worldui
    return worldui


def _job(root, ident):
    directory = _ui()._artifact(Path(root).resolve(), 'worlds/workshop-runs', ident)
    status = _ui()._read_json(_ui()._inside(directory, directory / 'status.json'))
    if status.get('id') != ident:
        raise HistoryError('Workshop job identity does not match its saved status')
    return directory, status


def _digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _semantic_config(cfg):
    # These fields describe the launch/display/recording surface, not a tick.
    # Sampling stays exact: legacy sampling consumes engine RNG, and even an
    # independent sampler must reproduce the same recorded observations.
    ignored = {'source', 'run.label', 'run.years', 'history.enabled'}
    return {key: value for key, value in cfg.describe().items() if key not in ignored}


def _compare(actual, expected, path):
    if isinstance(actual, np.generic):
        actual = actual.item()
    if isinstance(expected, np.generic):
        expected = expected.item()
    if isinstance(expected, np.ndarray):
        # Narrator similarity grids use NaN for unseen pairs. Their masks must
        # agree; matching unknown markers are equal state, not a replay drift.
        same = isinstance(actual, np.ndarray) and actual.dtype == expected.dtype and actual.shape == expected.shape and np.array_equal(actual, expected, equal_nan=True)
    elif isinstance(expected, np.random.Generator):
        if not isinstance(actual, np.random.Generator):
            raise HistoryError(f'Replay differs at {path}')
        return _compare(actual.bit_generator.state, expected.bit_generator.state, path)
    elif isinstance(expected, dict):
        if not isinstance(actual, dict) or actual.keys() != expected.keys():
            raise HistoryError(f'Replay differs at {path}')
        for key in expected:
            _compare(actual[key], expected[key], f'{path}.{key}')
        return
    elif isinstance(expected, (list, tuple)):
        if type(actual) is not type(expected) or len(actual) != len(expected):
            raise HistoryError(f'Replay differs at {path}')
        for index, value in enumerate(expected):
            _compare(actual[index], value, f'{path}[{index}]')
        return
    elif hasattr(expected, '__dict__'):
        if type(actual) is not type(expected):
            raise HistoryError(f'Replay differs at {path}')
        return _compare(vars(actual), vars(expected), path)
    else:
        same = type(actual) is type(expected) and actual == expected
    if not same:
        raise HistoryError(f'Replay differs at {path}')


def assert_equivalent(actual, narrator, expected, expected_narrator):
    _compare(_semantic_config(actual.cfg), _semantic_config(expected.cfg), 'configuration')
    # Match the checkpoint contract: schemas are checked through configuration;
    # the trade cache is recomputable and deliberately absent from checkpoints.
    omit = {'cfg', 'schema', '_trade_cache'}
    _compare({k: v for k, v in vars(actual).items() if k not in omit},
             {k: v for k, v in vars(expected).items() if k not in omit}, 'simulation')
    if narrator is None or expected_narrator is None:
        if narrator is not expected_narrator:
            raise HistoryError('Replay differs at narrator')
    else:
        omit = {'cfg', 'n'}  # n is derived from the already verified trait schema.
        _compare({k: v for k, v in vars(narrator).items() if k not in omit},
                 {k: v for k, v in vars(expected_narrator).items() if k not in omit}, 'narrator')


def source_chain(root, ident):
    chain, seen, expected_cfg = [], set(), None
    while ident is not None:
        if ident in seen or len(seen) >= 100:
            raise HistoryError('Invalid workshop ancestry')
        seen.add(ident)
        directory, status = _job(root, ident)
        if status.get('status') != 'complete':
            raise HistoryError('Only completed workshop worlds can be kept for stories')
        path = _ui()._inside(directory, directory / 'checkpoint.mores')
        sim, tracker, _ = checkpoint.load(path)
        if sim.year != status.get('year') or sim.year != status.get('target_year'):
            raise HistoryError('Completed checkpoint year does not match the job')
        if expected_cfg is not None and _semantic_config(sim.cfg) != expected_cfg:
            raise HistoryError('Workshop ancestry changed simulation conditions')
        expected_cfg = _semantic_config(sim.cfg)
        origin_sha = status.get('parent_checkpoint_sha256')
        if origin_sha is not None:
            origin = _ui()._inside(directory, directory / 'origin.mores')
            if not origin.is_file() or _digest(origin) != origin_sha:
                raise HistoryError('Workshop continuation origin differs from its pinned parent')
        chain.append({'id': ident, 'year': sim.year, 'start_year': status.get('start_year', 0),
                      'path': path, 'sha256': _digest(path), 'origin_sha256': origin_sha})
        ident = status.get('parent_job_id')
    chain.reverse()
    for index, node in enumerate(chain):
        if node['start_year'] != (chain[index - 1]['year'] if index else 0):
            raise HistoryError('Workshop ancestry has a missing year boundary')
        if node['origin_sha256'] is not None and (not index or node['origin_sha256'] != chain[index - 1]['sha256']):
            raise HistoryError('Workshop continuation origin differs from its pinned parent')
    return chain


def _ancestry_digest(chain):
    records = [{key: value for key, value in node.items() if key != 'path'} for node in chain]
    return hashlib.sha256(json.dumps(records, sort_keys=True).encode()).hexdigest()


class _BatchConnection:
    """Keep the real sink's writes in the coordinator's atomic replay batch."""
    def __init__(self, connection):
        self.connection = connection

    def __getattr__(self, key):
        return getattr(self.connection, key)

    def commit(self):
        # Publication includes checkpoint and sink high-water state below.
        pass


def _publish(sink, sim, ident, source_sha, ancestry_sha, *, verified=False):
    sink.flush()
    # The checkpoint retains the evolving registry. The real sink publishes
    # variant rows once in finish(); its append-only COPY must not be repeated.
    progress = {'year': sim.year, 'sink': checkpoint.encode({name: getattr(sink, name) for name in _SINK_STATE})}
    payload = checkpoint.dumps(sim, narrator=sink._narrator, run_id=sink.run_id)
    sink.conn.execute('''insert into run_checkpoint(run_id,year,format_version,payload)
        values(%s,%s,%s,%s) on conflict(run_id) do update set year=excluded.year,
        format_version=excluded.format_version,payload=excluded.payload,saved_at=now()''',
        (sink.run_id, sim.year, checkpoint.VERSION, payload))
    sink.conn.execute('''update run set workshop_job_id=%s,workshop_checkpoint_sha256=%s,
        workshop_ancestry_sha256=%s,workshop_status=%s,workshop_progress=%s::jsonb,
        last_year=%s,keep=%s where id=%s''',
        (ident, source_sha, ancestry_sha, 'verified' if verified else 'replaying',
         json.dumps(progress), sim.year, verified, sink.run_id))
    sink.conn.connection.commit()


def _progress(directory, value):
    result = {**value, 'updated_at': _ui()._now()}
    _ui()._write_json(_ui()._inside(directory, directory / 'history-status.json'), result)
    return {key: value for key, value in result.items() if key != 'pid'}


def promote(root, ident, *, dsn=None, on_progress=None, guard=None):
    """Replay/resume one source into its unique DB run, then verify and keep it."""
    root = Path(root).resolve()
    directory, job = _job(root, ident)
    paths = {name: _ui()._inside(directory, directory / name) for name in (
        '.history-worker.lock', '.history-launch.lock', 'history-status.json')}
    progress = dict(status='replaying', year=0, target_year=job['year'],
                    run_id=None, pid=os.getpid())
    sink = None
    try:
        with _ui()._lock(paths['.history-worker.lock']):
            with _ui()._lock(paths['.history-launch.lock'], blocking=True):
                if guard is not None:
                    previous_path = paths['history-status.json']
                    if previous_path.is_file():
                        previous = _ui()._read_json(previous_path)
                        progress.update(year=previous.get('year', 0), run_id=previous.get('run_id'))
                    if not guard():
                        return _progress(directory, {**progress, 'status': 'paused'})
                _progress(directory, progress)
            chain = source_chain(root, ident)
            source_sha, ancestry_sha = chain[-1]['sha256'], _ancestry_digest(chain)
            expected, expected_tracker, _ = checkpoint.load(chain[-1]['path'])
            if expected_tracker is None:
                raise HistoryError('The saved world has no narrative checkpoint to verify')
            cfg = replace(expected.cfg, history=replace(expected.cfg.history, enabled=True))
            progress['checkpoint_sha256'] = source_sha
            if guard is not None and not guard():
                return _progress(directory, {**progress, 'status': 'paused'})
            sink = PostgresSink(db.resolve_dsn(dsn), cfg, keep=False,
                                note=f'Verified workshop history: {ident}', narrator=NarrativeTracker(cfg))
            connection = sink.conn
            # A session lock remains held across batch commits and UI restarts.
            lock_id = int.from_bytes(hashlib.sha256(('workshop-history:' + ident).encode()).digest()[:8], 'big', signed=True)
            if not connection.execute('select pg_try_advisory_lock(%s)', (lock_id,)).fetchone()[0]:
                raise HistoryError('This workshop history is already being recorded')
            row = connection.execute('''select id,keep,workshop_checkpoint_sha256,
                workshop_ancestry_sha256,workshop_status,workshop_progress
                from run where workshop_job_id=%s''', (ident,)).fetchone()
            sink.conn = _BatchConnection(connection)
            if row:
                run_id, kept, source, ancestry, status, replay = row
                if (source, ancestry) != (source_sha, ancestry_sha):
                    raise HistoryError('The workshop source differs from its recorded history')
                progress['run_id'] = run_id
                if status == 'verified' and kept:
                    return _progress(directory, {**progress, 'status': 'verified', 'year': expected.year,
                        'history_url': f'/api/workshop/jobs/{ident}/history'})
                if kept:
                    raise HistoryError('This unfinished history was kept outside the workshop; it will not be replaced')
                saved = connection.execute('select payload from run_checkpoint where run_id=%s', (run_id,)).fetchone()
                if saved is None or not replay:
                    raise HistoryError('The recorded replay has no recoverable checkpoint')
                sim, tracker, metadata = checkpoint.loads(bytes(saved[0]))
                if metadata['run_id'] != run_id or sim.year != replay['year']:
                    raise HistoryError('Replay checkpoint identity does not match its history')
                if _semantic_config(sim.cfg) != _semantic_config(expected.cfg):
                    raise HistoryError('Replay configuration differs from its source')
                sink.run_id, sink._registry, sink._narrator = run_id, sim.variants, tracker
                restored_sink = checkpoint.decode(replay['sink'])
                for name, value in restored_sink.items():
                    if name not in _SINK_STATE:
                        raise HistoryError('Unsupported replay sink state')
                    setattr(sink, name, value)
                if '_ecology_snapshotted' not in restored_sink:
                    # Earlier replay checkpoints predate this bookkeeping.
                    # Recover only rows actually committed, never invent dates.
                    sink._ecology_snapshotted = {row[0] for row in connection.execute(
                        'select year from public.ecology_snapshot where run_id=%s', (run_id,)).fetchall()}
                if '_community_snapshotted' not in restored_sink:
                    sink._community_snapshotted = {row[0] for row in connection.execute(
                        'select year from public.community_snapshot where run_id=%s', (run_id,)).fetchall()}
                if '_life_snapshotted' not in restored_sink:
                    sink._life_snapshotted = {row[0] for row in connection.execute(
                        'select year from public.life_snapshot where run_id=%s', (run_id,)).fetchall()}
            else:
                sim = Simulation(cfg, terrain_field=expected.field)
                sink.begin(sim)
                progress['run_id'] = sink.run_id
                _publish(sink, sim, ident, source_sha, ancestry_sha)
            progress.update(year=sim.year, run_id=sink.run_id)
            _progress(directory, progress)
            boundaries = {node['year']: node for node in chain[:-1]}
            # Existing committed batches were checked before publication; verify
            # the next ancestor boundary as replay crosses it.
            while sim.year < expected.year:
                if guard is not None and not guard():
                    _publish(sink, sim, ident, source_sha, ancestry_sha)
                    progress.update(status='paused', year=sim.year, run_id=sink.run_id)
                    result = _progress(directory, progress)
                    if on_progress:
                        on_progress({**progress})
                    return result
                sink.record(sim, sim.step())
                if sim.year in boundaries:
                    node = boundaries[sim.year]
                    if _digest(node['path']) != node['sha256']:
                        raise HistoryError('Workshop ancestry changed during replay')
                    parent, parent_tracker, _ = checkpoint.load(node['path'])
                    assert_equivalent(sim, sink._narrator, parent, parent_tracker)
                if sim.year % BATCH_YEARS == 0 and sim.year < expected.year:
                    _publish(sink, sim, ident, source_sha, ancestry_sha)
                    progress.update(year=sim.year, run_id=sink.run_id)
                    _progress(directory, progress)
                    if on_progress:
                        on_progress({**progress})
            if guard is not None and not guard():
                _publish(sink, sim, ident, source_sha, ancestry_sha)
                progress.update(status='paused', year=sim.year, run_id=sink.run_id)
                result = _progress(directory, progress)
                if on_progress:
                    on_progress({**progress})
                return result
            if _digest(chain[-1]['path']) != source_sha:
                raise HistoryError('Workshop source changed during replay')
            assert_equivalent(sim, sink._narrator, expected, expected_tracker)
            sink.finish(sim)
            _publish(sink, sim, ident, source_sha, ancestry_sha, verified=True)
            return _progress(directory, {**progress, 'status': 'verified', 'year': sim.year,
                'run_id': sink.run_id, 'history_url': f'/api/workshop/jobs/{ident}/history'})
    except HTTPException:
        raise
    except Exception as exc:
        if sink is not None:
            sink.conn.rollback()
            if sink.run_id is not None:
                sink.conn.execute("update run set workshop_status='failed' where id=%s and workshop_job_id=%s and not keep", (sink.run_id, ident))
                raw = getattr(sink.conn, 'connection', sink.conn)
                raw.commit()
        _progress(directory, {**progress, 'status': 'failed',
                  'error': str(exc) if isinstance(exc, HistoryError) else 'History recording stopped; its committed progress is retained.'})
        raise
    finally:
        if sink is not None:
            sink.close()


def history_status(root, ident):
    directory, job = _job(root, ident)
    path = _ui()._inside(directory, directory / 'history-status.json')
    if not path.is_file():
        return {'status': 'not_kept', 'year': 0, 'target_year': job['year'], 'run_id': None}
    status = _ui()._read_json(path)
    if status.get('status') in {'queued', 'replaying'} and not _ui()._pid_alive(status.get('pid')):
        status = {**status, 'status': 'interrupted', 'error': 'History recording stopped; retry resumes its committed progress.'}
    return {key: value for key, value in status.items() if key != 'pid'}


def start(root, ident):
    directory, job = _job(root, ident)
    paths = {name: _ui()._inside(directory, directory / name) for name in (
        '.history-launch.lock', '.history-worker.lock', 'history-status.json',
        'history-worker.log')}
    if job.get('autopilot_id'):
        from .workshop_autopilot import controls_owned
        if controls_owned(root, job['autopilot_id']):
            raise HTTPException(409, 'This history belongs to an unfinished Autopilot run. Use its Autopilot controls to resume within its limits.')
    if job.get('status') != 'complete':
        raise HistoryError('Only completed workshop worlds can be kept for stories')
    with _ui()._lock(paths['.history-launch.lock']):
        current = history_status(root, ident)
        if current['status'] in {'queued', 'replaying', 'verified'}:
            return current
        with _ui()._lock(paths['.history-worker.lock']):
            pass
        value = {**current, 'status': 'queued', 'pid': os.getpid(), 'error': None}
        _progress(directory, value)
        command = [sys.executable, '-m', 'mores.workshop_history', '--root', str(Path(root).resolve()), '--keep-job', ident]
        if sys.platform == 'darwin' and shutil.which('caffeinate'):
            command = [shutil.which('caffeinate'), '-i', *command]
        environment = os.environ.copy()
        environment['PYTHONPATH'] = str(Path(__file__).resolve().parent.parent)
        try:
            with paths['history-worker.log'].open('a') as log:
                child = subprocess.Popen(command, cwd=root, env=environment, stdin=subprocess.DEVNULL,
                                         stdout=log, stderr=subprocess.STDOUT, start_new_session=True, close_fds=True)
            return _progress(directory, {**value, 'pid': child.pid})
        except OSError:
            _progress(directory, {**value, 'status': 'failed', 'error': 'Could not start history recording'})
            raise HistoryError('Could not start history recording') from None


def history_summary(root, ident, *, dsn=None, offset=0, limit=100):
    _job(root, ident)
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 200:
        raise HistoryError('Invalid history page')
    with db.connect(db.resolve_dsn(dsn)) as conn:
        conn.execute('set transaction read only')
        conn.execute("set local statement_timeout = '5s'")
        row = conn.execute("select id,label,last_year from run where workshop_job_id=%s and workshop_status='verified' and keep", (ident,)).fetchone()
        if row is None:
            raise HistoryError('This world has no verified story history yet')
        run_id, label, year = row
        from .place_names import from_database
        place_names = from_database(conn, run_id)
        population, settlements = conn.execute('select coalesce(sum(population),0),count(*) from culture_snapshot where run_id=%s and year=%s', (run_id, year)).fetchone()
        total = conn.execute('select count(*) from narrative_event where run_id=%s', (run_id,)).fetchone()[0]
        rows = conn.execute('''select id,year,type,settlement_id,other_id,dimension,
            from_value,to_value,trigger,magnitude,detail from narrative_event
            where run_id=%s order by year desc,id desc limit %s offset %s''', (run_id, limit, offset)).fetchall()
    names = ('event_id', 'year', 'type', 'settlement', 'other', 'dimension', 'from_value', 'to_value', 'trigger', 'magnitude', 'detail')
    events = []
    for row in reversed(rows):
        event = dict(zip(names, row))
        events.append(place_names.project({**event, 'id': f'event:{event["event_id"]}', 'text': narrate(event),
                       'citation': {'run_id': run_id, 'event_id': event['event_id']}}, event['year']))
    return {'run_id': run_id, 'label': label, 'year': year, 'population': int(population),
            'settlements': settlements, 'summary': f'Year {year}: {population} people in {settlements} settlements. History verified against the saved world.',
            'events': events, 'total_events': total, 'offset': offset, 'limit': limit,
            'next_offset': offset + len(rows) if offset + len(rows) < total else None}


def install_routes(router, workshop):
    @router.post('/jobs/{ident}/keep')
    async def keep(ident: str, request: Request):
        _ui()._trusted_host(request)
        body = await _ui()._body(request)
        if body:
            raise HTTPException(422, 'Keep for stories does not accept additional settings')
        try:
            return await run_in_threadpool(start, workshop.root, ident)
        except HistoryError as exc:
            raise HTTPException(409, str(exc)) from None

    @router.get('/jobs/{ident}/history-status')
    def status(ident: str, request: Request):
        _ui()._trusted_host(request)
        return history_status(workshop.root, ident)

    @router.get('/jobs/{ident}/history')
    def history(ident: str, request: Request, offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=200)):
        _ui()._trusted_host(request)
        try:
            return history_summary(workshop.root, ident, offset=offset, limit=limit)
        except HistoryError as exc:
            raise HTTPException(409, str(exc)) from None
        except db.DatabaseError:
            raise HTTPException(503, 'The history database is unavailable') from None


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument('--keep-job', required=True)
    arguments = parser.parse_args()
    promote(arguments.root, arguments.keep_job)
