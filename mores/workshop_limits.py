"""Cooperative Autopilot time and saved-data limits.

Saved data is owned file content (hard links counted once) plus PostgreSQL column
data for the one owned history, including externally stored checkpoint payloads.
Indexes, row/filesystem metadata and backups are additional overhead. These are
checkpoint-boundary limits, not filesystem quotas: data saved during the cached
measurement window and its final durable checkpoint can cross the cap. Free-space
reserve protects the next atomic checkpoint on the work filesystem.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import stat
import time

import psycopg
from psycopg import sql

from . import db

HEARTBEAT_SECONDS = 1.0
DATABASE_SECONDS = 10.0
DISK_HEADROOM = 64 * 1024 * 1024
IDENT = re.compile(r'^[a-z0-9][a-z0-9-]{0,100}$')


def _database_bytes(dsn, ident, run_id):
    """Read only owned row data, with bounded connection/query deadlines."""
    with psycopg.connect(db.resolve_dsn(dsn), connect_timeout=5,
                         options='-c default_transaction_read_only=on -c statement_timeout=2000 -c lock_timeout=500') as connection:
        deadline = time.monotonic() + 5
        row = connection.execute('select 1 from public.run where id=%s and workshop_job_id=%s',
                                 (run_id, ident)).fetchone()
        if row is None:
            raise ValueError('Owned history identity could not be verified')
        total = 0
        # Schema-derived table names are quoted identifiers, never SQL values.
        # This includes checkpoint payloads and future run-owned data tables.
        tables = connection.execute("""select c.table_schema,c.table_name,array_agg(c.column_name::text order by c.ordinal_position)
            from information_schema.columns c join information_schema.tables t
            on (c.table_schema,c.table_name)=(t.table_schema,t.table_name)
            where c.table_schema='public' and t.table_type='BASE TABLE'
              and (c.table_name='run' or exists (select 1 from information_schema.columns owned
                   where (owned.table_schema,owned.table_name)=(c.table_schema,c.table_name)
                   and owned.column_name='run_id'))
            group by c.table_schema,c.table_name order by c.table_name""").fetchall()
        for schema, table, columns in tables:
            remaining = min(2000, int((deadline - time.monotonic()) * 1000))
            if remaining < 1:
                raise TimeoutError('History measurement exceeded its deadline')
            connection.execute("select set_config('statement_timeout',%s,true)", (str(remaining),))
            # Whole-record size can measure an external TOAST pointer. Sizing
            # each column asks PostgreSQL for that value's stored data size.
            fields = sql.SQL(' + ').join(sql.SQL('coalesce(pg_column_size(r.{}),0)::bigint').format(sql.Identifier(name))
                                        for name in columns)
            condition = sql.SQL('id=%s and workshop_job_id=%s' if table == 'run' else 'run_id=%s')
            params = (run_id, ident) if table == 'run' else (run_id,)
            query = sql.SQL('select coalesce(sum({}),0) from {} r where {}').format(fields, sql.Identifier(schema, table), condition)
            total += int(connection.execute(query, params).fetchone()[0])
        return total


class Budget:
    """A coordinator-owned progress dictionary and one active monotonic window."""
    def __init__(self, root, pipeline_dir, plan, progress, *, dsn=None):
        self.root = Path(root).resolve()
        self.directory = Path(pipeline_dir).absolute()
        self.plan, self.progress, self.dsn = plan, progress, dsn
        self.reason = None
        self.started = time.monotonic()
        self.carried_seconds = float(progress.get('elapsed_seconds', 0))
        self._last_heartbeat = float('-inf')
        self._last_database = float('-inf')
        self._database_identity = None
        self._database_size = 0
        self._checkpoint_size = 0

    def _paths(self):
        paths = [self.directory]
        for key, relative in (('generation_id', 'reports/workshop-generations'),
                              ('generation_id', 'worlds'), ('job_id', 'worlds/workshop-runs')):
            ident = self.plan.get(key)
            if ident is not None:
                if not isinstance(ident, str) or not IDENT.fullmatch(ident):
                    raise ValueError('Invalid owned artifact identity')
                paths.append(self.root / relative / ident)
        for path in paths:
            if not path.resolve().is_relative_to(self.root):
                raise ValueError('Owned artifact escapes the work directory')
            current = path
            while current.resolve() != self.root:
                if current.is_symlink():
                    raise ValueError('Owned artifact root cannot be a symbolic link')
                current = current.parent
        return paths

    def _file_bytes(self):
        paths = self._paths()
        boundaries = [path.resolve() for path in paths]
        seen, total, checkpoint_size = set(), 0, 0
        pending = list(paths)
        while pending:
            path = pending.pop()
            try:
                details = path.lstat()
            except FileNotFoundError:
                continue  # Atomic progress replacement may race a directory scan.
            if stat.S_ISLNK(details.st_mode):
                resolved = path.resolve(strict=True)
                if not any(resolved.is_relative_to(boundary) for boundary in boundaries):
                    raise ValueError('Owned artifact points outside owned data')
                pending.append(resolved)
                continue
            inode = (details.st_dev, details.st_ino)
            if inode in seen:
                continue
            seen.add(inode)
            if stat.S_ISDIR(details.st_mode):
                pending.extend(path.iterdir())
            elif stat.S_ISREG(details.st_mode):
                total += details.st_size
                if path.suffix == '.mores':
                    checkpoint_size = max(checkpoint_size, details.st_size)
            else:
                raise ValueError('Unsupported owned artifact type')
        self._checkpoint_size = checkpoint_size
        return total

    def _run_id(self):
        run_id = self.progress.get('run_id')
        if run_id is None and self.plan.get('job_id'):
            path = self.root / 'worlds/workshop-runs' / self.plan['job_id'] / 'history-status.json'
            if path.exists():
                # The file traversal has already verified ownership boundaries.
                run_id = json.loads(path.read_text()).get('run_id')
        if run_id is not None and (type(run_id) is not int or run_id < 1):
            raise ValueError('Invalid owned database identity')
        return run_id

    def _measure(self, now, refresh_database):
        files = self._file_bytes()
        run_id = self._run_id()
        identity = (self.plan.get('job_id'), run_id)
        if refresh_database or identity != self._database_identity or now - self._last_database >= DATABASE_SECONDS:
            if run_id is not None:
                if not identity[0]:
                    raise ValueError('Database run has no owned workshop job')
                self._database_size = _database_bytes(self.dsn, identity[0], run_id)
            else:
                self._database_size = 0
            self._database_identity, self._last_database = identity, now
        self.progress.update(storage_bytes=files + self._database_size,
                             file_storage_bytes=files, database_storage_bytes=self._database_size,
                             database_measurement_age_seconds=round(max(0, now - self._last_database), 3))
        self.progress.pop('measurement_error', None)

    def _write(self, now):
        from .worldui import _now, _write_json
        self.progress['updated_at'] = _now()
        _write_json(self.directory / 'status.json', self.progress)
        self._last_heartbeat = now

    def check(self, force=False, reserve_bytes=0, *, refresh_database=False):
        now = time.monotonic()
        self.progress['elapsed_seconds'] = round(self.carried_seconds + max(0, now - self.started), 3)
        previous_reason, self.reason = self.reason, None
        limits = self.plan.get('limits', {})
        due = force or refresh_database or now - self._last_heartbeat >= HEARTBEAT_SECONDS
        if (self.directory / 'pause.request').exists():
            self.reason = 'user_pause'
        elif self.progress['elapsed_seconds'] >= limits.get('max_minutes', 480) * 60:
            self.reason = 'time_limit'
        elif not due and previous_reason in {'storage_limit', 'disk_space', 'measurement_failed'}:
            self.reason = previous_reason
        if due or self.reason:
            try:
                self._measure(now, refresh_database)
                if self.reason is None and self.progress['storage_bytes'] >= limits.get('max_storage_mb', 4096) * 1024 * 1024:
                    self.reason = 'storage_limit'
                reserve = max(self._checkpoint_size, int(reserve_bytes)) + DISK_HEADROOM
                if self.reason is None and shutil.disk_usage(self.directory).free < reserve:
                    self.reason = 'disk_space'
            except (OSError, ValueError, RuntimeError, psycopg.Error) as exc:
                self.reason = self.reason or 'measurement_failed'
                # Connection strings and raw PostgreSQL messages never enter UI.
                self.progress['measurement_error'] = f'Saved-data measurement failed ({type(exc).__name__}). Resume retries the check.'
        now = time.monotonic()
        self.progress['elapsed_seconds'] = round(self.carried_seconds + max(0, now - self.started), 3)
        if self.reason is None and self.progress['elapsed_seconds'] >= limits.get('max_minutes', 480) * 60:
            self.reason = 'time_limit'
        if due or (self.reason is not None and self.reason != previous_reason):
            self._write(now)
        return self.reason is None

    def snapshot(self):
        return {key: self.progress.get(key, 0) for key in
                ('elapsed_seconds', 'storage_bytes', 'file_storage_bytes', 'database_storage_bytes')}
