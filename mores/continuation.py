"""Continue worlds without rewriting their parents or regenerating cached names."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import tomllib
import weakref

from psycopg import sql

from . import checkpoint, config, db
from .engine import Simulation
from .narrative import NarrativeTracker
from .traits import dominant


class ContinuationError(ValueError):
    pass


def changed_config(cfg, path):
    """A hand-editable TOML file containing only the conditions being changed."""
    changes = tomllib.loads(Path(path).read_text())
    allowed = {"war", "weather", "migration", "culture", "alliance", "secession",
               "population", "settlements", "advancement", "trade", "disease", "ecology", "community", "life"}
    if set(changes) - allowed:
        raise ContinuationError("changes may adjust simulation conditions, not world identity or providers")
    record = cfg.describe()
    for section, fields in changes.items():
        if not isinstance(fields, dict):
            raise ContinuationError(f"{section} must be a table")
        for key, value in fields.items():
            full = f"{section}.{key}"
            if full not in record:
                raise ContinuationError(f"unknown condition: {full}")
            record[full] = value
    record["source"] = str(path)
    return config.from_record(record)


def _assert_recorded_state(conn, run_id, sim):
    with conn.cursor() as cur:
        cur.execute("select settlement_id,population,traits from public.culture_snapshot where run_id=%s and year=%s order by settlement_id", (run_id, sim.year))
        expected = cur.fetchall()
    living = sim.pop.living()
    homes = sim.pop.settlement[living]
    actual = []
    for settlement in sim.st.living().tolist():
        members = living[homes == settlement]
        if not members.size:
            continue
        values = dominant(sim.pop.traits[members], sim.value_counts)
        traits = {name: sim.variants.label(d, int(values[d])) for d, name in enumerate(sim.schema.names)}
        actual.append((settlement, int(members.size), traits))
    if expected != actual:
        raise ContinuationError(f"reconstructed year {sim.year} does not match run {run_id}; parent unchanged")
    if getattr(sim, "ecology", None) is not None:
        from .ecology import payload
        row = conn.execute('select detail from public.ecology_snapshot where run_id=%s and year=%s',
                           (run_id, sim.year)).fetchone()
        if row is None or row[0] != payload(sim):
            raise ContinuationError(f"reconstructed ecology at year {sim.year} does not match run {run_id}; parent unchanged")
    if getattr(sim, "community", None) is not None:
        from .community import payload
        row = conn.execute('select detail from public.community_snapshot where run_id=%s and year=%s',
                           (run_id, sim.year)).fetchone()
        if row is None or row[0] != payload(sim):
            raise ContinuationError(f"reconstructed community at year {sim.year} does not match run {run_id}; parent unchanged")
    if getattr(sim, 'life', None) is not None:
        from .life import payload
        row = conn.execute('select detail from public.life_snapshot where run_id=%s and year=%s',
                           (run_id, sim.year)).fetchone()
        if row is None or row[0] != payload(sim):
            raise ContinuationError(f'reconstructed personal lives at year {sim.year} do not match run {run_id}; parent unchanged')


def reconstruct(conn, run_id, *, progress_path=None, on_progress=None):
    """Replay a legacy root from its recorded seed; validate against stored censuses."""
    with conn.cursor() as cur:
        cur.execute("select config,last_year,parent_run_id,finished_at from public.run where id=%s", (run_id,))
        row = cur.fetchone()
    if row is None or row[3] is None:
        raise ContinuationError("reconstruction requires a finished recorded run")
    if row[2] is not None:
        raise ContinuationError("a child run must have its own checkpoint; reconstruct its parent separately")
    cfg, last_year = config.from_record(row[0]), row[1]
    sim, tracker = Simulation(cfg), NarrativeTracker(cfg) if cfg.narrative.enabled else None
    if tracker:
        tracker.initial(sim)
    if progress_path and Path(progress_path).exists():
        sim, tracker, metadata = checkpoint.load(progress_path)
        if metadata["run_id"] != run_id or sim.cfg.describe() != cfg.describe() or sim.year > last_year:
            raise ContinuationError("reconstruction progress belongs to another run")
    with conn.cursor() as cur:
        cur.execute("select distinct year from public.culture_snapshot where run_id=%s order by year", (run_id,))
        census_years = {r[0] for r in cur.fetchall()}
    while sim.year < last_year:
        events = sim.step()
        if tracker:
            tracker.observe(sim, events)
        if sim.year in census_years:
            _assert_recorded_state(conn, run_id, sim)
        if sim.year % 100 == 0:
            if progress_path:
                checkpoint.save(sim, progress_path, narrator=tracker, run_id=run_id)
            if on_progress:
                on_progress(sim)
    _assert_recorded_state(conn, run_id, sim)
    if progress_path:
        checkpoint.save(sim, progress_path, narrator=tracker, run_id=run_id)
    return sim, tracker


def restore_run(conn, run_id, *, progress_path=None, on_progress=None):
    with conn.cursor() as cur:
        cur.execute("select payload from public.run_checkpoint where run_id=%s", (run_id,))
        row = cur.fetchone()
    if row:
        sim, narrator, metadata = checkpoint.loads(bytes(row[0]))
        if metadata["run_id"] != run_id:
            raise ContinuationError("checkpoint run identity does not match")
        return sim, narrator
    return reconstruct(conn, run_id, progress_path=progress_path, on_progress=on_progress)


def register_checkpoint(conn, run_id, sim, narrator=None):
    """Store a verified final checkpoint without changing any historical row."""
    with conn.cursor() as cur:
        cur.execute("select config,last_year,finished_at from public.run where id=%s for share", (run_id,))
        row = cur.fetchone()
        if row is None or row[2] is None or row[1] != sim.year:
            raise ContinuationError("register only a finished world's final checkpoint")
        if config.from_record(row[0]).describe() != sim.cfg.describe():
            raise ContinuationError("checkpoint conditions differ from the recorded run")
        _assert_recorded_state(conn, run_id, sim)
        cur.execute("""insert into public.run_checkpoint(run_id,year,format_version,payload)
            values(%s,%s,%s,%s) on conflict(run_id) do update set year=excluded.year,
            format_version=excluded.format_version,payload=excluded.payload,saved_at=now()""",
            (run_id, sim.year, checkpoint.VERSION, checkpoint.dumps(sim, narrator=narrator, run_id=run_id)))
    conn.commit()


def continue_run(dsn, parent_id, *, years, changes=None, out=None, progress_path=None, on_progress=None):
    if type(years) is not int or years < 1:
        raise ContinuationError("continuation years must be positive")
    with db.connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute("select keep,last_year,finished_at from public.run where id=%s", (parent_id,))
            parent = cur.fetchone()
        if parent is None or not parent[0] or parent[2] is None:
            raise ContinuationError("continue a finished, kept run")
        sim, narrator = restore_run(conn, parent_id, progress_path=progress_path, on_progress=on_progress)
    if sim.year != parent[1]:
        raise ContinuationError("checkpoint year differs from the parent's final year")
    if changes:
        cfg = changed_config(sim.cfg, changes)
        sim, narrator, _ = checkpoint.loads(checkpoint.dumps(sim, narrator=narrator, run_id=parent_id), config_override=cfg)
    sim.cfg = replace(sim.cfg, history=replace(sim.cfg.history, enabled=True))
    from .history import PostgresSink
    sink = PostgresSink(dsn, sim.cfg, keep=True, note=f"continued from run {parent_id}", parent_run_id=parent_id, narrator=narrator)
    try:
        sink.begin(sim)
        final_year = sim.year + years
        for _ in range(years):
            sink.record(sim, sim.step())
            if on_progress and (sim.year % 10 == 0 or sim.year == final_year):
                on_progress(sim)
        sink.finish(sim)
        if out:
            checkpoint.save(sim, out, narrator=sink._narrator, run_id=sink.run_id)
        return sink.run_id
    finally:
        sink.close()


_READ_KEYS = {
    "settlement": ("id",), "region": ("id",), "settlement_region": ("settlement_id",),
    "trait_variant": ("dimension", "variant_id"),
    "culture_snapshot": ("year", "settlement_id"),
    "culture_census": ("year", "settlement_id", "dimension", "value"),
    "ecology_snapshot": ("year",),
    "community_snapshot": ("year",),
    "life_snapshot": ("year",),
    "life_event": (), "settlement_event": (), "trait_change": (),
    "narrative_event": (), "narrative_cause": (), "narrative_principal": (),
}
_SCOPED = weakref.WeakKeyDictionary()


def prepare_reads(conn, run_id):
    """Connection-local, read-only history views; no shared tables are changed.

    Earlier event IDs remain stable, so inherited cached prose retains its sources.
    Sinks use separate connections. Only the small flavor caches are copied to a
    child; the large history remains owned by its original run.
    """
    if _SCOPED.get(conn) == run_id:
        # A rollback can remove temporary views while leaving the Python cache.
        row = conn.execute("select parent_run_id from public.run where id=%s", (run_id,)).fetchone()
        if row and (row[0] is None or conn.execute("select to_regclass('pg_temp.narrative_event')").fetchone()[0] is not None):
            return
    chain, seen, cutoff = [], set(), None
    with conn.cursor() as cur:
        current = run_id
        while current is not None:
            if current in seen:
                raise ContinuationError("cyclic run ancestry")
            seen.add(current)
            cur.execute("select parent_run_id,start_year,last_year from public.run where id=%s", (current,))
            row = cur.fetchone()
            if row is None:
                raise ContinuationError(f"no run {current}")
            parent, start, last = row
            chain.append((current, start, last if cutoff is None else min(last, cutoff)))
            cutoff, current = start, parent
        if conn in _SCOPED:
            for table in _READ_KEYS:
                cur.execute(sql.SQL("drop view if exists pg_temp.{}").format(sql.Identifier(table)))
        if len(chain) == 1:
            _SCOPED[conn] = run_id
            return
        for table, keys in _READ_KEYS.items():
            cur.execute("select column_name from information_schema.columns where table_schema='public' and table_name=%s order by ordinal_position", (table,))
            columns = [row[0] for row in cur.fetchall()]
            parts = []
            for depth, (source, start, stop) in enumerate(chain):
                projected = sql.SQL(",").join(
                    sql.SQL("{}::bigint as run_id").format(sql.Literal(run_id)) if name == "run_id" else sql.Identifier(name)
                    for name in columns
                )
                condition = sql.SQL("run_id={}").format(sql.Literal(source))
                # Event dates can precede the run boundary: an extinction is
                # dated to the last holder's disappearance, then confirmed
                # years later. Run ownership, not the event's date, determines
                # which immutable branch supplies events and their evidence.
                if keys and "year" in columns:
                    condition += sql.SQL(" and year between {} and {}").format(sql.Literal(start), sql.Literal(stop))
                parts.append(sql.SQL("select {}, {} as _depth from public.{} where {}").format(projected, sql.Literal(depth), sql.Identifier(table), condition))
            fields = sql.SQL(",").join(map(sql.Identifier, columns))
            distinct = sql.SQL("")
            order = sql.SQL("")
            if keys:
                key_sql = sql.SQL(",").join(map(sql.Identifier, keys))
                distinct = sql.SQL("distinct on ({}) ").format(key_sql)
                order = sql.SQL(" order by {},_depth").format(key_sql)
            cur.execute(sql.SQL("create temp view {} as select {}{} from ({}) inherited{}").format(
                sql.Identifier(table), distinct, fields, sql.SQL(" union all ").join(parts), order))
    _SCOPED[conn] = run_id
