"""connection and migrations. plain sql, psycopg, no orm.

migrations are numbered, forward-only files in migrations/. applying one
records its filename in schema_migrations; anything unrecorded gets applied in
filename order. there are no down-migrations — to undo something, write the
next migration.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

import psycopg

DSN_ENV = "MORES_DATABASE_URL"
MIGRATION_PATTERN = re.compile(r"^(\d{3})_[a-z0-9_]+\.sql$")


class DatabaseError(RuntimeError):
    """something the caller can act on, phrased for a human."""


def migrations_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "migrations"


def _read_dotenv(path: Path, key: str) -> str | None:
    """read one key out of a .env file.

    deliberately tiny and dependency-free: `KEY=value`, `#` comments, optional
    `export`, optional surrounding quotes. the real environment always wins.
    """
    if not path.is_file():
        return None
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :]
        name, _, value = line.partition("=")
        if name.strip() == key:
            return value.strip().strip('"').strip("'")
    return None


def _from_dotenv(key: str) -> str | None:
    return _read_dotenv(Path(__file__).resolve().parent.parent / ".env", key)


def resolve_dsn(explicit: str | None = None, env_var: str = DSN_ENV) -> str:
    dsn = explicit or os.environ.get(env_var) or _from_dotenv(env_var)
    if not dsn:
        raise DatabaseError(
            f"no database url. set {env_var} in the environment or in .env "
            f"(see .env.example), or pass --dsn."
        )
    return dsn


def connect(dsn: str) -> psycopg.Connection:
    try:
        return psycopg.connect(dsn, autocommit=False)
    except psycopg.OperationalError as exc:
        raise DatabaseError(f"cannot reach postgres: {exc}".strip()) from None


@dataclass(frozen=True)
class Migration:
    number: int
    filename: str
    sql: str


def discover() -> list[Migration]:
    directory = migrations_dir()
    if not directory.is_dir():
        raise DatabaseError(f"no migrations directory at {directory}")
    found: list[Migration] = []
    seen: dict[int, str] = {}
    for path in sorted(directory.iterdir()):
        if path.suffix != ".sql":
            continue
        match = MIGRATION_PATTERN.match(path.name)
        if not match:
            raise DatabaseError(
                f"{path.name}: migrations must be named NNN_slug.sql (three digits, "
                f"lowercase slug)"
            )
        number = int(match.group(1))
        if number in seen:
            raise DatabaseError(
                f"duplicate migration number {number:03d}: {seen[number]} and {path.name}"
            )
        seen[number] = path.name
        found.append(Migration(number=number, filename=path.name, sql=path.read_text()))
    return found


def applied(conn: psycopg.Connection) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            """
            create table if not exists schema_migrations (
                filename   text primary key,
                applied_at timestamptz not null default now()
            )
            """
        )
        cur.execute("select filename from schema_migrations")
        return {row[0] for row in cur.fetchall()}


def migrate(conn: psycopg.Connection) -> list[str]:
    """apply every migration not yet recorded. returns what it applied."""
    done = applied(conn)
    conn.commit()
    pending = [m for m in discover() if m.filename not in done]
    for migration in pending:
        with conn.cursor() as cur:
            cur.execute(migration.sql)
            cur.execute(
                "insert into schema_migrations (filename) values (%s)", (migration.filename,)
            )
        conn.commit()
    return [m.filename for m in pending]


def prune(conn: psycopg.Connection, dry_run: bool = False) -> list[tuple]:
    """delete scratch runs and everything they produced.

    every history table cascades from run(id), so one delete takes the whole
    run with it. Workshop replays remain unkept until exact verification,
    but their owned rows are durable recovery state rather than scratch.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            select id, label, seed, last_year, started_at::timestamp(0),
                   (select count(*) from narrative_event e where e.run_id = run.id)
              from run
             where not keep and workshop_job_id is null
             order by started_at
            """
        )
        doomed = cur.fetchall()
        if doomed and not dry_run:
            cur.execute("delete from run where not keep and workshop_job_id is null")
    if dry_run:
        conn.rollback()
    else:
        conn.commit()
    return doomed


def set_keep(conn: psycopg.Connection, run_id: int, keep: bool, note: str | None = None) -> bool:
    with conn.cursor() as cur:
        if note is None:
            cur.execute("update run set keep = %s where id = %s", (keep, run_id))
        else:
            cur.execute(
                "update run set keep = %s, note = %s where id = %s", (keep, note, run_id)
            )
        changed = cur.rowcount > 0
    conn.commit()
    return changed


def status(conn: psycopg.Connection) -> list[tuple[str, bool]]:
    done = applied(conn)
    conn.commit()
    return [(m.filename, m.filename in done) for m in discover()]
