"""the simulation core: agents, settlements, and the yearly tick.

one tick is one year. the cultural rule is axelrod's dissemination model
(axelrod 1997, "the dissemination of culture") with two additions:

  * prestige bias multiplies the overlap probability rather than adding to it,
    so an overlap of zero stays zero and cultural boundaries can still freeze.
  * interaction is dense within a settlement and sparse between settlements,
    so settlements — not lattice cells — are the unit of divergence.

no llm call happens anywhere in this file. see mores/flavor.py.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .config import Config
from . import ecology, ruins
from .disease import advance as disease_advance
from .terrain import _RIVER, build_field
from .trade import network, weighted_choices
from .traits import choose, dominant, inherit, overlap, random_vectors, reroll_existing
from .variants import VariantRegistry


# how an agent came to hold the value it currently holds, per dimension.
#
# this is INSTRUMENTATION: it records what the tick already decided and changes
# no behaviour whatsoever (tests/test_engine.py asserts a run is bit-identical
# with it). it exists because migration's influence is diffuse and cumulative —
# there is no discrete moment to name — so the only truthful way to attribute a
# cultural shift is to count how its holders actually got it.
ACQUIRED_INHERITED = 0    # born holding it
ACQUIRED_LOCAL = 1        # copied from someone in the same settlement
ACQUIRED_FOREIGN = 2      # copied from another settlement, ordinary contact
ACQUIRED_SUBJUGATION = 3  # copied from this settlement's conqueror
ACQUIRED_MUTATION = 4     # drifted into existence here
ACQUIRED_MIGRATION = 5    # carried in by someone who moved here
ACQUIRED_FOUNDING = 6     # carried out by a founding party

ACQUIRED_NAMES = {
    ACQUIRED_INHERITED: "inherited",
    ACQUIRED_LOCAL: "local",
    ACQUIRED_FOREIGN: "foreign_contact",
    ACQUIRED_SUBJUGATION: "subjugation",
    ACQUIRED_MUTATION: "mutation",
    ACQUIRED_MIGRATION: "migration",
    ACQUIRED_FOUNDING: "founder_effect",
}


@dataclass
class Population:
    """struct-of-arrays agent store. dead slots are never reused, which keeps
    kin ids valid forever and makes lineage queries trivial."""

    n_dims: int
    traits: np.ndarray = field(init=False)
    acquired: np.ndarray = field(init=False)
    age: np.ndarray = field(init=False)
    settlement: np.ndarray = field(init=False)
    mother: np.ndarray = field(init=False)
    father: np.ndarray = field(init=False)
    born: np.ndarray = field(init=False)
    died: np.ndarray = field(init=False)
    alive: np.ndarray = field(init=False)
    n: int = 0

    def __post_init__(self) -> None:
        cap = 4096
        # int32, not int8: with open-ended novelty a dimension accumulates
        # thousands of variants over a run and int8 would wrap silently
        self.traits = np.zeros((cap, self.n_dims), dtype=np.int32)
        self.acquired = np.zeros((cap, self.n_dims), dtype=np.int8)
        self.age = np.zeros(cap, dtype=np.int16)
        self.settlement = np.full(cap, -1, dtype=np.int32)
        self.mother = np.full(cap, -1, dtype=np.int32)
        self.father = np.full(cap, -1, dtype=np.int32)
        self.born = np.zeros(cap, dtype=np.int32)
        self.died = np.full(cap, -1, dtype=np.int32)
        self.alive = np.zeros(cap, dtype=bool)

    @property
    def capacity(self) -> int:
        return self.alive.size

    def _reserve(self, extra: int) -> None:
        need = self.n + extra
        if need <= self.capacity:
            return
        cap = self.capacity
        while cap < need:
            cap *= 2
        pad = cap - self.capacity
        self.traits = np.vstack([self.traits, np.zeros((pad, self.n_dims), np.int32)])
        self.acquired = np.vstack([self.acquired, np.zeros((pad, self.n_dims), np.int8)])
        self.age = np.concatenate([self.age, np.zeros(pad, np.int16)])
        self.settlement = np.concatenate([self.settlement, np.full(pad, -1, np.int32)])
        self.mother = np.concatenate([self.mother, np.full(pad, -1, np.int32)])
        self.father = np.concatenate([self.father, np.full(pad, -1, np.int32)])
        self.born = np.concatenate([self.born, np.zeros(pad, np.int32)])
        self.died = np.concatenate([self.died, np.full(pad, -1, np.int32)])
        self.alive = np.concatenate([self.alive, np.zeros(pad, bool)])

    def add(
        self,
        traits: np.ndarray,
        settlement: np.ndarray,
        age: np.ndarray,
        mother: np.ndarray,
        father: np.ndarray,
        year: int,
        acquired: np.ndarray | None = None,
    ) -> np.ndarray:
        count = traits.shape[0]
        if count == 0:
            return np.empty(0, dtype=np.int64)
        self._reserve(count)
        ids = np.arange(self.n, self.n + count)
        self.traits[ids] = traits
        self.acquired[ids] = ACQUIRED_INHERITED if acquired is None else acquired
        self.settlement[ids] = settlement
        self.age[ids] = age
        self.mother[ids] = mother
        self.father[ids] = father
        self.born[ids] = year
        self.died[ids] = -1
        self.alive[ids] = True
        self.n += count
        return ids

    def living(self) -> np.ndarray:
        return np.flatnonzero(self.alive[: self.n])


@dataclass
class Settlements:
    """struct-of-arrays settlement store. like agents, dead slots are never
    reused — parent and conqueror ids stay valid forever — and the arrays grow
    on demand. [settlements].max_settlements bounds how many are ALIVE at
    once, not how many the run ever creates: a world that churns through its
    settlements keeps founding new ones where a fixed-slot world would
    silently freeze once the slots ran out."""

    capacity: int
    x: np.ndarray = field(init=False)
    y: np.ndarray = field(init=False)
    wealth: np.ndarray = field(init=False)
    founded: np.ndarray = field(init=False)
    parent: np.ndarray = field(init=False)
    conqueror: np.ndarray = field(init=False)
    subjugated_until: np.ndarray = field(init=False)
    victories: np.ndarray = field(init=False)
    wars: np.ndarray = field(init=False)
    trades: np.ndarray = field(init=False)
    ally: np.ndarray = field(init=False)
    allied_since: np.ndarray = field(init=False)
    allied_until: np.ndarray = field(init=False)
    discontent: np.ndarray = field(init=False)
    aggression: np.ndarray = field(init=False)
    openness: np.ndarray = field(init=False)
    industriousness: np.ndarray = field(init=False)
    wanderlust: np.ndarray = field(init=False)
    alive: np.ndarray = field(init=False)
    n: int = 0

    def __post_init__(self) -> None:
        cap = self.capacity
        self.x = np.zeros(cap)
        self.y = np.zeros(cap)
        self.wealth = np.zeros(cap)
        self.founded = np.zeros(cap, dtype=np.int32)
        self.parent = np.full(cap, -1, dtype=np.int32)
        self.conqueror = np.full(cap, -1, dtype=np.int32)
        self.subjugated_until = np.zeros(cap, dtype=np.int32)
        self.victories = np.zeros(cap, dtype=np.int32)
        self.wars = np.zeros(cap, dtype=np.int32)
        self.trades = np.zeros(cap, dtype=np.int32)
        # ALLIANCE: at most one ally at a time, symmetric, term-limited
        self.ally = np.full(cap, -1, dtype=np.int32)
        self.allied_since = np.zeros(cap, dtype=np.int32)
        self.allied_until = np.zeros(cap, dtype=np.int32)
        # consecutive years a settlement's cohesion has sat below the
        # secession threshold — the fuse on a faction walking out
        self.discontent = np.zeros(cap, dtype=np.int32)
        # a settlement can only LOSE cohesion it once had: a freshly random
        # world converging is not discontent, so the fuse stays disarmed until
        # the settlement has been cohesive at least once
        self.was_cohesive = np.zeros(cap, dtype=bool)
        # DISPOSITION: temperament multipliers resolved at creation, inherited
        # down a founding line, never changed by conquest — an occupied people
        # keeps its character even while its customs are pulled at.
        self.aggression = np.ones(cap)
        self.openness = np.ones(cap)
        self.industriousness = np.ones(cap)
        self.wanderlust = np.ones(cap)
        self.alive = np.zeros(cap, dtype=bool)

    def _reserve(self, extra: int) -> None:
        need = self.n + extra
        if need <= self.capacity:
            return
        cap = self.capacity
        while cap < need:
            cap *= 2
        pad = cap - self.capacity
        grow = {
            "x": 0.0, "y": 0.0, "wealth": 0.0,
            "founded": 0, "parent": -1, "conqueror": -1, "subjugated_until": 0,
            "victories": 0, "wars": 0, "trades": 0,
            "ally": -1, "allied_since": 0, "allied_until": 0,
            "discontent": 0, "was_cohesive": False,
            "aggression": 1.0, "openness": 1.0, "industriousness": 1.0,
            "wanderlust": 1.0, "alive": False,
        }
        for name, fill in grow.items():
            array = getattr(self, name)
            setattr(
                self,
                name,
                np.concatenate([array, np.full(pad, fill, dtype=array.dtype)]),
            )
        self.capacity = cap

    def add(self, x: float, y: float, parent: int, year: int) -> int:
        self._reserve(1)
        i = self.n
        self.x[i] = x
        self.y[i] = y
        self.wealth[i] = 0.0
        self.founded[i] = year
        self.parent[i] = parent
        self.conqueror[i] = -1
        self.subjugated_until[i] = 0
        self.victories[i] = 0
        self.wars[i] = 0
        self.trades[i] = 0
        self.ally[i] = -1
        self.allied_since[i] = 0
        self.allied_until[i] = 0
        self.discontent[i] = 0
        self.was_cohesive[i] = False
        if parent >= 0:
            self.aggression[i] = self.aggression[parent]
            self.openness[i] = self.openness[parent]
            self.industriousness[i] = self.industriousness[parent]
            self.wanderlust[i] = self.wanderlust[parent]
        else:
            self.aggression[i] = 1.0
            self.openness[i] = 1.0
            self.industriousness[i] = 1.0
            self.wanderlust[i] = 1.0
        self.alive[i] = True
        self.n += 1
        return i

    def living(self) -> np.ndarray:
        return np.flatnonzero(self.alive[: self.n])


@dataclass
class BirthBatch:
    ids: np.ndarray
    settlement: np.ndarray
    mother: np.ndarray
    father: np.ndarray


@dataclass
class DeathBatch:
    ids: np.ndarray
    settlement: np.ndarray
    age: np.ndarray


@dataclass
class MutationBatch:
    agents: np.ndarray
    settlement: np.ndarray
    dimension: np.ndarray
    old_value: np.ndarray
    new_value: np.ndarray


@dataclass
class MigrationBatch:
    agents: np.ndarray
    origin: np.ndarray
    destination: np.ndarray


@dataclass
class CopyBatch:
    """individual trait copies, as trait *indices*; the sink resolves names."""

    agents: np.ndarray
    settlement: np.ndarray
    dimension: np.ndarray
    old_value: np.ndarray
    new_value: np.ndarray


@dataclass
class YearEvents:
    """what happened this year. the history sink drains this into postgres.

    the per-agent batches stay as numpy arrays rather than dicts: at a few
    hundred births and deaths a year over thousands of years, building python
    objects here would cost more than the tick itself.
    """

    year: int = 0
    births: int = 0
    deaths: int = 0
    interactions: int = 0
    copies: int = 0
    mutations: int = 0
    migrations: int = 0
    foundings: list[dict] = field(default_factory=list)
    eras: list[dict] = field(default_factory=list)
    conquests: list[dict] = field(default_factory=list)
    extinctions: list[dict] = field(default_factory=list)
    alliances: list[dict] = field(default_factory=list)
    alliance_ends: list[dict] = field(default_factory=list)
    secessions: list[dict] = field(default_factory=list)
    weather: list[dict] = field(default_factory=list)
    ecology: list[dict] = field(default_factory=list)
    subsistence: list[dict] = field(default_factory=list)
    biota: list[dict] = field(default_factory=list)
    community: list[dict] = field(default_factory=list)
    life: list[dict] = field(default_factory=list)
    routes: list[dict] = field(default_factory=list)
    disease: list[dict] = field(default_factory=list)
    born: list[BirthBatch] = field(default_factory=list)
    died: list[DeathBatch] = field(default_factory=list)
    copied: list[CopyBatch] = field(default_factory=list)
    mutated: list[MutationBatch] = field(default_factory=list)
    moved: list[MigrationBatch] = field(default_factory=list)


class Simulation:
    def __init__(self, cfg: Config, rng: np.random.Generator | None = None, *, terrain_field=None) -> None:
        self.cfg = cfg
        self.rng = np.random.default_rng(cfg.run.seed) if rng is None else rng
        self.schema = cfg.traits
        self.variants = VariantRegistry(self.schema)
        self.open_novelty = cfg.culture.open_novelty
        # dispositions are fixed at creation and inherited, so if every initial
        # settlement is neutral the whole run is — the hot paths skip the
        # per-actor exponent work and stay bit-identical with older runs.
        # trait effects make dispositions CULTURAL, so they re-activate them.
        self._trait_effects = cfg.culture.trait_effects
        self._disp_active = cfg.disposition.active() or self._trait_effects
        # WEATHER (phase 7): the same deterministic elevation field the
        # database painter persists, plus a seeded climate cycle. its rng is
        # its own generator so the main stream is untouched either way.
        self.weather_on = cfg.weather.enabled
        self.field = None
        self._capacity_mult: np.ndarray | None = None
        self._regional_climate = None
        self._regional_weather = {}
        self._regional_drought = {}
        self._regional_flooding = set()
        self._infections = {}
        self._immunity = {}
        self._outbreaks = {}
        self._disease_seeded = False
        self._disease_rng = np.random.default_rng(cfg.run.seed ^ 0x44495345415345)
        self._trade_cache = {}
        self._trade_routes = []
        self._known_routes = set()
        if (self.weather_on or cfg.trade.enabled or cfg.terrain.generator == "worldengine"
                or (cfg.ecology.enabled and cfg.terrain.generator != "painter")):
            if terrain_field is not None:
                from .worldgen import validate_embedded
                validate_embedded(terrain_field, cfg)
                self.field = terrain_field
            else:
                self.field = build_field(cfg.run.seed, cfg.world, cfg.terrain)
        if self.weather_on:
            climate_rng = np.random.default_rng(cfg.run.seed ^ 0x57454154484552)
            self._climate_phases = (climate_rng.random(), climate_rng.random())
            self._drought = False
            self._flooding = False
            self._drought_since = 0
            self._habitat_n = 0
            self._moisture = np.zeros(0)
            self._riverine = np.zeros(0, dtype=bool)
            if cfg.weather.regional:
                from .weather import prepare
                self._regional_climate = prepare(self.field)
        # EARNED ERAS (phase 10): craft variants carry tiers, breakthroughs
        # raise them, and a settlement's era is the floor of its dominant
        # craft tiers — recomputed yearly, read by capacity and war.
        self._advancement = cfg.advancement.enabled
        self._craft_dims = np.flatnonzero(
            np.array([d.craft for d in self.schema.dimensions], dtype=bool)
        )
        self._era_tier = np.zeros(cfg.settlements.max_settlements, dtype=np.int64)
        self._known_era: dict[int, int] = {}
        self._alive_variants: list[np.ndarray] = []
        self.pop = Population(n_dims=self.schema.n)
        self.st = Settlements(capacity=cfg.settlements.max_settlements)
        self.year = 0
        self.events = YearEvents()
        self._geometry_dirty = True
        self._seed_world()
        self.ecology = ecology.initialize(self)
        self.community = None
        if cfg.community.enabled:
            from . import community
            self.community = community.initialize(self)
        self.life = None
        if cfg.life.enabled:
            from . import life
            self.life = life.initialize(self)
        self._effective_dispositions()
        self._refresh_eras()

    # ------------------------------------------------------------------
    # setup
    # ------------------------------------------------------------------

    def _seed_world(self) -> None:
        cfg = self.cfg
        rng = self.rng
        placed = 0
        attempts = 0
        while placed < cfg.population.initial_settlements and attempts < 10_000:
            attempts += 1
            x = rng.random() * cfg.world.width
            y = rng.random() * cfg.world.height
            if not self._far_enough(x, y):
                continue
            if self.field is not None and self.field.sea[self.field.cell_of(x, y)]:
                continue  # the world has real water now; nobody starts in it
            idx = self.st.add(x, y, parent=-1, year=0)
            (
                self.st.aggression[idx],
                self.st.openness[idx],
                self.st.industriousness[idx],
                self.st.wanderlust[idx],
            ) = cfg.disposition.resolve(idx)
            count = cfg.population.initial_agents_per_settlement
            if cfg.world.initial_culture == "per_settlement":
                base = random_vectors(rng, 1, self.variants.seed_counts)
                traits = np.repeat(base, count, axis=0)
                jitter = rng.random(traits.shape) < 0.1
                r, c = np.nonzero(jitter)
                if r.size:
                    traits[r, c] = (
                        rng.random(r.size) * self.variants.seed_counts[c]
                    ).astype(np.int32)
            else:
                traits = random_vectors(rng, count, self.variants.seed_counts)
            lo, hi = cfg.population.fertile_age
            age = rng.integers(lo, hi, size=count).astype(np.int16)
            self.pop.add(
                traits,
                np.full(count, idx, dtype=np.int32),
                age,
                np.full(count, -1, dtype=np.int32),
                np.full(count, -1, dtype=np.int32),
                year=0,
            )
            placed += 1
        self._refresh_geometry()

    def _far_enough(self, x: float, y: float) -> bool:
        live = self.st.living()
        if live.size == 0:
            return True
        d = np.hypot(self.st.x[live] - x, self.st.y[live] - y)
        return bool(d.min() >= self.cfg.settlements.min_separation)

    # ------------------------------------------------------------------
    # geometry — recomputed only when the settlement set changes
    # ------------------------------------------------------------------

    def _refresh_geometry(self) -> None:
        live = self.st.living()
        self._live_st = live
        n = live.size
        if n == 0:
            self._trade_routes = []
            self._trade_pairs = (np.zeros(0, np.int32), np.zeros(0, np.int32))
            self._dist = np.zeros((0, 0))
            self._contact = (np.zeros((0, 0), np.int32), np.zeros(0, np.int32))
            self._migrate_to = (np.zeros((0, 0), np.int32), np.zeros(0, np.int32))
            self._war_pairs = (np.zeros(0, np.int32), np.zeros(0, np.int32))
            self._geometry_dirty = False
            return
        dx = self.st.x[live][:, None] - self.st.x[live][None, :]
        dy = self.st.y[live][:, None] - self.st.y[live][None, :]
        dist = np.hypot(dx, dy)
        self._dist = dist
        contact_dist = dist
        radius = self.cfg.world.interaction_radius
        if self.cfg.trade.enabled:
            positions = [(int(s), float(self.st.x[s]), float(self.st.y[s])) for s in live]
            contact_dist, self._trade_routes = network(self.field, positions, self.cfg.trade, self._trade_cache)
            radius = self.cfg.trade.range
            pairs = {(r["a"], r["b"]) for r in self._trade_routes}
            for a, b in sorted(pairs - self._known_routes):
                self.events.routes.append({"type": "trade_route_opened", "year": self.year, "settlement": a, "other": b})
            for a, b in sorted(self._known_routes - pairs):
                self.events.routes.append({"type": "trade_route_closed", "year": self.year, "settlement": a, "other": b})
            self._known_routes = pairs
            self._trade_pairs = (np.array([r["a"] for r in self._trade_routes], np.int32),
                                 np.array([r["b"] for r in self._trade_routes], np.int32))
        self._contact = self._padded_neighbours(live, contact_dist, radius)
        if self.cfg.trade.enabled:
            table, counts = self._contact
            self._contact_costs = np.full(table.shape, np.inf)
            local = {int(s): i for i, s in enumerate(live)}
            for row, sid in enumerate(live):
                self._contact_costs[sid, :counts[sid]] = [contact_dist[row, local[int(t)]] for t in table[sid, :counts[sid]]]
        self._migrate_to = self._padded_neighbours(live, dist, self.cfg.migration.range)
        iu = np.triu_indices(n, k=1)
        within = dist[iu] <= self.cfg.war.range
        self._war_pairs = (live[iu[0][within]], live[iu[1][within]])
        self._geometry_dirty = False

    @staticmethod
    def _padded_neighbours(
        live: np.ndarray, dist: np.ndarray, radius: float
    ) -> tuple[np.ndarray, np.ndarray]:
        """for each live settlement, the ids of others within radius, right-padded.

        returns (table indexed by *global* settlement id, count per global id).
        """
        n = live.size
        mask = (dist <= radius) & ~np.eye(n, dtype=bool)
        counts = mask.sum(axis=1)
        width = max(1, int(counts.max()) if n else 1)
        table = np.zeros((live.max() + 1 if n else 1, width), dtype=np.int32)
        per_id = np.zeros(live.max() + 1 if n else 1, dtype=np.int32)
        for row in range(n):
            targets = live[mask[row]]
            gid = live[row]
            per_id[gid] = targets.size
            if targets.size:
                table[gid, : targets.size] = targets
        return table, per_id

    # ------------------------------------------------------------------
    # derived quantities
    # ------------------------------------------------------------------

    def settlement_counts(self) -> np.ndarray:
        living = self.pop.living()
        if living.size == 0:
            return np.zeros(self.st.n, dtype=np.int64)
        return np.bincount(self.pop.settlement[living], minlength=self.st.n)

    def settlement_prestige(self) -> np.ndarray:
        """normalised standing per settlement, in [0, 1]."""
        cfg = self.cfg.culture
        counts = self.settlement_counts()
        live = self.st.living()
        out = np.zeros(self.st.n)
        if live.size == 0:
            return out
        raw = (
            cfg.prestige_population_weight * np.log1p(counts[live])
            + cfg.prestige_wealth_weight * np.log1p(np.maximum(self.st.wealth[live], 0.0))
            + cfg.prestige_victory_weight * np.log1p(self.st.victories[live])
        )
        lo, hi = raw.min(), raw.max()
        out[live] = 0.5 if hi <= lo else (raw - lo) / (hi - lo)
        return out

    @property
    def value_counts(self) -> np.ndarray:
        """per-dimension count of variants EVER minted, seeds included.

        grows during an open-ended run, so every consumer must read it fresh
        rather than caching it at construction.
        """
        return self.variants.counts()

    def alive_variants(self, record_peak: bool = False) -> list[np.ndarray]:
        """per dimension, the sorted variant ids someone alive still holds.

        also the natural place to update each variant's high-water mark of
        practitioners — that is a property of the run, not of the narrative
        layer, and tracking it there left it wrong for any run with narration
        switched off.
        """
        living = self.pop.living()
        if living.size == 0:
            return [np.zeros(0, dtype=np.int64) for _ in range(self.schema.n)]
        traits = self.pop.traits[living]
        out = []
        for d in range(self.schema.n):
            ids, counts = np.unique(traits[:, d], return_counts=True)
            if record_peak:
                self.variants.observe_peak(d, ids, counts)
            out.append(ids)
        return out

    def agent_standing(
        self, agents: np.ndarray | None = None, prestige: np.ndarray | None = None
    ) -> np.ndarray:
        """an individual's standing: their settlement's, tempered by their age.

        this is the same quantity the interaction rule uses to weight who copies
        whom, exposed so that the highest-standing people present at an event
        can be recorded while they are still alive to be recorded.
        """
        if prestige is None:
            prestige = self.settlement_prestige()
        if agents is None:
            agents = self.pop.living()
        weight = self.cfg.culture.prestige_age_weight
        age_norm = np.clip(self.pop.age[agents] / self.cfg.population.max_age, 0.0, 1.0)
        return (prestige[self.pop.settlement[agents]] + weight * age_norm) / (1.0 + weight)

    # ------------------------------------------------------------------
    # the tick
    # ------------------------------------------------------------------

    def step(self) -> YearEvents:
        self.year += 1
        self.events = YearEvents(year=self.year)
        if self._geometry_dirty:
            self._refresh_geometry()
        self._expire_subjugation()
        self._expire_alliances()
        self._weather()
        if self.community is not None:
            from . import community
            community.begin_year(self)
        if self.life is not None:
            from . import life
            life.begin_year(self)
        ecology.advance(self)
        if self.community is not None:
            community.after_harvest(self)
        if self.life is not None:
            life.after_harvest(self)
            self._cull_empty_settlements()
        # the living variant pool is what imitation error re-rolls onto, so it
        # has to reflect the world at the start of the year
        self._alive_variants = self.alive_variants(record_peak=True)
        # what a settlement's people practise NOW decides how it behaves this
        # year (and re-binds the aliases: the arrays may have been regrown)
        self._effective_dispositions()
        # the year's eras are fixed before anything else happens, so
        # breakthroughs, capacity and war all read the same state of knowledge
        self._refresh_eras()
        self._age_and_die()
        disease_advance(self)
        self._reproduce()
        self._interact()
        self._drift()
        self._migrate()
        self._economy()
        if self.life is not None:
            life.after_economy(self)
        # marriages form before the year's wars, so a fresh alliance keeps the
        # peace from the wedding on
        self._ally()
        self._war()
        self._found()
        self._secede()
        if self.life is not None:
            life.finish_year(self)
        if self._geometry_dirty:
            self._refresh_geometry()
        ecology.finish_year(self)
        if self.community is not None:
            community.finish_year(self)
        return self.events

    def run(self, years: int, on_year=None) -> None:
        for _ in range(years):
            events = self.step()
            if on_year is not None:
                on_year(self, events)

    # -- demography ----------------------------------------------------

    def _age_and_die(self) -> None:
        cfg = self.cfg.population
        living = self.pop.living()
        if living.size == 0:
            return
        self.pop.age[living] += 1
        age = self.pop.age[living]
        p = np.full(living.size, cfg.death_rate_base, dtype=float)
        p[age <= 1] = cfg.infant_mortality
        old = age >= cfg.old_age
        p[old] = cfg.death_rate_old * (1.0 + (age[old] - cfg.old_age) / 20.0)
        counts = self.settlement_counts()
        homes = self.pop.settlement[living]
        occupancy = counts[homes] / self._capacity(homes)
        p += np.maximum(0.0, occupancy - 1.0) * cfg.crowding_mortality
        p[age >= cfg.max_age] = 1.0
        dead = living[self.rng.random(living.size) < p]
        if dead.size:
            self._record_deaths(dead)
        self._cull_empty_settlements()

    def _record_deaths(self, dead: np.ndarray) -> None:
        self.events.died.append(
            DeathBatch(
                ids=dead.astype(np.int64),
                settlement=self.pop.settlement[dead].copy(),
                age=self.pop.age[dead].copy(),
            )
        )
        self.pop.alive[dead] = False
        self.pop.died[dead] = self.year
        self.events.deaths += int(dead.size)

    def _reproduce(self) -> None:
        cfg = self.cfg.population
        living = self.pop.living()
        if living.size == 0:
            return
        lo, hi = cfg.fertile_age
        age = self.pop.age[living]
        fertile = living[(age >= lo) & (age <= hi)]
        if fertile.size < 2:
            return
        counts = self.settlement_counts()
        fertile_homes = self.pop.settlement[fertile]
        occupancy = counts[fertile_homes] / self._capacity(fertile_homes)
        room = np.clip(1.0 - occupancy**cfg.crowding_exponent, 0.0, 1.0)
        if self.life is not None and self.cfg.life.households_enabled:
            from .households import fertility_multiplier
            room = room * fertility_multiplier(self, fertile)
        bearing = fertile[self.rng.random(fertile.size) < cfg.birth_rate * room]
        if bearing.size == 0:
            return

        # index fertile agents by settlement so a partner can be drawn locally
        fs = self.pop.settlement[fertile]
        order = np.argsort(fs, kind="stable")
        by_settlement = fertile[order]
        sorted_s = fs[order]
        per = np.bincount(sorted_s, minlength=self.st.n)
        starts = np.concatenate([[0], np.cumsum(per)[:-1]])

        ms = self.pop.settlement[bearing]
        usable = per[ms] >= 2
        bearing, ms = bearing[usable], ms[usable]
        if bearing.size == 0:
            return
        offset = (self.rng.random(ms.size) * per[ms]).astype(np.int64)
        partner = by_settlement[starts[ms] + offset]
        clash = partner == bearing
        if clash.any():
            shifted = (offset[clash] + 1) % per[ms[clash]]
            partner[clash] = by_settlement[starts[ms[clash]] + shifted]

        if self.life is not None and self.cfg.life.relationships_enabled:
            from .relationships import coparents
            partner = coparents(self,bearing,partner,fertile)
            usable = partner >= 0
            bearing,ms,partner = bearing[usable],ms[usable],partner[usable]
            if bearing.size == 0:
                return

        children, took_bearer = inherit(
            self.rng, self.pop.traits[bearing], self.pop.traits[partner]
        )
        # IMITATION ERROR, not invention: a child mishearing a parent lands on a
        # practice that already exists. only mutation mints something new.
        drift_row, drift_col = choose(
            self.rng, children.shape, self.cfg.culture.inheritance_drift
        )
        drifted = np.zeros(children.shape, dtype=bool)
        if drift_row.size:
            drifted[drift_row, drift_col] = True
            children[drift_row, drift_col] = self._reroll(
                children[drift_row, drift_col], drift_col
            )
        # provenance follows the value down the generations, so a custom carried
        # in by migration two lifetimes ago is still credited to migration
        inherited_tags = np.where(
            took_bearer, self.pop.acquired[bearing], self.pop.acquired[partner]
        )
        inherited_tags[drifted] = ACQUIRED_MUTATION
        ids = self.pop.add(
            children,
            ms.astype(np.int32),
            np.zeros(bearing.size, dtype=np.int16),
            bearing.astype(np.int32),
            partner.astype(np.int32),
            self.year,
            acquired=inherited_tags.astype(np.int8),
        )
        self.events.births = int(bearing.size)
        self.events.born.append(
            BirthBatch(
                ids=ids.astype(np.int64),
                settlement=ms.astype(np.int32).copy(),
                mother=bearing.astype(np.int64),
                father=partner.astype(np.int64),
            )
        )

    # -- culture -------------------------------------------------------

    def _interact(self) -> None:
        """a year's worth of cultural contact, as sequential sub-rounds.

        each round every agent acts AT MOST ONCE. that constraint is load-bearing:
        axelrod's rule is inherently sequential, and batching several interactions
        per agent into one update makes an agent absorb dimensions from several
        different partners against a single frozen snapshot — a mosaic of the whole
        settlement rather than a step toward one neighbour. that destroys
        convergence entirely, and no amount of extra contact repairs it.
        """
        cfg = self.cfg.culture
        living = self.pop.living()
        if living.size < 2 or self.st.n == 0:
            return

        s = self.pop.settlement[living]
        order = np.argsort(s, kind="stable")
        members = living[order]
        sorted_s = s[order]
        per = np.bincount(sorted_s, minlength=self.st.n)
        starts = np.concatenate([[0], np.cumsum(per)[:-1]])

        # prestige is a settlement-level property; it does not move within a year
        prestige = self.settlement_prestige()

        rounds = max(0, int(cfg.interactions_per_agent))
        remainder = cfg.interactions_per_agent - rounds
        for round_index in range(rounds):
            self._interaction_round(members, members, per, starts, prestige, round_index=round_index)
        if remainder > 0:
            partial = members[self.rng.random(members.size) < remainder]
            if partial.size:
                self._interaction_round(partial, members, per, starts, prestige, round_index=rounds)

    def _interaction_round(
        self,
        actor: np.ndarray,
        members: np.ndarray,
        per: np.ndarray,
        starts: np.ndarray,
        prestige: np.ndarray,
        *,
        round_index: int = 0,
    ) -> None:
        cfg = self.cfg.culture
        n_events = actor.size
        if n_events == 0:
            return
        actor_s = self.pop.settlement[actor]

        contact_table, contact_count = self._contact
        # OPENNESS touch point 1: an open settlement's people reach abroad more
        foreign = self.rng.random(n_events) < cfg.foreign_contact_rate * self._open[actor_s]
        foreign &= contact_count[actor_s] > 0
        partner_s = actor_s.copy()

        if foreign.any():
            fs = actor_s[foreign]
            draws = self.rng.random(fs.size)
            pick = (weighted_choices(draws, self._contact_costs[fs]) if self.cfg.trade.enabled
                    else (draws * contact_count[fs]).astype(np.int64))
            chosen = contact_table[fs, pick]
            # a subjugated settlement is pulled toward its conqueror
            lord = self.st.conqueror[fs]
            pull = cfg.subjugation_pull
            if self.life is not None and self.cfg.life.occupation_enabled:
                from .governance import contact_multiplier
                pull = np.clip(pull * contact_multiplier(self, actor[foreign]), 0., 1.)
            pulled = (lord >= 0) & (self.rng.random(fs.size) < pull)
            chosen = np.where(pulled, lord, chosen)
            # ALLIANCE: marriage ties lean foreign contact toward the ally.
            # the conqueror's pull wins — occupation outranks in-laws. gated on
            # the rate so a no-alliance config keeps its exact rng stream.
            if self.cfg.alliance.rate > 0.0:
                friend = self.st.ally[fs]
                drawn = (
                    (friend >= 0)
                    & ~pulled
                    & (self.rng.random(fs.size) < self.cfg.alliance.contact_pull)
                )
                chosen = np.where(drawn, friend, chosen)
            partner_s[foreign] = chosen

        valid = per[partner_s] > 0
        # a same-settlement interaction needs someone else to talk to
        valid &= ~((partner_s == actor_s) & (per[actor_s] < 2))
        actor, actor_s, partner_s = actor[valid], actor_s[valid], partner_s[valid]
        if actor.size == 0:
            return

        offset = (self.rng.random(actor.size) * per[partner_s]).astype(np.int64)
        partner = members[starts[partner_s] + offset]
        distinct = partner != actor
        actor, partner = actor[distinct], partner[distinct]
        actor_s, partner_s = actor_s[distinct], partner_s[distinct]
        if actor.size == 0:
            return

        a_traits = self.pop.traits[actor]
        b_traits = self.pop.traits[partner]
        similarity = overlap(a_traits, b_traits)

        # prestige is a *multiplier* on the overlap probability, never an addend:
        # zero overlap must stay zero or cultural boundaries never freeze.
        age_norm = np.clip(self.pop.age / self.cfg.population.max_age, 0.0, 1.0)
        w_age = cfg.prestige_age_weight
        standing_a = (prestige[actor_s] + w_age * age_norm[actor]) / (1.0 + w_age)
        standing_b = (prestige[partner_s] + w_age * age_norm[partner]) / (1.0 + w_age)
        factor = 1.0 + cfg.prestige_weight * (standing_b - standing_a)

        lord = self.st.conqueror[actor_s]
        under_the_boot = lord == partner_s
        factor = np.where(under_the_boot, factor * cfg.subjugation_bias, factor)

        # homophily strength bends the overlap curve without ever lifting zero
        # off zero — the absorbing condition that lets boundaries freeze.
        # OPENNESS touch point 2: openness divides the exponent, so an open
        # actor tolerates difference and a closed one hardens the boundary
        if self._disp_active:
            exponent = cfg.homophily / self._open[actor_s]
            similarity = similarity ** exponent
        elif cfg.homophily != 1.0:
            similarity = similarity ** cfg.homophily
        p = np.clip(similarity * factor, 0.0, 1.0)
        engaged = (self.rng.random(actor.size) < p) & (similarity < 1.0)
        self.events.interactions += int(actor.size)
        if not engaged.any():
            return

        actor, partner = actor[engaged], partner[engaged]
        differing = self.pop.traits[actor] != self.pop.traits[partner]
        # pick a uniformly random dimension among those that differ
        scores = self.rng.random(differing.shape) * differing
        dim = scores.argmax(axis=1)
        # THE RATCHET (phase 10): nobody abandons a higher-tier craft for a
        # lower one — they talked, the actor didn't switch. this is what lets
        # a breakthrough become dominant instead of dying as a one-holder
        # curiosity. the ratchet is a CHOICE, so it breaks under the boot:
        # a copy imposed by the actor's conqueror replaces the better way —
        # the world's only honest road to a dark age (measured: without the
        # exemption, era regressions never occurred in any run). knowledge is
        # otherwise lost only when its holders die. consumes no rng, so the
        # off path stays bit-identical.
        if self._advancement and self._craft_dims.size:
            ratchet = np.zeros(actor.size, dtype=bool)
            actor_home = self.pop.settlement[actor]
            # imposition breaks the ratchet two ways while occupation lasts:
            # a copy straight from the conqueror, and a copy from a neighbour
            # who was already forced (their value is tagged SUBJUGATION) —
            # fear spreads inside the walls. after liberation the ratchet
            # re-arms, and any surviving keepers re-teach the better way.
            imposed = self.st.conqueror[actor_home] == self.pop.settlement[partner]
            occupied = self.st.conqueror[actor_home] >= 0
            for d in self._craft_dims.tolist():
                on_d = np.flatnonzero(dim == d)
                if on_d.size == 0:
                    continue
                tiers = self.variants.tiers(d)
                old_t = [tiers[int(v)] for v in self.pop.traits[actor[on_d], d]]
                new_t = [tiers[int(v)] for v in self.pop.traits[partner[on_d], d]]
                enforced = self.cfg.advancement.occupation_regression & (imposed[on_d] | (
                    occupied[on_d]
                    & (self.pop.acquired[partner[on_d], d] == ACQUIRED_SUBJUGATION)
                ))
                ratchet[on_d] = (np.array(old_t) > np.array(new_t)) & ~enforced
            if ratchet.any():
                keep = ~ratchet
                actor, partner, dim = actor[keep], partner[keep], dim[keep]
                engaged[engaged] = keep
                if actor.size == 0:
                    return
        sample = self.cfg.history.agent_trait_sample
        # capturing every copy is optional and expensive: a tuned 2000-year run
        # performs >100M of them. off by default; the settlement-level record
        # is what the spread and co-occurrence questions actually need.
        if sample > 0.0:
            if sample >= 1.0:
                keep = np.ones(actor.size, dtype=bool)
            elif self.cfg.history.copy_sampling == 'independent_v1':
                # A year can contain many copy rounds. Their identities come
                # from the physical loop, never from how many records we kept.
                # This stream is local: exact year-boundary resumes need no
                # additional state, and observing cannot consume human draws.
                seed = np.random.SeedSequence([self.cfg.run.seed, self.year, round_index, 0x434F5059])
                observation_rng = np.random.Generator(np.random.PCG64(seed))
                keep = observation_rng.random(actor.size) < sample
            else:
                keep = self.rng.random(actor.size) < sample
            if keep.any():
                kept_actor = actor[keep]
                kept_dim = dim[keep]
                self.events.copied.append(
                    CopyBatch(
                        agents=kept_actor.astype(np.int64),
                        settlement=self.pop.settlement[kept_actor].copy(),
                        dimension=kept_dim.astype(np.int16),
                        old_value=self.pop.traits[kept_actor, kept_dim].copy(),
                        new_value=self.pop.traits[partner[keep], kept_dim].copy(),
                    )
                )
        self.pop.traits[actor, dim] = self.pop.traits[partner, dim]

        # record HOW it arrived, so a later shift can be attributed truthfully.
        #
        # a copy WITHIN a settlement inherits the partner's tag rather than
        # being marked "local": the value was already here, and the channel that
        # brought it here is the partner's, not this hop. tagging it local
        # instead makes any outside influence die at the first re-copy — with 25
        # interactions a year that is almost immediately, which collapsed
        # everything to drift and reproduced the erasure this was meant to fix.
        # crossing a settlement boundary is a genuinely new channel, so those
        # get their own tag.
        home = actor_s[engaged]
        away = partner_s[engaged]
        channel = np.where(
            home == away, self.pop.acquired[partner, dim], ACQUIRED_FOREIGN
        )
        channel = np.where(self.st.conqueror[home] == away, ACQUIRED_SUBJUGATION, channel)
        self.pop.acquired[actor, dim] = channel.astype(np.int8)
        self.events.copies += int(actor.size)

    def _reroll(self, current: np.ndarray, dims: np.ndarray) -> np.ndarray:
        """land on a variant that already exists (imitation error)."""
        if self.open_novelty:
            return reroll_existing(self.rng, current, dims, self._alive_variants)
        counts = self.variants.seed_counts[dims]
        step = self.rng.integers(1, counts)
        return ((current.astype(np.int64) + step) % counts).astype(current.dtype)

    def _drift(self) -> None:
        """INVENTION. in an open-ended world this mints a brand new variant with
        a pointer to the one it descended from, so trait space grows and a lost
        variant is lost for good — its id is never reissued."""
        living = self.pop.living()
        rows, dims = choose(self.rng, (living.size, self.schema.n), self.cfg.culture.mutation_rate)
        agents = living[rows] if rows.size else rows
        old = self.pop.traits[agents, dims] if agents.size else np.empty(0, np.int32)
        if agents.size:
            if self.open_novelty:
                new = np.empty(agents.size, dtype=np.int32)
                homes = self.pop.settlement[agents]
                craft = set(self._craft_dims.tolist()) if self._advancement else set()
                for d in np.unique(dims):
                    where = np.flatnonzero(dims == d)
                    advance = (
                        self._breakthroughs(int(d), old[where], homes[where])
                        if int(d) in craft
                        else None
                    )
                    new[where] = self.variants.mint(
                        int(d), old[where], self.year, homes[where], advance=advance
                    )
            else:
                new = self._reroll(old, dims)
            self.pop.traits[agents, dims] = new
        else:
            new = np.empty(0, dtype=np.int32)
        self.events.mutations = int(agents.size)
        if agents.size:
            self.pop.acquired[agents, dims] = ACQUIRED_MUTATION
            self.events.mutated.append(
                MutationBatch(
                    agents=agents.astype(np.int64),
                    settlement=self.pop.settlement[agents].copy(),
                    dimension=dims.astype(np.int16),
                    old_value=old,
                    new_value=new,
                )
            )

    # -- earned eras (phase 10) ----------------------------------------

    def _refresh_eras(self) -> None:
        """each settlement's era tier: the floor of its dominant craft tiers.

        an era change is a chronicle event — 'the age arrived' or, when the
        practices that carried it die out, 'the age was lost'."""
        if not self._advancement or self._craft_dims.size == 0:
            return
        # settlement ids never stop growing (max_settlements caps the LIVING
        # count, not the ids), so the era array grows with them
        if self._era_tier.size < self.st.n:
            grown = np.zeros(max(self.st.n, self._era_tier.size * 2), dtype=np.int64)
            grown[: self._era_tier.size] = self._era_tier
            self._era_tier = grown
        self._era_tier[: self.st.n] = 0
        living = self.pop.living()
        if living.size == 0:
            return
        homes = self.pop.settlement[living]
        value_counts = self.value_counts
        for s in self.st.living().tolist():
            members = living[homes == s]
            if members.size == 0:
                continue
            dom = dominant(self.pop.traits[members], value_counts)
            craft = self._craft_dims.tolist()
            tiers = [self.variants.tier(int(d), int(dom[d])) for d in craft]
            era = min(tiers)
            self._era_tier[s] = era
            known = self._known_era.get(s)
            if known is None:
                self._known_era[s] = (era, tiers)
            elif era != known[0]:
                # the gate is the floor craft: for a rise, the dim that just
                # crossed (the previous floor); for a fall, the one now
                # holding the era down. its dominant way's holders carry the
                # provenance tags the narrative layer turns into causes.
                floor = known[1] if era > known[0] else tiers
                gate = craft[floor.index(min(floor))]
                holders = members[self.pop.traits[members, gate] == dom[gate]]
                values, counts = np.unique(
                    self.pop.acquired[holders, gate], return_counts=True
                )
                self.events.eras.append({
                    "year": self.year,
                    "settlement": s,
                    "from": known[0],
                    "to": era,
                    "dimension": self.schema.names[gate],
                    "tags": {int(t): int(c) for t, c in zip(values, counts)},
                })
                self._known_era[s] = (era, tiers)
            else:
                self._known_era[s] = (era, tiers)

    def _breakthroughs(
        self, dimension: int, parents: np.ndarray, homes: np.ndarray
    ) -> np.ndarray:
        """which of this year's craft mints advance a tier instead of landing
        beside their parent. the chance is scaled by what the minting
        settlement has earned — population and wealth — and capped so no
        craft outruns the settlement's era floor by more than craft_lead_max:
        knowledge advances as a front, not a spike."""
        cfg = self.cfg.advancement
        counts = self.settlement_counts()
        readiness = np.minimum(1.0, counts[homes] / cfg.breakthrough_population)
        readiness = readiness * np.minimum(
            1.0, self.st.wealth[homes] / cfg.breakthrough_wealth
        )
        advance = self.rng.random(parents.size) < cfg.breakthrough_chance * readiness
        if advance.any():
            tiers = np.array(
                [self.variants.tier(dimension, int(p)) for p in parents.tolist()],
                dtype=np.int64,
            )
            advance &= tiers + 1 <= self._era_tier[homes] + cfg.craft_lead_max
            if cfg.tier_cap:
                advance &= tiers + 1 <= cfg.tier_cap
        return advance

    # -- movement, economy, violence -----------------------------------

    def _migrate(self) -> None:
        if self.life is not None and self.cfg.life.households_enabled:
            from .households import movement
            movement(self)
            self._cull_empty_settlements()
            return
        cfg = self.cfg.migration
        living = self.pop.living()
        if living.size == 0:
            return
        # WANDERLUST touch point 1: restless settlements shed more migrants
        wander = self._wander[self.pop.settlement[living]]
        movers = living[self.rng.random(living.size) < cfg.rate * wander]
        if movers.size == 0:
            return
        table, count = self._migrate_to
        home = self.pop.settlement[movers]
        neighbours = table[home]
        in_range = np.arange(table.shape[1])[None, :] < count[home][:, None]
        # Deaths can abandon a settlement after this year's geometry was
        # cached. Moving into that dead ID would silently revive its population
        # without a founding and leave next year's contact table inconsistent.
        available = in_range & self.st.alive[neighbours]
        movable = available.any(axis=1)
        stale = bool(np.any((in_range & ~available)[movable]))
        movers, home, available = movers[movable], home[movable], available[movable]
        if movers.size == 0:
            return
        if self.ecology is not None or self._capacity_mult is not None or stale:
            # Same single destination draw, over currently occupied neighbors.
            neighbours = table[home]
            if self.ecology is not None:
                weights = ecology.food_multiplier(self, neighbours) * available
            elif self._capacity_mult is not None:
                weights = self._capacity_mult[neighbours] * available
            else:
                weights = available.astype(float)
            cumulative = np.cumsum(weights, axis=1)
            u = self.rng.random(home.size) * cumulative[:, -1]
            pick = (u[:, None] >= cumulative).sum(axis=1)
        else:
            pick = (self.rng.random(home.size) * count[home]).astype(np.int64)
        destination = table[home, pick]
        self.pop.settlement[movers] = destination
        # everything this person holds now counts as carried in
        self.pop.acquired[movers, :] = ACQUIRED_MIGRATION
        self.events.migrations = int(movers.size)
        self.events.moved.append(
            MigrationBatch(
                agents=movers.astype(np.int64),
                origin=home.astype(np.int32).copy(),
                destination=destination.astype(np.int32).copy(),
            )
        )

        if self.community is not None:
            from . import community
            community.people_moved(self, movers, home, destination)
            self._cull_empty_settlements()

    def _economy(self) -> None:
        cfg = self.cfg.settlements
        live = self.st.living()
        if live.size == 0:
            return
        counts = self.settlement_counts()
        # INDUSTRIOUSNESS touch points: harder-working settlements produce and
        # profit more; the trade *rate* is untouched — partners are geography
        self.st.wealth[live] += (
            counts[live] * cfg.wealth_per_capita * self._ind[live]
            - self.st.wealth[live] * cfg.wealth_decay
        )
        if self.ecology is not None:
            # Food-limited labor and finite woodland output affect production.
            production = ecology.food_multiplier(self, live)
            if getattr(self.cfg.ecology, 'society_enabled', False):
                labor = np.array([self.ecology.settlements.get(int(s), {}).get('labor_penalty', 0.) for s in live])
                production = production * (1. - labor)
            self.st.wealth[live] += (
                counts[live] * cfg.wealth_per_capita * self._ind[live]
                * (production - 1.)
                + ecology.resource_yield(self, live)
            )
        if self.community is not None:
            from . import community
            ritual_labor = community.labor_penalty(self, live)
            if np.any(ritual_labor):
                # Rituals consume a share of actual base production, after
                # the existing food and subsistence labor limits, exactly once.
                actual_production = production if self.ecology is not None else 1.
                self.st.wealth[live] -= (counts[live] * cfg.wealth_per_capita
                    * self._ind[live] * actual_production * ritual_labor)
        if self.life is not None:
            from . import construction, governance, households
            nutrition = households.nutrition_multiplier(self, live)
            works = construction.effects(self, live)['labor_penalty']
            dispute = governance.labor_penalty(self, live)
            remaining = nutrition * (1. - works) * (1. - dispute)
            actual = production if self.ecology is not None else np.ones(len(live))
            if self.community is not None:
                actual = actual * (1. - ritual_labor)
            self.st.wealth[live] -= counts[live] * cfg.wealth_per_capita * self._ind[live] * actual * (1. - remaining)
        i, j = self._trade_pairs if self.cfg.trade.enabled else self._war_pairs
        if i.size:
            traded = self.rng.random(i.size) < cfg.trade_rate
            if traded.any():
                if cfg.trade_accounting == 'per_pair_v1':
                    np.add.at(self.st.wealth, i[traded], cfg.trade_gain * self._ind[i[traded]])
                    np.add.at(self.st.wealth, j[traded], cfg.trade_gain * self._ind[j[traded]])
                else:
                    self.st.wealth[i[traded]] += cfg.trade_gain * self._ind[i[traded]]
                    self.st.wealth[j[traded]] += cfg.trade_gain * self._ind[j[traded]]
                # a settlement can sit in several trading pairs a year
                np.add.at(self.st.trades, i[traded], 1)
                np.add.at(self.st.trades, j[traded], 1)
        np.maximum(self.st.wealth, 0.0, out=self.st.wealth)

    def _war(self) -> None:
        cfg = self.cfg.war
        i_all, j_all = self._war_pairs
        if i_all.size == 0:
            return
        # AGGRESSION touch point: a war has an instigator, and the more warlike
        # of a pair sets its tempo — max, not mean, so one warlike line raises
        # the pair's rate even against a peaceable neighbour
        pair_aggression = np.maximum(self._agg[i_all], self._agg[j_all])
        pair_rate = cfg.rate * pair_aggression
        # ALLIANCE: a marriage pact suppresses war between the allied pair —
        # suppresses, never zeroes, because in-laws still fall out
        allied = self.st.ally[i_all] == j_all
        if allied.any():
            pair_rate = np.where(
                allied, pair_rate * self.cfg.alliance.war_suppression, pair_rate
            )
        contexts = None
        if self.community is not None:
            counts = self.settlement_counts()
            contexts = [self._community_conflict_context(int(i), int(j), float(rate), bool(pact), counts)
                        for i, j, rate, pact in zip(i_all, j_all, pair_rate, allied)]
            draws = self.rng.random(i_all.size)
            for context, draw in zip(contexts, draws):
                context['initiation_draw'] = float(draw)
                base = max(0., context['base_rate'])
                food, memory = context['shortage_pressure'], context['memory_pressure']
                # Removal can change which side would instigate. These
                # thresholds reconsider both directional choices, not just
                # the actor selected for the actual recorded encounter.
                context.setdefault('without_food_rate', min(1., base + memory))
                context.setdefault('without_memory_rate', min(1., base + food))
                context['shortage_contributed'] = bool(context['without_food_rate'] <= draw < context['augmented_rate'])
                context['memory_contributed'] = bool(context['without_memory_rate'] <= draw < context['augmented_rate'])
                for contribution, key, mechanism in (
                    ('shortage_contributed', context['source_shortage_key'], 'Removing unmet-food pressure would prevent this same draw from starting the war.'),
                    ('memory_contributed', context['source_memory_key'], context['memory_mechanism']),
                ):
                    if context[contribution] and key:
                        context['links'].append({'source_key': key, 'relationship': 'contributed_to', 'mechanism': mechanism})
                context['drivers'].append({'kind': 'initiation_draw', 'label': 'War initiation draw', 'value': float(draw), 'unit': 'uniform [0,1]'})
            fought = draws < np.array([context['augmented_rate'] for context in contexts])
        elif self.ecology is not None and getattr(self.cfg.ecology, 'society_enabled', False):
            counts = self.settlement_counts()
            contexts = [self._food_conflict_context(int(i), int(j), float(rate), bool(pact), counts)
                        for i, j, rate, pact in zip(i_all, j_all, pair_rate, allied)]
            draws = self.rng.random(i_all.size)
            for context, draw in zip(contexts, draws):
                context['initiation_draw'] = float(draw)
                contributed = context['base_rate'] <= draw < context['augmented_rate']
                context['shortage_contributed'] = bool(contributed)
                if contributed and context['source_shortage_key']:
                    context['links'] = [{'source_key': context['source_shortage_key'],
                        'relationship': 'contributed_to',
                        'mechanism': 'Unmet food needs increased the initiation probability enough for this same draw to start the war.'}]
                context['drivers'].append({'kind': 'initiation_draw', 'label': 'War initiation draw',
                                           'value': float(draw), 'unit': 'uniform [0,1]'})
            fought = draws < np.array([context['augmented_rate'] for context in contexts])
        else:
            draws = self.rng.random(i_all.size)
            fought = draws < pair_rate
        if not fought.any():
            return
        counts = self.settlement_counts()
        for index in np.flatnonzero(fought):
            i, j = i_all[index], j_all[index]
            if not (self.st.alive[i] and self.st.alive[j]):
                continue
            si, sj = self._strengths(int(i), int(j), counts)
            if si + sj <= 0:
                continue
            context = None if contexts is None else contexts[index]
            if self.life is not None and self.cfg.life.construction_enabled:
                from .construction import effects
                actor = (int(context['instigator']) if context is not None else
                         max((int(i),int(j)),key=lambda sid:(float(self._agg[sid]),-sid)))
                target = int(j) if actor == i else int(i)
                multiplier = float(effects(self,np.array([target]))['defense_multiplier'][0])
                if multiplier > 1.:
                    building = self.life['construction']['settlements'][target]['structures']['defenses']
                    before = si if target == i else sj
                    if target == i:
                        si *= multiplier
                    else:
                        sj *= multiplier
                    if context is None:
                        context = {'model':'life-v1', 'instigator':actor, 'intended_target':target,
                            'base_rate':float(pair_rate[index]), 'augmented_rate':float(pair_rate[index]),
                            'initiation_draw':float(draws[index]), 'drivers':[], 'links':[]}
                    if 'win_probability' in context:
                        context['pre_defense_win_probability'] = context['win_probability']
                        for driver in context['drivers']:
                            if driver['kind'] == 'war_risk':
                                driver['label'] = 'Pre-defense victory estimate used when deciding to fight'
                    context['win_probability'] = float((si if actor == i else sj)/(si+sj))
                    context['defense'] = {'settlement':target, 'multiplier':multiplier,
                        'strength_before':float(before), 'strength_after':float(before*multiplier),
                        'first_side':int(i), 'first_side_win_probability':float(si/(si+sj)),
                        'source_key':building['event_key']}
                    context['drivers'].append({'kind':'defense','label':'Target’s completed defense multiplier',
                        'value':multiplier,'unit':'combat-strength multiplier'})
                    context['links'].append({'source_key':building['event_key'],'relationship':'contributed_to',
                        'mechanism':'The completed maintained defenses increased the target’s combat strength used for the recorded outcome draw.'})
            outcome_draw = self.rng.random()
            if context is not None and 'defense' in context:
                context['defense']['outcome_draw'] = float(outcome_draw)
            winner, loser = (i, j) if outcome_draw < si / (si + sj) else (j, i)
            if context is None:
                self._resolve_conquest(int(winner), int(loser))
            else:
                self._resolve_conquest(int(winner), int(loser), context=context)

    def _food_conflict_context(self, i, j, base_rate, allied, counts, *, instigator=None):
        """Directional food pressure changes desire, while strength remains a risk."""
        si, sj = self._strengths(i, j, counts)
        suppression = self.cfg.alliance.war_suppression if allied else 1.
        choices = []
        for actor, target, own_strength, rival_strength in ((i, j, si, sj), (j, i, sj, si)):
            if instigator is not None and actor != instigator:
                continue
            own = self.ecology.settlements.get(actor, {})
            rival = self.ecology.settlements.get(target, {})
            unmet = max(0., float(own.get('food_unmet', 0.)))
            requirement = max(1., float(own.get('food_requirement', own.get('food_population', 0))))
            reserves = max(0., float(rival.get('food_reserves', 0.)))
            need = min(1., unmet / requirement)
            stocks = min(1., reserves / unmet) if unmet > 0 else 0.
            win = own_strength / (own_strength + rival_strength) if own_strength + rival_strength > 0 else 0.
            pressure = self.cfg.ecology.food_conflict_pressure * need * stocks * win * float(self._agg[actor]) * suppression
            # A mild shortfall can be recorded among the inputs, but only an
            # ongoing recorded crisis adds this optional conflict pressure.
            if not self.ecology.episodes.get(actor, {}).get('food_shortage'):
                pressure = 0.
            choices.append((pressure, float(self._agg[actor]), -actor, actor, target, unmet, reserves, win))
        pressure, _, _, actor, target, unmet, reserves, win = max(choices)
        augmented = min(1., max(0., base_rate) + pressure)
        key = self.ecology.episodes.get(actor, {}).get('food_shortage')
        return {'key': f'war:{self.year}:{actor}:{target}', 'model': 'subsistence-v1',
                'instigator': actor, 'intended_target': target,
                'base_rate': base_rate, 'augmented_rate': augmented,
                'before': base_rate, 'after': augmented, 'unit': 'annual initiation probability',
                'mechanism': 'The base war rate and food pressure are tested against the same initiation draw.',
                'food_need': unmet, 'rival_stocks': reserves, 'shortage_pressure': pressure,
                'win_probability': win, 'allied': allied, 'alliance_multiplier': suppression,
                'source_shortage_key': key, 'links': [],
                'drivers': [
                    {'kind': 'food_need', 'label': 'Unmet food requirement', 'value': unmet, 'unit': 'person-years'},
                    {'kind': 'rival_stocks', 'label': 'Intended target food reserves', 'value': reserves, 'unit': 'person-years'},
                    {'kind': 'war_risk', 'label': 'Instigator chance of victory', 'value': win, 'unit': 'probability'},
                    {'kind': 'alliance', 'label': 'Alliance war multiplier', 'value': suppression, 'unit': 'multiplier'},
                    {'kind': 'food_pressure', 'label': 'Added food conflict probability', 'value': pressure, 'unit': 'annual probability'},
                ]}

    def _community_conflict_context(self, i, j, base_rate, allied, counts):
        from . import community
        si, sj = self._strengths(i, j, counts)
        suppression = self.cfg.alliance.war_suppression if allied else 1.
        choices = []
        for actor, target, own_strength, rival_strength in ((i, j, si, sj), (j, i, sj, si)):
            win = own_strength / (own_strength + rival_strength) if own_strength + rival_strength > 0 else 0.
            if self.ecology is not None and self.cfg.ecology.society_enabled:
                context = self._food_conflict_context(i, j, base_rate, allied, counts, instigator=actor)
            else:
                context = {'instigator': actor, 'intended_target': target, 'base_rate': base_rate,
                    'food_need': 0., 'rival_stocks': 0., 'shortage_pressure': 0., 'source_shortage_key': None,
                    'win_probability': win, 'allied': allied, 'alliance_multiplier': suppression,
                    'before': base_rate, 'unit': 'annual initiation probability', 'drivers': [], 'links': []}
            recollection = community.war_pressure(self, actor, target)
            pressure = 0. if recollection is None else max(0., float(recollection['pressure'])) * win * float(self._agg[actor]) * suppression
            key = None if recollection is None else recollection.get('source_key')
            if not key:
                pressure = 0.
            context.update(model='community-v1', memory_pressure=pressure, source_memory_key=key,
                           memory_mechanism='' if recollection is None else recollection['mechanism'])
            context['augmented_rate'] = min(1., max(0., base_rate) + context['shortage_pressure'] + pressure)
            context['after'] = context['augmented_rate']
            context['drivers'].append({'kind': 'memory_pressure', 'label': 'Added remembered-grievance pressure', 'value': pressure, 'unit': 'annual probability'})
            choices.append(context)
        chosen = max(choices, key=lambda row: (row['shortage_pressure'] + row['memory_pressure'],
                    float(self._agg[row['instigator']]), -row['instigator']))
        chosen['without_food_rate'] = min(1., max(0., base_rate) + max(row['memory_pressure'] for row in choices))
        chosen['without_memory_rate'] = min(1., max(0., base_rate) + max(row['shortage_pressure'] for row in choices))
        return chosen

    def _strengths(self, i: int, j: int, counts: np.ndarray) -> tuple[float, float]:
        """a war's two sides: people plus wealth — and, ERA touch point 2,
        the better-knowing side hits harder tier for tier."""
        cfg = self.cfg.war
        si = counts[i] + cfg.strength_wealth_weight * self.st.wealth[i]
        sj = counts[j] + cfg.strength_wealth_weight * self.st.wealth[j]
        if self._advancement:
            per = self.cfg.advancement.war_strength_per_tier
            si *= 1.0 + per * self._era_tier[i]
            sj *= 1.0 + per * self._era_tier[j]
        return float(si), float(sj)

    def _resolve_conquest(self, winner: int, loser: int, *, context=None) -> None:
        cfg = self.cfg.war
        living = self.pop.living()
        held = living[self.pop.settlement[living] == loser]
        killed = 0
        if held.size:
            n_killed = int(held.size * cfg.losses)
            if n_killed:
                fallen = self.rng.choice(held, size=n_killed, replace=False)
                self._record_deaths(fallen)
                killed = n_killed
        tribute = self.st.wealth[loser] * cfg.tribute
        self.st.wealth[loser] -= tribute
        self.st.wealth[winner] += tribute
        self.st.victories[winner] += 1
        self.st.wars[winner] += 1
        self.st.wars[loser] += 1
        self.st.conqueror[loser] = winner
        self.st.subjugated_until[loser] = self.year + self.cfg.culture.subjugation_years
        # being conquered breaks the loser's marriage pact — including with the
        # winner, which is a betrayal the record should show
        self._break_alliance(loser, "conquest")
        record = {"year": self.year, "winner": winner, "loser": loser,
                  "killed": killed, "tribute": float(tribute)}
        if context is not None:
            context = dict(context)
            record['detail'] = context
        if context is not None and self.ecology is not None:
            source, recipient = self.ecology.settlements[loser], self.ecology.settlements[winner]
            before_source, before_recipient = float(source['food_reserves']), float(recipient['food_reserves'])
            room = max(0., float(self.settlement_counts()[winner]) * self.cfg.ecology.storage_years - recipient['food_reserves'])
            loot = min(max(0., source['food_reserves'] * cfg.tribute), room)
            source['food_reserves'] -= loot
            recipient['food_reserves'] += loot
            source['food_sent'] += loot
            recipient['food_received'] += loot
            context['food_loot'] = float(loot)
            context['food_transfer'] = {'from': loser, 'to': winner, 'amount': float(loot),
                'unit': 'person-years', 'source_before': before_source, 'source_after': float(source['food_reserves']),
                'recipient_before': before_recipient, 'recipient_after': float(recipient['food_reserves'])}
            record['detail'] = context
        if self.community is not None or self.life is not None:
            record.setdefault('detail', {})['key'] = f'conquest:{self.year}:{winner}:{loser}'
        if self.life is not None and self.cfg.life.relationships_enabled:
            from .relationships import leader
            record['detail']['observed_winner_leader'] = leader(self,winner)
            record['detail']['observed_residents'] = [int(person) for person in held if self.pop.alive[person]]
        self.events.conquests.append(record)
        self._cull_empty_settlements()

    def _expire_subjugation(self) -> None:
        expired = np.flatnonzero(
            (self.st.conqueror[: self.st.n] >= 0)
            & (self.st.subjugated_until[: self.st.n] <= self.year)
        )
        if expired.size:
            self.st.conqueror[expired] = -1

    # -- effective dispositions (phase 9) -------------------------------

    def _effective_dispositions(self) -> None:
        """what the touch points read this year: the config temperament,
        multiplied — when [culture].trait_effects is on — by the effects of
        each settlement's dominant values. re-bound every step because the
        underlying arrays are regrown as settlements are founded."""
        if not self._trait_effects:
            self._agg = self.st.aggression
            self._open = self.st.openness
            self._ind = self.st.industriousness
            self._wander = self.st.wanderlust
            return
        n = self.st.n
        mult = np.ones((max(n, 1), 4))
        living = self.pop.living()
        if living.size:
            homes = self.pop.settlement[living]
            value_counts = self.value_counts
            for s in self.st.living().tolist():
                members = living[homes == s]
                if members.size == 0:
                    continue
                dom = dominant(self.pop.traits[members], value_counts)
                for d, variant in enumerate(dom.tolist()):
                    effect = self.variants.effects(d, int(variant))
                    if effect is not None:
                        mult[s] *= effect
        self._agg = self.st.aggression[:n] * mult[:n, 0]
        self._open = self.st.openness[:n] * mult[:n, 1]
        self._ind = self.st.industriousness[:n] * mult[:n, 2]
        self._wander = self.st.wanderlust[:n] * mult[:n, 3]

    # -- weather (phase 7) ---------------------------------------------

    def climate_index(self, year: int) -> float:
        """the seeded climate cycle in [-1, 1]: a slow wave with a faster one
        laid over it, phases drawn once per run. pure — no rng consumed."""
        cfg = self.cfg.weather
        p1, p2 = self._climate_phases
        slow = np.sin(2.0 * np.pi * (year / cfg.period_years + p1))
        fast = np.sin(2.0 * np.pi * (year / (cfg.period_years / 2.7) + p2))
        return float(0.6 * slow + 0.4 * fast)

    def _refresh_habitat(self) -> None:
        """per-settlement moisture and riverine flags, extended as founded."""
        n = self.st.n
        if n == self._habitat_n:
            return
        h, w = self.field.labels.shape
        xs = self.st.x[:n]
        ys = self.st.y[:n]
        cols = np.clip((xs / self.cfg.world.width * w).astype(np.int64), 0, w - 1)
        rows = np.clip((ys / self.cfg.world.height * h).astype(np.int64), 0, h - 1)
        self._moisture = self.field.moisture[rows, cols]
        self._riverine = self.field.kinds[rows, cols] == _RIVER
        self._habitat_n = n

    def _weather(self) -> None:
        """this year's climate: capacity multipliers, and the crossings that
        count as events — a drought settling in or breaking, a flood year."""
        if not self.weather_on:
            return
        if self.cfg.weather.regional:
            self._regional_weather_step()
            return
        cfg = self.cfg.weather
        index = self.climate_index(self.year)
        self._refresh_habitat()
        # dry places are rain-limited and swing hardest in both directions;
        # wet valleys barely notice an ordinary drought
        vulnerability = 1.25 - self._moisture[: self.st.n]
        self._capacity_mult = np.clip(
            1.0 + cfg.amplitude * index * vulnerability, 0.4, 1.6
        )

        drought = index <= cfg.drought_threshold
        if drought and not self._drought:
            self._drought_since = self.year
            self.events.weather.append(
                {"type": "drought", "year": self.year, "index": round(index, 3)}
            )
        if self._drought and not drought:
            self.events.weather.append(
                {
                    "type": "drought_broke",
                    "year": self.year,
                    "index": round(index, 3),
                    "years": self.year - self._drought_since,
                }
            )
        self._drought = drought

        flooding = index >= cfg.flood_threshold
        if flooding and not self._flooding and cfg.flood_losses > 0.0:
            counts = self.settlement_counts()
            for s in self.st.living().tolist():
                if not self._riverine[s] or counts[s] == 0:
                    continue
                living = self.pop.living()
                held = living[self.pop.settlement[living] == s]
                n_killed = int(held.size * cfg.flood_losses)
                if n_killed:
                    fallen = self.rng.choice(held, size=n_killed, replace=False)
                    self._record_deaths(fallen)
                self.events.weather.append(
                    {
                        "type": "flood",
                        "year": self.year,
                        "settlement": int(s),
                        "killed": int(n_killed),
                        "index": round(index, 3),
                    }
                )
        self._flooding = flooding

    def weather_at(self, x: np.ndarray, y: np.ndarray) -> list[dict]:
        """Read this year's seasonal conditions without changing any sim state."""
        if not self.weather_on or not self.cfg.weather.regional:
            return []
        from .weather import prepare, sample
        prepared = self._regional_climate
        if prepared is None:
            prepared = prepare(self.field)
        return sample(self.field, prepared, self.cfg.run.seed, self.cfg.weather,
                      self.year, x, y)

    def _regional_weather_step(self) -> None:
        cfg = self.cfg.weather
        records = self.weather_at(self.st.x[:self.st.n], self.st.y[:self.st.n])
        self._regional_weather = dict(enumerate(records))
        self._capacity_mult = np.array([record['capacity_multiplier'] for record in records])
        live = set(self.st.living().tolist())
        self._regional_drought = {s: year for s, year in self._regional_drought.items() if s in live}
        self._regional_flooding.intersection_update(live)
        for s in sorted(live):
            record = records[s]
            index = record['water_balance_index']
            common = {'year': self.year, 'settlement': s,
                      'region_id': record['region_id'], 'weather': record}
            drought = index <= cfg.drought_threshold
            if drought and s not in self._regional_drought:
                self._regional_drought[s] = self.year
                self.events.weather.append({**common, 'type': 'drought', 'index': round(index, 3)})
            elif not drought and s in self._regional_drought:
                since = self._regional_drought.pop(s)
                self.events.weather.append({**common, 'type': 'drought_broke',
                                            'index': round(index, 3), 'years': self.year - since})
            flooding = record['riverine'] and record['flood_index'] >= cfg.flood_threshold
            if flooding and s not in self._regional_flooding:
                living = self.pop.living()
                held = living[self.pop.settlement[living] == s]
                killed = int(held.size * cfg.flood_losses)
                if killed:
                    self._record_deaths(self.rng.choice(held, size=killed, replace=False))
                self.events.weather.append({**common, 'type': 'flood', 'killed': killed,
                                            'index': round(record['flood_index'], 3)})
            if flooding:
                self._regional_flooding.add(s)
            else:
                self._regional_flooding.discard(s)

    def _capacity(self, settlements: np.ndarray) -> np.ndarray | float:
        """effective carrying capacity per settlement id, weather applied.

        ERA touch point 1: knowledge feeds people — each era tier raises the
        ceiling, so an advanced settlement grows past its neighbours and
        advancement is selected for."""
        base: np.ndarray | float = float(self.cfg.settlements.carrying_capacity)
        if self._advancement:
            base = base * (
                1.0
                + self.cfg.advancement.capacity_per_tier * self._era_tier[settlements]
            )
        if self.ecology is not None:
            return base * ecology.food_multiplier(self, settlements)
        if self._capacity_mult is None:
            return base
        return base * self._capacity_mult[settlements]

    # -- politics: marriage alliances and secession --------------------

    def _break_alliance(self, settlement: int, reason: str) -> None:
        partner = int(self.st.ally[settlement])
        if partner < 0:
            return
        self.st.ally[settlement] = -1
        self.st.ally[partner] = -1
        self.events.alliance_ends.append(
            {
                "year": self.year,
                "a": int(settlement),
                "b": partner,
                "reason": reason,
                "years_held": int(self.year - self.st.allied_since[settlement]),
            }
        )

    def _expire_alliances(self) -> None:
        lapsed = np.flatnonzero(
            (self.st.ally[: self.st.n] >= 0)
            & (self.st.allied_until[: self.st.n] <= self.year)
        )
        for s in lapsed.tolist():
            # _break_alliance clears both ends, so the partner's entry is gone
            # by the time the loop reaches it
            self._break_alliance(int(s), "lapsed")

    def _best_match(self, settlement: int, prestige: np.ndarray) -> int | None:
        """the highest-standing person of marriageable age, or None."""
        living = self.pop.living()
        members = living[self.pop.settlement[living] == settlement]
        lo, hi = self.cfg.population.fertile_age
        age = self.pop.age[members]
        members = members[(age >= lo) & (age <= hi)]
        if members.size == 0:
            return None
        standing = self.agent_standing(members, prestige)
        return int(members[int(np.argmax(standing))])

    def _ally(self) -> None:
        """marriage diplomacy: neighbouring pairs may seal a term-limited
        alliance by marrying their highest-standing people across it. the
        match from the lower-standing settlement moves — and everything they
        practise moves with them."""
        cfg = self.cfg.alliance
        if cfg.rate <= 0.0:
            return
        i_all, j_all = self._war_pairs
        if i_all.size == 0:
            return
        formed = self.rng.random(i_all.size) < cfg.rate
        if not formed.any():
            return
        prestige = self.settlement_prestige()
        for i, j in zip(i_all[formed].tolist(), j_all[formed].tolist()):
            i, j = int(i), int(j)
            if not (self.st.alive[i] and self.st.alive[j]):
                continue
            if self.st.ally[i] >= 0 or self.st.ally[j] >= 0:
                continue  # one marriage pact at a time
            if self.st.conqueror[i] == j or self.st.conqueror[j] == i:
                continue  # occupation already binds them; that is not an alliance
            match_i = self._best_match(i, prestige)
            match_j = self._best_match(j, prestige)
            if match_i is None or match_j is None:
                continue
            if prestige[i] >= prestige[j]:
                mover, old_home, new_home = match_j, j, i
            else:
                mover, old_home, new_home = match_i, i, j
            self.pop.settlement[mover] = new_home
            self.pop.acquired[mover, :] = ACQUIRED_MIGRATION
            self.events.migrations += 1
            self.events.moved.append(
                MigrationBatch(
                    agents=np.array([mover], dtype=np.int64),
                    origin=np.array([old_home], dtype=np.int32),
                    destination=np.array([new_home], dtype=np.int32),
                )
            )
            self.st.ally[i] = j
            self.st.ally[j] = i
            self.st.allied_since[i] = self.st.allied_since[j] = self.year
            self.st.allied_until[i] = self.st.allied_until[j] = self.year + cfg.years
            self.events.alliances.append(
                {
                    "year": self.year,
                    "a": i,
                    "b": j,
                    "spouses": [int(match_i), int(match_j)],
                    "moved": int(mover),
                    "until": int(self.year + cfg.years),
                }
            )

    def _secede(self) -> None:
        """a settlement whose cohesion stays low long enough can lose its
        coherent minority: the people sharing fewer than half their customs
        with the majority walk out together and found their own settlement —
        peacefully, or through civil war."""
        cfg = self.cfg.secession
        if cfg.rate <= 0.0:
            return
        living = self.pop.living()
        if living.size == 0:
            return
        homes = self.pop.settlement[living]
        counts = self.settlement_counts()
        value_counts = self.value_counts
        for s in self.st.living().tolist():
            # the faction and the remainder must each still be a settlement
            if counts[s] < cfg.min_faction * 2:
                self.st.discontent[s] = 0
                continue
            members = living[homes == s]
            traits = self.pop.traits[members]
            dom = dominant(traits, value_counts)
            agreement = (traits == dom).mean(axis=1)
            if float(agreement.mean()) >= cfg.cohesion_threshold:
                self.st.was_cohesive[s] = True
                self.st.discontent[s] = 0
                continue
            if not self.st.was_cohesive[s]:
                continue  # never yet cohesive — converging, not fracturing
            self.st.discontent[s] += 1
            if self.st.discontent[s] < cfg.years:
                continue
            if self.rng.random() >= cfg.rate:
                continue
            faction = members[agreement < 0.5]
            if (
                faction.size < cfg.min_faction
                or members.size - faction.size < cfg.min_faction
            ):
                continue
            self._resolve_secession(int(s), faction, members)

    def _resolve_secession(
        self, origin: int, faction: np.ndarray, members: np.ndarray
    ) -> None:
        cfg = self.cfg.settlements
        # deliberately NOT bounded by max_settlements: that knob caps colonial
        # expansion, and a full world stays full — but a fractured settlement
        # splits regardless of how crowded the map is. geography (placement
        # below) is secession's only limit, and secession is rare.
        lo, hi = cfg.founding_distance
        placed = False
        for _ in range(12):
            theta = self.rng.random() * 2 * np.pi
            r = lo + self.rng.random() * (hi - lo)
            x = float(np.clip(self.st.x[origin] + r * np.cos(theta), 0, self.cfg.world.width))
            y = float(np.clip(self.st.y[origin] + r * np.sin(theta), 0, self.cfg.world.height))
            if self._far_enough(x, y):
                placed = True
                break
        if not placed:
            return
        killed = 0
        civil_war = bool(self.rng.random() < self.cfg.secession.civil_war_chance)
        if civil_war:
            # the parting turns violent before the faction fights its way out
            losses = self.cfg.war.losses
            loyal = members[~np.isin(members, faction)]
            for side in (faction, loyal):
                n_killed = int(side.size * losses)
                if n_killed:
                    fallen = self.rng.choice(side, size=n_killed, replace=False)
                    self._record_deaths(fallen)
                    killed += n_killed
            faction = faction[self.pop.alive[faction]]
        if self.community is not None and not faction.size:
            self._cull_empty_settlements()
            return
        child = self.st.add(x, y, parent=origin, year=self.year)
        self.pop.settlement[faction] = child
        self.pop.acquired[faction, :] = ACQUIRED_FOUNDING
        ecology.settlement_founded(self, child)
        if self.community is not None:
            from . import community
            ruins.record_founding(self, int(child), int(origin), faction)
            self.events.foundings.append({'year': self.year, 'settlement': int(child), 'parent': int(origin),
                'party': int(faction.size), 'detail': {'key': f'founding:{self.year}:{child}', 'secession': True}})
            community.settlement_founded(self, int(child), int(origin), faction)
            self._cull_empty_settlements()
        self.st.discontent[origin] = 0
        self.events.secessions.append(
            {
                "year": self.year,
                "settlement": int(child),
                "origin": int(origin),
                "party": int(faction.size),
                "civil_war": civil_war,
                "killed": int(killed),
            }
        )
        self._geometry_dirty = True

    def _cull_empty_settlements(self) -> None:
        counts = self.settlement_counts()
        gone = np.flatnonzero(self.st.alive[: self.st.n] & (counts[: self.st.n] == 0))
        if gone.size == 0:
            return
        self.st.alive[gone] = False
        orphaned = np.flatnonzero(np.isin(self.st.conqueror[: self.st.n], gone))
        self.st.conqueror[orphaned] = -1
        for s in gone:
            self._break_alliance(int(s), "abandonment")
            event = {"year": self.year, "settlement": int(s)}
            if self.community is not None:
                event['detail'] = {'key': f'abandonment:{self.year}:{s}'}
            self.events.extinctions.append(event)
            if self.community is not None:
                from . import community
                community.settlement_abandoned(self, int(s), event)
        self._geometry_dirty = True

    def _found(self) -> None:
        cfg = self.cfg.settlements
        live = self.st.living()
        if live.size == 0 or live.size >= cfg.max_settlements:
            return
        counts = self.settlement_counts()
        ready = live[
            (counts[live] >= cfg.founding_threshold * cfg.carrying_capacity)
            & (counts[live] > cfg.founding_party)
        ]
        if ready.size == 0:
            return
        # WANDERLUST touch point 2: restless lines colonise more readily
        ready = ready[
            self.rng.random(ready.size) < cfg.founding_rate * self._wander[ready]
        ]
        living = self.pop.living()
        alive_now = live.size
        segments = None
        if self.cfg.trade.enabled and self.cfg.trade.settlement_attraction > 0:
            from .trade import route_segments
            segments = route_segments(self._trade_routes)
        for parent in ready:
            if alive_now >= cfg.max_settlements:
                break
            lo, hi = cfg.founding_distance
            placed = False
            best_score = -1.0
            returning = ruins.candidate(self, int(parent))
            if returning is not None:
                x, y, placed = returning['x'], returning['y'], True
            for _ in range(0 if returning is not None else 12):
                theta = self.rng.random() * 2 * np.pi
                r = lo + self.rng.random() * (hi - lo)
                cx = float(np.clip(self.st.x[parent] + r * np.cos(theta), 0, self.cfg.world.width))
                cy = float(np.clip(self.st.y[parent] + r * np.sin(theta), 0, self.cfg.world.height))
                if not self._far_enough(cx, cy):
                    continue
                if self.field is None and self.ecology is None:
                    x, y, placed = cx, cy, True
                    break
                if self.field is None:
                    score = ecology.attraction(self, cx, cy)
                    if score > best_score:
                        best_score, x, y, placed = score, cx, cy, True
                    continue
                # WEATHER: founders read the land — wet ground and river
                # frontage beat the first empty spot
                row, col = self.field.cell_of(cx, cy)
                score = float(self.field.moisture[row, col])
                if self.field.kinds[row, col] == _RIVER:
                    score += 0.15
                if self.field.sea[row, col]:
                    continue  # nobody founds a settlement in open water
                if self.weather_on and self.cfg.weather.regional:
                    score = self.weather_at(np.array([cx]), np.array([cy]))[0]['capacity_multiplier']
                if segments is not None:
                    from .trade import proximity
                    score += self.cfg.trade.settlement_attraction * proximity((cx, cy), segments)
                if self.ecology is not None:
                    score += ecology.attraction(self, cx, cy)
                if score > best_score:
                    best_score, x, y, placed = score, cx, cy, True
            if not placed:
                continue
            pool = living[self.pop.settlement[living] == parent]
            if pool.size <= cfg.founding_party:
                continue
            child = self.st.add(x, y, parent=int(parent), year=self.year)
            alive_now += 1
            party = self.rng.choice(pool, size=cfg.founding_party, replace=False)
            self.pop.settlement[party] = child
            self.pop.acquired[party, :] = ACQUIRED_FOUNDING
            ecology.settlement_founded(self, child)
            event = {"year": self.year, "settlement": int(child),
                     "parent": int(parent), "party": int(cfg.founding_party)}
            if self.community is not None:
                from . import community
                event['detail'] = {'key': f'founding:{self.year}:{child}'}
                if returning is not None:
                    event['detail'].update(resettles=returning['former_settlement'], site_id=returning['id'])
                ruins.record_founding(self, int(child), int(parent), party, resettles=returning)
            self.events.foundings.append(event)
            if self.community is not None:
                community.settlement_founded(self, int(child), int(parent), party, resettles=returning)
            self._geometry_dirty = True
