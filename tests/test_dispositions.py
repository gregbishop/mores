"""phase 5 — per-settlement dispositions.

four temperament multipliers (aggression, openness, industriousness,
wanderlust), configured per founding settlement, inherited down a line, applied
at exactly four engine touch points. tested at the MECHANISM, like homophily:
each axis is verified where it bites, not through emergent statistics.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from mores import config as config_mod
from mores.config import ConfigError, DispositionCfg, DispositionOverride, WarCfg
from mores.engine import ACQUIRED_FOREIGN, Simulation, YearEvents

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


def disposed(cfg, disposition: DispositionCfg):
    cfg = replace(cfg, disposition=disposition)
    cfg.validate()
    return cfg


def override(settlement: int, **axes) -> DispositionCfg:
    return DispositionCfg(overrides=(DispositionOverride(settlement, **axes),))


# --------------------------------------------------------------------------
# config
# --------------------------------------------------------------------------


def test_disposition_section_loads_defaults_and_overrides(config_path):
    cfg = config_mod.load(config_path(BASE + """
[disposition]
aggression = 1.2

[disposition.overrides.2]
wanderlust = 2.0
openness = 0.5
"""))
    assert cfg.disposition.aggression == 1.2
    assert cfg.disposition.resolve(0) == (1.2, 1.0, 1.0, 1.0)
    assert cfg.disposition.resolve(2) == (1.2, 0.5, 1.0, 2.0)
    assert cfg.disposition.active()


def test_omitting_the_section_means_every_multiplier_is_neutral(config_path):
    cfg = config_mod.load(config_path(BASE))
    assert cfg.disposition.resolve(0) == (1.0, 1.0, 1.0, 1.0)
    assert not cfg.disposition.active()


@pytest.mark.parametrize(
    "body, message",
    [
        ("[disposition]\ncourage = 2.0\n", "unknown keys"),
        ("[disposition]\naggression = 0.0\n", "positive"),
        ("[disposition]\naggression = -1.5\n", "positive"),
        ("[disposition]\naggression = true\n", "number"),
        ("[disposition.overrides.pigs]\naggression = 2.0\n", "settlement index"),
        ("[disposition.overrides.0]\ncourage = 2.0\n", "unknown keys"),
        ("[disposition.overrides.0]\nopenness = 0\n", "positive"),
        # tiny worlds have 8 initial settlements in the shipped default
        ("[disposition.overrides.99]\naggression = 2.0\n", "no such initial"),
    ],
)
def test_bad_disposition_config_is_rejected_loudly(config_path, body, message):
    with pytest.raises(ConfigError, match=message):
        config_mod.load(config_path(BASE + "\n" + body))


def test_dispositions_round_trip_through_the_run_record(config_path):
    """dispositions are config, so the run row is their only provenance."""
    import json

    cfg = config_mod.load(config_path(BASE + """
[disposition.overrides.1]
industriousness = 1.5
"""))
    record = cfg.describe()
    assert record["disposition.aggression"] == 1.0
    assert record["disposition.overrides"] == [
        {
            "settlement": 1,
            "aggression": None,
            "openness": None,
            "industriousness": 1.5,
            "wanderlust": None,
        }
    ]
    json.dumps(record, default=str)  # the history sink stores exactly this


# --------------------------------------------------------------------------
# resolution and inheritance
# --------------------------------------------------------------------------


def test_overrides_land_on_the_right_settlement_and_only_it():
    cfg = disposed(tiny_config(4, 4), override(2, aggression=1.7, wanderlust=0.4))
    sim = Simulation(cfg)
    assert sim.st.aggression[2] == 1.7
    assert sim.st.wanderlust[2] == 0.4
    assert sim.st.openness[2] == 1.0
    for other in (0, 1, 3):
        assert sim.st.aggression[other] == 1.0
        assert sim.st.wanderlust[other] == 1.0


def test_daughters_inherit_their_lines_temperament():
    cfg = disposed(tiny_config(4, 4), override(0, aggression=1.7, openness=2.0))
    sim = Simulation(cfg)
    child = sim.st.add(x=1.0, y=1.0, parent=0, year=10)
    grandchild = sim.st.add(x=2.0, y=2.0, parent=child, year=20)
    for s in (child, grandchild):
        assert sim.st.aggression[s] == 1.7
        assert sim.st.openness[s] == 2.0
        assert sim.st.industriousness[s] == 1.0
    stranger = sim.st.add(x=3.0, y=3.0, parent=1, year=30)
    assert sim.st.aggression[stranger] == 1.0


def test_neutral_dispositions_change_nothing_even_on_the_active_code_path():
    """the guard flag is an optimisation, never a behaviour switch: forcing the
    per-actor exponent path with all-neutral multipliers must reproduce the
    default run bit for bit."""
    a = Simulation(tiny_config(6, 6, 6))
    b = Simulation(tiny_config(6, 6, 6))
    b._disp_active = True
    for _ in range(30):
        a.step()
        b.step()
    assert np.array_equal(a.pop.traits[: a.pop.n], b.pop.traits[: b.pop.n])
    assert np.array_equal(a.pop.settlement[: a.pop.n], b.pop.settlement[: b.pop.n])
    assert np.array_equal(a.st.wealth, b.st.wealth)
    assert a.year == b.year and a.pop.n == b.pop.n


# --------------------------------------------------------------------------
# the four touch points
# --------------------------------------------------------------------------


def _fresh_events(sim):
    sim.events = YearEvents(year=sim.year)


def test_aggression_scales_the_war_rate():
    def conquests_with(disposition: DispositionCfg) -> int:
        cfg = disposed(tiny_config(6, 6), disposition)
        cfg = replace(cfg, war=WarCfg(rate=0.02))
        sim = Simulation(cfg)
        total = 0
        for _ in range(150):
            _fresh_events(sim)
            sim._war()
            total += len(sim.events.conquests)
        return total

    calm = conquests_with(DispositionCfg())
    warlike = conquests_with(DispositionCfg(aggression=4.0))
    assert warlike > calm * 2, f"aggression did not raise the war rate: {calm} / {warlike}"


def test_one_warlike_line_raises_the_pair_rate_against_peaceable_neighbours():
    """the more aggressive of a pair sets its tempo — max, not mean — so a
    single warlike founding line fights more even in a peaceful world."""
    cfg = disposed(tiny_config(6, 6), override(0, aggression=5.0))
    cfg = replace(cfg, war=WarCfg(rate=0.01))
    sim = Simulation(cfg)
    involved = 0
    elsewhere = 0
    for _ in range(400):
        _fresh_events(sim)
        sim._war()
        for c in sim.events.conquests:
            if 0 in (c["winner"], c["loser"]):
                involved += 1
            else:
                elsewhere += 1
    assert involved > elsewhere, (
        f"settlement 0 at 5x aggression fought {involved} wars while the three "
        f"neutral pairs together fought {elsewhere}"
    )


def test_wanderlust_scales_outbound_migration():
    def migrations_with(disposition: DispositionCfg) -> int:
        sim = Simulation(disposed(tiny_config(6, 6), disposition))
        total = 0
        for _ in range(200):
            _fresh_events(sim)
            sim._migrate()
            total += sim.events.migrations
        return total

    settled = migrations_with(DispositionCfg())
    restless = migrations_with(DispositionCfg(wanderlust=4.0))
    assert restless > settled * 2, (
        f"wanderlust did not raise migration: {settled} / {restless}"
    )


def test_wanderlust_scales_colony_founding():
    def founded_first_try(wanderlust: float, seed_offset: int) -> bool:
        cfg = disposed(tiny_config(4, 4), DispositionCfg(wanderlust=wanderlust))
        cfg = replace(
            cfg,
            run=replace(cfg.run, seed=7 + seed_offset),
            settlements=replace(cfg.settlements, founding_rate=0.5),
        )
        sim = Simulation(cfg)
        # crowd settlement 0 past the founding threshold
        living = sim.pop.living()
        sim.pop.settlement[living[:70]] = 0
        _fresh_events(sim)
        sim._found()
        return len(sim.events.foundings) > 0

    # at founding_rate 0.5 a wanderlust of 2 makes founding certain; at 1.0 the
    # same seeds must miss sometimes, or the multiplier never reached the draw
    always = [founded_first_try(2.0, k) for k in range(12)]
    sometimes = [founded_first_try(1.0, k) for k in range(12)]
    assert all(always)
    assert not all(sometimes)


def test_industriousness_scales_wealth_and_trade_gain():
    cfg = disposed(tiny_config(4, 4), override(0, industriousness=2.0))
    cfg = replace(cfg, settlements=replace(cfg.settlements, trade_rate=0.0))
    sim = Simulation(cfg)
    counts = sim.settlement_counts()
    sim._economy()
    per_capita = cfg.settlements.wealth_per_capita
    assert sim.st.wealth[0] == pytest.approx(counts[0] * per_capita * 2.0)
    assert sim.st.wealth[1] == pytest.approx(counts[1] * per_capita)

    # with certain trade, the hard-working settlement profits double per deal
    trading = replace(cfg, settlements=replace(cfg.settlements, trade_rate=1.0))
    a = Simulation(trading)
    partners_of_0 = int(
        ((a._war_pairs[0] == 0) | (a._war_pairs[1] == 0)).sum()
    )
    if partners_of_0 == 0:
        pytest.skip("seed placed settlement 0 out of trading range")
    a._economy()
    gain_0 = a.st.wealth[0] - a.settlement_counts()[0] * per_capita * 2.0
    assert gain_0 == pytest.approx(cfg.settlements.trade_gain * 2.0 * partners_of_0)
    assert int(a.st.trades[0]) == partners_of_0


def test_openness_scales_foreign_contact():
    def foreign_holdings(openness: float) -> int:
        cfg = disposed(
            tiny_config(8, 8, 8, 8, foreign_contact_rate=0.05, interactions_per_agent=1.0),
            DispositionCfg(openness=openness),
        )
        sim = Simulation(cfg)
        for _ in range(30):
            _fresh_events(sim)
            sim._alive_variants = sim.alive_variants()
            sim._interact()
        return int((sim.pop.acquired[sim.pop.living()] == ACQUIRED_FOREIGN).sum())

    closed = foreign_holdings(1.0)
    open_ = foreign_holdings(3.0)
    assert open_ > closed * 1.5, (
        f"openness did not raise foreign acquisition: {closed} / {open_}"
    )


def test_openness_softens_homophily():
    """an open people at homophily 2 behaves like a tolerant one: the exponent
    is divided, so copies at half overlap rise with openness."""

    def copies_at(openness: float) -> int:
        cfg = disposed(
            tiny_config(
                8, 8, 8, 8,
                homophily=2.0,
                mutation_rate=0.0,
                inheritance_drift=0.0,
                prestige_weight=0.0,
                interactions_per_agent=1.0,
            ),
            DispositionCfg(openness=openness),
        )
        sim = Simulation(cfg)
        living = sim.pop.living()
        half = np.array([0, 0, 1, 1], dtype=np.int32)
        other = np.array([0, 0, 2, 2], dtype=np.int32)
        sim.pop.traits[living[0::2]] = half
        sim.pop.traits[living[1::2]] = other
        total = 0
        for _ in range(40):
            _fresh_events(sim)
            sim._alive_variants = sim.alive_variants()
            sim._interact()
            total += sim.events.copies
            sim.pop.traits[living[0::2]] = half
            sim.pop.traits[living[1::2]] = other
        return total

    fussy = copies_at(1.0)      # exponent 2.0 → p = 0.25 at half overlap
    tolerant = copies_at(4.0)   # exponent 0.5 → p = 0.71 at half overlap
    assert tolerant > fussy * 1.5, (
        f"openness did not soften homophily: {fussy} / {tolerant}"
    )


# --------------------------------------------------------------------------
# per-line accounting
# --------------------------------------------------------------------------


def test_line_roots_follow_parent_chains():
    from mores.stats import line_roots

    sim = Simulation(tiny_config(4, 4))
    child = sim.st.add(x=1.0, y=1.0, parent=0, year=5)
    grandchild = sim.st.add(x=2.0, y=2.0, parent=child, year=9)
    roots = line_roots(sim.st)
    assert roots[child] == 0
    assert roots[grandchild] == 0
    assert roots[1] == 1


def test_line_activity_aggregates_wars_and_trades_by_founding_line():
    from mores.stats import line_activity

    cfg = disposed(tiny_config(4, 4), override(0, aggression=3.0))
    sim = Simulation(cfg)
    child = sim.st.add(x=1.0, y=1.0, parent=0, year=5)
    # move some people in so the daughter is a real settlement
    living = sim.pop.living()
    sim.pop.settlement[living[:10]] = child

    sim.st.wars[0] = 4
    sim.st.wars[child] = 2
    sim.st.trades[child] = 5
    sim.st.victories[0] = 3

    lines = {s.line: s for s in line_activity(sim)}
    assert lines[0].wars == 6
    assert lines[0].trades == 5
    assert lines[0].victories == 3
    assert lines[0].settlements == 2
    assert lines[0].aggression == 3.0
    assert lines[1].wars == 0
    assert lines[1].aggression == 1.0


def test_format_lines_reports_every_line():
    from mores.stats import format_lines, line_activity

    sim = Simulation(tiny_config(4, 4))
    text = format_lines(line_activity(sim))
    assert "disposition" in text
    assert len(text.splitlines()) == 1 + 4
