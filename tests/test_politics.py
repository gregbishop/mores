"""phase 6 — marriage alliances and secession.

engine-level politics on the disposition plumbing. alliances are settlement
state (one ally, term-limited, symmetric); secession is a sustained-discontent
fuse on the trait matrix. tested at the mechanism, like every other knob.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from mores import config as config_mod
from mores.config import AllianceCfg, ConfigError, SecessionCfg, WarCfg
from mores.engine import (
    ACQUIRED_FOUNDING,
    ACQUIRED_MIGRATION,
    Simulation,
    YearEvents,
)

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


def politicized(cfg, alliance: AllianceCfg | None = None, secession: SecessionCfg | None = None):
    if alliance is not None:
        cfg = replace(cfg, alliance=alliance)
    if secession is not None:
        cfg = replace(cfg, secession=secession)
    cfg.validate()
    return cfg


def _fresh_events(sim):
    sim.events = YearEvents(year=sim.year)


# --------------------------------------------------------------------------
# config
# --------------------------------------------------------------------------


def test_political_sections_load_and_default_off(config_path):
    cfg = config_mod.load(config_path(BASE))
    assert cfg.alliance.rate == 0.0
    assert cfg.secession.rate == 0.0
    enabled = config_mod.load(config_path(BASE + """
[alliance]
rate = 0.02

[secession]
rate = 0.5
"""))
    assert enabled.alliance.rate == 0.02
    assert enabled.secession.rate == 0.5


def test_shipped_config_enables_the_political_layer():
    cfg = config_mod.load("config/mores.toml")
    assert cfg.alliance.rate > 0.0
    assert cfg.secession.rate > 0.0


@pytest.mark.parametrize(
    "body, message",
    [
        ("[alliance]\nrate = 1.5\n", "alliance"),
        ("[alliance]\nyears = 0\n", "years"),
        ("[alliance]\nwar_suppression = -0.1\n", "war_suppression"),
        ("[secession]\ncohesion_threshold = 2.0\n", "cohesion_threshold"),
        ("[secession]\nmin_faction = 1\n", "min_faction"),
        ("[secession]\nyears = 0\n", "years"),
    ],
)
def test_bad_political_config_is_rejected_loudly(config_path, body, message):
    with pytest.raises(ConfigError, match=message):
        config_mod.load(config_path(BASE + "\n" + body))


# --------------------------------------------------------------------------
# alliances
# --------------------------------------------------------------------------


def test_marriage_seals_a_symmetric_term_limited_alliance():
    cfg = politicized(tiny_config(4, 4), alliance=AllianceCfg(rate=1.0, years=50))
    sim = Simulation(cfg)
    _fresh_events(sim)
    sim._ally()
    assert sim.events.alliances, "rate 1.0 with neighbouring pairs formed no alliance"
    for alliance in sim.events.alliances:
        a, b = alliance["a"], alliance["b"]
        assert sim.st.ally[a] == b and sim.st.ally[b] == a
        assert sim.st.allied_until[a] == sim.year + 50
        # the marriage moved one spouse across the pair, customs and all
        mover = alliance["moved"]
        assert mover in alliance["spouses"]
        assert sim.pop.settlement[mover] in (a, b)
        assert (sim.pop.acquired[mover] == ACQUIRED_MIGRATION).all()
    # one pact at a time, and every pointer is mutual
    allied = np.flatnonzero(sim.st.ally[: sim.st.n] >= 0)
    for s in allied.tolist():
        assert sim.st.ally[sim.st.ally[s]] == s


def test_a_settlement_already_allied_does_not_marry_again():
    cfg = politicized(tiny_config(4, 4), alliance=AllianceCfg(rate=1.0))
    sim = Simulation(cfg)
    _fresh_events(sim)
    sim._ally()
    first = {(a["a"], a["b"]) for a in sim.events.alliances}
    _fresh_events(sim)
    sim._ally()
    for alliance in sim.events.alliances:
        a, b = alliance["a"], alliance["b"]
        assert not any(a in pair or b in pair for pair in first), (
            "an already-allied settlement married into a second pact"
        )


def test_allied_pairs_do_not_fight_while_the_pact_holds():
    cfg = politicized(
        tiny_config(4, 4), alliance=AllianceCfg(rate=1.0, war_suppression=0.0)
    )
    cfg = replace(cfg, war=WarCfg(rate=0.05))
    sim = Simulation(cfg)
    _fresh_events(sim)
    sim._ally()
    assert sim.events.alliances
    fought = 0
    for _ in range(300):
        # a pact can be broken mid-test by a third party's conquest, so the
        # violation to look for is a war between CURRENTLY allied settlements
        held = {
            frozenset((s, int(sim.st.ally[s])))
            for s in np.flatnonzero(sim.st.ally[: sim.st.n] >= 0).tolist()
        }
        _fresh_events(sim)
        sim._war()
        for c in sim.events.conquests:
            fought += 1
            assert frozenset((c["winner"], c["loser"])) not in held, (
                "an allied pair fought while the pact held, at suppression 0"
            )
    assert fought, "no wars at all — the suppression test saw no contrast"


def test_an_alliance_lapses_when_its_term_runs_out():
    cfg = politicized(tiny_config(4, 4), alliance=AllianceCfg(rate=1.0, years=5))
    sim = Simulation(cfg)
    _fresh_events(sim)
    sim._ally()
    pair = sim.events.alliances[0]
    a, b = pair["a"], pair["b"]
    sim.year += 5
    _fresh_events(sim)
    sim._expire_alliances()
    assert sim.st.ally[a] == -1 and sim.st.ally[b] == -1
    ends = [e for e in sim.events.alliance_ends if {e["a"], e["b"]} == {a, b}]
    assert ends and ends[0]["reason"] == "lapsed"
    assert ends[0]["years_held"] == 5


def test_conquest_breaks_the_losers_alliance():
    cfg = politicized(tiny_config(4, 4), alliance=AllianceCfg(rate=1.0))
    sim = Simulation(cfg)
    _fresh_events(sim)
    sim._ally()
    pair = sim.events.alliances[0]
    loser, friend = pair["a"], pair["b"]
    attacker = next(
        s for s in sim.st.living().tolist() if s not in (loser, friend)
    )
    _fresh_events(sim)
    sim._resolve_conquest(attacker, loser)
    assert sim.st.ally[loser] == -1 and sim.st.ally[friend] == -1
    ends = [e for e in sim.events.alliance_ends if e["reason"] == "conquest"]
    assert ends and {ends[0]["a"], ends[0]["b"]} == {loser, friend}


def test_contact_pull_leans_an_allys_foreign_contact_toward_the_ally():
    """with pull 1.0 every foreign contact of the allied settlement reaches its
    ally, so a distinctive value held only elsewhere can never arrive."""

    def stray_values(pull: float) -> int:
        cfg = politicized(
            tiny_config(
                3, 3, 3, 3,
                foreign_contact_rate=0.3,
                interactions_per_agent=1.0,
                mutation_rate=0.0,
                inheritance_drift=0.0,
                prestige_weight=0.0,
            ),
            alliance=AllianceCfg(rate=1.0, contact_pull=pull),
        )
        # everyone in range of everyone, so every settlement has neighbours
        cfg = replace(cfg, world=replace(cfg.world, interaction_radius=64.0))
        sim = Simulation(cfg)
        table, contact_count = sim._contact
        home = next(
            s for s in sim.st.living().tolist() if contact_count[s] >= 2
        )
        friend, stranger = int(table[home, 0]), int(table[home, 1])
        sim.st.ally[home] = friend
        sim.st.ally[friend] = home

        living = sim.pop.living()
        homes = sim.pop.settlement[living]
        ours = np.array([0, 0, 0, 0], dtype=np.int32)
        friendly = np.array([1, 1, 0, 0], dtype=np.int32)
        strange = np.array([0, 0, 2, 2], dtype=np.int32)
        strays = 0
        for _ in range(25):
            sim.pop.traits[living] = ours
            sim.pop.traits[living[homes == friend]] = friendly
            sim.pop.traits[living[homes == stranger]] = strange
            _fresh_events(sim)
            sim._alive_variants = sim.alive_variants()
            sim._interact()
            local = living[homes == home]
            strays += int((sim.pop.traits[local][:, 2:] == 2).sum())
        return strays

    assert stray_values(1.0) == 0, "full pull still let a stranger's custom in"
    assert stray_values(0.0) > 0, "no pull should leave contact free to stray"


# --------------------------------------------------------------------------
# secession
# --------------------------------------------------------------------------


def _plant_faction(sim, settlement: int, size: int) -> np.ndarray:
    """give `size` members of one settlement a culture fully unlike the rest.

    every OTHER settlement is made perfectly cohesive, so the fuse can only
    burn in the one under test.
    """
    living = sim.pop.living()
    majority = np.zeros(sim.schema.n, dtype=np.int32)
    deviant = np.ones(sim.schema.n, dtype=np.int32)
    sim.pop.traits[living] = majority
    members = living[sim.pop.settlement[living] == settlement]
    faction = members[:size]
    sim.pop.traits[faction] = deviant
    # these are established settlements losing cohesion, not a random world
    # still converging — arm the fuse
    sim.st.was_cohesive[: sim.st.n] = True
    return faction


def secession_config(**kwargs):
    defaults = dict(
        rate=1.0, cohesion_threshold=0.9, years=3, min_faction=8, civil_war_chance=0.0
    )
    defaults.update(kwargs)
    return SecessionCfg(**defaults)


def test_sustained_discontent_lets_a_coherent_faction_secede():
    cfg = politicized(tiny_config(4, 4, 4, 4), secession=secession_config())
    sim = Simulation(cfg)
    faction = _plant_faction(sim, 0, 10)
    for expected in (1, 2):
        _fresh_events(sim)
        sim._secede()
        assert sim.st.discontent[0] == expected
        assert not sim.events.secessions, "the fuse fired before `years` ran"
    _fresh_events(sim)
    sim._secede()
    assert sim.events.secessions, "sustained discontent never seceded"
    event = sim.events.secessions[0]
    child = event["settlement"]
    assert event["origin"] == 0 and event["civil_war"] is False
    assert sim.st.parent[child] == 0
    assert (sim.pop.settlement[faction] == child).all()
    assert (sim.pop.acquired[faction] == ACQUIRED_FOUNDING).all()
    assert event["party"] == faction.size
    assert sim.st.discontent[0] == 0


def test_a_settlement_that_was_never_cohesive_cannot_secede():
    """a freshly random world converging is not discontent: the fuse only arms
    once a settlement has been cohesive at least once."""
    cfg = politicized(tiny_config(4, 4, 4, 4), secession=secession_config())
    sim = Simulation(cfg)
    faction = _plant_faction(sim, 0, 10)
    sim.st.was_cohesive[: sim.st.n] = False
    for _ in range(6):
        _fresh_events(sim)
        sim._secede()
    assert sim.st.discontent[0] == 0
    assert not sim.events.secessions
    # once cohesion is reached even briefly, the fuse arms
    sim.pop.traits[faction] = np.zeros(sim.schema.n, dtype=np.int32)
    _fresh_events(sim)
    sim._secede()
    assert sim.st.was_cohesive[0]
    sim.pop.traits[faction] = np.ones(sim.schema.n, dtype=np.int32)
    _fresh_events(sim)
    sim._secede()
    assert sim.st.discontent[0] == 1


def test_recovered_cohesion_resets_the_fuse():
    cfg = politicized(tiny_config(4, 4, 4, 4), secession=secession_config())
    sim = Simulation(cfg)
    faction = _plant_faction(sim, 0, 10)
    _fresh_events(sim)
    sim._secede()
    assert sim.st.discontent[0] == 1
    # the deviants convert back — cohesion recovers, the clock resets
    sim.pop.traits[faction] = np.zeros(sim.schema.n, dtype=np.int32)
    _fresh_events(sim)
    sim._secede()
    assert sim.st.discontent[0] == 0
    assert not sim.events.secessions


def test_a_faction_below_the_floor_cannot_take_the_settlement_with_it():
    cfg = politicized(
        tiny_config(4, 4, 4, 4), secession=secession_config(min_faction=12)
    )
    sim = Simulation(cfg)
    _plant_faction(sim, 0, 10)  # a faction of 10 against a floor of 12
    for _ in range(6):
        _fresh_events(sim)
        sim._secede()
    assert not sim.events.secessions


def test_civil_war_kills_on_both_sides_before_the_faction_leaves():
    cfg = politicized(
        tiny_config(4, 4, 4, 4), secession=secession_config(civil_war_chance=1.0)
    )
    sim = Simulation(cfg)
    faction = _plant_faction(sim, 0, 10)
    for _ in range(3):
        _fresh_events(sim)
        sim._secede()
    assert sim.events.secessions
    event = sim.events.secessions[0]
    assert event["civil_war"] is True
    # 12% of a faction of 10 and of 15 loyalists is one dead on each side
    assert event["killed"] == 2
    assert sim.events.deaths == 2
    survivors = faction[sim.pop.alive[faction]]
    assert event["party"] == survivors.size
    assert (sim.pop.settlement[survivors] == event["settlement"]).all()


# --------------------------------------------------------------------------
# room to secede: the settlement cap bounds the living, not the ever-created
# --------------------------------------------------------------------------


def test_settlement_slots_grow_past_the_initial_capacity():
    sim = Simulation(tiny_config(4, 4))
    initial = sim.st.capacity
    for k in range(initial + 5):
        sim.st.add(x=float(k % 30), y=float(k // 30), parent=0, year=k)
    assert sim.st.n == 4 + initial + 5
    assert sim.st.capacity > initial
    # the grown slots carry correct defaults and inheritance
    assert sim.st.ally[sim.st.n - 1] == -1
    assert sim.st.aggression[sim.st.n - 1] == 1.0


def test_max_settlements_bounds_the_living_not_the_dead():
    """a world that has churned through many settlements must still found new
    ones — the old fixed-slot cap silently froze all founding (and secession)
    once the run had created max_settlements EVER."""
    cfg = tiny_config(4, 4)
    sim = Simulation(cfg)
    # bury a pile of dead settlements: more corpses than the whole cap
    for k in range(cfg.settlements.max_settlements + 3):
        s = sim.st.add(x=1.0, y=1.0, parent=0, year=1)
        sim.st.alive[s] = False
    living = sim.pop.living()
    sim.pop.settlement[living[:70]] = 0  # crowd settlement 0 past the threshold
    sim.cfg = replace(cfg, settlements=replace(cfg.settlements, founding_rate=1.0))
    _fresh_events(sim)
    sim._found()
    assert sim.events.foundings, "a churned world stopped founding forever"


# --------------------------------------------------------------------------
# the zero-rate stream guarantee
# --------------------------------------------------------------------------


def test_disabled_politics_consume_no_randomness():
    """a stored config from before this phase has no [alliance] or [secession]
    section; its replay must not spend a single extra rng draw."""
    sim = Simulation(tiny_config(4, 4))
    state = repr(sim.rng.bit_generator.state)
    _fresh_events(sim)
    sim._ally()
    sim._secede()
    sim._expire_alliances()
    assert repr(sim.rng.bit_generator.state) == state
    assert not sim.events.alliances and not sim.events.secessions


# --------------------------------------------------------------------------
# narrative
# --------------------------------------------------------------------------


def test_political_events_reach_the_narrative_layer():
    from mores.narrative import (
        ALLIANCE_BROKEN,
        CIVIL_WAR,
        MARRIAGE_ALLIANCE,
        SETTLEMENT_SECEDED,
        NarrativeTracker,
    )

    cfg = politicized(
        tiny_config(4, 4),
        alliance=AllianceCfg(rate=1.0),
        secession=secession_config(),
    )
    sim = Simulation(cfg)
    tracker = NarrativeTracker(cfg)
    tracker.initial(sim)
    _fresh_events(sim)
    sim.year += 1
    sim.events.year = sim.year
    sim._ally()
    pair = sim.events.alliances[0]
    sim.events.alliance_ends.append(
        {"year": sim.year, "a": pair["a"], "b": pair["b"], "reason": "conquest", "years_held": 12}
    )
    sim.events.secessions.append(
        {"year": sim.year, "settlement": 3, "origin": 0, "party": 9, "civil_war": False, "killed": 0}
    )
    sim.events.secessions.append(
        {"year": sim.year, "settlement": 2, "origin": 1, "party": 8, "civil_war": True, "killed": 3}
    )
    events = tracker.observe(sim, sim.events)
    types = [e.type for e in events]
    assert MARRIAGE_ALLIANCE in types
    assert ALLIANCE_BROKEN in types
    assert SETTLEMENT_SECEDED in types
    assert CIVIL_WAR in types
    for event in events:
        assert event.causes, f"{event.type} left the cause distribution empty"


def test_political_sentences_read_as_sentences():
    from mores.narrative import NarrativeEvent, narrate
    from mores import narrative as n

    marriage = narrate(NarrativeEvent(
        year=100, type=n.MARRIAGE_ALLIANCE, settlement=1, other=2,
        detail={"spouses": [10, 20], "moved": 20, "until": 150},
    ))
    assert "alliance by marriage" in marriage

    broken = narrate(NarrativeEvent(
        year=130, type=n.ALLIANCE_BROKEN, settlement=1, other=2,
        detail={"reason": "conquest", "years_held": 30},
    ))
    assert "broken by conquest" in broken

    lapsed = narrate(NarrativeEvent(
        year=150, type=n.ALLIANCE_BROKEN, settlement=1, other=2,
        detail={"reason": "lapsed", "years_held": 50},
    ))
    assert "lapsed" in lapsed

    seceded = narrate(NarrativeEvent(
        year=200, type=n.SETTLEMENT_SECEDED, settlement=9, other=4,
        detail={"party": 17, "killed": 0, "civil_war": False},
    ))
    assert "walked out" in seceded and "settlement 9" in seceded

    civil = narrate(NarrativeEvent(
        year=210, type=n.CIVIL_WAR, settlement=9, other=4,
        detail={"party": 14, "killed": 6, "civil_war": True},
    ))
    assert "turned on itself" in civil and "killing 6" in civil
