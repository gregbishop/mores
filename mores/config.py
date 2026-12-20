"""configuration loading.

the trait schema is *data*. no trait name, no trait value, and no dimension
count appears anywhere in model logic — the engine only ever sees an integer
matrix and a vector of per-dimension value counts. adding a dimension to the
toml is a zero-code-change operation.
"""

from __future__ import annotations

import dataclasses
import hashlib
import ipaddress
import json
import math
import re
import tomllib
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import get_args, get_origin, get_type_hints

import numpy as np


class ConfigError(ValueError):
    """a config file that the model cannot run."""


@lru_cache(maxsize=None)
def _field_types(cls):
    return get_type_hints(cls)


def _validate_numeric_fields(cls, values, path):
    """Check declared numbers before construction and across resolved records.

    Integer-valued floats and booleans are not counts. Float settings may retain
    integer literals, but every numerical value must be representable and finite.
    Existing per-setting validation below remains responsible for value ranges.
    """
    def check(expected, value, location):
        optional = get_args(expected)
        if type(None) in optional:
            if value is None:
                return
            expected = next(kind for kind in optional if kind is not type(None))
        if expected is int:
            if type(value) is not int:
                raise ConfigError(f'{location}: expected an integer')
        elif expected is float:
            try:
                valid = type(value) in (int, float) and math.isfinite(value)
            except OverflowError:
                valid = False
            if not valid:
                raise ConfigError(f'{location}: expected a finite number')
        elif expected is bool:
            if type(value) is not bool:
                raise ConfigError(f'{location}: expected a boolean')
        elif get_origin(expected) is tuple:
            kinds = get_args(expected)
            if not isinstance(value, (list, tuple)) or (kinds[-1] is not Ellipsis and len(value) != len(kinds)):
                raise ConfigError(f'{location}: invalid sequence')
            for index, item in enumerate(value):
                check(kinds[0] if kinds[-1] is Ellipsis else kinds[index], item, f'{location}[{index}]')
        elif dataclasses.is_dataclass(value):
            _validate_numeric_fields(type(value), vars(value), location)

    types = _field_types(cls)
    for name, value in values.items():
        if name in types:
            check(types[name], value, f'{path}.{name}' if path else f'[{name}]')


# --------------------------------------------------------------------------
# trait schema
# --------------------------------------------------------------------------


_EFFECT_AXES = ("aggression", "openness", "industriousness", "wanderlust")


@dataclass(frozen=True)
class ValueEffects:
    """behavioural multipliers a trait value carries (phase 9), on the same
    four axes as [disposition]. the engine multiplies a settlement's config
    disposition by the effects of its dominant values, so culture starts to
    have consequences and selection can act on it."""

    aggression: float = 1.0
    openness: float = 1.0
    industriousness: float = 1.0
    wanderlust: float = 1.0

    def as_tuple(self) -> tuple[float, float, float, float]:
        return (self.aggression, self.openness, self.industriousness, self.wanderlust)

    def payload(self) -> dict:
        return {
            name: getattr(self, name)
            for name in _EFFECT_AXES
            if getattr(self, name) != 1.0
        }


@dataclass(frozen=True)
class Dimension:
    """one cultural dimension: a name and its mutually exclusive values.

    `effects` is parallel to `values`; None means behaviourally neutral,
    which is the overwhelmingly common case. `craft` marks the dimension as
    knowledge (phase 10): its variants carry a tier that breakthroughs can
    raise, and the settlement's era derives from its dominant craft tiers.
    """

    name: str
    values: tuple[str, ...]
    effects: tuple[ValueEffects | None, ...] = ()
    craft: bool = False

    def __post_init__(self) -> None:
        if not self.effects:
            object.__setattr__(self, "effects", (None,) * len(self.values))


@dataclass(frozen=True)
class TraitSchema:
    dimensions: tuple[Dimension, ...]

    @property
    def n(self) -> int:
        return len(self.dimensions)

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(d.name for d in self.dimensions)

    def value_counts(self) -> np.ndarray:
        """per-dimension number of possible values — the only shape the engine sees."""
        return np.array([len(d.values) for d in self.dimensions], dtype=np.int64)

    def fingerprint(self) -> str:
        """stable id for this trait set.

        runs carrying different fingerprints are not comparable; phase 3 stores
        this on the run row so history stays queryable across schema changes.
        deliberately blind to effect declarations: effects change behaviour
        (recorded via [culture].trait_effects in the run config), not which
        trait set this is — declaring them must not orphan old history.
        """
        canonical = json.dumps(
            [[d.name, list(d.values)] for d in self.dimensions],
            separators=(",", ":"),
            sort_keys=False,
        )
        return hashlib.sha256(canonical.encode()).hexdigest()[:16]

    def payload(self) -> list[dict]:
        """world-level description of the trait set, for state consumers."""
        out = []
        for d in self.dimensions:
            entry: dict = {"name": d.name, "values": list(d.values)}
            declared = {
                value: effect.payload()
                for value, effect in zip(d.values, d.effects)
                if effect is not None and effect.payload()
            }
            if declared:
                entry["effects"] = declared
            if d.craft:
                entry["craft"] = True
            out.append(entry)
        return out


def _parse_traits(raw: object) -> TraitSchema:
    if not isinstance(raw, list) or not raw:
        raise ConfigError("traits.dimensions: expected at least one [[traits.dimensions]] table")
    dims: list[Dimension] = []
    seen: set[str] = set()
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ConfigError(f"traits.dimensions[{i}]: expected a table")
        unknown = set(item) - {"name", "values", "craft"}
        if unknown:
            raise ConfigError(f"traits.dimensions[{i}]: unknown keys {sorted(unknown)}")
        name = item.get("name")
        values = item.get("values")
        craft = item.get("craft", False)
        if not isinstance(craft, bool):
            raise ConfigError(f"traits.dimensions[{i}]: 'craft' must be a boolean")
        if not isinstance(name, str) or not name:
            raise ConfigError(f"traits.dimensions[{i}]: 'name' must be a non-empty string")
        if name in seen:
            raise ConfigError(f"traits.dimensions[{i}]: duplicate dimension name {name!r}")
        seen.add(name)
        if not isinstance(values, list) or len(values) < 2:
            raise ConfigError(f"{name}: 'values' must be a list of at least 2 entries")
        # a value is a bare string, or a table adding behavioural effects:
        #   values = ["river", { name = "the_wolf", effects = { aggression = 1.3 } }]
        plain: list[str] = []
        effects: list[ValueEffects | None] = []
        for entry in values:
            if isinstance(entry, str):
                plain.append(entry)
                effects.append(None)
                continue
            if not isinstance(entry, dict):
                raise ConfigError(f"{name}: values must be strings or tables")
            unknown_keys = set(entry) - {"name", "effects"}
            if unknown_keys:
                raise ConfigError(
                    f"{name}: value table has unknown keys {sorted(unknown_keys)}"
                )
            value_name = entry.get("name")
            if not isinstance(value_name, str) or not value_name:
                raise ConfigError(f"{name}: a value table needs a non-empty 'name'")
            declared = entry.get("effects")
            if not isinstance(declared, dict) or not declared:
                raise ConfigError(
                    f"{name}.{value_name}: a value table without effects is just a "
                    f"string — declare 'effects' or use the plain form"
                )
            bad_axes = set(declared) - set(_EFFECT_AXES)
            if bad_axes:
                raise ConfigError(
                    f"{name}.{value_name}: unknown effect axes {sorted(bad_axes)} "
                    f"— the axes are {list(_EFFECT_AXES)}"
                )
            axes = {
                axis: _positive_multiplier(v, f"{name}.{value_name}.effects.{axis}")
                for axis, v in declared.items()
            }
            plain.append(value_name)
            effects.append(ValueEffects(**axes))
        if len(set(plain)) != len(plain):
            raise ConfigError(f"{name}: 'values' contains duplicates")
        if len(plain) > 127:
            raise ConfigError(f"{name}: at most 127 values per dimension (traits are int8)")
        dims.append(
            Dimension(name=name, values=tuple(plain), effects=tuple(effects), craft=craft)
        )
    return TraitSchema(dimensions=tuple(dims))


# --------------------------------------------------------------------------
# tuning sections
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class RunCfg:
    seed: int = 20260817
    years: int = 1000
    report_every: int = 100
    label: str = "unnamed"


@dataclass(frozen=True)
class WorldCfg:
    width: float = 64.0
    height: float = 64.0
    interaction_radius: float = 12.0
    initial_culture: str = "random"  # "random" | "per_settlement"


@dataclass(frozen=True)
class TerrainCfg:
    # "painter": the phase-2 layout painter (bands + voronoi sites).
    # "elevation": the phase-7 generator — seeded fBm elevation and moisture,
    # sea level from land_fraction, rivers from downhill flow accumulation,
    # regions as connected components of classified cells. "worldengine":
    # a pinned numeric world bundle. All backends fill
    # the same two tables; downstream reads only region.kind via regions_for.
    generator: str = "painter"
    sites: int = 12
    river_halfwidth: float = 3.0
    coast_halfwidth: float = 5.0
    kinds: tuple[str, ...] = ("plain", "forest", "uplands", "marsh")
    # elevation-backend classification shares. sea level sits at the elevation
    # quantile leaving land_fraction of cells dry; rivers are the top
    # river_share of land by flow accumulation; uplands the highest
    # upland_share of land; the wettest low-lying marsh_share becomes marsh
    # and the wettest forest_share of what remains becomes forest.
    land_fraction: float = 0.85
    river_share: float = 0.02
    upland_share: float = 0.2
    forest_share: float = 0.35
    marsh_share: float = 0.08
    # Imported bundles are immutable world identity. Paths in TOML are relative
    # to that TOML; checkpoints embed the field and do not need the source file.
    world_file: str = ""
    world_sha256: str = ""


@dataclass(frozen=True)
class PopulationCfg:
    initial_settlements: int = 8
    initial_agents_per_settlement: int = 40
    fertile_age: tuple[int, int] = (16, 45)
    birth_rate: float = 0.075
    death_rate_base: float = 0.012
    death_rate_old: float = 0.09
    infant_mortality: float = 0.15
    old_age: int = 55
    max_age: int = 90
    crowding_exponent: float = 6.0
    crowding_mortality: float = 0.25


@dataclass(frozen=True)
class CultureCfg:
    interactions_per_agent: float = 1.0
    # HOMOPHILY STRENGTH: the exponent on cultural overlap in the interaction
    # probability. 1.0 is unmodified axelrod (probability IS the overlap).
    # above 1 people become fussier — only the very similar interact, so
    # boundaries harden. below 1 they become tolerant and the world mixes.
    # zero overlap stays zero at any exponent, so boundaries can still freeze.
    homophily: float = 1.0
    mutation_rate: float = 0.0002
    inheritance_drift: float = 0.01
    prestige_weight: float = 0.6
    prestige_population_weight: float = 1.0
    prestige_wealth_weight: float = 1.0
    prestige_victory_weight: float = 1.5
    prestige_age_weight: float = 0.3
    foreign_contact_rate: float = 0.06
    subjugation_bias: float = 2.5
    subjugation_pull: float = 0.5
    subjugation_years: int = 60
    # OPEN-ENDED NOVELTY. true: mutation mints a brand new variant with a
    # pointer to the one it descended from, so trait space grows over a run and
    # a lost variant is lost for good. false: the old closed set, where a
    # "regain" is really a re-roll collision and permanent loss is impossible.
    # inheritance_drift is imitation error either way and never mints.
    open_novelty: bool = True
    # PHASE 9: trait values with declared effects actually change behaviour —
    # the engine multiplies each settlement's config disposition by the
    # effects of its dominant values, at the same four touch points, so
    # customs are selected on and culture has consequences. default off so a
    # stored run config replays exactly.
    trait_effects: bool = False


@dataclass(frozen=True)
class EraCfg:
    """one rung of the era ladder: a name for the record, a style fragment
    for imagery, and vocabulary guidance for the flavor pass. the engine
    never reads this — a settlement's era tier maps into the ladder at
    presentation time, clamped to its top rung."""

    name: str
    style: str
    vocabulary: str = ""


@dataclass(frozen=True)
class AdvancementCfg:
    """phase 10: earned eras. a mint on a craft dimension is usually lateral
    (a new way), but with a gated probability it is a BREAKTHROUGH (a better
    way, tier + 1). the gate is what the settlement has earned: population
    and wealth, capped so no craft runs far ahead of the rest. tier feeds
    back through carrying capacity and war strength, so advancement is
    selected for rather than decorative.

    the dataclass default is OFF: a stored run config that predates this
    section must replay its rng stream identically. the shipped toml
    enables it."""

    enabled: bool = False
    # Recorded explicitly so pre-regression histories retain their original ratchet.
    occupation_regression: bool = True
    # base breakthrough probability, scaled by readiness in [0, 1]
    breakthrough_chance: float = 0.03
    # population and wealth at which a settlement is fully ready; below,
    # readiness falls off linearly. big, rich places advance; hamlets stall.
    breakthrough_population: float = 150.0
    breakthrough_wealth: float = 30.0
    # a craft may lead the settlement's era (its floor craft tier) by at
    # most this many tiers — knowledge advances as a front, not a spike
    craft_lead_max: int = 2
    # breakthroughs never mint past this tier; 0 = unbounded. the shipped
    # config caps at the ladder's top rung, so a finished world sits in its
    # last age instead of climbing into unnamed tiers with compounding
    # capacity (measured: uncapped, the world hit tier 19 by year 750 and
    # the population exploded with it)
    tier_cap: int = 0
    # per era tier: carrying capacity multiplier 1 + n*tier, war strength
    # multiplier 1 + n*tier
    capacity_per_tier: float = 0.15
    war_strength_per_tier: float = 0.10
    eras: tuple[EraCfg, ...] = ()

    def era_name(self, tier: int) -> str:
        """the ladder rung a tier reads as, clamped to the top — tiers past
        the config's imagination still belong to its last age."""
        if not self.eras:
            return f"era {tier}"
        return self.eras[min(tier, len(self.eras) - 1)].name

    def era_style(self, tier: int) -> EraCfg | None:
        if not self.eras:
            return None
        return self.eras[min(tier, len(self.eras) - 1)]

    def era_by_name(self, name: str) -> EraCfg:
        """look an era up by its ladder name — a misspelling fails loudly
        instead of silently rendering the wrong age."""
        for era in self.eras:
            if era.name == name:
                return era
        known = ", ".join(e.name for e in self.eras) or "(no eras configured)"
        raise ConfigError(f"no era named {name!r} — the ladder has: {known}")


def _parse_advancement(raw: object) -> AdvancementCfg:
    if raw is None:
        return AdvancementCfg()
    if not isinstance(raw, dict):
        raise ConfigError("[advancement]: expected a table")
    eras_raw = raw.pop("eras", None)
    eras: list[EraCfg] = []
    if eras_raw is not None:
        if not isinstance(eras_raw, list):
            raise ConfigError("[[advancement.eras]]: expected an array of tables")
        known = {f.name for f in dataclasses.fields(EraCfg)}
        for i, item in enumerate(eras_raw):
            if not isinstance(item, dict):
                raise ConfigError(f"[[advancement.eras]][{i}]: expected a table")
            unknown = set(item) - known
            if unknown:
                raise ConfigError(
                    f"[[advancement.eras]][{i}]: unknown keys {sorted(unknown)}"
                )
            eras.append(EraCfg(**item))
    section = _section(AdvancementCfg, raw, "advancement")
    return dataclasses.replace(section, eras=tuple(eras))


@dataclass(frozen=True)
class SettlementCfg:
    carrying_capacity: int = 220
    founding_threshold: float = 0.7
    founding_rate: float = 0.05
    founding_party: int = 20
    founding_distance: tuple[float, float] = (4.0, 14.0)
    min_separation: float = 3.0
    max_settlements: int = 120
    trade_rate: float = 0.02
    trade_gain: float = 4.0
    trade_accounting: str = 'legacy'  # historical assignment | per_pair_v1 accumulation
    wealth_per_capita: float = 0.02
    wealth_decay: float = 0.02


@dataclass(frozen=True)
class DiseaseCfg:
    enabled: bool = False
    transmission: float = 1.2
    foreign_transmission: float = 0.12
    initial_cases: int = 1
    spillover_rate: float = 0.001
    duration: int = 3
    immunity_years: int = 15
    mortality: float = 0.08


@dataclass(frozen=True)
class TradeCfg:
    """Terrain-cost contacts. Off for recorded worlds that predate routes."""
    enabled: bool = False
    range: float = 20.0
    slope_cost: float = 8.0
    forest_cost: float = 1.4
    marsh_cost: float = 2.0
    river_cost: float = 0.7
    sea_cost: float = 3.0
    settlement_attraction: float = 0.0


@dataclass(frozen=True)
class WarCfg:
    rate: float = 0.006
    range: float = 16.0
    losses: float = 0.12
    tribute: float = 0.25
    strength_wealth_weight: float = 0.5


@dataclass(frozen=True)
class MigrationCfg:
    rate: float = 0.004
    range: float = 20.0


@dataclass(frozen=True)
class EcologyCfg:
    """Stylized aggregate living landscape; missing historical sections stay off."""

    enabled: bool = False
    grid_side: int = 48
    plant_regrowth: float = 0.18
    wildlife_recovery: float = 0.12
    harvest_pressure: float = 1.0
    woodcutting_pressure: float = 0.025
    food_dependence: float = 0.85
    resource_wealth_gain: float = 0.08
    crop_area_per_person: float = 0.018
    storage_years: float = 1.5
    livestock_per_person: float = 0.12
    society_enabled: bool = False
    biodiversity_enabled: bool = False
    food_trade_capacity: float = 0.18
    food_trade_price: float = 0.06
    irrigation_cost: float = 0.03
    food_conflict_pressure: float = 0.04
    pest_pressure: float = 0.35
    crop_disease_pressure: float = 0.25
    species_turnover: float = 0.12


@dataclass(frozen=True)
class CommunityCfg:
    """Consequential traditions; missing historical sections keep the model off."""

    enabled: bool = False
    memories_enabled: bool = True
    factions_enabled: bool = True
    rituals_enabled: bool = True
    breeding_enabled: bool = True
    resettlement_enabled: bool = True
    adult_age: int = 16
    faction_inheritance: float = .8
    memory_half_life: float = 120.
    memory_war_pressure: float = .02
    festival_interval: int = 12
    festival_food_per_person: float = .015
    festival_wealth_per_person: float = .01
    breeding_rate: float = .015
    breeding_cost: float = .01
    return_distance: float = 24.
    return_min_years: int = 12


@dataclass(frozen=True)
class LifeCfg:
    """Optional personal hardship, durable obligations and civic institutions."""

    enabled: bool = False
    households_enabled: bool = True
    obligations_enabled: bool = True
    leadership_enabled: bool = True
    construction_enabled: bool = True
    occupation_enabled: bool = True
    adult_age: int = 16
    nutrition_decline: float = .12
    nutrition_recovery: float = .08
    starvation_threshold: float = .2
    starvation_risk: float = .10
    refuge_threshold: float = .55
    refuge_distance: float = 24.
    return_years: int = 8
    aid_capacity: float = .12
    aid_distance: float = 16.
    loan_term: int = 10
    debt_grace: int = 5
    project_years: int = 6
    construction_labor: float = .12
    maintenance: float = .005
    occupation_tribute: float = .04
    resistance_pressure: float = .10
    relationships_enabled: bool = False
    romance_enabled: bool = True
    relationship_capacity: int = 8
    relationship_memory_years: int = 40
    relationship_formation: float = .10
    relationship_decay: float = .015
    relationship_influence: float = .6
    relationship_romance_rate: float = .04
    knowledge_enabled: bool = False
    knowledge_capacity: int = 8
    knowledge_memory_years: int = 30
    knowledge_sharing: float = .35
    knowledge_distortion: float = .12
    knowledge_influence: float = .6
    homecoming_enabled: bool = False
    homecoming_wait_years: int = 2
    homecoming_patience: int = 40
    competing_goals_enabled: bool = False
    goal_home_weight: float = .35
    goal_food_weight: float = 2.
    goal_connection_weight: float = 1.5


@dataclass(frozen=True)
class WeatherCfg:
    """phase 7: seeded climate over the elevation terrain. a smooth
    drought/rain cycle modulates every settlement's carrying capacity by its
    local moisture (dry places swing hardest, both ways), migrants weigh
    destinations by this year's conditions, founders prefer wet ground, and
    the crossings — drought setting in, drought breaking, a river flooding —
    become narratable events.

    Regional mode adds local annual anomalies, four seasons and climate-driven
    capacity. Its events identify the settlement and retain seasonal evidence.

    default OFF so a stored run config replays its rng stream; requires
    [terrain].generator = "elevation" or "worldengine" (the painter has no elevation to
    derive weather from)."""

    enabled: bool = False
    amplitude: float = 0.35        # peak capacity swing at vulnerability 1.0
    period_years: int = 60         # dominant climate cycle; a second, faster
                                   # seeded cycle overlays it
    drought_threshold: float = -0.55  # climate index at or below = drought
    flood_threshold: float = 0.75  # index at or above floods river valleys
    flood_losses: float = 0.04     # share of a flooded settlement lost
    regional: bool = False        # preserve the global cycle for stored runs
    regional_variability: float = 0.65  # strength of local wet/dry anomalies
    seasonal_amplitude: float = 0.2     # seasonal temperature index swing
    spatial_scale: float = 0.25   # weather pattern size / longest world side


@dataclass(frozen=True)
class AllianceCfg:
    """marriage alliances (phase 6). the highest-standing people of two
    neighbouring settlements marry; the allied pair suppresses war between
    them and leans its foreign contact toward each other. an alliance decays
    after a fixed term — the married generation dies — and breaks at once
    when either party is conquered.

    the dataclass default is OFF: a stored run config that predates this
    section must replay its run identically. the shipped toml enables it."""

    rate: float = 0.0           # per eligible neighbouring pair per year; 0 disables
    years: int = 50             # how long an alliance holds before it lapses
    war_suppression: float = 0.1  # multiplier on the allied pair's war rate
    contact_pull: float = 0.3   # chance an ally's foreign contact goes to the ally


@dataclass(frozen=True)
class SecessionCfg:
    """secession and civil war (phase 6). a settlement whose cohesion stays
    below the threshold for `years` running can lose its coherent minority —
    the people who share fewer than half their customs with the majority walk
    out and found a settlement of their own, peacefully or not.

    the dataclass default is OFF, like [alliance]'s, for stored-config replay."""

    rate: float = 0.0           # per eligible settlement-year once sustained; 0 disables
    cohesion_threshold: float = 0.55
    years: int = 20             # cohesion must stay low this long, consecutively
    min_faction: int = 15       # the walkout needs this many people to be a settlement
    civil_war_chance: float = 0.3  # chance the parting turns violent


# DISPOSITION AXES. all four are multipliers on existing rates, defaulting to
# 1.0 (no effect). they are resolved once per settlement at creation — a
# daughter inherits its parent's, so a founding line keeps its temperament —
# and applied at exactly four engine touch points:
#   aggression       war rate for pairs this settlement could attack
#   openness         foreign contact rate; also divides the homophily exponent,
#                    so an open people is tolerant and a closed one fussy
#   industriousness  trade gain and per-capita wealth
#   wanderlust       outbound migration and colony-founding propensity
_DISPOSITION_AXES = ("aggression", "openness", "industriousness", "wanderlust")


@dataclass(frozen=True)
class DispositionOverride:
    """a founding settlement's temperament, keyed by initial settlement index.

    an axis left as None inherits the [disposition] section default.
    """

    settlement: int
    aggression: float | None = None
    openness: float | None = None
    industriousness: float | None = None
    wanderlust: float | None = None


@dataclass(frozen=True)
class DispositionCfg:
    """phase 5: hand-tuned founding temperaments. config-level on purpose —
    phase 9 computes the same four multipliers from held trait values, and
    multiplies them with these."""

    aggression: float = 1.0
    openness: float = 1.0
    industriousness: float = 1.0
    wanderlust: float = 1.0
    overrides: tuple[DispositionOverride, ...] = ()

    def resolve(self, initial_index: int) -> tuple[float, float, float, float]:
        """the four multipliers for one initial settlement, overrides applied."""
        axes = {name: getattr(self, name) for name in _DISPOSITION_AXES}
        for override in self.overrides:
            if override.settlement == initial_index:
                for name in _DISPOSITION_AXES:
                    value = getattr(override, name)
                    if value is not None:
                        axes[name] = value
        return tuple(axes[name] for name in _DISPOSITION_AXES)

    def active(self) -> bool:
        """whether any settlement anywhere can carry a non-neutral multiplier."""
        if any(getattr(self, name) != 1.0 for name in _DISPOSITION_AXES):
            return True
        return any(
            getattr(o, name) not in (None, 1.0)
            for o in self.overrides
            for name in _DISPOSITION_AXES
        )


def _parse_disposition(raw: object) -> DispositionCfg:
    if raw is None:
        return DispositionCfg()
    if not isinstance(raw, dict):
        raise ConfigError("[disposition]: expected a table")
    unknown = set(raw) - set(_DISPOSITION_AXES) - {"overrides"}
    if unknown:
        raise ConfigError(f"[disposition]: unknown keys {sorted(unknown)}")
    defaults = {}
    for name in _DISPOSITION_AXES:
        if name in raw:
            defaults[name] = _positive_multiplier(raw[name], f"[disposition].{name}")
    overrides_raw = raw.get("overrides", {})
    if not isinstance(overrides_raw, dict):
        raise ConfigError("[disposition.overrides]: expected tables keyed by settlement index")
    overrides = []
    for key, table in sorted(overrides_raw.items()):
        if not re.fullmatch(r"[0-9]+", key):
            raise ConfigError(
                f"[disposition.overrides.{key}]: key must be an initial settlement index"
            )
        if not isinstance(table, dict):
            raise ConfigError(f"[disposition.overrides.{key}]: expected a table")
        bad = set(table) - set(_DISPOSITION_AXES)
        if bad:
            raise ConfigError(f"[disposition.overrides.{key}]: unknown keys {sorted(bad)}")
        axes = {
            name: _positive_multiplier(value, f"[disposition.overrides.{key}].{name}")
            for name, value in table.items()
        }
        overrides.append(DispositionOverride(settlement=int(key), **axes))
    overrides.sort(key=lambda o: o.settlement)
    return DispositionCfg(**defaults, overrides=tuple(overrides))


def _positive_multiplier(value: object, path: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{path}: expected a number")
    if not value > 0:
        raise ConfigError(f"{path}: multipliers must be positive — 1.0 means no effect")
    return float(value)


_LOCAL_ENDPOINT = re.compile(
    r"^https?://(?P<host>\[[^\]]+\]|[^/:?#]+)"
    r"(?::(?P<port>[0-9]+))?(?:/[^\s]*)?$",
    re.IGNORECASE,
)


def _is_loopback_endpoint(endpoint: object) -> bool:
    if not isinstance(endpoint, str):
        return False
    matched = _LOCAL_ENDPOINT.fullmatch(endpoint)
    if matched is None:
        return False
    port = matched.group("port")
    if port is not None and not 0 < int(port) <= 65_535:
        return False
    host = matched.group("host")
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if host.casefold() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@dataclass(frozen=True)
class FlavorCfg:
    """the post-hoc flavour pass. never touched by the tick loop.

    the pass may cover thousands of variants, so requests are batched and every
    generated text is cached against its subject — a second run fills gaps only.
    """

    provider: str = "local"              # cloud is an explicit scratch override
    model: str = "gemma-3-27b"
    endpoint: str = "http://127.0.0.1:1234/v1"   # lm studio / openai-compatible
    # local models are often reasoning tuned and will spend the whole output
    # budget thinking, leaving the json truncated. this pass wants the answer.
    disable_thinking: bool = True
    batch_size: int = 24                 # variants named per request
    max_tokens: int = 8000
    # naming every variant a run ever minted is mostly naming things nobody
    # ever practised; this is the establishment bar for getting a name
    min_peak_holders: int = 5
    # share of a batch that may ignore the voice profile's phonology before the
    # pass stops. a model that ignores the profile produces names that pass the
    # dictionary and still say nothing about the culture — the failure the word
    # check cannot see.
    max_disobedient_share: float = 0.34
    # a phonology thinner than this makes every name in a culture a near
    # anagram of every other, which surfaces as name collisions rather than
    # as anything the obedience check can see
    min_consonants: int = 8
    # a story section's fact sheet carries at most this many events (the
    # heaviest, chronology restored; 0 = uncapped). a war-heavy 5000-year
    # world put 1,766 events in one window and the prompt outlived the
    # provider timeout as pure prompt processing.
    story_events_max: int = 120
    # attempts at a usable voice profile before giving up. each is a FRESH
    # sample on the clean prompt — appending the fault list made the next answer
    # worse on every local model tried, so there is nothing to gain from a third.
    voice_attempts: int = 2
    # how many of a culture's already-issued names are shown back to it so it
    # can avoid colliding. preventing a collision costs prompt tokens; detecting
    # one costs a whole extra request.
    taken_names_shown: int = 60
    # events per narration request. smaller than the naming batch on purpose:
    # each event carries its causes and detail, so the prompt is dense
    narration_batch_size: int = 8
    # events kept per type per chronicle window. magnitudes are not comparable
    # across types, so each type is ranked against itself and capped here
    chronicle_per_type: int = 8
    # documentary sections a script window is split into. each section is one
    # voice-over paragraph synthesized from that span's cached narrations
    documentary_sections: int = 6
    # a figure must have LED this many narratable events to be worth naming.
    # the reference run has 10,663 distinct principals; ten leadings cuts that
    # to a cast of about 930, roughly fifteen per settlement
    min_figure_events: int = 10
    # the asymmetric half: a figure kin-linked to someone already named earns a
    # name at this much lower bar. founders earn visibility, descendants inherit
    # it — a single global threshold gives families only two generations deep
    kin_figure_events: int = 3
    # figures share one phonology across a whole lineage and collide far more
    # readily than customs do, so more of the spent list is quoted back
    taken_figure_names_shown: int = 120
    # a settlement renames itself when its census similarity to the snapshot
    # at its last naming drops below this — the same name worn by changed
    # speech, a sound shift rather than a new word (decision 2026-08-18)
    rename_similarity: float = 0.5
    # renames per settlement per run. a place that renames every census reads
    # as noise, not history
    name_fallback_attempts: int = 512 # bounded search for missing imposed names after model retries
    language_similarity_threshold: float = 0.5 # recorded sound-overlap marker, not measured comprehension
    max_renames: int = 3
    # remembered rites per founding line. selection rotates across founding,
    # conquest wins and majority customs before taking a second event of a type
    festivals_per_line: int = 3
    # recent remembered history stays exact; older events drift, then become myth
    myth_horizon_years: int = 100
    myth_deep_years: int = 400
    # customs described per request. far smaller than the naming batch: each
    # answer is three or four sentences, not two words
    description_batch_size: int = 5
    # the year the material profiles and culture portraits are drawn at
    portrait_year: int = 650
    # list prices, only used to show an estimate before spending anything
    input_per_mtok: float = 5.0
    output_per_mtok: float = 25.0

    def __post_init__(self) -> None:
        if self.myth_horizon_years < 0 or self.myth_horizon_years >= self.myth_deep_years:
            raise ValueError(
                "myth horizons require 0 <= myth_horizon_years < myth_deep_years"
            )
        if self.provider == "local" and not _is_loopback_endpoint(self.endpoint):
            raise ConfigError(
                "[flavor].endpoint must use a loopback host for the local provider"
            )


@dataclass(frozen=True)
class MonumentsCfg:
    """phase 8: what the chronicle leaves standing. these are editorial
    reading-surface choices like [narrative]'s — a conquest does not dig a
    mass grave at any particular death toll, we decide it does here. stored
    on the run like every other section, and the renderer reads them back
    from the run row, so an old surface re-renders the same way."""

    mass_grave_killed: int = 12    # conquest deaths that earn a mass grave
    shown_per_settlement: int = 8  # monuments listed before the rest are counted
    ruin_sight_radius: float = 12.0  # how far a ruin is visible to neighbours


@dataclass(frozen=True)
class MeasurementCfg:
    """how the reported statistics are computed.

    these change what the numbers MEAN, not what the world does, so they live
    apart from the model knobs — but they are knobs, and leaving them as
    defaults buried in function signatures made runs incomparable.
    """

    region_similarity: float = 0.75
    overlap_sample: int = 6000


@dataclass(frozen=True)
class StreamCfg:
    host: str = "127.0.0.1"
    port: int = 8765
    years_per_second: float = 4.0
    years_per_frame: int = 1
    history_years: int = 2000


@dataclass(frozen=True)
class HistoryCfg:
    """what gets written to postgres.

    agent_trait_sample is the one knob that can dwarf everything else: a tuned
    2000-year run performs over 100 million individual trait copies, so 1.0
    means ~100M rows and a run that is bound by inserts rather than by the sim.
    settlement-level trait changes are always recorded and are what the spread
    and co-occurrence questions actually need.
    """

    enabled: bool = False
    life_events: bool = True
    census_every: int = 25
    agent_trait_sample: float = 0.0
    copy_sampling: str = 'legacy'  # historical engine RNG | independent_v1 round-local RNG
    flush_years: int = 50


@dataclass(frozen=True)
class NarrativeCfg:
    """thresholds that decide when something counts as an EVENT.

    these are editorial choices, not physics: a custom does not become
    "the majority" at any particular share, we decide it does at 0.5.
    """

    enabled: bool = True
    majority_threshold: float = 0.5
    divergence_threshold: float = 0.35
    convergence_threshold: float = 0.75
    generation_years: int = 25
    mutation_survival_generations: int = 4
    migration_wave_share: float = 0.04
    # a share alone is not enough — early settlements are small enough that two
    # travellers clear any percentage, and "an influx of 2 people" explains nothing
    migration_wave_minimum: int = 6
    # arrivals from one origin accumulate over this many years before being
    # judged a wave — migration here is a trickle, never a single-year surge
    wave_window_years: int = 10
    # a wave's causal reach is much shorter than a conquest's: people arriving
    # is a moment, occupation is a condition
    wave_cause_years: int = 12
    recent_cause_years: int = 30
    # rare values touch zero holders constantly; extinction only counts once a
    # value has stayed gone this long, and is dated to when it actually vanished
    extinction_confirm_years: int = 25
    # highest-standing people recorded per involved settlement, at event time.
    # kin links plus prestige are what make dynasties reconstructible later, and
    # the moment is not recoverable once those agents are dead.
    principals_per_settlement: int = 3
    # most minted variants die with one holder who never taught anyone.
    # extinction is only worth narrating for a practice that ESTABLISHED.
    extinction_min_establishment: int = 5


@dataclass(frozen=True)
class StructureRule:
    """how many of what a settlement builds, and which traits decide its form.

    the trait *names* live here in config, never in model logic. the engine is
    untouched by this; only the state payload resolves the names to indices.
    """

    kind: str
    per_people: int = 30
    type_from: str | None = None
    orientation_from: str | None = None


def _parse_structures(raw: object) -> tuple[StructureRule, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise ConfigError("[[structures]]: expected an array of tables")
    known = {f.name for f in dataclasses.fields(StructureRule)}
    rules = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ConfigError(f"[[structures]][{i}]: expected a table")
        unknown = set(item) - known
        if unknown:
            raise ConfigError(f"[[structures]][{i}]: unknown keys {sorted(unknown)}")
        _validate_numeric_fields(StructureRule, item, f'[structures][{i}]')
        if not isinstance(item.get("kind"), str) or not item["kind"]:
            raise ConfigError(f"[[structures]][{i}]: 'kind' must be a non-empty string")
        if item.get("per_people", 30) < 1:
            raise ConfigError(f"{item['kind']}: 'per_people' must be at least 1")
        rules.append(StructureRule(**item))
    return tuple(rules)


_PAIR_FIELDS = {"fertile_age", "founding_distance"}
_TUPLE_FIELDS = _PAIR_FIELDS | {"kinds"}


def _section(cls, raw: object, path: str):
    if raw is None:
        return cls()
    if not isinstance(raw, dict):
        raise ConfigError(f"[{path}]: expected a table")
    known = {f.name for f in dataclasses.fields(cls)}
    unknown = set(raw) - known
    if unknown:
        raise ConfigError(f"[{path}]: unknown keys {sorted(unknown)}")
    kwargs = {}
    for key, value in raw.items():
        if key in _TUPLE_FIELDS:
            if not isinstance(value, list):
                raise ConfigError(f"[{path}].{key}: expected a list")
            if key in _PAIR_FIELDS and len(value) != 2:
                raise ConfigError(f"[{path}].{key}: expected a 2-element list")
            value = tuple(value)
        kwargs[key] = value
    _validate_numeric_fields(cls, kwargs, f'[{path}]')
    return cls(**kwargs)


@dataclass(frozen=True)
class Config:
    traits: TraitSchema
    run: RunCfg = field(default_factory=RunCfg)
    world: WorldCfg = field(default_factory=WorldCfg)
    terrain: TerrainCfg = field(default_factory=TerrainCfg)
    population: PopulationCfg = field(default_factory=PopulationCfg)
    culture: CultureCfg = field(default_factory=CultureCfg)
    settlements: SettlementCfg = field(default_factory=SettlementCfg)
    war: WarCfg = field(default_factory=WarCfg)
    trade: TradeCfg = field(default_factory=TradeCfg)
    disease: DiseaseCfg = field(default_factory=DiseaseCfg)
    migration: MigrationCfg = field(default_factory=MigrationCfg)
    disposition: DispositionCfg = field(default_factory=DispositionCfg)
    alliance: AllianceCfg = field(default_factory=AllianceCfg)
    secession: SecessionCfg = field(default_factory=SecessionCfg)
    weather: WeatherCfg = field(default_factory=WeatherCfg)
    ecology: EcologyCfg = field(default_factory=EcologyCfg)
    community: CommunityCfg = field(default_factory=CommunityCfg)
    life: LifeCfg = field(default_factory=LifeCfg)
    advancement: AdvancementCfg = field(default_factory=AdvancementCfg)
    measurement: MeasurementCfg = field(default_factory=MeasurementCfg)
    stream: StreamCfg = field(default_factory=StreamCfg)
    history: HistoryCfg = field(default_factory=HistoryCfg)
    narrative: NarrativeCfg = field(default_factory=NarrativeCfg)
    flavor: FlavorCfg = field(default_factory=FlavorCfg)
    monuments: MonumentsCfg = field(default_factory=MonumentsCfg)
    structures: tuple[StructureRule, ...] = ()
    source: str = "<inline>"

    def validate(self) -> None:
        _validate_numeric_fields(type(self), vars(self), '')
        for name, value, corrected in (
            ('[settlements].trade_accounting', self.settlements.trade_accounting, 'per_pair_v1'),
            ('[history].copy_sampling', self.history.copy_sampling, 'independent_v1'),
        ):
            if type(value) is not str or value not in ('legacy', corrected):
                raise ConfigError(f"{name} must be 'legacy' or '{corrected}'")
        for name in ('enabled', 'households_enabled', 'obligations_enabled',
                     'leadership_enabled', 'construction_enabled', 'occupation_enabled',
                     'relationships_enabled', 'romance_enabled', 'knowledge_enabled', 'homecoming_enabled',
                     'competing_goals_enabled'):
            if type(getattr(self.life, name)) is not bool:
                raise ConfigError(f"[life].{name} must be a boolean")
        for name, low, high in (('adult_age', 1, 100), ('return_years', 1, 100),
                                ('homecoming_wait_years', 1, 100), ('homecoming_patience', 1, 500),
                                ('loan_term', 1, 100), ('debt_grace', 1, 100), ('project_years', 2, 100),
                                ('knowledge_capacity', 1, 32), ('knowledge_memory_years', 1, 500),
                                ('relationship_capacity', 2, 32), ('relationship_memory_years', 1, 500)):
            value = getattr(self.life, name)
            if type(value) is not int or not low <= value <= high:
                raise ConfigError(f"[life].{name} must be a whole number in [{low}, {high}]")
        for name, low, high in (
            ('goal_home_weight', 0, 5), ('goal_food_weight', 0, 5), ('goal_connection_weight', 0, 5),
            ('nutrition_decline', 0, 1), ('nutrition_recovery', 0, 1),
            ('starvation_threshold', 0, 1), ('starvation_risk', 0, 1),
            ('refuge_threshold', 0, 1), ('refuge_distance', .1, 1000),
            ('aid_capacity', 0, 1), ('aid_distance', .1, 1000),
            ('construction_labor', 0, .5), ('maintenance', 0, 1),
            ('occupation_tribute', 0, .5), ('resistance_pressure', 0, .5),
            ('knowledge_sharing', 0, 1), ('knowledge_distortion', 0, 1), ('knowledge_influence', 0, 1),
            ('relationship_formation', 0, 1), ('relationship_decay', 0, 1),
            ('relationship_influence', 0, 1), ('relationship_romance_rate', 0, 1),
        ):
            value = getattr(self.life, name)
            if type(value) not in (int, float) or not low <= value <= high:
                raise ConfigError(f"[life].{name} must be finite and in [{low}, {high}]")
        for name in ('enabled', 'memories_enabled', 'factions_enabled',
                     'rituals_enabled', 'breeding_enabled', 'resettlement_enabled'):
            if type(getattr(self.community, name)) is not bool:
                raise ConfigError(f"[community].{name} must be a boolean")
        for name, low, high in (('adult_age', 1, 100), ('festival_interval', 1, 100),
                                ('return_min_years', 0, 1000)):
            value = getattr(self.community, name)
            if type(value) is not int or not low <= value <= high:
                raise ConfigError(f"[community].{name} must be a whole number in [{low}, {high}]")
        for name, low, high in (
            ('faction_inheritance', 0, 1), ('memory_half_life', 1, 1000),
            ('memory_war_pressure', 0, .2), ('festival_food_per_person', 0, .2),
            ('festival_wealth_per_person', 0, 1), ('breeding_rate', 0, .1),
            ('breeding_cost', 0, 1), ('return_distance', .1, 1000),
        ):
            value = getattr(self.community, name)
            if type(value) not in (int, float) or not low <= value <= high:
                raise ConfigError(f"[community].{name} must be finite and in [{low}, {high}]")
        for name in ('enabled', 'society_enabled', 'biodiversity_enabled'):
            if type(getattr(self.ecology, name)) is not bool:
                raise ConfigError(f"[ecology].{name} must be a boolean")
        if type(self.ecology.grid_side) is not int or not 8 <= self.ecology.grid_side <= 64:
            raise ConfigError("[ecology].grid_side must be an integer in [8, 64]")
        for name, maximum in {
            "plant_regrowth": 1., "wildlife_recovery": 1., "harvest_pressure": 4.,
            "woodcutting_pressure": 1., "food_dependence": 1., "resource_wealth_gain": 2.,
            "crop_area_per_person": .2, "storage_years": 10., "livestock_per_person": 2.,
            "food_trade_capacity": 1., "food_trade_price": 2., "irrigation_cost": 1.,
            "food_conflict_pressure": 1., "pest_pressure": 1., "crop_disease_pressure": 1.,
            "species_turnover": 1.,
        }.items():
            value = getattr(self.ecology, name)
            if type(value) not in (int, float) or not 0 <= value <= maximum:
                raise ConfigError(f"[ecology].{name} must be finite and in [0, {maximum}]")
        if not 1 <= self.flavor.name_fallback_attempts <= 10000:
            raise ConfigError("[flavor].name_fallback_attempts must be between 1 and 10000")
        if not 0 < self.flavor.language_similarity_threshold < 1:
            raise ConfigError("[flavor].language_similarity_threshold must be in (0, 1)")
        for name in ("transmission", "foreign_transmission"):
            if not 0 <= getattr(self.disease, name) < float("inf"):
                raise ConfigError(f"[disease].{name} must be non-negative and finite")
        for name in ("mortality", "spillover_rate"):
            if not 0 <= getattr(self.disease, name) <= 1:
                raise ConfigError(f"[disease].{name} must be in [0, 1]")
        for name in ("initial_cases", "duration", "immunity_years"):
            value = getattr(self.disease, name)
            if type(value) is not int or value < (1 if name == "duration" else 0):
                raise ConfigError(f"[disease].{name} must be a valid whole number")
        for name in ("range", "forest_cost", "marsh_cost", "river_cost", "sea_cost"):
            if not 0 < getattr(self.trade, name) < float("inf"):
                raise ConfigError(f"[trade].{name} must be positive and finite")
        if not 0 <= self.trade.slope_cost < float("inf"):
            raise ConfigError("[trade].slope_cost must be non-negative and finite")
        if not 0 <= self.trade.settlement_attraction < float("inf"):
            raise ConfigError("[trade].settlement_attraction must be non-negative and finite")
        if self.world.initial_culture not in {"random", "per_settlement"}:
            raise ConfigError("[world].initial_culture must be 'random' or 'per_settlement'")
        if self.terrain.generator not in {"painter", "elevation", "worldengine"}:
            raise ConfigError("[terrain].generator must be 'painter', 'elevation' or 'worldengine'")
        if self.terrain.generator == "worldengine":
            if not isinstance(self.terrain.world_file, str) or not self.terrain.world_file:
                raise ConfigError("[terrain].world_file is required for worldengine")
            digest = self.terrain.world_sha256
            if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                raise ConfigError("[terrain].world_sha256 must pin the bundle's SHA-256")
        if self.terrain.sites < 1:
            raise ConfigError("[terrain].sites must be at least 1")
        for name, value in (
            ("land_fraction", self.terrain.land_fraction),
            ("river_share", self.terrain.river_share),
            ("upland_share", self.terrain.upland_share),
            ("forest_share", self.terrain.forest_share),
            ("marsh_share", self.terrain.marsh_share),
        ):
            if not 0.0 < value < 1.0:
                raise ConfigError(f"[terrain].{name} must be in (0, 1)")
        if self.terrain.forest_share + self.terrain.marsh_share >= 1.0:
            raise ConfigError(
                "[terrain].forest_share + marsh_share must leave room for plains"
            )
        if self.terrain.river_halfwidth < 0 or self.terrain.coast_halfwidth < 0:
            raise ConfigError("[terrain] halfwidths must be non-negative")
        if not self.terrain.kinds or not all(self.terrain.kinds):
            raise ConfigError("[terrain].kinds must contain at least one non-empty kind")
        reserved_terrain = {"coast", "river_valley"} & set(self.terrain.kinds)
        if reserved_terrain:
            names = ", ".join(sorted(reserved_terrain))
            raise ConfigError(
                f"[terrain].kinds contains reserved feature kind(s): {names}"
            )
        if self.culture.homophily <= 0.0:
            raise ConfigError(
                "[culture].homophily must be positive; at 0 every pair interacts "
                "regardless of overlap and cultural boundaries cannot exist"
            )
        if not 0.0 <= self.culture.prestige_weight <= 1.0:
            raise ConfigError(
                "[culture].prestige_weight must be in [0, 1] — above 1 the prestige "
                "multiplier can go negative and stop being a probability"
            )
        for name, value in (
            ("mutation_rate", self.culture.mutation_rate),
            ("inheritance_drift", self.culture.inheritance_drift),
            ("foreign_contact_rate", self.culture.foreign_contact_rate),
        ):
            if not 0.0 <= value <= 1.0:
                raise ConfigError(f"[culture].{name} must be in [0, 1]")
        lo, hi = self.population.fertile_age
        if lo >= hi:
            raise ConfigError("[population].fertile_age must be [low, high] with low < high")
        if self.population.initial_settlements > self.settlements.max_settlements:
            raise ConfigError("[population].initial_settlements exceeds [settlements].max_settlements")
        if self.settlements.founding_party < 2:
            raise ConfigError("[settlements].founding_party must be at least 2")
        if self.stream.years_per_frame < 1:
            raise ConfigError("[stream].years_per_frame must be at least 1")
        if self.stream.years_per_second <= 0:
            raise ConfigError("[stream].years_per_second must be positive")
        if not 0.0 <= self.history.agent_trait_sample <= 1.0:
            raise ConfigError("[history].agent_trait_sample must be in [0, 1]")
        if self.history.census_every < 0:
            raise ConfigError("[history].census_every must be 0 (never) or positive")
        if self.history.flush_years < 1:
            raise ConfigError("[history].flush_years must be at least 1")
        for name, value in (
            ("majority_threshold", self.narrative.majority_threshold),
            ("divergence_threshold", self.narrative.divergence_threshold),
            ("convergence_threshold", self.narrative.convergence_threshold),
            ("migration_wave_share", self.narrative.migration_wave_share),
        ):
            if not 0.0 < value <= 1.0:
                raise ConfigError(f"[narrative].{name} must be in (0, 1]")
        if self.narrative.divergence_threshold >= self.narrative.convergence_threshold:
            raise ConfigError(
                "[narrative].divergence_threshold must be below convergence_threshold, "
                "or a pair would be reported as diverging and converging at once"
            )
        if self.monuments.mass_grave_killed < 1:
            raise ConfigError("[monuments].mass_grave_killed must be at least 1")
        if self.monuments.shown_per_settlement < 1:
            raise ConfigError("[monuments].shown_per_settlement must be at least 1")
        if self.monuments.ruin_sight_radius <= 0:
            raise ConfigError("[monuments].ruin_sight_radius must be positive")
        if self.weather.enabled and self.terrain.generator not in {"elevation", "worldengine"}:
            raise ConfigError(
                "[weather].enabled requires [terrain].generator = 'elevation' or 'worldengine' — "
                "the painter has no elevation to derive weather from"
            )
        if not 0.0 <= self.weather.amplitude < 1.0:
            raise ConfigError("[weather].amplitude must be in [0, 1)")
        if not -1.0 < self.weather.drought_threshold < 0.0:
            raise ConfigError("[weather].drought_threshold must be in (-1, 0)")
        if not 0.0 < self.weather.flood_threshold < 1.0:
            raise ConfigError("[weather].flood_threshold must be in (0, 1)")
        if not 0.0 <= self.weather.flood_losses <= 0.5:
            raise ConfigError("[weather].flood_losses must be in [0, 0.5]")
        if self.weather.period_years < 2:
            raise ConfigError("[weather].period_years must be at least 2")
        if type(self.weather.regional) is not bool:
            raise ConfigError("[weather].regional must be a boolean")
        if self.weather.regional and not self.weather.enabled:
            raise ConfigError("[weather].regional requires [weather].enabled")
        for name in ("regional_variability", "seasonal_amplitude", "spatial_scale"):
            value = getattr(self.weather, name)
            if type(value) not in (int, float) or not 0 <= value <= 1:
                raise ConfigError(f"[weather].{name} must be in [0, 1]")
        if self.weather.spatial_scale == 0:
            raise ConfigError("[weather].spatial_scale must be greater than zero")
        if self.advancement.enabled and not any(d.craft for d in self.traits.dimensions):
            raise ConfigError(
                "[advancement].enabled needs at least one craft dimension — "
                "mark one with craft = true in [[traits.dimensions]]"
            )
        if not 0.0 <= self.advancement.breakthrough_chance <= 1.0:
            raise ConfigError("[advancement].breakthrough_chance must be in [0, 1]")
        for name, value in (
            ("breakthrough_population", self.advancement.breakthrough_population),
            ("breakthrough_wealth", self.advancement.breakthrough_wealth),
        ):
            if value <= 0:
                raise ConfigError(f"[advancement].{name} must be positive")
        if self.advancement.craft_lead_max < 1:
            raise ConfigError("[advancement].craft_lead_max must be at least 1")
        if self.advancement.tier_cap < 0:
            raise ConfigError("[advancement].tier_cap must be 0 (unbounded) or positive")
        for name, value in (
            ("capacity_per_tier", self.advancement.capacity_per_tier),
            ("war_strength_per_tier", self.advancement.war_strength_per_tier),
        ):
            if value < 0:
                raise ConfigError(f"[advancement].{name} must be non-negative")
        seen_eras: set[str] = set()
        for i, era in enumerate(self.advancement.eras):
            if not era.name:
                raise ConfigError(f"[[advancement.eras]][{i}]: 'name' must be non-empty")
            if era.name in seen_eras:
                raise ConfigError(f"[[advancement.eras]]: duplicate era name {era.name!r}")
            seen_eras.add(era.name)
            if not era.style:
                raise ConfigError(f"[[advancement.eras]] {era.name!r}: 'style' must be non-empty")
        for name, value in (
            ("rate", self.alliance.rate),
            ("contact_pull", self.alliance.contact_pull),
        ):
            if not 0.0 <= value <= 1.0:
                raise ConfigError(f"[alliance].{name} must be in [0, 1]")
        if self.alliance.war_suppression < 0.0:
            raise ConfigError("[alliance].war_suppression must be non-negative")
        if self.alliance.years < 1:
            raise ConfigError("[alliance].years must be at least 1")
        for name, value in (
            ("rate", self.secession.rate),
            ("cohesion_threshold", self.secession.cohesion_threshold),
            ("civil_war_chance", self.secession.civil_war_chance),
        ):
            if not 0.0 <= value <= 1.0:
                raise ConfigError(f"[secession].{name} must be in [0, 1]")
        if self.secession.years < 1:
            raise ConfigError("[secession].years must be at least 1")
        if self.secession.min_faction < 2:
            raise ConfigError("[secession].min_faction must be at least 2")
        seen_overrides: set[int] = set()
        for override in self.disposition.overrides:
            if not 0 <= override.settlement < self.population.initial_settlements:
                raise ConfigError(
                    f"[disposition.overrides.{override.settlement}]: no such initial "
                    f"settlement — indices run 0.."
                    f"{self.population.initial_settlements - 1}"
                )
            if override.settlement in seen_overrides:
                raise ConfigError(
                    f"[disposition.overrides.{override.settlement}]: duplicate override"
                )
            seen_overrides.add(override.settlement)
        if self.flavor.provider not in {"anthropic", "local"}:
            raise ConfigError("[flavor].provider must be 'anthropic' or 'local'")
        if self.flavor.batch_size < 1:
            raise ConfigError("[flavor].batch_size must be at least 1")
        if self.narrative.generation_years < 1:
            raise ConfigError("[narrative].generation_years must be at least 1")
        names = set(self.traits.names)
        for rule in self.structures:
            for field_name in ("type_from", "orientation_from"):
                dimension = getattr(rule, field_name)
                if dimension is not None and dimension not in names:
                    raise ConfigError(
                        f"structure {rule.kind!r}: {field_name} = {dimension!r} is not a "
                        f"trait dimension. known: {sorted(names)}"
                    )

    def describe(self) -> dict:
        """flat record of the active configuration, for run provenance."""
        out = {"source": self.source, "trait_fingerprint": self.traits.fingerprint()}
        for f in dataclasses.fields(self):
            if f.name in {"traits", "source", "structures"}:
                continue
            section = getattr(self, f.name)
            for sf in dataclasses.fields(section):
                value = getattr(section, sf.name)
                # nested tables (disposition overrides) become plain dicts so the
                # record stays json — the run row is the round-trip surface
                if isinstance(value, tuple) and value and dataclasses.is_dataclass(value[0]):
                    value = [dataclasses.asdict(item) for item in value]
                out[f"{f.name}.{sf.name}"] = value
        out["traits.dimensions"] = self.traits.payload()
        out["structures"] = [dataclasses.asdict(rule) for rule in self.structures]
        return out


def from_record(record: dict) -> Config:
    """Restore the fully resolved configuration recorded with a historical run."""
    dimensions = []
    for item in record["traits.dimensions"]:
        values = tuple(item["values"])
        effects = item.get("effects", {})
        dimensions.append(Dimension(
            name=item["name"], values=values, craft=item.get("craft", False),
            effects=tuple(ValueEffects(**effects[value]) if value in effects else None for value in values),
        ))
    defaults = Config(traits=TraitSchema(tuple(dimensions)))
    kwargs = {"traits": defaults.traits, "source": record.get("source", "<recorded>")}
    for item in dataclasses.fields(defaults):
        name = item.name
        if name in {"traits", "source", "structures"}:
            continue
        raw = {key[len(name) + 1:]: value for key, value in record.items() if key.startswith(name + ".")}
        raw = json.loads(json.dumps(raw))
        if name == "advancement":
            raw.setdefault("occupation_regression", False)
            kwargs[name] = _parse_advancement(raw)
        elif name == "disposition":
            if isinstance(raw.get("overrides"), list):
                raw["overrides"] = {
                    str(item["settlement"]): {key: value for key, value in item.items()
                                              if key != "settlement" and value is not None}
                    for item in raw["overrides"]
                }
            kwargs[name] = _parse_disposition(raw)
        else:
            kwargs[name] = _section(type(getattr(defaults, name)), raw, name)
    kwargs["structures"] = _parse_structures(record.get("structures"))
    cfg = Config(**kwargs)
    cfg.validate()
    if record.get("trait_fingerprint", cfg.traits.fingerprint()) != cfg.traits.fingerprint():
        raise ConfigError("recorded trait fingerprint does not match its dimensions")
    return cfg


def load(path: str | Path) -> Config:
    path = Path(path)
    try:
        raw = tomllib.loads(path.read_text())
    except FileNotFoundError:
        raise ConfigError(f"no such config file: {path}") from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: {exc}") from None

    known = {
        "trade",
        "disease",
        "run",
        "world",
        "terrain",
        "population",
        "culture",
        "settlements",
        "war",
        "migration",
        "disposition",
        "alliance",
        "secession",
        "weather",
        "ecology",
        "community",
        "life",
        "advancement",
        "monuments",
        "traits",
        "stream",
        "measurement",
        "structures",
        "history",
        "narrative",
        "flavor",
    }
    unknown = set(raw) - known
    if unknown:
        raise ConfigError(f"{path}: unknown top-level sections {sorted(unknown)}")

    traits_raw = raw.get("traits", {})
    if not isinstance(traits_raw, dict):
        raise ConfigError("[traits]: expected a table containing [[traits.dimensions]]")

    cfg = Config(
        traits=_parse_traits(traits_raw.get("dimensions")),
        run=_section(RunCfg, raw.get("run"), "run"),
        world=_section(WorldCfg, raw.get("world"), "world"),
        terrain=_section(TerrainCfg, raw.get("terrain"), "terrain"),
        population=_section(PopulationCfg, raw.get("population"), "population"),
        culture=_section(CultureCfg, raw.get("culture"), "culture"),
        settlements=_section(SettlementCfg, raw.get("settlements"), "settlements"),
        war=_section(WarCfg, raw.get("war"), "war"),
        trade=_section(TradeCfg, raw.get("trade"), "trade"),
        disease=_section(DiseaseCfg, raw.get("disease"), "disease"),
        migration=_section(MigrationCfg, raw.get("migration"), "migration"),
        disposition=_parse_disposition(raw.get("disposition")),
        alliance=_section(AllianceCfg, raw.get("alliance"), "alliance"),
        secession=_section(SecessionCfg, raw.get("secession"), "secession"),
        weather=_section(WeatherCfg, raw.get("weather"), "weather"),
        ecology=_section(EcologyCfg, raw.get("ecology"), "ecology"),
        community=_section(CommunityCfg, raw.get("community"), "community"),
        life=_section(LifeCfg, raw.get("life"), "life"),
        advancement=_parse_advancement(raw.get("advancement")),
        monuments=_section(MonumentsCfg, raw.get("monuments"), "monuments"),
        stream=_section(StreamCfg, raw.get("stream"), "stream"),
        measurement=_section(MeasurementCfg, raw.get("measurement"), "measurement"),
        history=_section(HistoryCfg, raw.get("history"), "history"),
        narrative=_section(NarrativeCfg, raw.get("narrative"), "narrative"),
        flavor=_section(FlavorCfg, raw.get("flavor"), "flavor"),
        structures=_parse_structures(raw.get("structures")),
        source=str(path),
    )
    if cfg.terrain.generator == "worldengine" and cfg.terrain.world_file:
        from dataclasses import replace
        imported = Path(cfg.terrain.world_file).expanduser()
        if not imported.is_absolute():
            imported = path.parent / imported
        cfg = replace(cfg, terrain=replace(cfg.terrain, world_file=str(imported.resolve())))
    cfg.validate()
    return cfg
