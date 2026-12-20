"""phase 10 — earned eras: craft dimensions, tiers, breakthroughs.

advancement gives the engine an upward axis: variants on craft dimensions
carry a tier, minted breakthroughs raise it where the settlement has earned
it, and a settlement's era derives from what its people actually practise.
tested at the mechanism, like effects (phase 9) before it.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from mores import config as config_mod
from mores.config import AdvancementCfg, ConfigError, EraCfg
from mores.engine import Simulation
from mores.variants import VariantRegistry

from .conftest import tiny_config

CRAFTED = """
[run]
seed = 1

[advancement]
enabled = true

[[advancement.eras]]
name = "mudbrick age"
style = "mudbrick and reed boats"

[[advancement.eras]]
name = "age of kilns"
style = "fired brick and bronze"

[[traits.dimensions]]
name = "toolcraft"
craft = true
values = ["flint", "bone", "ground_stone"]

[[traits.dimensions]]
name = "greeting"
values = ["bow", "gift"]
"""

PLAIN = """
[run]
seed = 1

[[traits.dimensions]]
name = "toolcraft"
values = ["flint", "bone", "ground_stone"]

[[traits.dimensions]]
name = "greeting"
values = ["bow", "gift"]
"""


# -- config ---------------------------------------------------------------


def test_craft_flag_and_advancement_section_parse(config_path):
    cfg = config_mod.load(config_path(CRAFTED))
    assert cfg.traits.dimensions[0].craft is True
    assert cfg.traits.dimensions[1].craft is False
    assert cfg.advancement.enabled is True
    assert [e.name for e in cfg.advancement.eras] == ["mudbrick age", "age of kilns"]
    assert cfg.advancement.eras[1].style == "fired brick and bronze"


def test_craft_flag_does_not_change_the_trait_fingerprint(config_path):
    crafted = config_mod.load(config_path(CRAFTED))
    plain = config_mod.load(config_path(PLAIN))
    assert crafted.traits.fingerprint() == plain.traits.fingerprint()


def test_advancement_needs_a_craft_dimension(config_path):
    body = CRAFTED.replace("craft = true\n", "")
    with pytest.raises(ConfigError, match="craft"):
        config_mod.load(config_path(body))


def test_era_tables_are_validated(config_path):
    duplicated = CRAFTED.replace('name = "age of kilns"', 'name = "mudbrick age"')
    with pytest.raises(ConfigError, match="duplicate"):
        config_mod.load(config_path(duplicated))
    unstyled = CRAFTED.replace('style = "fired brick and bronze"', 'style = ""')
    with pytest.raises(ConfigError, match="style"):
        config_mod.load(config_path(unstyled))


def test_unknown_dimension_keys_stay_rejected(config_path):
    body = CRAFTED.replace("craft = true", "kraft = true")
    with pytest.raises(ConfigError, match="kraft"):
        config_mod.load(config_path(body))


def test_describe_records_the_advancement_section(config_path):
    described = config_mod.load(config_path(CRAFTED)).describe()
    assert described["advancement.enabled"] is True
    assert described["advancement.eras"][0]["name"] == "mudbrick age"


# -- registry -------------------------------------------------------------


def crafted_schema():
    return config_mod.TraitSchema(
        dimensions=(
            config_mod.Dimension(name="toolcraft", values=("flint", "bone"), craft=True),
            config_mod.Dimension(name="greeting", values=("bow", "gift")),
        )
    )


def test_seed_tiers_are_zero_on_craft_dimensions_and_absent_elsewhere():
    registry = VariantRegistry(crafted_schema())
    assert registry.tier(0, 0) == 0
    assert registry.tier(0, 1) == 0
    assert registry.tier(1, 0) is None


def test_minted_variants_inherit_tier_and_breakthroughs_raise_it():
    registry = VariantRegistry(crafted_schema())
    parents = np.array([0], dtype=np.int64)
    where = np.array([0], dtype=np.int64)
    lateral = registry.mint(0, parents, year=10, settlements=where)
    assert registry.tier(0, int(lateral[0])) == 0
    raised = registry.mint(
        0, lateral, year=20, settlements=where, advance=np.array([True])
    )
    assert registry.tier(0, int(raised[0])) == 1
    grandchild = registry.mint(0, raised, year=30, settlements=where)
    assert registry.tier(0, int(grandchild[0])) == 1
    plain = registry.mint(1, parents, year=10, settlements=where)
    assert registry.tier(1, int(plain[0])) is None


def test_variant_payload_carries_tier_for_craft_dimensions():
    registry = VariantRegistry(crafted_schema())
    assert registry.payload(0, 0)["tier"] == 0
    assert "tier" not in registry.payload(1, 0)


# -- engine ---------------------------------------------------------------


def crafted_sim(enabled: bool = True, craft: bool = True, **knobs) -> Simulation:
    from mores.config import (
        Config,
        Dimension,
        PopulationCfg,
        RunCfg,
        SettlementCfg,
        TraitSchema,
        WorldCfg,
    )

    schema = TraitSchema(
        dimensions=(
            Dimension(name="toolcraft", values=("flint", "bone"), craft=craft),
            Dimension(name="watercraft", values=("raft", "reed_boat"), craft=craft),
            Dimension(name="greeting", values=("bow", "gift")),
        )
    )
    cfg = Config(
        traits=schema,
        run=RunCfg(seed=7, years=40, report_every=20),
        world=WorldCfg(width=32.0, height=32.0, interaction_radius=10.0),
        population=PopulationCfg(initial_settlements=4, initial_agents_per_settlement=25),
        settlements=SettlementCfg(carrying_capacity=80, max_settlements=20, founding_party=8),
        advancement=AdvancementCfg(enabled=enabled, **knobs),
    )
    cfg.validate()
    return Simulation(cfg)


def raise_dominant_tier(sim: Simulation, settlement: int, dimension: int, tier: int) -> int:
    """mint a chain up to `tier` and hand it to every member of the settlement."""
    variant = 0
    where = np.array([settlement], dtype=np.int64)
    for _ in range(tier):
        variant = int(
            sim.variants.mint(
                dimension,
                np.array([variant], dtype=np.int64),
                year=sim.year,
                settlements=where,
                advance=np.array([True]),
            )[0]
        )
    living = sim.pop.living()
    members = living[sim.pop.settlement[living] == settlement]
    sim.pop.traits[members, dimension] = variant
    return variant


def test_era_is_the_floor_of_dominant_craft_tiers():
    sim = crafted_sim()
    raise_dominant_tier(sim, settlement=0, dimension=0, tier=3)
    raise_dominant_tier(sim, settlement=0, dimension=1, tier=1)
    sim._refresh_eras()
    assert sim._era_tier[0] == 1, "the era is the floor craft, not the peak"
    assert sim._era_tier[1] == 0


def test_an_era_change_lands_in_the_year_events():
    sim = crafted_sim()
    sim._refresh_eras()  # baseline: everyone at tier 0
    raise_dominant_tier(sim, settlement=0, dimension=0, tier=2)
    raise_dominant_tier(sim, settlement=0, dimension=1, tier=2)
    sim._refresh_eras()
    changes = {(e["settlement"], e["from"], e["to"]) for e in sim.events.eras}
    assert (0, 0, 2) in changes
    lost = raise_dominant_tier(sim, settlement=0, dimension=1, tier=0)
    assert lost == 0
    sim._refresh_eras()
    changes = {(e["settlement"], e["from"], e["to"]) for e in sim.events.eras}
    assert (0, 2, 0) in changes


def test_breakthroughs_need_population_and_wealth():
    sim = crafted_sim(
        breakthrough_chance=1.0, breakthrough_population=1.0, breakthrough_wealth=1.0
    )
    parents = np.zeros(64, dtype=np.int64)
    homes = np.zeros(64, dtype=np.int64)
    sim.st.wealth[0] = 0.0  # nothing earned yet
    assert not sim._breakthroughs(0, parents, homes).any()
    sim.st.wealth[0] = 50.0
    assert sim._breakthroughs(0, parents, homes).all()


def test_the_coupling_cap_holds_the_knowledge_front_together():
    sim = crafted_sim(
        breakthrough_chance=1.0,
        breakthrough_population=1.0,
        breakthrough_wealth=1.0,
        craft_lead_max=1,
    )
    sim.st.wealth[0] = 50.0
    ahead = raise_dominant_tier(sim, settlement=0, dimension=0, tier=1)
    sim._refresh_eras()  # era stays 0: watercraft never advanced
    parents = np.full(8, ahead, dtype=np.int64)
    homes = np.zeros(8, dtype=np.int64)
    assert not sim._breakthroughs(0, parents, homes).any(), (
        "toolcraft at tier 1 may not reach tier 2 while the era floor is 0"
    )
    behind = np.zeros(8, dtype=np.int64)  # watercraft seeds may still advance
    assert sim._breakthroughs(1, behind, homes).all()


def test_tiers_actually_rise_over_a_favourable_run():
    sim = crafted_sim(
        breakthrough_chance=1.0, breakthrough_population=1.0, breakthrough_wealth=0.01
    )
    sim.cfg = replace(
        sim.cfg, culture=config_mod.CultureCfg(mutation_rate=0.02)
    )
    for _ in range(40):
        sim.step()
    top = max(
        sim.variants.tier(d, v) or 0
        for d in (0, 1)
        for v in range(sim.variants.count(d))
    )
    assert top >= 1, "a rich, ready world never had a single breakthrough"


def test_capacity_and_war_strength_rise_with_era():
    sim = crafted_sim(capacity_per_tier=0.2, war_strength_per_tier=0.5)
    sim._era_tier[0] = 5
    sim._era_tier[1] = 0
    both = np.array([0, 1], dtype=np.int64)
    capacity = sim._capacity(both)
    assert capacity[0] == pytest.approx(80 * 2.0)
    assert capacity[1] == pytest.approx(80 * 1.0)
    counts = np.zeros(sim.st.n, dtype=np.int64)
    counts[0] = counts[1] = 100
    si, sj = sim._strengths(0, 1, counts)
    assert si == pytest.approx(sj * 3.5)


def test_an_era_change_names_its_gating_craft_and_how_it_was_held():
    """the event says WHICH craft moved the floor and carries the
    provenance tags of the people holding its new dominant way — the raw
    material the narrative layer turns into causes."""
    from mores.engine import ACQUIRED_FOREIGN

    sim = crafted_sim()
    sim._refresh_eras()  # baseline
    raise_dominant_tier(sim, settlement=0, dimension=0, tier=1)
    raise_dominant_tier(sim, settlement=0, dimension=1, tier=1)
    living = sim.pop.living()
    members = living[sim.pop.settlement[living] == 0]
    sim.pop.acquired[members, 1] = ACQUIRED_FOREIGN  # watercraft came by contact
    sim._refresh_eras()
    event = next(e for e in sim.events.eras if e["settlement"] == 0)
    assert event["to"] == 1
    # both dims crossed together; the gate is the previous floor — dim 0 was
    # tied with dim 1 at 0, argmin picks the first, and its holders' tags ride
    assert event["dimension"] in ("toolcraft", "watercraft")
    assert sum(event["tags"].values()) == members.size


def test_narrative_turns_era_tags_into_causes():
    from mores import narrative as N
    from mores.engine import ACQUIRED_FOREIGN, ACQUIRED_MUTATION, YearEvents
    from mores.narrative import NarrativeTracker

    ladder = (EraCfg(name="the mudbrick age", style="mud"),
              EraCfg(name="the age of kilns", style="kilns"))
    sim = crafted_sim(eras=ladder)
    tracker = NarrativeTracker(sim.cfg)
    out = tracker.observe(sim, YearEvents(year=9, eras=[{
        "settlement": 0, "from": 0, "to": 1, "dimension": "toolcraft",
        "tags": {ACQUIRED_MUTATION: 3, ACQUIRED_FOREIGN: 1},
    }]))
    event = next(e for e in out if e.type == N.ERA_ENTERED)
    assert event.dimension == "toolcraft"
    assert event.causes[N.MUTATION] == pytest.approx(0.75)
    assert event.causes[N.NEIGHBOUR_CONTACT] == pytest.approx(0.25)
    assert event.dominant_cause() == N.MUTATION


def test_era_changes_become_named_narrative_events():
    from mores import narrative as N
    from mores.engine import YearEvents
    from mores.narrative import NarrativeTracker

    ladder = (
        EraCfg(name="the mudbrick age", style="mud"),
        EraCfg(name="the age of kilns", style="kilns"),
    )
    sim = crafted_sim(eras=ladder)
    tracker = NarrativeTracker(sim.cfg)
    sim.year = 5
    entered = tracker.observe(
        sim, YearEvents(year=5, eras=[{"settlement": 0, "from": 0, "to": 1}])
    )
    event = next(e for e in entered if e.type == N.ERA_ENTERED)
    assert event.settlement == 0
    assert event.detail["era"] == "the age of kilns"
    assert event.detail["previous_era"] == "the mudbrick age"
    assert event.detail["from_tier"] == 0 and event.detail["to_tier"] == 1

    lost = tracker.observe(
        sim, YearEvents(year=6, eras=[{"settlement": 0, "from": 1, "to": 0}])
    )
    event = next(e for e in lost if e.type == N.ERA_LOST)
    assert event.detail["era"] == "the mudbrick age"
    assert event.detail["previous_era"] == "the age of kilns"


def test_era_names_clamp_to_the_top_of_the_ladder():
    from mores import narrative as N
    from mores.engine import YearEvents
    from mores.narrative import NarrativeTracker

    ladder = (EraCfg(name="the mudbrick age", style="mud"),)
    sim = crafted_sim(eras=ladder)
    tracker = NarrativeTracker(sim.cfg)
    out = tracker.observe(
        sim, YearEvents(year=1, eras=[{"settlement": 0, "from": 3, "to": 4}])
    )
    event = next(e for e in out if e.type == N.ERA_ENTERED)
    assert event.detail["era"] == "the mudbrick age"
    assert event.detail["to_tier"] == 4, "the raw tier stays in the record"


def test_the_tier_cap_makes_the_top_rung_a_summit():
    sim = crafted_sim(
        breakthrough_chance=1.0,
        breakthrough_population=1.0,
        breakthrough_wealth=1.0,
        craft_lead_max=5,
        tier_cap=1,
    )
    sim.st.wealth[0] = 500.0
    at_cap = raise_dominant_tier(sim, settlement=0, dimension=0, tier=1)
    sim._refresh_eras()
    homes = np.zeros(8, dtype=np.int64)
    assert not sim._breakthroughs(0, np.full(8, at_cap, dtype=np.int64), homes).any(), (
        "a breakthrough minted past the cap"
    )
    assert sim._breakthroughs(0, np.zeros(8, dtype=np.int64), homes).all(), (
        "below the cap must still advance"
    )


def test_nobody_abandons_a_better_craft_for_a_worse_one():
    """the ratchet: a copy that would REGRESS a craft tier is suppressed, so
    a breakthrough can become dominant instead of dying as a one-holder
    curiosity. spread still works — the lower-tier partner converts."""
    sim = crafted_sim()
    living = sim.pop.living()
    # everyone identical except settlement 0, where a tier-1 toolcraft reigns
    sim.pop.traits[living] = np.array([0, 0, 0], dtype=np.int32)
    better = raise_dominant_tier(sim, settlement=0, dimension=0, tier=1)
    sim._refresh_eras()
    keepers = living[sim.pop.settlement[living] == 0]
    for _ in range(30):
        sim._interact()
    assert (sim.pop.traits[keepers, 0] == better).all(), (
        "a tier-1 holder copied their neighbour's tier-0 practice"
    )


def test_conquest_breaks_the_ratchet_and_lets_dark_ages_happen():
    """the ratchet is a choice — nobody freely trades a better way for a
    worse one. imposition is not a choice: under subjugation the
    conqueror's way replaces the better one, which is the world's only
    honest road to a dark age (measured: without this, era regressions
    never occurred in any tuning run)."""
    sim = crafted_sim()
    # the shipped world's contact intensity, not the sparse dataclass default
    sim.cfg = replace(
        sim.cfg, culture=config_mod.CultureCfg(interactions_per_agent=25.0)
    )
    living = sim.pop.living()
    sim.pop.traits[living] = np.array([0, 0, 0], dtype=np.int32)
    better = raise_dominant_tier(sim, settlement=0, dimension=0, tier=2)
    sim._refresh_eras()
    keepers = living[sim.pop.settlement[living] == 0]
    # free contact: the ratchet holds
    for _ in range(20):
        sim._interact()
    assert (sim.pop.traits[keepers, 0] == better).all()
    # settlement 1 conquers settlement 0: the tier-0 way is imposed
    sim.st.conqueror[0] = 1
    sim.st.subjugated_until[0] = sim.year + 200
    for _ in range(60):
        sim._interact()
    regressed = int((sim.pop.traits[keepers, 0] != better).sum())
    assert regressed > 0, (
        "an occupied people kept a practice their conqueror stamps out"
    )
    # liberation re-arms the ratchet: if anyone still keeps the better way,
    # it re-spreads; if nobody does, it is gone for good — both are honest
    held_at_liberation = int((sim.pop.traits[keepers, 0] == better).sum())
    sim.st.conqueror[0] = -1
    for _ in range(40):
        sim._interact()
    held_after = int((sim.pop.traits[keepers, 0] == better).sum())
    if held_at_liberation > 0:
        assert held_after > held_at_liberation, (
            "surviving keepers failed to re-teach the better way after liberation"
        )
    else:
        assert held_after == 0, "lost knowledge cannot return by itself"


def test_eras_survive_settlement_ids_growing_past_the_initial_capacity():
    """max_settlements caps the living count, not the ids — a long run kept
    founding past id 120 and the fixed-size era array crashed the tick."""
    sim = crafted_sim()
    grow_past = sim.st.capacity + 3
    while sim.st.n < grow_past:
        idx = sim.st.add(x=1.0, y=1.0, parent=-1, year=sim.year)
        sim.st.alive[idx] = True
    sim._refresh_eras()
    assert sim._era_tier.size >= sim.st.n


# -- film style -----------------------------------------------------------


def test_no_era_keeps_the_pre_advancement_look_verbatim():
    from mores import filmstyle

    assert filmstyle.style_world(None).startswith(
        "an ancient river-valley world of mudbrick settlements"
    )
    assert "weathered fresco painting" in filmstyle.style_world(None)
    assert filmstyle.keyframe_style(None).startswith(
        "Ancient world chronicle illustration"
    )


def test_an_era_resolves_its_own_visual_world():
    from mores import filmstyle

    steam = EraCfg(
        name="the age of steam", style="steam engines and tall smokestacks"
    )
    style = filmstyle.style_world(steam)
    assert "the age of steam" in style
    assert "steam engines and tall smokestacks" in style
    assert "weathered fresco painting" in style, "the medium is the film's identity"
    assert "mudbrick settlements" not in style
    frame = filmstyle.keyframe_style(steam)
    assert "the age of steam" in frame and "smokestacks" in frame
    assert "no text, no letters, no writing" in frame
    prompt = filmstyle.system_prompt(style, steam)
    assert "no modern objects" not in prompt, (
        "the mudbrick-era object ban would fight a machine-age description"
    )
    assert "beyond what this era's description names" in prompt


def test_era_lookup_by_name_fails_loudly_on_a_misspelling():
    ladder = (EraCfg(name="the mudbrick age", style="mud"),)
    cfg = AdvancementCfg(eras=ladder)
    assert cfg.era_by_name("the mudbrick age").style == "mud"
    with pytest.raises(ConfigError, match="the mudbrick age"):
        cfg.era_by_name("the mudbric age")


def test_advancement_off_is_bit_identical_to_a_plain_run():
    """declaring craft dimensions must change nothing until the flag is on:
    same seed, same years — same traits and the same rng stream consumed."""
    flagged = crafted_sim(enabled=False, craft=True)
    plain = crafted_sim(enabled=False, craft=False)
    for _ in range(30):
        flagged.step()
        plain.step()
    assert np.array_equal(flagged.pop.traits, plain.pop.traits)
    assert flagged.rng.bit_generator.state == plain.rng.bit_generator.state
    assert not flagged.events.eras and not plain.events.eras
