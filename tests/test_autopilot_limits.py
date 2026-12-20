"""Limits count only owned data and survive a stopped worker's restart."""
import json
import os
from types import SimpleNamespace

import pytest


def make_budget(tmp_path, monkeypatch, **limits):
    from mores import workshop_limits
    clock = [100.0]
    monkeypatch.setattr(workshop_limits.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(workshop_limits.shutil, 'disk_usage', lambda _: SimpleNamespace(free=10**12))
    directory = tmp_path / 'reports/workshop-autopilot/sample'
    directory.mkdir(parents=True)
    plan = {'limits': {'max_minutes': 480, 'max_storage_mb': 4096, **limits},
            'generation_id': 'owned-world', 'job_id': 'owned-history'}
    progress = {'id': 'sample', 'status': 'running', 'stage': 'simulation', 'elapsed_seconds': 30}
    return workshop_limits.Budget(tmp_path, directory, plan, progress), clock, plan, progress


def test_active_time_carries_forward_without_counting_paused_wall_time(tmp_path, monkeypatch):
    budget, clock, plan, progress = make_budget(tmp_path, monkeypatch, max_minutes=1)
    assert budget.check()
    clock[0] += 29
    assert budget.check()
    assert progress['elapsed_seconds'] == 59
    clock[0] += 1
    assert not budget.check()
    assert budget.reason == 'time_limit'
    assert json.loads((budget.directory / 'status.json').read_text())['elapsed_seconds'] == 60
    plan['limits']['max_minutes'] = 2
    clock[0] += 10000
    from mores.workshop_limits import Budget
    resumed = Budget(tmp_path, budget.directory, plan, progress)
    assert resumed.check()
    assert progress['elapsed_seconds'] == 60


def test_file_accounting_deduplicates_hardlinks_and_ignores_unowned_worlds(tmp_path, monkeypatch):
    budget, _, _, progress = make_budget(tmp_path, monkeypatch)
    generation = tmp_path / 'reports/workshop-generations/owned-world/attempt-one'
    generation.mkdir(parents=True)
    source = generation / 'world.npz'
    source.write_bytes(b'a' * 1200)
    published = tmp_path / 'worlds/owned-world'
    published.mkdir(parents=True)
    os.link(source, published / source.name)
    unrelated = tmp_path / 'worlds/someone-elses-world'
    unrelated.mkdir()
    (unrelated / 'world.npz').write_bytes(b'b' * 10000)
    assert budget.check()
    assert progress['file_storage_bytes'] == 1200
    assert progress['storage_bytes'] == 1200


def test_external_symlink_fails_closed_without_scanning_its_target(tmp_path, monkeypatch):
    budget, _, _, _ = make_budget(tmp_path, monkeypatch)
    (budget.directory / 'external').symlink_to('/etc')
    assert not budget.check()
    assert budget.reason == 'measurement_failed'


def test_pause_marker_is_checked_even_inside_heartbeat_window(tmp_path, monkeypatch):
    budget, _, _, _ = make_budget(tmp_path, monkeypatch)
    assert budget.check()
    (budget.directory / 'pause.request').touch()
    assert not budget.check()
    assert budget.reason == 'user_pause'


def test_saved_data_limit_and_checkpoint_disk_reserve_are_distinct(tmp_path, monkeypatch):
    from mores import workshop_limits
    budget, clock, _, progress = make_budget(tmp_path, monkeypatch, max_storage_mb=1)
    (budget.directory / 'checkpoint.mores').write_bytes(b'x' * (1024 * 1024))
    assert not budget.check()
    assert budget.reason == 'storage_limit'
    budget.plan['limits']['max_storage_mb'] = 10
    monkeypatch.setattr(workshop_limits.shutil, 'disk_usage', lambda _: SimpleNamespace(free=100))
    clock[0] += 1
    assert not budget.check(force=True)
    assert budget.reason == 'disk_space'
    assert progress['storage_bytes'] >= 1024 * 1024


def test_database_accounting_is_cached_and_uses_only_owned_run(tmp_path, monkeypatch):
    from mores import workshop_limits
    budget, clock, _, progress = make_budget(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(workshop_limits, '_database_bytes', lambda dsn, ident, run_id: calls.append((ident, run_id)) or 4500)
    progress['run_id'] = 17
    assert budget.check()
    assert progress['database_storage_bytes'] == 4500
    clock[0] += 2
    assert budget.check()
    assert calls == [('owned-history', 17)]
    clock[0] += 10
    assert budget.check()
    assert len(calls) == 2


def test_committed_history_status_supplies_run_identity_before_callback(tmp_path, monkeypatch):
    from mores import workshop_limits
    budget, _, _, progress = make_budget(tmp_path, monkeypatch)
    history = tmp_path / 'worlds/workshop-runs/owned-history'
    history.mkdir(parents=True)
    (history / 'history-status.json').write_text(json.dumps({'status': 'replaying', 'run_id': 23}))
    calls = []
    monkeypatch.setattr(workshop_limits, '_database_bytes', lambda dsn, ident, run_id: calls.append((ident, run_id)) or 99)
    assert budget.check()
    assert calls == [('owned-history', 23)]
    assert progress['database_storage_bytes'] == 99


def test_measurement_failure_is_visible_and_not_treated_as_zero(tmp_path, monkeypatch):
    from mores import workshop_limits
    budget, _, _, progress = make_budget(tmp_path, monkeypatch)
    progress['run_id'] = 5
    def unavailable(*args):
        raise OSError('database is unavailable')
    monkeypatch.setattr(workshop_limits, '_database_bytes', unavailable)
    assert not budget.check()
    assert budget.reason == 'measurement_failed'
    assert 'measurement_error' in progress


def test_heartbeat_does_not_overwrite_new_coordinator_stage(tmp_path, monkeypatch):
    budget, clock, _, progress = make_budget(tmp_path, monkeypatch)
    assert budget.check()
    progress['stage'] = 'history'
    clock[0] += 1
    assert budget.check()
    assert json.loads((budget.directory / 'status.json').read_text())['stage'] == 'history'


def test_limit_remains_false_between_measurement_heartbeats(tmp_path, monkeypatch):
    budget, _, _, _ = make_budget(tmp_path, monkeypatch, max_storage_mb=1)
    (budget.directory / 'checkpoint.mores').write_bytes(b'x' * 1024 * 1024)
    assert not budget.check()
    assert not budget.check()
    assert budget.reason == 'storage_limit'


def test_owned_root_cannot_be_replaced_by_link_to_an_unowned_world(tmp_path, monkeypatch):
    budget, _, _, _ = make_budget(tmp_path, monkeypatch)
    unrelated = tmp_path / 'worlds/unrelated'
    unrelated.mkdir(parents=True)
    (unrelated / 'private-data').write_bytes(b'untouched')
    (tmp_path / 'worlds/owned-world').symlink_to(unrelated)
    assert not budget.check()
    assert budget.reason == 'measurement_failed'


def test_forced_heartbeat_keeps_database_cache_but_final_refresh_measures_again(tmp_path, monkeypatch):
    from mores import workshop_limits
    budget, clock, _, progress = make_budget(tmp_path, monkeypatch)
    progress['run_id'] = 13
    calls = []
    monkeypatch.setattr(workshop_limits, '_database_bytes', lambda *args: calls.append(args) or 100)
    assert budget.check(force=True)
    clock[0] += 1
    assert budget.check(force=True)
    assert len(calls) == 1
    assert budget.check(force=True, refresh_database=True)
    assert len(calls) == 2


def test_database_measurement_uses_read_only_connection_and_owned_parameterized_queries(monkeypatch):
    from mores import workshop_limits
    queries, options = [], []
    class Connection:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def execute(self, query, params=None):
            rendered = query if isinstance(query, str) else query.as_string()
            queries.append((rendered, params))
            if 'information_schema.columns' in rendered:
                assert 'array_agg(c.column_name::text order by c.ordinal_position)' in rendered
                return SimpleNamespace(fetchall=lambda: [('public', 'run', ['id', 'config']),
                    ('public', 'narrative_event', ['run_id', 'detail']),
                    ('public', 'run_checkpoint', ['run_id', 'payload'])])
            return SimpleNamespace(fetchone=lambda: (200,))
    monkeypatch.setattr(workshop_limits.db, 'resolve_dsn', lambda dsn: 'fake')
    monkeypatch.setattr(workshop_limits.psycopg, 'connect', lambda dsn, **kwargs: options.append(kwargs) or Connection())
    assert workshop_limits._database_bytes(None, 'owned-job', 17) == 600
    assert options[0]['connect_timeout'] == 5
    assert 'default_transaction_read_only=on' in options[0]['options']
    assert 'statement_timeout=2000' in options[0]['options']
    assert queries[0][1] == (17, 'owned-job')
    measured = [(query, params) for query, params in queries if 'coalesce(sum(' in query]
    assert len(measured) == 3
    assert any('pg_column_size(r."payload")' in query for query, _ in measured)
    assert 'pg_column_size(r)' not in ''.join(query for query, _ in measured)
    assert all(('where run_id=%s' in query and params == (17,)) or
               ('where id=%s and workshop_job_id=%s' in query and params == (17, 'owned-job'))
               for query, params in measured)


def test_measurement_time_counts_toward_active_limit(tmp_path, monkeypatch):
    from mores import workshop_limits
    budget, clock, _, progress = make_budget(tmp_path, monkeypatch, max_minutes=1)
    clock[0] += 29
    progress['run_id'] = 13
    def slow_measurement(*args):
        clock[0] += 2
        return 100
    monkeypatch.setattr(workshop_limits, '_database_bytes', slow_measurement)
    assert not budget.check()
    assert budget.reason == 'time_limit'
    assert progress['elapsed_seconds'] == 61


def test_free_space_reserves_checkpoint_replacement_plus_growth_headroom(tmp_path, monkeypatch):
    from mores import workshop_limits
    budget, _, _, _ = make_budget(tmp_path, monkeypatch)
    with (budget.directory / 'checkpoint.mores').open('wb') as stream:
        stream.truncate(70 * 1024 * 1024)
    monkeypatch.setattr(workshop_limits.shutil, 'disk_usage', lambda _: SimpleNamespace(free=100 * 1024 * 1024))
    assert not budget.check()
    assert budget.reason == 'disk_space'
