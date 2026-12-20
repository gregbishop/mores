"""running the example queries in queries/*.sql.

they are plain sql files with named parameters, so they work identically from
psql, pgadmin, or here — this module just fills in sensible defaults for
run_id and year so a question can be asked without looking anything up first.
"""

from __future__ import annotations

from pathlib import Path

import psycopg

from .db import DatabaseError


def queries_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "queries"


def available() -> list[str]:
    directory = queries_dir()
    if not directory.is_dir():
        return []
    return sorted(p.stem for p in directory.glob("*.sql"))


def load(name: str) -> str:
    path = queries_dir() / f"{name}.sql"
    if not path.is_file():
        raise DatabaseError(f"no query named {name!r}. available: {', '.join(available())}")
    return path.read_text()


def summary(name: str) -> str:
    """the first comment line of a query, used for --list."""
    for line in load(name).splitlines():
        stripped = line.strip()
        if stripped.startswith("--"):
            text = stripped.lstrip("-").strip()
            if text:
                return text
    return ""


def latest_run(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute("select id from run order by started_at desc limit 1")
        row = cur.fetchone()
    if row is None:
        raise DatabaseError("no runs logged yet — run with --log first")
    return row[0]


def latest_year(conn: psycopg.Connection, run_id: int) -> int:
    with conn.cursor() as cur:
        cur.execute("select max(year) from culture_snapshot where run_id = %s", (run_id,))
        row = cur.fetchone()
    if row is None or row[0] is None:
        raise DatabaseError(f"run {run_id} has no culture snapshots")
    return row[0]


def run(conn: psycopg.Connection, name: str, params: dict) -> tuple[list[str], list[tuple]]:
    params = {"types": None, **params}
    if params.get("run_id") is not None:
        from .continuation import prepare_reads
        prepare_reads(conn, params["run_id"])
    sql = load(name)
    with conn.cursor() as cur:
        try:
            cur.execute(sql, params)
        except psycopg.errors.UndefinedParameter as exc:
            raise DatabaseError(f"{name}: {exc}") from None
        columns = [d.name for d in cur.description]
        return columns, cur.fetchall()


def format_table(columns: list[str], rows: list[tuple], limit: int = 60) -> str:
    if not rows:
        return "(no rows)"
    shown = rows[:limit]
    cells = [[("" if v is None else str(v)) for v in row] for row in shown]
    widths = [
        max(len(columns[i]), max((len(row[i]) for row in cells), default=0))
        for i in range(len(columns))
    ]
    out = ["  ".join(c.ljust(w) for c, w in zip(columns, widths))]
    out.append("  ".join("-" * w for w in widths))
    for row in cells:
        out.append("  ".join(c.ljust(w) for c, w in zip(row, widths)))
    if len(rows) > limit:
        out.append(f"... {len(rows) - limit} more rows")
    return "\n".join(out)
