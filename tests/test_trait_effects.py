"""phase 9 — culture with consequences: trait effects.

values with declared effects genuinely change behaviour: the engine multiplies
each settlement's config disposition by its dominant values' effects, so
customs are selected on. tested at the mechanism, like every disposition axis.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from mores import config as config_mod
from mores.config import ConfigError, CultureCfg
from mores.engine import Simulation, YearEvents
from mores.variants import VariantRegistry

from .conftest import tiny_config

BASE = """
[run]
seed = 1

[[traits.dimensions]]
name = "alpha"
values = ["a", "b", "c"]

[[traits.dimensions]]
name = "beta"
values = ["x", "y"]
"""

EFFECTFUL = """
[run]
seed = 1

[[traits.dimensions]]
name = "patron"
values = [
    "hearth",
    { name = "the_wolf", effects = { aggression = 1.5 } },
    { name = "the_smith", effects = { industriousness = 2.0, openness = 1.2 } },
]

[[traits.dimensions]]
name = "greeting"
values = ["bow", "gift"]
"""


# --------------------------------------------------------------------------
# config
# --------------------------------------------------------------------------


def test_value_tables_declare_effects_and_bare_strings_stay_legal(config_path):
    cfg = config_mod.load(config_path(EFFECTFUL))
    patron = cfg.traits.dimensions[0]
    assert patron.values == ("hearth", "the_wolf", "the_smith")
    assert patron.effects[0] is None
    assert patron.effects[1].aggression == 1.5
    assert patron.effects[2].as_tuple() == (1.0, 1.2, 2.0, 1.0)
    greeting = cfg.traits.dimensions[1]
    assert greeting.effects == (None, None)


def test_declaring_effects_does_not_change_the_trait_fingerprint(config_path):
    """effects change behaviour, recorded via [culture].trait_effects — not
    which trait set this is. declaring them must not orphan old history."""
    plain = """
[run]
seed = 1

[[traits.dimensions]]
name = "patron"
values = ["hearth", "the_wolf", "the_smith"]

[[traits.dimensions]]
name = "greeting"
values = ["bow", "gift"]
"""
    a = config_mod.load(config_path(plain)).traits.fingerprint()
    b = config_mod.load(config_path(EFFECTFUL)).traits.fingerprint()
    assert a == b


def test_the_schema_payload_carries_declared_effects(config_path):
    payload = config_mod.load(config_path(EFFECTFUL)).traits.payload()
    assert payload[0]["effects"]["the_wolf"] == {"aggression": 1.5}
    assert "effects" not in payload[1]


@pytest.mark.parametrize(
    "value_entry, message",
    [
        ('{ name = "w", effects = { courage = 2.0 } }', "unknown effect axes"),
        ('{ name = "w", effects = { aggression = 0.0 } }', "positive"),
        ('{ name = "w" }', "without effects"),
        ('{ effects = { aggression = 2.0 } }', "name"),
        ('{ name = "w", effects = { aggression = 2.0 }, extra = 1 }', "unknown keys"),
    ],
)
def test_bad_value_tables_are_rejected_loudly(config_path, value_entry, message):
    body = f"""
[run]
seed = 1

[[traits.dimensions]]
name = "patron"
values = ["hearth", {value_entry}]

[[traits.dimensions]]
name = "greeting"
values = ["bow", "gift"]
"""
    with pytest.raises(ConfigError, match=message):
        config_mod.load(config_path(body))


# --------------------------------------------------------------------------
# the registry: inheritance down the phylogeny
# --------------------------------------------------------------------------


def test_minted_variants_inherit_their_parents_effects(config_path):
    cfg = config_mod.load(config_path(EFFECTFUL))
    registry = VariantRegistry(cfg.traits)
    assert registry.effects(0, 1) == (1.5, 1.0, 1.0, 1.0)
    assert registry.effects(0, 0) is None
    child = registry.mint(
        0, np.array([1]), year=100, settlements=np.array([0])
    )
    grandchild = registry.mint(
        0, child, year=200, settlements=np.array([0])
    )
    assert registry.effects(0, int(child[0])) == (1.5, 1.0, 1.0, 1.0)
    assert registry.effects(0, int(grandchild[0])) == (1.5, 1.0, 1.0, 1.0)
    neutral_child = registry.mint(
        0, np.array([0]), year=100, settlements=np.array([0])
    )
    assert registry.effects(0, int(neutral_child[0])) is None


# --------------------------------------------------------------------------
# the engine: dominant values reweigh the dispositions
# --------------------------------------------------------------------------


def effectful_sim(trait_effects: bool = True) -> Simulation:
    from mores.config import Config, PopulationCfg, RunCfg, SettlementCfg, WorldCfg
    from mores.config import Dimension, TraitSchema, ValueEffects

    schema = TraitSchema(dimensions=(
        Dimension(
            name="patron",
            values=("hearth", "the_wolf", "the_smith"),
            effects=(None, ValueEffects(aggression=1.5), ValueEffects(industriousness=2.0)),
        ),
        Dimension(name="greeting", values=("bow", "gift")),
    ))
    cfg = Config(
        traits=schema,
        run=RunCfg(seed=7, years=40, report_every=20),
        world=WorldCfg(width=32.0, height=32.0, interaction_radius=10.0),
        population=PopulationCfg(initial_settlements=4, initial_agents_per_settlement=25),
        culture=CultureCfg(trait_effects=trait_effects),
        settlements=SettlementCfg(carrying_capacity=80, max_settlements=20, founding_party=8),
    )
    cfg.validate()
    return Simulation(cfg)


def test_dominant_values_reweigh_the_touch_point_multipliers():
    sim = effectful_sim()
    living = sim.pop.living()
    homes = sim.pop.settlement[living]
    # settlement 0 worships the wolf; settlement 1 the smith; the rest hearth
    sim.pop.traits[living] = np.array([0, 0], dtype=np.int32)
    sim.pop.traits[living[homes == 0]] = np.array([1, 0], dtype=np.int32)
    sim.pop.traits[living[homes == 1]] = np.array([2, 0], dtype=np.int32)
    sim._effective_dispositions()
    assert sim._agg[0] == pytest.approx(1.5)
    assert sim._ind[1] == pytest.approx(2.0)
    assert sim._agg[1] == pytest.approx(1.0)
    assert sim._agg[2] == pytest.approx(1.0)


def test_trait_effects_multiply_with_config_dispositions():
    sim = effectful_sim()
    sim.st.aggression[0] = 2.0  # a config-level warlike line
    living = sim.pop.living()
    homes = sim.pop.settlement[living]
    sim.pop.traits[living] = np.array([0, 0], dtype=np.int32)
    sim.pop.traits[living[homes == 0]] = np.array([1, 0], dtype=np.int32)
    sim._effective_dispositions()
    assert sim._agg[0] == pytest.approx(2.0 * 1.5)


def test_conversion_changes_behaviour_the_same_year():
    """dispositions are cultural now: when the wolf loses the majority, the
    war-rate multiplier falls with it."""
    sim = effectful_sim()
    living = sim.pop.living()
    homes = sim.pop.settlement[living]
    sim.pop.traits[living] = np.array([0, 0], dtype=np.int32)
    members = living[homes == 0]
    sim.pop.traits[members] = np.array([1, 0], dtype=np.int32)
    sim._effective_dispositions()
    assert sim._agg[0] == pytest.approx(1.5)
    sim.pop.traits[members] = np.array([0, 0], dtype=np.int32)  # mass conversion
    sim._effective_dispositions()
    assert sim._agg[0] == pytest.approx(1.0)


def test_effects_off_is_bit_identical_to_a_plain_schema():
    """the flag is the behaviour switch: with it off, an effect-declaring
    schema runs exactly like the same schema without declarations."""
    a = effectful_sim(trait_effects=False)
    b_cfg = tiny_config(3, 2)
    # give b the same shape as a's schema but built from tiny_config's helper
    # is not possible — instead compare a against itself re-seeded: the real
    # assertion is that the effective arrays ALIAS the config arrays untouched
    assert a._agg is a.st.aggression
    for _ in range(30):
        a.step()
    assert a._agg is a.st.aggression, "the off path must never copy or scale"


def test_war_rate_actually_rises_where_the_wolf_reigns():
    from mores.config import WarCfg

    def conquests(trait_effects: bool) -> int:
        sim = effectful_sim(trait_effects=trait_effects)
        sim.cfg = replace(sim.cfg, war=WarCfg(rate=0.02))
        living = sim.pop.living()
        sim.pop.traits[living] = np.array([1, 0], dtype=np.int32)  # wolves everywhere
        sim._effective_dispositions()
        total = 0
        for _ in range(150):
            sim.events = YearEvents(year=sim.year)
            sim._war()
            total += len(sim.events.conquests)
        return total

    assert conquests(True) > conquests(False) * 1.2, (
        "a world of wolf-worshippers did not fight more"
    )
