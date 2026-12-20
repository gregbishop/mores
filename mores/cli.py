"""headless runner. phase 1 output is numbers on stdout."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

from . import config as config_mod
from . import db as db_mod
from .engine import Simulation
from .stats import HEADER, format_dimensions, format_lines, format_row, line_activity, measure
from .state import snapshot

DEFAULT_CONFIG = "config/mores.toml"


def _run(args: argparse.Namespace) -> int:
    try:
        cfg = config_mod.load(args.config)
    except config_mod.ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2

    overrides = {}
    if args.years is not None:
        overrides["years"] = args.years
    if args.seed is not None:
        overrides["seed"] = args.seed
    if args.report_every is not None:
        overrides["report_every"] = args.report_every
    if overrides:
        from dataclasses import replace

        cfg = replace(cfg, run=replace(cfg.run, **overrides))

    cfg = _history_config(cfg, args)

    from . import db, history

    try:
        sink = history.open_sink(cfg, args.dsn, keep=args.keep, note=args.note)
    except db.DatabaseError as exc:
        print(f"{exc}", file=sys.stderr)
        return 2

    sim = Simulation(cfg)
    metric_rng = np.random.default_rng(cfg.run.seed ^ 0x5EED)

    print(f"mores — run '{cfg.run.label}'  seed={cfg.run.seed}  config={cfg.source}")
    print(
        f"trait set {cfg.traits.fingerprint()}: {cfg.traits.n} dimensions, "
        f"{'×'.join(str(len(d.values)) for d in cfg.traits.dimensions)} "
        f"= {int(np.prod([len(d.values) for d in cfg.traits.dimensions])):,} possible cultures"
    )
    print()
    print(HEADER)

    started = time.perf_counter()
    totals = {
        "births": 0, "deaths": 0, "foundings": 0, "conquests": 0,
        "copies": 0, "mutations": 0, "alliances": 0, "secessions": 0,
    }

    def on_year(sim: Simulation, events) -> None:
        sink.record(sim, events)
        totals["births"] += events.births
        totals["deaths"] += events.deaths
        totals["copies"] += events.copies
        totals["mutations"] += events.mutations
        totals["foundings"] += len(events.foundings)
        totals["conquests"] += len(events.conquests)
        totals["alliances"] += len(events.alliances)
        totals["secessions"] += len(events.secessions)
        if sim.year % cfg.run.report_every == 0:
            report = measure(sim, rng=metric_rng)
            print(format_row(report))
            if args.dimensions:
                print(format_dimensions(report))

    sink.begin(sim)
    sim.run(cfg.run.years, on_year=on_year)
    sink.finish(sim)
    elapsed = time.perf_counter() - started

    final = measure(sim, rng=metric_rng)
    print()
    print(
        f"{cfg.run.years} years in {elapsed:.1f}s "
        f"({cfg.run.years / max(elapsed, 1e-9):.0f} years/s)"
    )
    print(
        f"births {totals['births']:,}  deaths {totals['deaths']:,}  "
        f"trait copies {totals['copies']:,}  mutations {totals['mutations']:,}  "
        f"foundings {totals['foundings']:,}  conquests {totals['conquests']:,}  "
        f"alliances {totals['alliances']:,}  secessions {totals['secessions']:,}"
    )
    print()
    print("final trait distribution:")
    print(format_dimensions(final))
    print()
    print("founding lines:")
    print(format_lines(line_activity(sim)))

    if args.snapshot:
        Path(args.snapshot).write_text(json.dumps(snapshot(sim), indent=2))
        print(f"\nwrote world snapshot to {args.snapshot}")
    if args.checkpoint:
        from .checkpoint import save
        save(sim, args.checkpoint, narrator=getattr(sink, "_narrator", None), run_id=sink.run_id)
        print(f"wrote resumable checkpoint to {args.checkpoint}")
    if getattr(sink, "run_id", None) is not None:
        retention = "keep" if args.keep else "scratch (mores db prune will delete it)"
        print(f"\nlogged to postgres as run {sink.run_id} — {retention}")
        print(f"  uv run mores narrate --run-id {sink.run_id}")
        if not args.keep:
            print(f"  uv run mores db keep --run-id {sink.run_id} --note '...'")
        sink.close()
    return 0


def _history_config(cfg, args: argparse.Namespace):
    """--log switches history on regardless of what the config file says."""
    from dataclasses import replace

    if getattr(args, "log", False) and not cfg.history.enabled:
        cfg = replace(cfg, history=replace(cfg.history, enabled=True))
    return cfg


def _db(args: argparse.Namespace) -> int:
    from . import db

    try:
        conn = db.connect(db.resolve_dsn(args.dsn))
    except db.DatabaseError as exc:
        print(f"{exc}", file=sys.stderr)
        return 2
    try:
        if args.action == "migrate":
            done = db.migrate(conn)
            if done:
                for name in done:
                    print(f"applied {name}")
            else:
                print("already up to date")
        elif args.action == "prune":
            doomed = db.prune(conn, dry_run=args.dry_run)
            if not doomed:
                print("no scratch runs to prune")
            else:
                for run_id, label, seed, years, started, events in doomed:
                    print(
                        f"{'would delete' if args.dry_run else 'deleted':>13}  "
                        f"run {run_id:<5} {label:<16} seed={seed} {years}y "
                        f"{events:,} events  {started}"
                    )
                verb = "would free" if args.dry_run else "deleted"
                print(f"\n{verb} {len(doomed)} scratch run(s)")
        elif args.action == "keep":
            if args.run_id is None:
                print("db keep needs --run-id", file=sys.stderr)
                return 2
            if db.set_keep(conn, args.run_id, True, args.note):
                print(f"run {args.run_id} marked keep")
            else:
                print(f"no run {args.run_id}", file=sys.stderr)
                return 1
        elif args.action == "scratch":
            if args.run_id is None:
                print("db scratch needs --run-id", file=sys.stderr)
                return 2
            if db.set_keep(conn, args.run_id, False, args.note):
                print(f"run {args.run_id} marked scratch")
            else:
                print(f"no run {args.run_id}", file=sys.stderr)
                return 1
        else:
            for name, is_applied in db.status(conn):
                print(f"{'applied' if is_applied else 'pending':>8}  {name}")
    except db.DatabaseError as exc:
        print(f"{exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    return 0


def _query(args: argparse.Namespace) -> int:
    from . import db, queries

    if args.list or not args.name:
        for name in queries.available():
            print(f"{name:<24}  {queries.summary(name)}")
        return 0

    try:
        conn = db.connect(db.resolve_dsn(args.dsn))
    except db.DatabaseError as exc:
        print(f"{exc}", file=sys.stderr)
        return 2
    try:
        run_id = args.run_id if args.run_id is not None else queries.latest_run(conn)
        params = {
            "run_id": run_id,
            "settlement": args.settlement,
            "limit": args.limit,
            "min_settlements": args.min_settlements,
            "dimension": args.dimension,
            "value": args.value,
            "from_year": args.from_year,
            "to_year": args.to_year,
            "per_type": args.per_type or 8,
            "types": None,
        }
        sql = queries.load(args.name)
        if "%(year)s" in sql:
            params["year"] = args.year if args.year is not None else queries.latest_year(conn, run_id)
        columns, rows = queries.run(conn, args.name, params)
        described = ", ".join(
            f"{k}={v}" for k, v in params.items() if v is not None and f"%({k})s" in sql
        )
        if args.name == "culture":
            print(_culture_portrait(conn, run_id, args.settlement, columns, rows))
        elif getattr(args, "format", "table") == "md":
            print(_chronicle_markdown(conn, run_id, columns, rows))
        else:
            print(f"# {args.name}  ({described})\n")
            print(queries.format_table(columns, rows, limit=args.rows))
    except db.DatabaseError as exc:
        print(f"{exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    return 0



def _chronicle_markdown(conn, run_id: int, columns, rows) -> str:
    """a chronicle as markdown prose rather than a table.

    the world's own names are bolded so a reader can find the customs and people
    in a wall of settlement numbers. the [t] marker that flags a template
    fallback in the terminal is deliberately dropped here: it is a signal about
    how a sentence was produced, which matters while tuning the pass and is
    noise in something meant to be read.
    """
    import re
    from .place_names import from_database
    places = from_database(conn, run_id)

    index = {name: i for i, name in enumerate(columns)}
    if "narration" not in index or "year" not in index:
        raise db_mod.DatabaseError("--format md only applies to the chronicle query")

    with conn.cursor() as cur:
        cur.execute(
            "select label from trait_variant where run_id = %s and label not like '%%#%%'",
            (run_id,),
        )
        names = {r[0] for r in cur.fetchall() if r[0]}
        cur.execute(
            "select text from flavor_text where run_id = %s "
            "and kind in ('figure_name', 'dynasty_name', 'line_name', "
            "'settlement_name', 'exonym', 'imposed_name')",
            (run_id,),
        )
        names |= {r[0] for r in cur.fetchall() if r[0]}

    def bolded(text: str) -> str:
        # longest first, so "Grashu Stavith" wins over "Grashu"; each match is
        # stashed behind a placeholder so a name inside an already-bolded name
        # is not re-wrapped.
        matched: list[str] = []

        def stash(m):
            matched.append(m.group(0))
            return f"\x00{len(matched) - 1}\x00"

        for name in sorted(names, key=len, reverse=True):
            if not name or not _in_text_hint(text, name):
                continue
            # these names carry an apostrophe as a glottal stop, written straight
            # in one sentence and curly in another, so both forms match either
            body = "['\u2019]".join(
                re.escape(part) for part in re.split(r"['\u2019]", name)
            )
            text = re.sub(
                r"(?<![\w'\u2019])" + body + r"(?![\w'\u2019])", stash, text
            )
        # wrap what the sentence ACTUALLY said, not the stored spelling of it —
        # bolding must not quietly rewrite a character of the narration
        for i, original in enumerate(matched):
            text = text.replace(f"\x00{i}\x00", f"**{original}**")
        return text

    # a year header is only written when that year has something to say. an
    # un-narrated window used to render as a column of bare headers and exit 0 —
    # a 506-byte file of nothing, with no hint that `flavor narrate` was the
    # missing step.
    out, year, missing = [], None, 0
    for row in rows:
        sentence = row[index["narration"]]
        if not sentence:
            missing += 1
            continue
        if row[index["year"]] != year:
            year = row[index["year"]]
            out.append(f"## Year {year}")
        named = places.text(sentence, year)
        names.update(places.index(year).values())
        out.append(bolded(named))
    if missing:
        span = f"{rows[0][index['year']]}-{rows[-1][index['year']]}" if rows else "?"
        print(
            f"warning: {missing} of {len(rows)} events in this window have no "
            f"narration yet. generate them with:\n"
            f"  uv run mores flavor narrate --run-id {run_id} "
            f"--from {span.split('-')[0]} --to {span.split('-')[-1]}",
            file=sys.stderr,
        )
    if not out:
        raise db_mod.DatabaseError(
            "nothing in this window has been narrated yet — see the warning above"
        )
    # a blank line between every block. single newlines are not line breaks in
    # markdown — consecutive event lines render as one run-on paragraph, which
    # looks correct in a terminal and wrong everywhere it is actually read.
    return "\n\n".join(out).strip() or "(no events)"


def _in_text_hint(text: str, name: str) -> bool:
    """cheap pre-filter before building a regex for every known name."""
    import re as _re

    head = _re.split(r"['\u2019\s]", name)[0]
    return len(head) < 3 or head[:4] in text


def _culture_portrait(conn, run_id: int, settlement: int, columns, rows) -> str:
    """a settlement as it stood: its things first, then every custom it kept.

    the material profile is printed once at the top rather than repeated per
    custom — it belongs to the people, not to any one of their practices.
    """
    from .config import load as load_config
    from .flavor import FlavorPass, FlavorStore
    from .place_names import from_database
    places = from_database(conn, run_id)

    if settlement is None:
        raise db_mod.DatabaseError("the culture query needs --settlement")
    index = {name: i for i, name in enumerate(columns)}
    if not rows:
        raise db_mod.DatabaseError(
            f"no census for settlement {settlement} — it may not have existed then"
        )

    store = FlavorStore(conn)
    pass_ = FlavorPass(load_config(DEFAULT_CONFIG), store, None)
    settlements = pass_.scoped(run_id, None)
    material = pass_.material_for(run_id, settlement, settlements)
    lineage = pass_.lineage_of(settlements, settlement)

    censused = rows[0][index["censused"]]
    population = rows[0][index["population"]]
    out = [
        f"# {places.name(settlement, censused)}, year {censused}",
        f"\nof the founding lineage of {places.name(lineage, censused)}"
        + (f" · {population} people" if population else ""),
    ]
    if material:
        out.append("\n## What they have\n")
        if material.get("feel"):
            out.append(f"*{material['feel']}*\n")
        for key in ("dress", "textiles", "adornment", "hair", "tools", "vessels",
                    "dwelling_interior"):
            if material.get(key):
                out.append(f"**{key.replace('_', ' ').title()}** — {material[key]}\n")
        if material.get("deviations"):
            out.append(f"**Their own drift** — {material['deviations']}\n")
    else:
        out.append("\n*(no material profile yet — run `mores flavor describe`)*\n")

    out.append("## What they keep\n")
    for row in rows:
        custom = row[index["custom"]]
        dimension = row[index["dimension"]].replace("_", " ")
        holders = row[index["holders"]]
        out.append(f"### {custom}")
        out.append(f"*{dimension} · kept by {holders} people*\n")
        description = row[index["description"]]
        out.append(description if description else
                   "*(no description yet — run `mores flavor describe`)*")
        out.append("")
    return places.text("\n".join(out).strip(), censused)

def _narrate(args: argparse.Namespace) -> int:
    """render the narrative event log into sentences. no model involved."""
    from . import db, queries
    from .narrative import NarrativeEvent, narrate
    from .place_names import from_database

    try:
        conn = db.connect(db.resolve_dsn(args.dsn))
    except db.DatabaseError as exc:
        print(f"{exc}", file=sys.stderr)
        return 2
    try:
        run_id = args.run_id if args.run_id is not None else queries.latest_run(conn)
        name = "settlement-story" if args.settlement is not None else "narrative-chronicle"
        params = {"run_id": run_id, "limit": args.limit, "settlement": args.settlement,
                  "types": [t.strip() for t in args.type.split(",")] if args.type else None}
        columns, rows = queries.run(conn, name, params)
        places = from_database(conn, run_id)
    except db.DatabaseError as exc:
        print(f"{exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()

    index = {column: i for i, column in enumerate(columns)}
    shown = 0
    for row in rows:
        event = NarrativeEvent(
            year=row[index["year"]],
            type=row[index["type"]],
            trigger=row[index["trigger"]],
            settlement=row[index["settlement_id"]],
            other=row[index["other_id"]],
            dimension=row[index["dimension"]],
            from_value=row[index["from_value"]],
            to_value=row[index["to_value"]],
            magnitude=row[index["magnitude"]],
            detail=row[index["detail"]] or {},
            causes=row[index["causes"]] or {},
        )
        print(places.text(narrate(event), event.year))
        shown += 1
    if shown == 0:
        print("(no events)")
    return 0


def _voice(args: argparse.Namespace) -> int:
    """speak a documentary script. local kokoro weights only — no model fetch."""
    from . import db, queries
    from .voice import synthesize_script

    try:
        conn = db.connect(db.resolve_dsn(args.dsn))
    except db.DatabaseError as exc:
        print(f"{exc}", file=sys.stderr)
        return 2
    try:
        run_id = args.run_id if args.run_id is not None else queries.latest_run(conn)
        if run_id is None:
            print("no runs logged yet — run with --log first", file=sys.stderr)
            return 2
        out = Path(args.out) if args.out else Path("renders") / f"run-{run_id}-audio"
        written = synthesize_script(
            conn, run_id, args.from_year, args.to_year, out,
            voice=args.voice,
            on_progress=lambda i, title, seconds: print(
                f"  section {i + 1}  {seconds:5.1f}s  {title}"
            ),
        )
    except (db.DatabaseError, OSError, ValueError) as exc:
        print(f"{exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    print(f"wrote {len(written)} wav file(s) to {out}")
    return 0


class FlavorPolicyError(ValueError):
    """a flavor request that would cross a retained-world privacy boundary."""


def _guarded_flavor_provider(conn, run_id, cfg, args, providers):
    """build a provider only after retention and override policy is known."""
    with conn.cursor() as cur:
        cur.execute("select keep from run where id = %s", (run_id,))
        row = cur.fetchone()
    if row is None:
        raise FlavorPolicyError(f"no run {run_id}")

    if row[0]:
        overrides = [
            name
            for name in ("provider", "model", "endpoint")
            if getattr(args, name, None) is not None
        ]
        if overrides:
            raise FlavorPolicyError(
                "provider, model, and endpoint overrides are for scratch runs only; "
                f"run {run_id} is kept"
            )
    if cfg.flavor.provider != "local":
        retention = "kept" if row[0] else "scratch"
        raise FlavorPolicyError(
            f"{retention} run {run_id} may only use the local flavor provider"
        )

    return providers.build(cfg)


def _flavor(args: argparse.Namespace) -> int:
    """the post-hoc flavour pass. never reachable from a tick."""
    from . import db, providers
    from .flavor import FlavorPass, FlavorStore, rename_points

    try:
        cfg = config_mod.load(args.config)
    except config_mod.ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2

    from dataclasses import replace

    overrides = {}
    if args.provider:
        overrides["provider"] = args.provider
    if args.model:
        overrides["model"] = args.model
    if args.endpoint:
        overrides["endpoint"] = args.endpoint
    if args.batch_size:
        overrides["batch_size"] = args.batch_size
    try:
        if overrides:
            cfg = replace(cfg, flavor=replace(cfg.flavor, **overrides))
        cfg.validate()
    except config_mod.ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2

    try:
        conn = db.connect(db.resolve_dsn(args.dsn))
    except db.DatabaseError as exc:
        print(f"{exc}", file=sys.stderr)
        return 2

    store = FlavorStore(conn)
    pass_ = None
    written = 0
    try:
        run_id = args.run_id if args.run_id is not None else store.latest_run()
        if run_id is None:
            print("no runs logged yet — run with --log first", file=sys.stderr)
            return 1
        if not store.run_exists(run_id):
            print(f"no run {run_id}", file=sys.stderr)
            return 1
        from .continuation import prepare_reads
        prepare_reads(conn, run_id)

        if args.action == "forget":
            pass_ = FlavorPass(cfg, store, provider=None)
            scope = None
            if args.lineage is not None:
                scope = set(pass_.scoped(run_id, args.lineage))
            if args.settlement is not None:
                scope = (scope or set()) | {args.settlement}
            if args.kinds:
                kinds = [k.strip() for k in args.kinds.split(",") if k.strip()]
                allowed = {
                    "line_name", "settlement_name", "exonym", "imposed_name",
                    "festival", "myth", "documentary_section",
                }
                unknown = set(kinds) - allowed
                if unknown:
                    print(
                        f"unknown kind(s): {', '.join(sorted(unknown))} — "
                        f"choose from {', '.join(sorted(allowed))}",
                        file=sys.stderr,
                    )
                    return 2
                counts = store.forget_kinds(run_id, kinds, scope)
                if args.lineage is not None:
                    where = f"founding line {args.lineage}"
                elif args.settlement is not None:
                    where = f"settlement {args.settlement}"
                else:
                    where = "the whole run"
                print(f"run {run_id}: forgot names for {where}")
                for kind, dropped in counts.items():
                    print(f"  {dropped:>5} {kind.replace('_', ' ')}(s)")
                print(
                    "  re-run `mores flavor names` or `mores flavor remember` "
                    "to regenerate them"
                )
                return 0
            counts = store.forget(run_id, scope)
            where = f"founding line {args.lineage}" if args.lineage is not None else "the whole run"
            print(f"run {run_id}: forgot {counts['voices']} voice profile(s) and "
                  f"{counts['labels']} label(s) for {where}")
            print(f"  {counts['reverted']} variant(s) reverted to opaque ids")
            print("  re-run `mores flavor run` to regenerate them")
            return 0

        if args.action == "repair-names":
            pass_ = FlavorPass(cfg, store, provider=None)
            written = pass_.generate_imposed_names(run_id, store.existing_voices(run_id), lineage=args.lineage, fallback_only=True,
                on_progress=lambda interval, name: print(f"  filled settlement {interval['settlement']} at year {interval['from_year']}: {name}", flush=True))
            print(f"filled {written} missing imposed names from recorded phonology; existing names retained")
            return 0

        if args.action == "status":
            c = store.coverage(run_id)
            n = c["names"]
            print(f"run {run_id}")
            print(f"  voice profiles   {c['voices']:>6} of {c['settlements']:<6} settlements")
            print(f"  variant labels   {c['labelled_variants']:>6} of {c['minted_variants']:<6} minted variants")
            print(f"  line names       {n['line_name']:>6}")
            print(f"  settlement names {n['settlement_name']:>6} (renames included)")
            print(f"  exonyms          {n['exonym']:>6}")
            print(f"  imposed names    {n['imposed_name']:>6}")
            print(f"  festivals        {n['festival']:>6}")
            print(f"  myths            {len(store.existing_texts(run_id, 'myth')):>6}")
            missing = c["settlements"] - c["voices"]
            unnamed = c["minted_variants"] - c["labelled_variants"]
            if missing or unnamed:
                print(f"\n  missing: {missing} voices, {unnamed} labels")
                print("  run `mores flavor run` to fill the gaps")
            else:
                print("\n  complete")
            return 0

        if args.action in {"describe", "materials"}:
            year = args.year or cfg.flavor.portrait_year
            try:
                provider = _guarded_flavor_provider(conn, run_id, cfg, args, providers)
            except providers.ProviderError as exc:
                print(f"{exc}", file=sys.stderr)
                return 2
            pass_ = FlavorPass(cfg, store, provider)
            voices = store.existing_voices(run_id)
            if not voices:
                print("no voice profiles — run `mores flavor run` first", file=sys.stderr)
                return 2
            print(f"\nmaterial culture profiles (grounded at year {year})")
            made = pass_.generate_material_profiles(
                run_id, voices, year, roots_only=args.roots_only,
                on_progress=lambda l, s_, t: print(
                    f"  line {l:<4}{'' if s_ is None else f'settlement {s_} drift'}  {t[:90]}"
                ),
            )
            print(f"  {made} profile(s) generated")
            if args.action == "materials":
                return 0

            every = store.variants(run_id, cfg.flavor.min_peak_holders)
            named = [v for v in every if not v["is_seed"] and "#" not in (v["label"] or "#")]
            named.sort(key=lambda v: -v["peak"])
            if args.gate:
                named = named[: args.gate]
            print(f"\ncustom descriptions ({len(named)} customs)")
            written = pass_.describe_customs(
                run_id, voices, named, year,
                on_progress=lambda v, t: print(f"  {v['label']:<24} {t[:80]}…"),
            )
            print(f"\ndescribed {written} custom(s).")
            _flavor_report(pass_, None)
            return 0

        if args.action == "figures":
            people = store.figures_with_kin(
                run_id, cfg.flavor.min_figure_events, cfg.flavor.kin_figure_events
            )
            done = store.existing_texts(run_id, "figure_name")
            todo = [p for p in people if f"figure:{p['agent']}" not in done]
            print(f"run {run_id} — figures leading >= {cfg.flavor.min_figure_events} events")
            print(f"  figures            {len(people)}")
            print(f"  already named      {len(people) - len(todo)}")
            print(f"  to name            {len(todo)}")
            if not args.yes and todo:
                if input("\nproceed? [y/N] ").strip().lower() not in {"y", "yes"}:
                    print("nothing generated")
                    return 0
            try:
                provider = _guarded_flavor_provider(conn, run_id, cfg, args, providers)
            except providers.ProviderError as exc:
                print(f"{exc}", file=sys.stderr)
                return 2
            pass_ = FlavorPass(cfg, store, provider)
            voices = store.existing_voices(run_id)
            if not voices:
                print("no voice profiles — run `mores flavor run` first", file=sys.stderr)
                return 2
            made = pass_.generate_person_conventions(
                run_id, voices,
                on_progress=lambda l, p_: print(f"  line {l:<4} person-name convention"),
            )
            if made:
                print(f"  amended {made} founding line(s) with a person-name convention")
            written = pass_.generate_figure_names(
                run_id, voices, cfg.flavor.min_figure_events,
                on_progress=lambda p_, n: print(f"  settlement {p_['settlement']:<4} {n}"),
            )
            named = {
                int(k.split(":", 1)[1]): v
                for k, v in store.existing_texts(run_id, "figure_name").items()
            }
            lines = pass_.dynasties(run_id, named)
            dynasties = pass_.name_dynasties(
                run_id, voices,
                on_progress=lambda l, n: print(f"  line of {len(l['members'])}  {n}"),
            )
            print(f"\nnamed {written} figure(s) and {dynasties} of "
                  f"{len(lines)} kin line(s) of two or more")
            _flavor_report(pass_, None)
            return 0

        if args.action == "narrate":
            if args.from_year is None or args.to_year is None:
                print("flavor narrate needs --from-year and --to-year", file=sys.stderr)
                return 2
            per_type = args.per_type or cfg.flavor.chronicle_per_type
            events = store.chronicle_events(run_id, args.from_year, args.to_year, per_type)
            todo = [
                e for e in events
                if f"event:{e['id']}" not in store.existing_texts(run_id, "event_narration")
            ]
            batches = -(-len(todo) // max(1, cfg.flavor.narration_batch_size))
            print(f"run {run_id} — chronicle {args.from_year}–{args.to_year}")
            print(f"  events selected   {len(events)} (top {per_type} per type)")
            print(f"  already narrated  {len(events) - len(todo)}")
            print(f"  to generate       {len(todo)} in {batches} request(s)")
            if not todo:
                print("\nnothing to do — run `mores query chronicle` to read it")
                return 0
            if not args.yes:
                if input("\nproceed? [y/N] ").strip().lower() not in {"y", "yes"}:
                    print("nothing generated")
                    return 0
            try:
                provider = _guarded_flavor_provider(conn, run_id, cfg, args, providers)
            except providers.ProviderError as exc:
                print(f"{exc}", file=sys.stderr)
                return 2
            pass_ = FlavorPass(cfg, store, provider)
            written = pass_.narrate_events(
                run_id, args.from_year, args.to_year, per_type,
                on_progress=lambda e, s: print(f"  {e['year']}  {s}"),
            )
            print(f"\nnarrated {written} event(s).")
            _flavor_report(pass_, None)
            return 0

        if args.action == "documentary":
            if args.myth == "list":
                candidates = store.myth_candidates(run_id)
                if not candidates:
                    print("no myths cached — run `mores flavor remember` first")
                    return 0
                print(f"run {run_id} — most promising remembered events:")
                for c in candidates:
                    tier = (c["detail"] or {}).get("tier", "?")
                    print(f"  --myth {c['settlement']}:"
                          f"{(c['detail'] or {}).get('true_event_id')}  "
                          f"year {c['year']:<5} {c['type']:<22} "
                          f"{tier:<13} weight {c['weight']:.0f}")
                return 0
            if args.myth:
                try:
                    myth_settlement, myth_event = (
                        int(part) for part in args.myth.split(":")
                    )
                except ValueError:
                    print("--myth wants SETTLEMENT:EVENT_ID or 'list'",
                          file=sys.stderr)
                    return 2
                try:
                    provider = _guarded_flavor_provider(conn, run_id, cfg, args, providers)
                except providers.ProviderError as exc:
                    print(f"{exc}", file=sys.stderr)
                    return 2
                pass_ = FlavorPass(cfg, store, provider)
                try:
                    written = pass_.documentary_myth(
                        run_id, myth_settlement, myth_event,
                        on_progress=lambda i, movement, t: print(
                            f"  movement {i + 1}  {movement}: {t}"
                        ),
                    )
                except ValueError as exc:
                    print(f"{exc}", file=sys.stderr)
                    return 2
                print(f"\nwrote {written} movement(s).")
                print("run `mores render` to read it")
                _flavor_report(pass_, None)
                return 0
            if args.from_year is None or args.to_year is None:
                print("flavor documentary needs --from-year and --to-year",
                      file=sys.stderr)
                return 2
            sections = args.sections or cfg.flavor.documentary_sections
            if args.settlement is not None:
                window = f"doc:s{args.settlement}:{args.from_year}-{args.to_year}:"
                have = sum(
                    1 for s in store.existing_texts(run_id, "documentary_section")
                    if s.startswith(window)
                )
                events = store.settlement_events(
                    run_id, args.settlement, args.from_year, args.to_year
                )
                print(f"run {run_id} — the story of settlement {args.settlement}, "
                      f"{args.from_year}–{args.to_year}")
                print(f"  recorded events     {len(events)}")
                print(f"  sections planned    {sections}")
                print(f"  sections cached     {have}")
                if not events:
                    print("no recorded events in that window", file=sys.stderr)
                    return 2
                if have >= sections:
                    print("\nnothing to do — run `mores render` to read the script")
                    return 0
                if not args.yes:
                    if input("\nproceed? [y/N] ").strip().lower() not in {"y", "yes"}:
                        print("nothing generated")
                        return 0
                try:
                    provider = _guarded_flavor_provider(conn, run_id, cfg, args, providers)
                except providers.ProviderError as exc:
                    print(f"{exc}", file=sys.stderr)
                    return 2
                pass_ = FlavorPass(cfg, store, provider)
                try:
                    written = pass_.documentary_story(
                        run_id, args.settlement, args.from_year, args.to_year,
                        sections,
                        on_progress=lambda i, a, b, t: print(
                            f"  part {i + 1}  years {a}–{b}  {t}"
                        ),
                        register=getattr(args, "register", "story"),
                    )
                except ValueError as exc:
                    print(f"{exc}", file=sys.stderr)
                    return 2
                print(f"\nwrote {written} story section(s).")
                print("run `mores render` to read the script")
                _flavor_report(pass_, None)
                return 0

            per_type = args.per_type or cfg.flavor.chronicle_per_type
            narrated = store.existing_texts(run_id, "event_narration")
            events = store.chronicle_events(
                run_id, args.from_year, args.to_year, per_type
            )
            told = sum(1 for e in events if f"event:{e['id']}" in narrated)
            window = f"doc:{args.from_year}-{args.to_year}:"
            have = sum(
                1 for s in store.existing_texts(run_id, "documentary_section")
                if s.startswith(window)
            )
            print(f"run {run_id} — documentary {args.from_year}–{args.to_year}")
            print(f"  events selected     {len(events)} (top {per_type} per type)")
            print(f"  narrations to use   {told}")
            print(f"  sections planned    {sections}")
            print(f"  sections cached     {have}")
            if told == 0:
                print(
                    "no event narrations cached for that window — run "
                    "`mores flavor narrate` first",
                    file=sys.stderr,
                )
                return 2
            if have >= sections:
                print("\nnothing to do — run `mores render` to read the script")
                return 0
            if not args.yes:
                if input("\nproceed? [y/N] ").strip().lower() not in {"y", "yes"}:
                    print("nothing generated")
                    return 0
            try:
                provider = _guarded_flavor_provider(conn, run_id, cfg, args, providers)
            except providers.ProviderError as exc:
                print(f"{exc}", file=sys.stderr)
                return 2
            pass_ = FlavorPass(cfg, store, provider)
            try:
                written = pass_.documentary_sections(
                    run_id, args.from_year, args.to_year, sections, per_type,
                    on_progress=lambda i, a, b, t: print(
                        f"  section {i + 1}  years {a}–{b}  {t}"
                    ),
                )
            except ValueError as exc:
                print(f"{exc}", file=sys.stderr)
                return 2
            print(f"\nwrote {written} documentary section(s).")
            print("run `mores render` to read the script")
            _flavor_report(pass_, None)
            return 0

        if args.action == "remember":
            from .flavor import myth_tier

            portrait_year = args.year or cfg.flavor.portrait_year
            pass_ = FlavorPass(cfg, store, provider=None)
            scope = set(pass_.scoped(run_id, args.lineage))
            events = store.narrated_events_for(run_id, scope)
            if not events:
                print(
                    "no canonical event narrations are available to remember; "
                    "run `mores flavor narrate` first"
                )
                return 0
            done = store.existing_texts(run_id, "myth")
            todo = [
                event for event in events
                if f"myth:{event['settlement']}:{event['id']}" not in done
            ]
            tier_counts = {"accurate": 0, "drifted": 0, "mythologized": 0}
            for event in todo:
                tier_counts[myth_tier(
                    event["year"], portrait_year,
                    cfg.flavor.myth_horizon_years,
                    cfg.flavor.myth_deep_years,
                )] += 1
            where = (
                f"founding line {args.lineage}" if args.lineage is not None
                else "the whole world"
            )
            print(f"run {run_id} — remembered history at year {portrait_year}")
            print(f"  scope              {where}")
            print(f"  narrated views     {len(events)}")
            print(f"  already remembered {len(events) - len(todo)}")
            print(f"  to remember        {len(todo)}")
            for tier in ("accurate", "drifted", "mythologized"):
                print(f"    {tier:<13} {tier_counts[tier]}")
            if not todo:
                print("\nnothing to generate — every narrated view is cached")
                return 0
            voices = store.existing_voices(run_id)
            missing_voices = sorted({
                event["settlement"] for event in todo
                if event["settlement"] not in voices
                and myth_tier(
                    event["year"], portrait_year,
                    cfg.flavor.myth_horizon_years,
                    cfg.flavor.myth_deep_years,
                ) != "accurate"
            })
            if missing_voices:
                print(
                    f"missing voice profiles for {len(missing_voices)} settlement(s); "
                    "run `mores flavor run` first",
                    file=sys.stderr,
                )
                return 2
            if not args.yes:
                if input("\nproceed? [y/N] ").strip().lower() not in {"y", "yes"}:
                    print("nothing generated")
                    return 0
            try:
                provider = _guarded_flavor_provider(conn, run_id, cfg, args, providers)
            except providers.ProviderError as exc:
                print(f"{exc}", file=sys.stderr)
                return 2
            pass_ = FlavorPass(cfg, store, provider)
            written = pass_.generate_myths(
                run_id, voices, portrait_year, lineage=args.lineage,
                on_progress=lambda sid, event, tier, text: print(
                    f"  settlement {sid:<3} year {event['year']:<4} {tier}"
                ),
            )
            print(f"\nremembered {written} event view(s).")
            _flavor_report(pass_, None)
            return 0

        if args.action == "names":
            # the pending counts come from the store alone — no provider is
            # built, and nothing is generated, before the plan is agreed to
            pass_ = FlavorPass(cfg, store, provider=None)
            scoped = pass_.scoped(run_id, args.lineage)
            roots = {pass_.lineage_of(scoped, sid) for sid in scoped}
            line_done = store.existing_texts(run_id, "line_name")
            place_done = store.existing_texts(run_id, "settlement_name")
            exo_done = store.existing_texts(run_id, "exonym")
            imposed_done = store.existing_texts(run_id, "imposed_name")
            festival_done = store.existing_texts(run_id, "festival")

            lines_todo = sum(1 for r in roots if f"line:{r}" not in line_done)
            places_todo = sum(
                1 for sid in scoped if f"settlement:{sid}" not in place_done
            )
            renames_todo = sum(
                1 for sid in scoped
                for year, _, _ in rename_points(
                    store.snapshot_series(run_id, sid),
                    cfg.flavor.rename_similarity, cfg.flavor.max_renames,
                )
                if f"settlement:{sid}@{year}" not in place_done
            )
            everyone = store.settlements(run_id)
            reach = store.neighbor_map(run_id, everyone, cfg.world.interaction_radius)
            pairs_todo = sum(
                1 for root, targets in reach.items() if root in scoped
                for target in targets if f"exonym:{root}:{target}" not in exo_done
                # the generator also skips targets with no endonym yet — count
                # the same way, or --lineage runs re-prompt forever over pairs
                # no request will ever be made for
                and f"settlement:{target}" in place_done
            )
            intervals_todo = sum(
                1 for iv in store.subjugation_intervals(run_id)
                if iv["conqueror"] in scoped
                and f"imposed:{iv['settlement']}:{iv['from_year']}" not in imposed_done
            )
            festival_candidates = store.festival_candidates(
                run_id, cfg.flavor.festivals_per_line
            )
            festivals_todo = sum(
                1 for root in roots for event in festival_candidates.get(root, [])
                if f"festival:{root}:{event['id']}" not in festival_done
            )
            todo = (
                lines_todo + places_todo + renames_todo + pairs_todo
                + intervals_todo + festivals_todo
            )

            scope = f" (founding line {args.lineage} only)" if args.lineage is not None else ""
            print(f"run {run_id} — the world names itself{scope}")
            print(f"  line names        {lines_todo} pending")
            print(f"  settlement names  {places_todo} pending")
            print(f"  renames           {renames_todo} pending")
            print(f"  exonym pairs      {pairs_todo} pending")
            print(f"  imposed names     {intervals_todo} pending")
            print(f"  festivals         {festivals_todo} pending")
            if not todo:
                print("\nnothing to generate — every name is already cached")
                return 0
            if not args.yes:
                # OSError: a closed or captured stdin cannot consent
                try:
                    answer = input("\nproceed? [y/N] ").strip().lower()
                except (EOFError, OSError):
                    answer = ""
                if answer not in {"y", "yes"}:
                    print("nothing generated")
                    return 0
            try:
                provider = _guarded_flavor_provider(conn, run_id, cfg, args, providers)
            except providers.ProviderError as exc:
                print(f"{exc}", file=sys.stderr)
                return 2
            pass_ = FlavorPass(cfg, store, provider)
            voices = store.existing_voices(run_id)
            if not voices:
                print("no voice profiles — run `mores flavor run` first", file=sys.stderr)
                return 2

            print("\nline names")
            made = pass_.generate_line_names(
                run_id, voices, lineage=args.lineage,
                on_progress=lambda l, name: print(f"  line {l:<4} {name}"),
            )
            print("\nsettlement names")
            made += pass_.generate_settlement_names(
                run_id, voices, lineage=args.lineage,
                on_progress=lambda s_, name: print(f"  settlement {s_:<4} {name}"),
            )
            print("\nrenames")
            made += pass_.generate_renames(
                run_id, voices, lineage=args.lineage,
                on_progress=lambda s_, name: print(f"  settlement {s_:<4} now {name}"),
            )
            print("\nexonyms")
            made += pass_.generate_exonyms(
                run_id, voices, lineage=args.lineage,
                on_progress=lambda l, t, name: print(
                    f"  line {l:<4} for settlement {t:<4} {name}"
                ),
            )
            print("\nimposed names")
            made += pass_.generate_imposed_names(
                run_id, voices, lineage=args.lineage,
                on_progress=lambda iv, name: print(
                    f"  settlement {iv['settlement']:<4} held from "
                    f"{iv['from_year']}: {name}"
                ),
            )
            print("\nfestivals")
            made += pass_.generate_festivals(
                run_id, voices, lineage=args.lineage,
                on_progress=lambda line, event, name: print(
                    f"  line {line:<4} year {event['year']:<4} {name}"
                ),
            )
            print(f"\nnamed {made} of {todo} pending thing(s).")
            _flavor_report(pass_, None)
            return 0

        # ---- budget guard: nothing is generated before this is agreed to ----
        pass_ = FlavorPass(cfg, store, provider=None)
        plan = pass_.plan(run_id, args.lineage)
        if plan.calls == 0:
            print(f"run {run_id}: nothing to generate — everything is already named")
            return 0

        scope = f" (founding line {args.lineage} only)" if args.lineage is not None else ""
        print(f"run {run_id} — flavour pass plan{scope}")
        print(f"  provider          {cfg.flavor.provider} / {cfg.flavor.model}")
        print(f"  voice profiles    {plan.voices_full} full + {plan.voices_derived} inherited")
        print(f"  variant labels    {plan.labels} in {plan.label_batches} batches "
              f"of up to {cfg.flavor.batch_size}")
        print(f"  already cached    {plan.already_done['voices']} voices, "
              f"{plan.already_done['labels']} labels (these will not be regenerated)")
        print(f"  requests          {plan.calls}")
        print(f"  rough tokens      ~{plan.est_input_tokens:,} in, ~{plan.est_output_tokens:,} out")
        if cfg.flavor.provider == "anthropic":
            cost = plan.cost(cfg.flavor.input_per_mtok, cfg.flavor.output_per_mtok)
            print(f"  rough cost        ~${cost:.2f} at list prices")

        if not args.yes:
            try:
                answer = input("\nproceed? [y/N] ").strip().lower()
            except EOFError:
                answer = ""
            if answer not in {"y", "yes"}:
                print("nothing generated")
                return 0

        try:
            provider = _guarded_flavor_provider(conn, run_id, cfg, args, providers)
        except providers.ProviderError as exc:
            print(f"{exc}", file=sys.stderr)
            return 2
        pass_ = FlavorPass(cfg, store, provider)

        print("\nstage 1 — voice profiles")
        voices = pass_.generate_voices(
            run_id,
            lineage=args.lineage,
            on_progress=lambda v: print(
                f"  settlement {v['settlement']:<4} "
                + ("inherited from " + str(v["parent"]) if v["parent"] is not None
                   else "founding voice")
            ),
        )
        print(f"\nstage 2 — variant labels ({cfg.flavor.model})")
        written = pass_.generate_labels(
            run_id, voices, lineage=args.lineage,
            on_progress=lambda dimension, item: print(
                f"  {dimension:<20} {item['label']}"
            ),
        )
        _flavor_report(pass_, written)
    except providers.ProviderError as exc:
        print(f"\nflavour pass stopped: {exc}", file=sys.stderr)
        print("everything generated so far is cached; re-run to continue.", file=sys.stderr)
        # a run that dies without saying what it spent is a broken instrument
        # too. the stats belong to the attempt, not to its success.
        _flavor_report(pass_, None)
        return 2
    except (db.DatabaseError, FlavorPolicyError) as exc:
        print(f"{exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    return 0


def _render(args: argparse.Namespace) -> int:
    """write the settlement files. no model involved — a reading surface."""
    from . import db, queries
    from .render import render_world

    try:
        conn = db.connect(db.resolve_dsn(args.dsn))
    except db.DatabaseError as exc:
        print(f"{exc}", file=sys.stderr)
        return 2
    try:
        run_id = args.run_id if args.run_id is not None else queries.latest_run(conn)
        if run_id is None:
            print("no runs logged yet — run with --log first", file=sys.stderr)
            return 2
        out = Path(args.out) if args.out else Path("renders") / f"run-{run_id}"
        written, remembered = render_world(
            conn, run_id, out, remembered=args.remembered
        )
    except (db.DatabaseError, OSError, ValueError) as exc:
        print(f"{exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    print(f"wrote {written} settlement file(s) and index.md to {out}")
    if args.remembered:
        print(
            f"wrote {remembered} remembered settlement file(s) to "
            f"{out / 'remembered'}"
        )
    return 0


def _export_vault(args: argparse.Namespace) -> int:
    """publish one kept run into its generator-owned life-vault subtree."""
    from . import db
    from .render import export_vault

    try:
        conn = db.connect(db.resolve_dsn(args.dsn))
    except db.DatabaseError as exc:
        print(f"{exc}", file=sys.stderr)
        return 2
    try:
        options = {"section": args.section} if getattr(args, "section", None) else {}
        target = export_vault(conn, args.run_id, args.world, args.vault, **options)
    except (db.DatabaseError, OSError, ValueError) as exc:
        print(f"{exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    print(f"exported kept run {args.run_id} to {target}")
    previous = target / ".previous"
    if not previous.is_symlink() and previous.is_dir():
        print(f"preserved prior output at {previous}")
    return 0


def _terrain(args: argparse.Namespace) -> int:
    """paint or inspect the deterministic terrain attached to a run."""
    from dataclasses import fields, replace

    from . import db, queries, terrain

    try:
        conn = db.connect(db.resolve_dsn(args.dsn))
    except db.DatabaseError as exc:
        print(f"{exc}", file=sys.stderr)
        return 2
    try:
        run_id = args.run_id if args.run_id is not None else queries.latest_run(conn)
        if run_id is None:
            print("no runs recorded", file=sys.stderr)
            return 1
        row = conn.execute(
            "select seed, config from run where id = %s", (run_id,)
        ).fetchone()
        if row is None:
            print(f"no run {run_id}", file=sys.stderr)
            return 1

        if args.action == "paint":
            cfg = config_mod.load(args.config)
            seed, stored = row

            def restored(section, value):
                updates = {}
                for field in fields(value):
                    key = f"{section}.{field.name}"
                    if key not in stored:
                        continue
                    item = stored[key]
                    if isinstance(getattr(value, field.name), tuple):
                        item = tuple(item)
                    updates[field.name] = item
                return replace(value, **updates)

            terrain_cfg = restored("terrain", cfg.terrain)
            if "terrain.generator" not in stored:
                # a stored config predating the elevation backend painted with
                # the painter; the current file's choice must not leak back
                terrain_cfg = replace(terrain_cfg, generator="painter")
            result = terrain.paint(
                conn,
                run_id,
                seed,
                restored("world", cfg.world),
                terrain_cfg,
            )
            if result["painted"]:
                print(
                    f"painted run {run_id}: {result['regions']} regions, "
                    f"{result['settlements']} settlements assigned"
                )
            else:
                print(
                    f"run {run_id} already painted: {result['regions']} regions, "
                    f"{result['settlements']} settlements assigned"
                )
        else:
            regions = conn.execute(
                "select count(*) from region where run_id = %s", (run_id,)
            ).fetchone()[0]
            assigned = conn.execute(
                "select count(*) from settlement_region where run_id = %s", (run_id,)
            ).fetchone()[0]
            settlements = conn.execute(
                "select count(*) from settlement where run_id = %s", (run_id,)
            ).fetchone()[0]
            print(
                f"run {run_id}: {regions} regions; "
                f"{assigned}/{settlements} settlements assigned"
            )
    except (config_mod.ConfigError, db.DatabaseError) as exc:
        print(f"{exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    return 0


def _serve(args: argparse.Namespace) -> int:
    try:
        cfg = config_mod.load(args.config)
    except config_mod.ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2

    from dataclasses import replace

    overrides = {}
    if args.host is not None:
        overrides["host"] = args.host
    if args.port is not None:
        overrides["port"] = args.port
    if args.years_per_second is not None:
        overrides["years_per_second"] = args.years_per_second
    if overrides:
        cfg = replace(cfg, stream=replace(cfg.stream, **overrides))
    if args.seed is not None:
        cfg = replace(cfg, run=replace(cfg.run, seed=args.seed))

    import uvicorn

    from . import history
    from .server import create_app, web_dir

    if not web_dir().is_dir():
        print(f"no web client at {web_dir()}", file=sys.stderr)
        return 2

    cfg = _history_config(cfg, args)
    try:
        sink = history.open_sink(cfg, args.dsn, keep=args.keep, note=args.note)
    except db_mod.DatabaseError as exc:
        print(f"{exc}", file=sys.stderr)
        return 2

    print(f"mores — run '{cfg.run.label}'  seed={cfg.run.seed}  trait set {cfg.traits.fingerprint()}")
    if cfg.history.enabled:
        print("logging history to postgres")
    print(f"watch it at http://{cfg.stream.host}:{cfg.stream.port}/")
    uvicorn.run(
        create_app(cfg, sink, start_paused=args.paused),
        host=cfg.stream.host,
        port=cfg.stream.port,
        log_level="warning",
    )
    return 0


def _checkpoint(args: argparse.Namespace) -> int:
    from . import checkpoint, continuation
    try:
        with db_mod.connect(db_mod.resolve_dsn(args.dsn)) as conn:
            sim, narrator = continuation.restore_run(conn, args.run_id, progress_path=args.progress,
                on_progress=lambda sim: print(f"verified reconstruction through year {sim.year}", flush=True))
            if args.register:
                continuation.register_checkpoint(conn, args.run_id, sim, narrator)
        checkpoint.save(sim, args.out, narrator=narrator, run_id=args.run_id)
        print(f"checkpoint saved: run {args.run_id}, year {sim.year}")
        return 0
    except (db_mod.DatabaseError, ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


def _continue(args: argparse.Namespace) -> int:
    from . import checkpoint, continuation
    try:
        if args.years < 1:
            raise ValueError("--years must be positive")
        if args.run_id is not None:
            child = continuation.continue_run(db_mod.resolve_dsn(args.dsn), args.run_id,
                years=args.years, changes=args.changes, out=args.out, progress_path=args.progress,
                on_progress=lambda sim: print(f"year {sim.year}", flush=True))
            print(f"kept child run {child}; parent run {args.run_id} unchanged")
        else:
            if not args.out:
                raise ValueError("checkpoint continuation requires --out for the new checkpoint")
            if Path(args.out).resolve() == Path(args.checkpoint).resolve():
                raise ValueError("--out must differ from the parent checkpoint")
            sim, narrator, metadata = checkpoint.load(args.checkpoint)
            if args.changes:
                cfg = continuation.changed_config(sim.cfg, args.changes)
                sim, narrator, metadata = checkpoint.load(args.checkpoint, config_override=cfg)
            for _ in range(args.years):
                events = sim.step()
                if narrator:
                    narrator.observe(sim, events)
            # This file owns new, unlogged years; it is no longer the parent's database checkpoint.
            checkpoint.save(sim, args.out, narrator=narrator)
            print(f"continued headless world to year {sim.year}; saved {args.out}")
        return 0
    except (db_mod.DatabaseError, ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


def _images(args):
    from . import imagery
    import httpx
    try:
        client = imagery.Comfy(args.endpoint) if args.generate else None
        with db_mod.connect(db_mod.resolve_dsn(args.dsn)) as conn:
            if args.inherit_parent:
                print(f"inherited {imagery.inherit_parent(conn, args.run_id)} parent culture cache entries")
            manifest = imagery.generate(conn, args.run_id, args.out, client=client, model=args.model, line=args.line)
        print(f"{len(manifest)} culture image entries; {sum('sha256' in d for d in manifest)} cached assets")
        return 0
    except (db_mod.DatabaseError, ValueError, OSError, httpx.HTTPError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


def _ask(args):
    from . import oracle
    from .providers import OpenAICompatibleProvider, ProviderError
    try:
        cfg = config_mod.load(args.config)
        provider = None
        if not args.evidence_only:
            oracle.validate_local_endpoint(cfg.flavor.endpoint)
            provider = OpenAICompatibleProvider(cfg.flavor.model, cfg.flavor.endpoint)
        request = oracle.plan(args.question, provider)
        with db_mod.connect(db_mod.resolve_dsn(args.dsn)) as conn:
            evidence = oracle.gather(conn, args.run_id, request, args.limit)
        if args.evidence_out:
            Path(args.evidence_out).parent.mkdir(parents=True, exist_ok=True)
            Path(args.evidence_out).write_text(json.dumps({
                'run_id': args.run_id, 'question': args.question,
                'request': request, 'evidence': evidence,
            }, indent=2, ensure_ascii=False, default=str) + '\n')
        output = json.dumps(evidence, indent=2, default=str) if args.evidence_only else oracle.answer(args.question, evidence, provider)
        if args.out:
            Path(args.out).parent.mkdir(parents=True, exist_ok=True)
            Path(args.out).write_text(output + "\n")
        else:
            print(output)
        return 0
    except (db_mod.DatabaseError, ValueError, OSError, ProviderError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


def _languages(args):
    from . import languages
    try:
        with db_mod.connect(db_mod.resolve_dsn(args.dsn)) as conn:
            data = languages.read(conn, args.run_id)
        output = json.dumps(data, indent=2) if args.json else languages.markdown(data, lambda sid: f"settlement {sid}")
        if args.out:
            Path(args.out).parent.mkdir(parents=True, exist_ok=True)
            Path(args.out).write_text(output + "\n")
        else:
            print(output)
        return 0
    except (db_mod.DatabaseError, ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


def _show_config(args: argparse.Namespace) -> int:
    try:
        cfg = config_mod.load(args.config)
    except config_mod.ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(cfg.describe(), indent=2, default=str))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mores", description="cultural evolution simulator")
    sub = parser.add_subparsers(dest="command", required=True)

    from .worldgen import add_commands
    add_commands(sub)

    run = sub.add_parser("run", help="run the simulation headless")
    run.add_argument("--config", default=DEFAULT_CONFIG)
    run.add_argument("--years", type=int, help="override [run].years")
    run.add_argument("--seed", type=int, help="override [run].seed")
    run.add_argument("--report-every", type=int, help="override [run].report_every")
    run.add_argument(
        "--dimensions",
        action="store_true",
        help="print the per-dimension breakdown at every report, not just at the end",
    )
    run.add_argument("--snapshot", help="write the final world state to this json file")
    run.add_argument("--checkpoint", help="write full resumable state to this explicit file")
    run.add_argument("--log", action="store_true", help="log this run's history to postgres")
    run.add_argument("--dsn", help=f"postgres url (default ${db_mod.DSN_ENV})")
    run.add_argument(
        "--keep",
        action="store_true",
        help="mark this run as worth keeping; without it the run is scratch and "
        "`mores db prune` will delete it",
    )
    run.add_argument("--note", help="why this run is worth keeping")
    run.set_defaults(func=_run)

    saved = sub.add_parser("checkpoint", help="export full state, reconstructing a legacy run if necessary")
    saved.add_argument("--run-id", type=int, required=True)
    saved.add_argument("--out", required=True)
    saved.add_argument("--progress", help="resumable reconstruction checkpoint; saved every 100 years")
    saved.add_argument("--dsn", help=f"database connection from ${db_mod.DSN_ENV}")
    saved.add_argument("--register", action="store_true", help="also store the verified final state for fast future database continuations")
    saved.set_defaults(func=_checkpoint)

    continued = sub.add_parser("continue", help="continue a kept run as a child, or a checkpoint headlessly")
    source = continued.add_mutually_exclusive_group(required=True)
    source.add_argument("--run-id", type=int)
    source.add_argument("--checkpoint")
    continued.add_argument("--years", type=int, required=True)
    continued.add_argument("--changes", help="TOML containing only changed simulation conditions")
    continued.add_argument("--out", help="new checkpoint destination; required for headless continuation")
    continued.add_argument("--progress", help="resumable legacy reconstruction checkpoint")
    continued.add_argument("--dsn", help=f"database connection from ${db_mod.DSN_ENV}")
    continued.set_defaults(func=_continue)

    images = sub.add_parser("images", help="prepare editable local culture-image workflows and optionally generate")
    images.add_argument("--run-id", type=int, required=True)
    images.add_argument("--out", required=True)
    images.add_argument("--dsn")
    images.add_argument("--line", type=int)
    images.add_argument("--generate", action="store_true")
    images.add_argument("--inherit-parent", action="store_true", help="reuse a completed parent gallery from before this run's branch; retain existing child work")
    images.add_argument("--endpoint", default="http://127.0.0.1:8188")
    images.add_argument("--model", default="sd_xl_base_1.0.safetensors")
    images.set_defaults(func=_images)

    ask = sub.add_parser("ask", help="ask the local oracle for a read-only answer with row citations")
    ask.add_argument("question")
    ask.add_argument("--run-id", type=int, required=True)
    ask.add_argument("--config", default=DEFAULT_CONFIG)
    ask.add_argument("--dsn")
    ask.add_argument("--evidence-only", action="store_true")
    ask.add_argument("--evidence-out", help="save the query filters and complete bounded evidence beside the answer")
    ask.add_argument("--limit", type=int, default=60)
    ask.add_argument("--out")
    ask.set_defaults(func=_ask)

    languages = sub.add_parser("languages", help="derive families and sound drift from recorded voices")
    languages.add_argument("--run-id", type=int, required=True)
    languages.add_argument("--dsn")
    languages.add_argument("--json", action="store_true")
    languages.add_argument("--out")
    languages.set_defaults(func=_languages)

    database = sub.add_parser("db", help="migrations and run retention")
    database.add_argument(
        "action",
        choices=["migrate", "status", "prune", "keep", "scratch"],
        help="prune deletes unkept scratch runs; workshop recovery histories are retained",
    )
    database.add_argument("--dsn", help=f"postgres url (default ${db_mod.DSN_ENV})")
    database.add_argument("--run-id", type=int, help="for keep / scratch")
    database.add_argument("--note", help="why this run is worth keeping")
    database.add_argument(
        "--dry-run", action="store_true", help="for prune: list what would go, delete nothing"
    )
    database.set_defaults(func=_db)

    query = sub.add_parser("query", help="run one of the example queries in queries/")
    query.add_argument("name", nargs="?", help="query name; omit to list them")
    query.add_argument("--list", action="store_true", help="list available queries")
    query.add_argument("--from", "--from-year", dest="from_year", type=int,
                       help="chronicle: first year")
    query.add_argument("--to", "--to-year", dest="to_year", type=int,
                       help="chronicle: last year")
    query.add_argument("--per-type", type=int, help="chronicle: events kept per type")
    query.add_argument("--settlement", type=int, help="culture: which settlement")
    query.add_argument(
        "--format", choices=["table", "md"], default="table",
        help="md renders a chronicle as markdown prose; redirect it with > to save",
    )
    query.add_argument("--dsn", help=f"postgres url (default ${db_mod.DSN_ENV})")
    query.add_argument("--run-id", type=int, help="which run (default: the most recent)")
    query.add_argument("--year", type=int, help="which year (default: the run's last census)")
    query.add_argument("--dimension", help="trait dimension, for the spread queries")
    query.add_argument("--value", help="trait value, for the spread queries")
    query.add_argument("--limit", type=int, default=40, help="sql-side row limit")
    query.add_argument("--rows", type=int, default=60, help="rows to print")
    query.add_argument(
        "--min-settlements", type=int, default=3, help="co-occurrence support threshold"
    )
    query.set_defaults(func=_query)

    flavor = sub.add_parser(
        "flavor", help="post-hoc pass: names and prose over a finished run"
    )
    flavor.add_argument(
        "action",
        choices=[
            "run", "status", "repair-names", "forget", "narrate", "documentary", "remember",
            "figures", "describe", "materials", "names",
        ],
    )
    flavor.add_argument("--config", default=DEFAULT_CONFIG)
    flavor.add_argument("--dsn", help=f"postgres url (default ${db_mod.DSN_ENV})")
    flavor.add_argument("--run-id", type=int, help="which run (default: the most recent)")
    flavor.add_argument("--provider", choices=["local"])
    flavor.add_argument("--model", help="override [flavor].model")
    flavor.add_argument("--endpoint", help="override [flavor].endpoint (local provider)")
    flavor.add_argument("--roots-only", action="store_true", help="materials/describe: generate founding-line material profiles only")
    flavor.add_argument("--batch-size", type=int, help="variants named per request")
    flavor.add_argument(
        "--lineage", type=int,
        help="scope to one founding line (its root settlement id) — check a "
             "culture's voice before committing to the whole world",
    )
    flavor.add_argument("--from", "--from-year", dest="from_year", type=int,
                        help="narrate: first year")
    flavor.add_argument("--to", "--to-year", dest="to_year", type=int,
                        help="narrate: last year")
    flavor.add_argument("--gate", type=int,
                        help="describe: stop after this many customs, for review")
    flavor.add_argument(
        "--year", type=int,
        help="describe/remember: portrait year to ground generated prose at",
    )
    flavor.add_argument(
        "--per-type", type=int,
        help="narrate/documentary: events kept per type "
             "(default [flavor].chronicle_per_type)",
    )
    flavor.add_argument(
        "--sections", type=int,
        help="documentary: sections the window is split into "
             "(default [flavor].documentary_sections)",
    )
    flavor.add_argument(
        "--settlement", type=int,
        help="documentary: tell one settlement's story instead of the "
             "whole window — names resolved, storyteller register. "
             "forget: scope --kinds to this settlement's cached rows",
    )
    flavor.add_argument(
        "--register",
        choices=["story", "saga"],
        default="story",
        help="documentary --settlement: 'story' = the history-documentary "
             "voice; 'saga' = present-tense war drama (plan 025)",
    )
    flavor.add_argument(
        "--myth",
        help="documentary: SETTLEMENT:EVENT_ID — three movements on how that "
             "culture remembers the event vs the record; 'list' shows the "
             "most promising candidates",
    )
    flavor.add_argument(
        "--kinds",
        help="forget: comma-separated kinds to drop (line_name, settlement_name, "
             "exonym, imposed_name, festival, myth, documentary_section). forgetting "
             "settlement_name also drops the exonyms and imposed names aimed "
             "at the forgotten places — their prompts quoted the forgotten "
             "endonyms. without --kinds, forget keeps today's behaviour: "
             "voices and labels.",
    )
    flavor.add_argument(
        "--yes", action="store_true", help="skip the confirmation prompt"
    )
    flavor.set_defaults(func=_flavor)

    narrate_cmd = sub.add_parser(
        "narrate", help="render the narrative event log as sentences"
    )
    narrate_cmd.add_argument("--dsn", help=f"postgres url (default ${db_mod.DSN_ENV})")
    narrate_cmd.add_argument("--run-id", type=int, help="which run (default: the most recent)")
    narrate_cmd.add_argument(
        "--settlement", type=int, help="only events this settlement took part in"
    )
    narrate_cmd.add_argument("--type", help="comma-separated event types to keep")
    narrate_cmd.add_argument("--limit", type=int, default=200)
    narrate_cmd.set_defaults(func=_narrate)

    voice = sub.add_parser(
        "voice",
        help="speak a documentary script: one wav per section plus a combined "
             "narration.wav (local kokoro weights; fetch script first)",
    )
    voice.add_argument("--dsn", help=f"postgres url (default ${db_mod.DSN_ENV})")
    voice.add_argument("--run-id", type=int, help="which run (default: the most recent)")
    voice.add_argument("--from", "--from-year", dest="from_year", type=int,
                       required=True, help="script window: first year")
    voice.add_argument("--to", "--to-year", dest="to_year", type=int,
                       required=True, help="script window: last year")
    voice.add_argument(
        "--voice", default="am_michael",
        help="kokoro voice name under models/kokoro/voices/ (default am_michael)",
    )
    voice.add_argument(
        "--out",
        help="directory to write into (default renders/run-<id>-audio/)",
    )
    voice.set_defaults(func=_voice)

    render = sub.add_parser(
        "render",
        help="write the settlement files: one md per settlement plus an index, "
             "as an obsidian vault",
    )
    render.add_argument("--dsn", help=f"postgres url (default ${db_mod.DSN_ENV})")
    render.add_argument("--run-id", type=int, help="which run (default: the most recent)")
    render.add_argument(
        "--out",
        help="directory to write into (default renders/run-<id>/ scratch)",
    )
    render.add_argument(
        "--remembered", action="store_true",
        help="also write non-canonical remembered histories under remembered/",
    )
    render.set_defaults(func=_render)

    export = sub.add_parser(
        "export-vault",
        help="export one kept run into a generator-owned life-vault world subtree",
    )
    export.add_argument("--dsn", help=f"postgres url (default ${db_mod.DSN_ENV})")
    export.add_argument("--run-id", type=int, required=True, help="kept run to export")
    export.add_argument(
        "--world", required=True, help="lowercase world slug for the canonical world"
    )
    export.add_argument(
        "--vault", required=True, help="existing local Obsidian vault root"
    )
    export.add_argument("--section", help="optional owned subsection beside other generated work, such as history")
    export.set_defaults(func=_export_vault)

    terrain = sub.add_parser(
        "terrain", help="paint or inspect a run's deterministic terrain"
    )
    terrain.add_argument("action", choices=["paint", "status"])
    terrain.add_argument("--config", default=DEFAULT_CONFIG)
    terrain.add_argument("--dsn", help=f"postgres url (default ${db_mod.DSN_ENV})")
    terrain.add_argument("--run-id", type=int, help="which run (default: the most recent)")
    terrain.set_defaults(func=_terrain)

    serve = sub.add_parser("serve", help="run the sim and stream it to the browser")
    serve.add_argument("--config", default=DEFAULT_CONFIG)
    serve.add_argument("--host", help="override [stream].host")
    serve.add_argument("--port", type=int, help="override [stream].port")
    serve.add_argument(
        "--years-per-second", type=float, help="override [stream].years_per_second"
    )
    serve.add_argument("--seed", type=int, help="override [run].seed")
    serve.add_argument("--paused", action="store_true", help="open the world workshop without advancing the live viewer")
    serve.add_argument("--log", action="store_true", help="log this run's history to postgres")
    serve.add_argument("--dsn", help=f"postgres url (default ${db_mod.DSN_ENV})")
    serve.add_argument("--keep", action="store_true", help="mark this run as worth keeping")
    serve.add_argument("--note", help="why this run is worth keeping")
    serve.set_defaults(func=_serve)

    show = sub.add_parser("config", help="print the resolved configuration and trait fingerprint")
    show.add_argument("--config", default=DEFAULT_CONFIG)
    show.set_defaults(func=_show_config)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())


def _flavor_report(pass_, written) -> None:
    """what the attempt cost and what it lost, on success or abort alike."""
    if pass_ is None:
        return
    st = pass_.stats
    lat = sorted(st["latencies"])
    if written is not None:
        print(f"\nnamed {written} variants. run `mores flavor status` for coverage.")
    if lat:
        median = lat[len(lat) // 2]
        print(f"\ncost and latency")
        print(f"  requests          {st['calls']}")
        print(f"  wall clock        {st['seconds']:.0f}s ({st['seconds'] / 60:.1f} min)")
        print(f"  per call          {median:.1f}s median, "
              f"{lat[0]:.1f}s fastest, {lat[-1]:.1f}s slowest")
        print(f"  tokens            {st['input_tokens']:,} in / {st['output_tokens']:,} out")
        # the share of calls spent re-asking rather than naming, which is the
        # number that says whether the guards are paying for themselves
        burn = st["retried_batches"] / st["calls"] if st["calls"] else 0.0
        print(f"  retry burn        {st['retried_batches']} of {st['calls']} calls ({burn:.0%})")
    print(f"\nguard")
    print(f"  leaked a real word  {st['leaked']}")
    print(f"  batches retried     {st['retried_batches']}")
    print(f"  dropped after retry {st['dropped']}")
    print(f"  name collisions     {st['collided']}")
    print(f"  unchanged renames   {st['unchanged']}")
    print(f"  distant renames     {st['distant_renames']}")
    print(f"  fallback shifts     {st['fallback_shifts']}")
    print(f"  returned blank      {st['blank']}")
    print(f"  oversized names     {st['oversized']}")
    print(f"  malformed rites     {st['festival_faults']}")
    for rejected_rite in pass_.festival_rejections:
        print("    rejected: " + rejected_rite["candidate"])
        print("    reasons:  " + "; ".join(rejected_rite["faults"]))
    print(f"  malformed myths     {st['myth_faults']}")
    for rejected_myth in pass_.myth_rejections:
        print(
            f"    rejected event {rejected_myth['event_id']}: "
            + rejected_myth["candidate"]
        )
        print("    reasons:  " + "; ".join(rejected_myth["faults"]))
    print(f"  never answered      {st['unanswered']}")
    print(f"  second sweep        {st['second_sweep']} retried")
    print(f"  ignored the voice   {len(pass_.disobedient)}")
    print(f"  batches abandoned   {st['batches_abandoned']}")
    print(f"  profiles regenerated {st['contradictory_profiles']}")
    print(f"  drift deletions refused {st['drift_deletions_refused']}")
    if st["narration_faults"] or st["narrations_templated"]:
        print(f"  narrations with unsupported facts {st['narration_faults']}")
        print(f"  fell back to a template           {st['narrations_templated']}")
    if pass_.disobedient:
        print(f"\n{len(pass_.disobedient)} name(s) ignored their own settlement's voice:")
        for d in pass_.disobedient[:10]:
            where = d.get("settlement")
            print(f"  {d['label']:<32} uses {', '.join(d['used_avoided'])}"
                  f"{f' (settlement {where})' if where is not None else ''}")
    if getattr(pass_, "failed", None):
        print(f"\n{len(pass_.failed)} variant(s) FAILED — batch abandoned for ignoring its voice:")
        for f in sorted(pass_.failed, key=lambda f: -f["peak"])[:15]:
            print(f"  {f['dimension']}#{f['id']}  (peak {f['peak']}, settlement {f['settlement']})")
    if pass_.unnamed:
        print(f"\n{len(pass_.unnamed)} variant(s) FAILED — no name written:")
        for u in sorted(pass_.unnamed, key=lambda u: -u["peak"])[:15]:
            print(f"  {u['dimension']}#{u['id']}  (peak {u['peak']} practitioners)")
    if pass_.rejected:
        leaks = [r for r in pass_.rejected if r.get("leaked")]
        clashes = [r for r in pass_.rejected if r.get("collided")]
        blanks = [r for r in pass_.rejected if r.get("blank")]
        if leaks:
            print(f"\n{len(leaks)} name(s) dropped for smuggling real words in:")
            for r in leaks[:10]:
                print(f"  {r['label']:<32} leaked {', '.join(r['leaked'])}")
        if clashes:
            print(f"\n{len(clashes)} name(s) dropped for colliding with a name already in use:")
            for r in clashes[:10]:
                print(f"  {r['label']}")
        if blanks:
            print(f"\n{len(blanks)} variant(s) came back with an empty name.")
