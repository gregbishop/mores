"""writing a run's history to postgres.

nothing here runs inside the tick. the engine emits a YearEvents record and the
sink drains it, buffering rows and flushing them with COPY every
`[history].flush_years`. a sim with no sink attached behaves identically.

what gets written, and why:

    life_event        one row per birth and death, with kin
    settlement_event  foundings, conquests, extinctions
    trait_change      every change of a settlement's dominant value on one
                      dimension — and, optionally, sampled individual copies
    culture_snapshot  each settlement's whole dominant vector as jsonb, so the
                      JOINT distribution survives ("which values co-occur")
    culture_census    how many people actually hold each value, so "spread" can
                      mean adoption rather than just a shift in the mode

dimensions and values are stored as NAMES IN ROWS or as jsonb keys, never as
columns. adding a dimension needs no migration.
"""

from __future__ import annotations

import json
from typing import Protocol

import numpy as np

from . import db, ecology, terrain
from .config import Config
from .engine import Simulation, YearEvents
from .narrative import NarrativeEvent, NarrativeTracker
from .traits import dominant


class Sink(Protocol):
    def begin(self, sim: Simulation) -> None: ...
    def record(self, sim: Simulation, events: YearEvents) -> None: ...
    def finish(self, sim: Simulation) -> None: ...


class NullSink:
    """the default. a run with no history behaves exactly like one with."""

    run_id = None

    def begin(self, sim: Simulation) -> None:
        pass

    def record(self, sim: Simulation, events: YearEvents) -> None:
        pass

    def finish(self, sim: Simulation) -> None:
        pass


class PostgresSink:
    def __init__(self, dsn: str, cfg: Config, keep: bool = False, note: str | None = None,
                 parent_run_id: int | None = None, narrator=None) -> None:
        self.cfg = cfg
        self.conn = db.connect(dsn)
        self.keep = keep
        self.note = note
        self.parent_run_id = parent_run_id
        self.run_id: int | None = None
        self._names = list(cfg.traits.names)
        # variant labels come from the run's registry, not from config: with
        # open-ended novelty the set grows during the run
        self._registry = None
        self._previous: dict[int, tuple[int, ...]] = {}
        self._known_settlements: set[int] = set()
        self._snapshotted: set[int] = set()
        self._ecology_snapshotted: set[int] = set()
        self._community_snapshotted: set[int] = set()
        self._life_snapshotted: set[int] = set()
        self._pending_years = 0
        self._narrator = narrator if narrator is not None else (NarrativeTracker(cfg) if cfg.narrative.enabled else None)
        self._reset_buffers()

    # -- buffers -------------------------------------------------------

    def _reset_buffers(self) -> None:
        self._life: list[tuple] = []
        self._settlement_events: list[tuple] = []
        self._trait_changes: list[tuple] = []
        self._snapshots: list[tuple] = []
        self._ecology_snapshots: list[tuple] = []
        self._community_snapshots: list[tuple] = []
        self._life_snapshots: list[tuple] = []
        self._census: list[tuple] = []
        self._settlements: list[tuple] = []
        self._extinctions: list[tuple] = []
        self._narrative: list[NarrativeEvent] = []

    def _value_name(self, dimension: int, value: int) -> str:
        return self._registry.label(dimension, int(value))

    # -- lifecycle -----------------------------------------------------

    def begin(self, sim: Simulation) -> None:
        cfg = self.cfg
        self._registry = sim.variants
        with self.conn.cursor() as cur:
            if self.parent_run_id is not None:
                cur.execute("select keep, last_year, finished_at from run where id=%s for share", (self.parent_run_id,))
                parent = cur.fetchone()
                if parent is None or not parent[0] or parent[1] != sim.year or parent[2] is None:
                    raise ValueError("continuation requires a finished, kept parent at the checkpoint year")
            cur.execute(
                """
                insert into run (label, seed, trait_fingerprint, trait_schema, config,
                                 keep, note, parent_run_id, start_year)
                values (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                returning id
                """,
                (
                    cfg.run.label,
                    cfg.run.seed,
                    cfg.traits.fingerprint(),
                    json.dumps(cfg.traits.payload()),
                    # the FULLY RESOLVED config: actual values, not a file path,
                    # so a run stays interpretable after the file has moved on
                    json.dumps(cfg.describe(), default=str),
                    self.keep,
                    self.note,
                    self.parent_run_id,
                    sim.year,
                ),
            )
            self.run_id = cur.fetchone()[0]
            if self.parent_run_id is not None:
                cur.execute("""insert into voice_profile
                    select %s, settlement_id, lineage_id, parent_id, phonology, naming,
                           register, deviations, model, prompt_sha, generated_at
                    from voice_profile where run_id=%s""", (self.run_id, self.parent_run_id))
                cur.execute("""insert into flavor_text
                    select %s, kind, subject, text, detail, settlement_id, model, prompt_sha, generated_at
                    from flavor_text where run_id=%s""", (self.run_id, self.parent_run_id))
        self.conn.commit()
        self._capture_settlements(sim)
        self._snapshot(sim)
        if self.parent_run_id is None:
            self._buffer_conditions(sim.events)
        if self._narrator is not None and self.parent_run_id is None:
            self._buffer_narrative(self._narrator.initial(sim))
        if self.parent_run_id is not None:
            self._buffer_branch_life(sim)
            self._previous = {s: tuple(int(v) for v in vector)
                              for s, vector in self._dominant_by_settlement(sim).items()}
        self.flush()
        terrain.paint(
            self.conn, self.run_id, cfg.run.seed, cfg.world, cfg.terrain,
            field=sim.field if cfg.terrain.generator == "worldengine" else None,
        )

    def _buffer_branch_life(self, sim):
        """Record newly observed lives at a branch boundary without copying history."""
        events = getattr(sim.events, 'life', [])
        if not events:
            return
        keys = [event['detail']['key'] for event in events]
        inherited = {row[0] for row in self.conn.execute("""
            with recursive ancestors as (
                select id,parent_run_id from public.run where id=%s
                union
                select r.id,r.parent_run_id from public.run r join ancestors a on r.id=a.parent_run_id
            ), recorded as (
                select run_id,year,detail from public.narrative_event
                union all select run_id,year,detail from public.settlement_event
            ) select distinct e.detail->>'key' from recorded e join ancestors a on a.id=e.run_id
              where e.year=%s and e.detail->>'key'=any(%s)
            """, (self.parent_run_id, sim.year, keys))}
        fresh = [event for event in events if event['detail']['key'] not in inherited]
        if not fresh:
            return
        boundary = YearEvents(year=sim.year, life=fresh)
        self._buffer_conditions(boundary)
        if self._narrator is not None:
            self._buffer_narrative(self._narrator.life_activation(sim, boundary))

    def finish(self, sim: Simulation) -> None:
        from . import checkpoint

        self._snapshot(sim)
        self.flush()
        self._write_variants(sim)
        with self.conn.cursor() as cur:
            cur.execute("""insert into run_checkpoint (run_id,year,format_version,payload)
                values (%s,%s,%s,%s) on conflict (run_id) do update
                set year=excluded.year,format_version=excluded.format_version,
                    payload=excluded.payload,saved_at=now()""",
                (self.run_id, sim.year, checkpoint.VERSION,
                 checkpoint.dumps(sim, narrator=self._narrator, run_id=self.run_id)))
            cur.execute(
                "update run set finished_at = now(), last_year = %s where id = %s",
                (sim.year, self.run_id),
            )
        self.conn.commit()

    def _buffer_conditions(self, events):
        run, year = self.run_id, events.year
        for event in events.routes + events.disease:
            detail = {k: v for k, v in event.items() if k not in {"type", "settlement", "other", "year"}}
            self._settlement_events.append((run, year, event["type"], event["settlement"], event.get("other"), json.dumps(detail)))
        for event in [event for name in ('biota', 'subsistence', 'ecology', 'community', 'life') for event in getattr(events, name, [])]:
            self._settlement_events.append((run, event["year"], event["type"], event["settlement"],
                                            event.get("other"), json.dumps(event["detail"])))


    def _write_variants(self, sim: Simulation) -> None:
        """the run's whole variant registry, written once at the end.

        peak_holders is a high-water mark that is only final when the run is,
        so this cannot be streamed year by year without rewriting rows.
        """
        registry = sim.variants
        axes = ("aggression", "openness", "industriousness", "wanderlust")
        inherited = {}
        if self.parent_run_id is not None:
            inherited = {(d, v): label for d, v, label in self.conn.execute(
                "select dimension,variant_id,label from public.trait_variant where run_id=%s", (self.parent_run_id,)).fetchall()}
        rows = []
        for d, name in enumerate(registry.names):
            for variant in range(registry.count(d)):
                parent = registry.parent(d, variant)
                born_in = registry.born_where(d, variant)
                effects = registry.effects(d, variant)
                rows.append(
                    (
                        self.run_id,
                        name,
                        variant,
                        inherited.get((name, variant), registry.label(d, variant)),
                        None if parent < 0 else parent,
                        registry.born_year(d, variant),
                        None if born_in < 0 else born_in,
                        registry.peak(d, variant),
                        registry.is_seed(d, variant),
                        None if effects is None else json.dumps(
                            {a: v for a, v in zip(axes, effects) if v != 1.0}
                        ),
                        registry.tier(d, variant),
                    )
                )
        self._copy(
            "trait_variant (run_id, dimension, variant_id, label, parent_id, "
            "born_year, born_in, peak_holders, is_seed, effects, tier)",
            rows,
        )
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # -- per year ------------------------------------------------------

    def record(self, sim: Simulation, events: YearEvents) -> None:
        year = sim.year
        run = self.run_id

        self._capture_settlements(sim)

        if self.cfg.history.life_events:
            for batch in events.born:
                for agent, settlement, mother, father in zip(
                    batch.ids.tolist(),
                    batch.settlement.tolist(),
                    batch.mother.tolist(),
                    batch.father.tolist(),
                ):
                    self._life.append((run, year, "birth", agent, settlement, mother, father, None))
            for batch in events.died:
                for agent, settlement, age in zip(
                    batch.ids.tolist(), batch.settlement.tolist(), batch.age.tolist()
                ):
                    self._life.append((run, year, "death", agent, settlement, None, None, age))

        for founding in events.foundings:
            self._settlement_events.append(
                (
                    run,
                    year,
                    "founding",
                    founding["settlement"],
                    founding["parent"],
                    json.dumps({"party": founding["party"], **founding.get("detail", {})}),
                )
            )
        for conquest in events.conquests:
            self._settlement_events.append(
                (
                    run,
                    year,
                    "conquest",
                    conquest["loser"],
                    conquest["winner"],
                    json.dumps({"killed": conquest["killed"], "tribute": conquest["tribute"],
                                **conquest.get('detail', {})}),
                )
            )
        for extinction in events.extinctions:
            self._settlement_events.append(
                (run, year, "extinction", extinction["settlement"], None, json.dumps(extinction.get("detail", {})))
            )
            self._extinctions.append((year, run, extinction["settlement"]))

        self._buffer_conditions(events)

        for change in events.eras:
            self._settlement_events.append(
                (
                    run,
                    year,
                    "era_entered" if change["to"] > change["from"] else "era_lost",
                    change["settlement"],
                    None,
                    json.dumps(
                        {
                            "from_tier": change["from"],
                            "to_tier": change["to"],
                            "era": self.cfg.advancement.era_name(change["to"]),
                            "previous_era": self.cfg.advancement.era_name(change["from"]),
                        }
                    ),
                )
            )

        for alliance in events.alliances:
            self._settlement_events.append(
                (
                    run,
                    year,
                    "alliance",
                    alliance["a"],
                    alliance["b"],
                    json.dumps({"spouses": alliance["spouses"], "until": alliance["until"]}),
                )
            )
        for end in events.alliance_ends:
            self._settlement_events.append(
                (
                    run,
                    year,
                    "alliance_broken",
                    end["a"],
                    end["b"],
                    json.dumps({"reason": end["reason"], "years_held": end["years_held"]}),
                )
            )
        for secession in events.secessions:
            self._settlement_events.append(
                (
                    run,
                    year,
                    "civil_war" if secession["civil_war"] else "secession",
                    secession["settlement"],
                    secession["origin"],
                    json.dumps({"party": secession["party"], "killed": secession["killed"]}),
                )
            )
        for episode in events.weather:
            # Droughts (global or local) live in narrative_event; floods also
            # earn a structural row with their complete seasonal evidence.
            if episode["type"] == "flood":
                self._settlement_events.append(
                    (
                        run,
                        year,
                        "flood",
                        episode["settlement"],
                        None,
                        json.dumps({k: v for k, v in episode.items()
                                    if k not in {"type", "year", "settlement"}}),
                    )
                )

        for batch in events.copied:
            for agent, settlement, dimension, old, new in zip(
                batch.agents.tolist(),
                batch.settlement.tolist(),
                batch.dimension.tolist(),
                batch.old_value.tolist(),
                batch.new_value.tolist(),
            ):
                self._trait_changes.append(
                    (
                        run,
                        year,
                        "agent",
                        agent,
                        settlement,
                        self._names[dimension],
                        self._value_name(dimension, old),
                        self._value_name(dimension, new),
                    )
                )

        self._track_settlement_cultures(sim)

        if self._narrator is not None:
            self._buffer_narrative(self._narrator.observe(sim, events))

        census_every = self.cfg.history.census_every
        if census_every and year % census_every == 0:
            self._snapshot(sim)

        self._pending_years += 1
        if self._pending_years >= self.cfg.history.flush_years:
            self.flush()

    # -- derived records -----------------------------------------------

    def _buffer_narrative(self, events) -> None:
        self._narrative.extend(events)

    def _capture_settlements(self, sim: Simulation) -> None:
        for s in sim.st.living().tolist():
            if s in self._known_settlements:
                continue
            self._known_settlements.add(s)
            self._settlements.append(
                (
                    self.run_id,
                    s,
                    int(sim.st.founded[s]),
                    int(sim.st.parent[s]) if sim.st.parent[s] >= 0 else None,
                    float(sim.st.x[s]),
                    float(sim.st.y[s]),
                )
            )

    def _dominant_by_settlement(self, sim: Simulation) -> dict[int, np.ndarray]:
        living = sim.pop.living()
        if living.size == 0:
            return {}
        homes = sim.pop.settlement[living]
        out = {}
        for s in sim.st.living().tolist():
            members = living[homes == s]
            if members.size:
                out[s] = dominant(sim.pop.traits[members], sim.value_counts)
        return out

    def _track_settlement_cultures(self, sim: Simulation) -> None:
        """one row per dimension whose dominant value moved, per settlement."""
        current = self._dominant_by_settlement(sim)
        for s, vector in current.items():
            key = tuple(int(v) for v in vector)
            before = self._previous.get(s)
            if before is None:
                self._previous[s] = key
                continue
            if before == key:
                continue
            for d, (old, new) in enumerate(zip(before, key)):
                if old != new:
                    self._trait_changes.append(
                        (
                            self.run_id,
                            sim.year,
                            "settlement",
                            s,
                            s,
                            self._names[d],
                            self._value_name(d, old),
                            self._value_name(d, new),
                        )
                    )
            self._previous[s] = key
        for gone in set(self._previous) - set(current):
            del self._previous[gone]

    def _snapshot(self, sim: Simulation) -> None:
        # A landscape continues after its last human dies. Keep its own census
        # bookkeeping so the demographic early returns cannot drop that state.
        if getattr(sim, "ecology", None) is not None and sim.year not in self._ecology_snapshotted:
            self._ecology_snapshots.append((self.run_id, sim.year, json.dumps(ecology.payload(sim))))
            self._ecology_snapshotted.add(sim.year)
        if getattr(sim, "community", None) is not None and sim.year not in self._community_snapshotted:
            from .community import payload
            self._community_snapshots.append((self.run_id, sim.year, json.dumps(payload(sim))))
            self._community_snapshotted.add(sim.year)
        if getattr(sim, 'life', None) is not None and sim.year not in self._life_snapshotted:
            from .life import payload
            self._life_snapshots.append((self.run_id, sim.year, json.dumps(payload(sim))))
            self._life_snapshotted.add(sim.year)
        # finish() always snapshots the final year, which may already be a
        # census year — snapshot rows are keyed (run, year, settlement), so
        # doing it twice is a primary-key violation, not a duplicate row.
        if sim.year in self._snapshotted:
            return
        living = sim.pop.living()
        if living.size == 0:
            return
        self._snapshotted.add(sim.year)
        homes = sim.pop.settlement[living]
        counts = sim.settlement_counts()
        for s in sim.st.living().tolist():
            members = living[homes == s]
            if members.size == 0:
                continue
            traits = sim.pop.traits[members]
            dom = dominant(traits, sim.value_counts)
            self._snapshots.append(
                (
                    self.run_id,
                    sim.year,
                    s,
                    int(counts[s]),
                    float((traits == dom).mean()),
                    json.dumps(
                        {self._names[d]: self._value_name(d, int(dom[d])) for d in range(len(dom))}
                    ),
                )
            )
            for d in range(traits.shape[1]):
                hist = np.bincount(traits[:, d], minlength=int(sim.value_counts[d]))
                for value, holders in enumerate(hist.tolist()):
                    if holders:
                        self._census.append(
                            (self.run_id, sim.year, s, self._names[d], self._value_name(d, value), holders)
                        )

    # -- writing -------------------------------------------------------

    def flush(self) -> None:
        if self.run_id is None:
            return
        self._copy(
            "settlement (run_id, id, founded, parent_id, x, y)", self._settlements
        )
        self._copy(
            "life_event (run_id, year, kind, agent_id, settlement_id, mother_id, father_id, age)",
            self._life,
        )
        self._copy(
            "settlement_event (run_id, year, kind, settlement_id, other_id, detail)",
            self._settlement_events,
        )
        self._copy(
            "trait_change (run_id, year, scope, subject_id, settlement_id, dimension, "
            "old_value, new_value)",
            self._trait_changes,
        )
        self._copy(
            "culture_snapshot (run_id, year, settlement_id, population, cohesion, traits)",
            self._snapshots,
        )
        self._copy(
            "culture_census (run_id, year, settlement_id, dimension, value, holders)",
            self._census,
        )
        self._copy("ecology_snapshot (run_id, year, detail)", self._ecology_snapshots)
        self._copy("community_snapshot (run_id, year, detail)", self._community_snapshots)
        self._copy("life_snapshot (run_id, year, detail)", self._life_snapshots)
        self._write_narrative()
        if self._extinctions:
            with self.conn.cursor() as cur:
                cur.executemany(
                    "update settlement set extinct = %s where run_id = %s and id = %s",
                    self._extinctions,
                )
        terrain.assign_pending(self.conn, self.run_id, self.cfg.world)
        self.conn.commit()
        self._reset_buffers()
        self._pending_years = 0

    def _write_narrative(self) -> None:
        """narrative rows need their generated ids back, so causes and
        principals can point at them — COPY cannot return them, so this one
        table is inserted rather than copied."""
        if not self._narrative:
            return
        with self.conn.cursor() as cur:
            for event in self._narrative:
                cur.execute(
                    """
                    insert into narrative_event
                        (run_id, year, type, settlement_id, other_id, dimension,
                         from_value, to_value, trigger, participants, magnitude, detail)
                    values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    returning id
                    """,
                    (
                        self.run_id, event.year, event.type, event.settlement, event.other,
                        event.dimension, event.from_value, event.to_value, event.trigger,
                        list(event.participants), event.magnitude,
                        json.dumps(event.detail, default=str),
                    ),
                )
                event_id = cur.fetchone()[0]
                if event.causes:
                    cur.executemany(
                        "insert into narrative_cause (run_id, event_id, cause, weight) "
                        "values (%s, %s, %s, %s)",
                        [
                            (self.run_id, event_id, cause, float(weight))
                            for cause, weight in event.causes.items()
                        ],
                    )
                if event.principals:
                    cur.executemany(
                        "insert into narrative_principal "
                        "(run_id, event_id, settlement_id, agent_id, rank, standing, age) "
                        "values (%s, %s, %s, %s, %s, %s, %s)",
                        [
                            (self.run_id, event_id, p["settlement"], p["agent"],
                             p["rank"], p["standing"], p["age"])
                            for p in event.principals
                        ],
                    )

    def _copy(self, target: str, rows: list[tuple]) -> None:
        if not rows:
            return
        with self.conn.cursor() as cur, cur.copy(f"copy {target} from stdin") as copy:
            for row in rows:
                copy.write_row(row)


def open_sink(
    cfg: Config, dsn: str | None, keep: bool = False, note: str | None = None
) -> Sink:
    """a postgres sink when history is switched on, otherwise a no-op."""
    if not cfg.history.enabled:
        return NullSink()
    return PostgresSink(db.resolve_dsn(dsn), cfg, keep=keep, note=note)
