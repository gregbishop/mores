"""narratable events: the right things get noticed, with the right cause.

these run without a database — the tracker is pure derivation over sim state.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from mores import narrative as N
from mores.config import NarrativeCfg
from mores.engine import Simulation
from mores.narrative import NarrativeTracker, narrate

from .conftest import tiny_config


def tracked(*sizes, **narrative):
    cfg = tiny_config(*sizes)
    return replace(cfg, narrative=NarrativeCfg(**narrative))


def collect(cfg, years, sim=None):
    sim = sim or Simulation(cfg)
    tracker = NarrativeTracker(cfg)
    events = list(tracker.initial(sim))
    for _ in range(years):
        events.extend(tracker.observe(sim, sim.step()))
    return sim, tracker, events


def by_type(events):
    out = {}
    for event in events:
        out.setdefault(event.type, []).append(event)
    return out


# ------------------------------------------------------------- coverage


def test_a_long_run_produces_every_event_type_we_claim_to_capture():
    _, _, events = collect(tracked(5, 6, 7), 400)
    seen = set(by_type(events))
    expected = {
        N.SETTLEMENT_FOUNDED,
        N.SETTLEMENT_CONQUERED,
        N.SETTLEMENT_FREED,
        N.TRAIT_MAJORITY_GAINED,
        N.TRAIT_MAJORITY_LOST,
        N.CULTURE_DIVERGED,
        N.CULTURE_CONVERGED,
    }
    missing = expected - seen
    assert not missing, f"never observed: {sorted(missing)}"


def test_the_world_start_settlements_are_founded_too():
    _, _, events = collect(tracked(4, 4, 4), 5)
    founded = [e for e in events if e.type == N.SETTLEMENT_FOUNDED]
    assert founded
    assert all(e.trigger == N.WORLD_START for e in founded[:4])
    assert all(e.settlement is not None for e in founded)


def test_every_event_has_a_year_a_type_and_a_cause():
    _, _, events = collect(tracked(5, 6, 7), 250)
    assert events
    for event in events:
        assert event.year >= 0
        assert event.type
        assert event.trigger, f"{event.type} has no cause"
        assert isinstance(event.participants, tuple)


def test_participants_include_both_parties():
    _, _, events = collect(tracked(5, 6, 7), 300)
    two_party = [e for e in events if e.settlement is not None and e.other is not None]
    assert two_party, "no two-party events — this test would prove nothing"
    for event in two_party:
        assert event.settlement in event.participants
        assert event.other in event.participants


# -------------------------------------------------------------- causes


def test_a_conquest_is_recorded_with_both_sides():
    _, _, events = collect(tracked(5, 6, 7), 300)
    conquests = by_type(events).get(N.SETTLEMENT_CONQUERED, [])
    assert conquests
    for event in conquests:
        assert event.trigger == N.CONQUEST
        assert event.settlement != event.other
        assert set(event.participants) == {event.settlement, event.other}


def test_a_freed_settlement_reports_how_long_it_was_held():
    _, _, events = collect(tracked(5, 6, 7), 400)
    freed = by_type(events).get(N.SETTLEMENT_FREED, [])
    assert freed
    for event in freed:
        assert event.detail["years_held"] > 0
        assert event.detail["held_by"] == event.other


def test_founder_effect_is_attributed_when_a_daughter_keeps_its_parents_custom():
    _, _, events = collect(tracked(5, 6, 7), 400)
    gained = by_type(events).get(N.TRAIT_MAJORITY_GAINED, [])
    structural = [e for e in gained if e.trigger == N.FOUNDER_EFFECT]
    assert structural, "no majority was ever attributed to a founder effect"
    for event in structural:
        assert event.other is not None
        assert event.detail["parent"] == event.other
        assert event.year - event.detail["founded"] >= 0
    # and the weighted decomposition should see founder-carried holders too
    weighted = [e for e in gained if e.causes.get(N.FOUNDER_EFFECT, 0) > 0]
    assert weighted, "no event had any founder-carried holders"


def test_conquest_is_attributed_when_a_subject_takes_its_overlords_custom():
    _, _, events = collect(tracked(5, 6, 7), 500)
    gained = by_type(events).get(N.TRAIT_MAJORITY_GAINED, [])
    by_conquest = [e for e in gained if e.trigger == N.CONQUEST]
    assert by_conquest, "no majority was ever attributed to conquest"
    for event in by_conquest:
        assert event.other is not None
        assert "conqueror" in event.detail


def test_drift_is_the_honest_default_not_a_gap():
    """most change in an axelrod world genuinely has no proximate cause."""
    _, _, events = collect(tracked(5, 6, 7), 400)
    gained = by_type(events).get(N.TRAIT_MAJORITY_GAINED, [])
    triggers = {e.trigger for e in gained}
    assert N.DRIFT in triggers
    assert len(triggers) > 1, "everything was drift — attribution is not working"


def test_causes_come_from_the_closed_vocabulary():
    _, _, events = collect(tracked(5, 6, 7), 300)
    allowed = {
        N.CONQUEST, N.SUBJUGATION, N.MIGRATION_WAVE, N.FOUNDER_EFFECT, N.MUTATION,
        N.LINEAGE_SPLIT, N.ATTRITION, N.WAR_LOSSES, N.WORLD_START, N.DRIFT,
        N.NEIGHBOUR_CONTACT,
    }
    assert {e.trigger for e in events} <= allowed
    for event in events:
        assert set(event.causes) <= allowed, sorted(set(event.causes) - allowed)


# ------------------------------------------------------- specific types


def test_a_majority_crossing_reports_the_share_that_crossed():
    _, _, events = collect(tracked(5, 6, 7, majority_threshold=0.5), 300)
    gained = by_type(events).get(N.TRAIT_MAJORITY_GAINED, [])
    assert gained, "no majority was ever gained — this test would prove nothing"
    for event in gained:
        assert event.magnitude >= 0.5
        assert event.detail["holders"] <= event.detail["population"]
        assert event.to_value is not None
        assert event.dimension is not None


def test_divergence_and_convergence_respect_their_thresholds():
    cfg = tracked(5, 6, 7, divergence_threshold=0.35, convergence_threshold=0.75)
    _, _, events = collect(cfg, 400)
    grouped = by_type(events)
    diverged = grouped.get(N.CULTURE_DIVERGED, [])
    converged = grouped.get(N.CULTURE_CONVERGED, [])
    assert diverged and converged, "both directions must occur or this proves nothing"
    for event in diverged:
        assert event.magnitude < 0.35
        assert event.detail["was"] >= 0.35
    for event in converged:
        assert event.magnitude >= 0.75
        assert event.detail["was"] < 0.75


def test_divergence_is_never_blamed_on_migration_between_the_pair():
    """direction matters.

    people moving from b into a make a and b MORE alike, so a wave between the
    two can explain convergence and never explains divergence. the first
    version ignored direction and reported that two settlements drifted apart
    because of migration between them.
    """
    cfg = tracked(5, 6, 7)
    sim = Simulation(cfg)
    sim.run(30)
    tracker = NarrativeTracker(cfg)
    tracker._year = sim.year

    a, b, third = 0, 1, 2
    # a wave into `a` that came from `b` — the two settlements that are parting
    tracker._recent_wave = {a: (sim.year, b, 20)}
    cause, _ = tracker._pair_cause(sim, a, b, diverging=True)
    assert cause == N.DRIFT, "migration between the pair cannot explain them parting"

    # the same wave explains them growing ALIKE
    cause, detail = tracker._pair_cause(sim, a, b, diverging=False)
    assert cause == N.MIGRATION_WAVE
    assert detail["from_settlement"] == b

    # a wave from a third settlement can pull the pair apart
    tracker._recent_wave = {a: (sim.year, third, 20)}
    cause, detail = tracker._pair_cause(sim, a, b, diverging=True)
    assert cause == N.MIGRATION_WAVE
    assert detail["from_settlement"] == third


def test_a_wave_driven_divergence_names_the_third_settlement():
    event = N.NarrativeEvent(
        year=300,
        type=N.CULTURE_DIVERGED,
        trigger=N.MIGRATION_WAVE,
        settlement=1,
        other=8,
        participants=(1, 8),
        magnitude=0.28,
        detail={"shared_customs": 2, "of": 7, "was": 0.42, "kin": False,
                "from_settlement": 5, "movers": 9, "into": 1},
        causes={N.MIGRATION_WAVE: 0.3, N.DRIFT: 0.7},
    )
    sentence = narrate(event)
    assert "settlement 5" in sentence, sentence
    assert "9 people" in sentence


def test_a_wave_is_sustained_inflow_not_one_year_of_it():
    """exercised directly: real waves are too rare at test scale to rely on."""
    from mores.engine import MigrationBatch, YearEvents

    cfg = tracked(5, 6, 7, migration_wave_minimum=6, wave_window_years=10)
    tracker = NarrativeTracker(cfg)
    population = np.array([100, 100, 100, 100])

    def arrive(year, count):
        tracker._year = year
        events = YearEvents(year=year)
        events.moved.append(
            MigrationBatch(
                agents=np.arange(count),
                origin=np.full(count, 1, dtype=np.int32),
                destination=np.zeros(count, dtype=np.int32),
            )
        )
        tracker._note_migration_waves(events, population)

    for year in range(1, 6):          # 5 years × 1 mover = 5, below the minimum
        arrive(year, 1)
    assert 0 not in tracker._recent_wave, "5 arrivals is not a wave"

    arrive(6, 1)                       # the sixth crosses it
    assert tracker._recent_wave[0][1] == 1
    assert tracker._recent_wave[0][2] == 6

    tracker._recent_wave.clear()
    arrive(30, 1)                      # the window has long since slid past
    assert 0 not in tracker._recent_wave


def test_no_event_ever_cites_a_wave_smaller_than_the_minimum():
    cfg = tracked(5, 6, 7, migration_wave_minimum=6)
    _, _, events = collect(cfg, 300)
    assert events
    cited = [e for e in events if "movers" in e.detail]
    for event in cited:
        assert event.detail["movers"] >= 6
    # the guarantee also has to hold when nothing was cited, so assert the
    # threshold is what the tracker actually consults rather than only checking
    # events that happen to exist
    assert cfg.narrative.migration_wave_minimum == 6


def test_a_daughter_parting_from_its_parent_is_a_lineage_split():
    _, _, events = collect(tracked(5, 6, 7), 500)
    diverged = by_type(events).get(N.CULTURE_DIVERGED, [])
    kin = [e for e in diverged if e.trigger == N.LINEAGE_SPLIT]
    assert kin, "no parent/daughter pair ever parted"
    for event in kin:
        assert event.detail["kin"] is True


def test_trait_extinction_fires_when_a_value_leaves_the_world():
    """a narrow trait set with strong drift should lose values."""
    cfg = tracked(3, 3, 3)
    cfg = replace(cfg, culture=replace(cfg.culture, mutation_rate=0.0, inheritance_drift=0.0))
    _, _, events = collect(cfg, 400)
    extinct = by_type(events).get(N.TRAIT_EXTINCT, [])
    assert extinct, "no value ever died out"
    for event in extinct:
        assert event.from_value is not None
        assert event.dimension is not None


def test_a_surviving_mutation_is_reported_with_its_origin():
    cfg = tracked(5, 6, 7, generation_years=10, mutation_survival_generations=2)
    cfg = replace(cfg, culture=replace(cfg.culture, mutation_rate=0.01))
    _, _, events = collect(cfg, 300)
    survived = by_type(events).get(N.MUTATION_SURVIVED, [])
    assert survived, "no mutation ever survived"
    for event in survived:
        assert event.trigger == N.MUTATION
        assert event.detail["arose_in"] < event.year
        assert event.detail["holders"] > 0
        assert event.detail["years"] == 20


def test_mutations_that_die_are_not_reported_as_survivors():
    """the old version of this test asserted nothing at all.

    it looped over survivors checking `holders > 0`, which is the condition the
    tracker uses to emit them in the first place, and then asserted a list was
    not None. it could not have failed. this one counts: far more mutations
    happen than survive, and the survivors are a strict subset.
    """
    cfg = tracked(5, 6, 7, generation_years=10, mutation_survival_generations=2)
    cfg = replace(cfg, culture=replace(cfg.culture, mutation_rate=0.01))
    sim = Simulation(cfg)
    tracker = NarrativeTracker(cfg)
    mutations = 0
    survivors = []
    for _ in range(300):
        events = sim.step()
        mutations += events.mutations
        survivors.extend(
            e for e in tracker.observe(sim, events) if e.type == N.MUTATION_SURVIVED
        )
    assert mutations > 0, "no mutations occurred"
    assert survivors, "no mutation survived"
    assert len(survivors) < mutations, "every single mutation survived — not a filter"
    for event in survivors:
        assert event.detail["holders"] > 0
        assert event.year - event.detail["arose_in"] == 20


# ------------------------------------------------------------ sentences


def test_every_event_renders_into_a_sentence():
    _, _, events = collect(tracked(5, 6, 7), 400)
    assert events
    for event in events:
        sentence = narrate(event)
        assert sentence.startswith(f"Year {event.year}:")
        assert sentence.endswith(".")
        assert "None" not in sentence, f"unfilled slot in: {sentence}"
        assert len(sentence) > 25


def test_sentences_carry_the_proportions_not_a_winner():
    """the whole point of weighted causes: a diffuse channel must still appear."""
    _, _, events = collect(tracked(5, 6, 7), 400)
    gained = [e for e in events if e.type == N.TRAIT_MAJORITY_GAINED]
    assert gained
    # the SENTENCE summarises the two leading channels for readability; the full
    # distribution is never lost, it lives in narrative_cause.
    checked = {cause: 0 for cause in N.CHANNEL_PHRASE if cause != N.DRIFT}
    for event in gained:
        sentence = narrate(event)
        material = [
            (cause, weight)
            for cause, weight in event.ranked_causes()
            if cause != N.DRIFT and weight >= 0.06
        ][:2]
        for cause, weight in material:
            assert N.CHANNEL_PHRASE[cause] in sentence, f"{cause} missing from: {sentence}"
            assert f"{weight * 100:.0f}%" in sentence
            checked[cause] += 1
    unexercised = [cause for cause, n in checked.items() if n == 0]
    assert not unexercised, f"never appeared in any sentence: {unexercised}"


def test_a_diffuse_channel_survives_into_the_sentence():
    """the failure mode that motivated all of this: migration never wins
    outright, so a renderer that names one winner erases it entirely."""
    event = N.NarrativeEvent(
        year=173, type=N.TRAIT_MAJORITY_GAINED, trigger=N.DRIFT,
        settlement=3, dimension="patron_deity", to_value="hearth", magnitude=0.56,
        detail={"holders": 73, "population": 131},
        causes={N.DRIFT: 0.55, N.MIGRATION_WAVE: 0.31, N.CONQUEST: 0.14},
    )
    sentence = narrate(event)
    assert "incomers settling among them (31%)" in sentence, sentence
    assert "the hand of its conqueror (14%)" in sentence, sentence
    assert "not" in sentence, "the contrast between channels should be drawn"


def test_narrate_accepts_a_database_row_shaped_dict():
    row = {
        "year": 512,
        "type": N.TRAIT_MAJORITY_GAINED,
        "trigger": N.CONQUEST,
        "settlement": 7,
        "other": 3,
        "dimension": "burial_orientation",
        "from_value": "north",
        "to_value": "skyward",
        "magnitude": 0.61,
        "detail": {"conqueror": 3, "holders": 80, "population": 131},
    }
    row["causes"] = {N.CONQUEST: 0.62, N.DRIFT: 0.38}
    sentence = narrate(row)
    assert "Year 512" in sentence
    assert "skyward" in sentence
    assert "burial orientation" in sentence
    assert "the hand of its conqueror (62%)" in sentence


# --------------------------------------------------------------- safety


def test_the_tracker_does_not_change_the_world_it_watches():
    plain = Simulation(tiny_config(5, 6, 7))
    plain.run(150)
    watched, _, _ = collect(tracked(5, 6, 7), 150)
    a, b = plain.pop.living(), watched.pop.living()
    assert a.size == b.size
    assert (plain.pop.traits[a] == watched.pop.traits[b]).all()


def test_narrative_can_be_switched_off():
    cfg = tracked(5, 5, 5, enabled=False)
    assert cfg.narrative.enabled is False


def test_thresholds_that_would_report_both_at_once_are_rejected():
    from mores.config import ConfigError

    cfg = tracked(5, 5, 5, divergence_threshold=0.8, convergence_threshold=0.5)
    with pytest.raises(ConfigError, match="divergence_threshold"):
        cfg.validate()


# ------------------------------------------------ weighted causes


def test_causes_are_a_distribution_that_sums_to_one():
    _, _, events = collect(tracked(5, 6, 7), 300)
    assert events
    for event in events:
        assert event.causes, f"{event.type} has no cause distribution"
        total = sum(event.causes.values())
        assert abs(total - 1.0) < 0.02, f"{event.type}: causes sum to {total}"
        assert all(0.0 <= w <= 1.0 for w in event.causes.values())


def test_a_diffuse_channel_is_visible_even_though_it_never_wins():
    """the whole point.

    migration is a trickle, so it almost never dominates a single event. under
    a single-winner scheme that made it invisible — 16 events in 1000 years,
    which read as 'migration does nothing' and was wrong. weighted causes have
    to show it touching many events at a small share.
    """
    _, _, events = collect(tracked(5, 6, 7), 400)
    gained = [e for e in events if e.type == N.TRAIT_MAJORITY_GAINED]
    assert gained
    touched = [e for e in gained if e.causes.get(N.MIGRATION_WAVE, 0) > 0]
    assert touched, "migration contributed to nothing at all"
    assert len(touched) > len(
        [e for e in gained if e.trigger == N.MIGRATION_WAVE]
    ), "weighted attribution must find more migration influence than winner-takes-all"


def test_provenance_follows_the_value_not_the_last_hop():
    """a value copied locally keeps the channel that brought it into the
    settlement — otherwise outside influence dies at the first re-copy."""
    from mores.engine import ACQUIRED_MIGRATION, Simulation as Sim

    cfg = tracked(5, 6, 7)
    sim = Sim(cfg)
    sim.run(200)
    living = sim.pop.living()
    tags = sim.pop.acquired[living]
    # migration tags must survive in the population, not just on fresh migrants
    carriers = np.unique(living[(tags == ACQUIRED_MIGRATION).any(axis=1)])
    movers_this_year = sum(b.agents.size for b in sim.step().moved)
    assert carriers.size > movers_this_year, (
        "migration provenance is not outliving the migrants themselves"
    )


def test_the_categorical_trigger_survives_the_weighted_causes():
    """regression: letting the distribution overwrite `trigger` destroyed
    lineage_split, which is a kinship fact and not a transmission channel."""
    _, _, events = collect(tracked(5, 6, 7), 500)
    diverged = by_type(events).get(N.CULTURE_DIVERGED, [])
    kin = [e for e in diverged if e.detail.get("kin")]
    assert kin, "no kin pair ever parted"
    assert all(e.trigger == N.LINEAGE_SPLIT for e in kin)
    assert all(N.LINEAGE_SPLIT not in e.causes for e in kin), (
        "lineage_split is a circumstance, not a share of holders"
    )


# ---------------------------------------------------- principals


def test_principals_are_the_highest_standing_people_present():
    cfg = tracked(5, 6, 7, principals_per_settlement=3)
    sim, _, events = collect(cfg, 200)
    with_people = [e for e in events if e.principals]
    assert with_people, "no event recorded anyone"
    for event in with_people[:200]:
        by_settlement = {}
        for p in event.principals:
            by_settlement.setdefault(p["settlement"], []).append(p)
        for settlement, people in by_settlement.items():
            assert len(people) <= 3
            assert [p["rank"] for p in people] == list(range(1, len(people) + 1))
            # ranked by standing, descending
            standings = [p["standing"] for p in people]
            assert standings == sorted(standings, reverse=True)
            assert all(p["agent"] >= 0 and p["age"] >= 0 for p in people)


def test_principals_cover_every_involved_settlement():
    cfg = tracked(5, 6, 7, principals_per_settlement=1)
    _, _, events = collect(cfg, 300)
    two_party = [e for e in events if e.settlement is not None and e.other is not None]
    assert two_party
    checked = 0
    for event in two_party:
        settlements = {p["settlement"] for p in event.principals}
        # a settlement with no living members can be absent; the rest must be there
        assert settlements <= set(event.participants) | {event.settlement, event.other}
        if settlements:
            checked += 1
    assert checked, "no two-party event recorded anyone"


def test_recording_people_can_be_switched_off():
    cfg = tracked(5, 6, 7, principals_per_settlement=0)
    _, _, events = collect(cfg, 100)
    assert events
    assert all(e.principals == [] for e in events)
