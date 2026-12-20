from __future__ import annotations

import numpy as np
import pytest
from dataclasses import replace

from mores.engine import Simulation
from mores.stats import measure

from .conftest import tiny_config


@pytest.mark.parametrize('routes', [False, True])
@pytest.mark.parametrize('industry', [[1., 1., 1.], [.5, 2., 3.]])
def test_versioned_trade_credits_each_pair_without_changing_draws(routes, industry):
    cfg = tiny_config(3, 3)
    cfg = replace(cfg, population=replace(cfg.population, initial_settlements=3),
                  terrain=replace(cfg.terrain, generator='elevation'),
                  trade=replace(cfg.trade, enabled=routes),
                  settlements=replace(cfg.settlements, trade_rate=1., trade_gain=4.,
                                      wealth_per_capita=0., wealth_decay=0.))
    results = {}
    for mode in ('legacy', 'per_pair_v1'):
        sim = Simulation(replace(cfg, settlements=replace(cfg.settlements, trade_accounting=mode)))
        sim.st.wealth[:] = 0.
        sim._ind[:3] = industry
        pairs = (np.array([0, 0, 1]), np.array([1, 2, 2]))
        empty = (np.zeros(0, dtype=int), np.zeros(0, dtype=int))
        sim._trade_pairs, sim._war_pairs = (pairs, empty) if routes else (empty, pairs)
        expected_rng = np.random.default_rng()
        expected_rng.bit_generator.state = sim.rng.bit_generator.state
        expected_rng.random(3)
        sim._economy()
        assert sim.st.trades[:3].tolist() == [2, 2, 2]
        assert sim.rng.bit_generator.state == expected_rng.bit_generator.state
        results[mode] = sim.st.wealth[:3].copy()
    np.testing.assert_array_equal(results['legacy'], np.array([4., 8., 4.]) * industry)
    np.testing.assert_array_equal(results['per_pair_v1'], np.array([8., 8., 8.]) * industry)


def test_legacy_fractional_sampling_keeps_its_original_population_and_rng():
    import hashlib
    import json
    from mores import checkpoint
    cfg = tiny_config(3, 3, 3)
    cfg = replace(cfg, history=replace(cfg.history, agent_trait_sample=.5))
    sim = Simulation(cfg)
    sim.run(10)
    # Integer stores and PCG64 state captured before cards513/514 at64e60f2.
    raw = json.dumps(checkpoint.encode({'pop': sim.pop, 'rng': sim.rng}),
                     sort_keys=True, separators=(',', ':')).encode()
    assert hashlib.sha256(raw).hexdigest() == '97b8c7d16aa17d53af6ef06ba4b8a5b9891ef64293348248930e4ffd1346fcd3'


@pytest.mark.parametrize('accounting', ['legacy', 'per_pair_v1'])
def test_independent_copy_sampling_preserves_all_physical_state_and_narrative_sources(accounting):
    from collections import Counter
    from mores import checkpoint
    from mores.narrative import NarrativeTracker
    cfg = tiny_config(3, 3, 3, interactions_per_agent=2.5)
    cfg = replace(cfg, settlements=replace(cfg.settlements, trade_accounting=accounting))
    sims = [Simulation(replace(cfg, history=replace(cfg.history,
                        agent_trait_sample=sample, copy_sampling='independent_v1')))
            for sample in (0., .25, .5, 1.)]
    trackers = [NarrativeTracker(sim.cfg) for sim in sims]
    observations = [Counter() for sim in sims]
    for tracker, sim in zip(trackers, sims):
        tracker.initial(sim)
    for _ in range(15):
        states, events, narratives = [], [], []
        for index, (sim, tracker) in enumerate(zip(sims, trackers)):
            event = sim.step()
            states.append(checkpoint.encode({key: value for key, value in vars(sim).items()
                          if key not in {'cfg', 'schema', 'events', '_trade_cache'}}))
            events.append(checkpoint.encode({key: value for key, value in vars(event).items() if key != 'copied'}))
            narratives.append(checkpoint.encode(tracker.observe(sim, event)))
            for batch in event.copied:
                observations[index].update((sim.year, *row) for row in zip(
                    batch.agents.tolist(), batch.settlement.tolist(), batch.dimension.tolist(),
                    batch.old_value.tolist(), batch.new_value.tolist()))
        assert all(value == states[0] for value in states)
        assert all(value == events[0] for value in events)
        assert all(value == narratives[0] for value in narratives)
    assert not observations[0]
    assert 0 < observations[1].total() < observations[2].total() < observations[3].total()
    assert observations[1] <= observations[2] <= observations[3]


def test_independent_sampling_distinguishes_repeated_rounds_without_persistent_state():
    from mores import checkpoint
    cfg = tiny_config(3, 3, 3)
    cfg = replace(cfg, history=replace(cfg.history, agent_trait_sample=.5, copy_sampling='independent_v1'))
    copies, states = [], []
    for ordinal in (0, 0, 1):
        sim = Simulation(cfg)
        sim.year = 7
        sim._alive_variants = sim.alive_variants()
        members = sim.pop.living()
        per = np.bincount(sim.pop.settlement[members], minlength=sim.st.n)
        starts = np.concatenate([[0], np.cumsum(per)[:-1]])
        fields = set(vars(sim))
        sim._interaction_round(members, members, per, starts, sim.settlement_prestige(), round_index=ordinal)
        assert set(vars(sim)) == fields
        copies.append(checkpoint.encode(sim.events.copied))
        states.append(checkpoint.encode({'pop': sim.pop, 'rng': sim.rng}))
    assert copies[0] == copies[1] and copies[0] != copies[2]
    assert states[0] == states[1] == states[2]


def test_same_seed_gives_the_same_world():
    a = Simulation(tiny_config(5, 5, 5))
    b = Simulation(tiny_config(5, 5, 5))
    a.run(60)
    b.run(60)
    living_a, living_b = a.pop.living(), b.pop.living()
    assert living_a.size == living_b.size
    assert (a.pop.traits[living_a] == b.pop.traits[living_b]).all()


@pytest.mark.parametrize("sizes", [(3, 3), (5, 6, 7, 5, 6, 7), (4,) * 9])
def test_the_engine_runs_on_any_trait_shape(sizes):
    """the ninth-dimension test: shape comes from config only."""
    sim = Simulation(tiny_config(*sizes))
    sim.run(50)
    living = sim.pop.living()
    assert living.size > 0
    assert sim.pop.traits.shape[1] == len(sizes)
    assert (sim.pop.traits[living] < sim.value_counts).all()


def test_population_grows_then_settles_under_carrying_capacity():
    sim = Simulation(tiny_config(5, 5, 5))
    start = sim.pop.living().size
    sim.run(200)
    counts = sim.settlement_counts()[sim.st.living()]
    assert sim.pop.living().size > start
    assert counts.max() <= sim.cfg.settlements.carrying_capacity * 1.4


def test_zero_overlap_pairs_never_copy_even_at_maximum_prestige():
    """the absorbing condition. if this breaks, cultural boundaries stop existing."""
    cfg = tiny_config(4, 4, 4, 4, prestige_weight=1.0, mutation_rate=0.0, inheritance_drift=0.0)
    sim = Simulation(cfg)
    living = sim.pop.living()
    half = living.size // 2
    # two camps that share nothing at all
    sim.pop.traits[living[:half]] = np.array([0, 0, 0, 0], dtype=np.int8)
    sim.pop.traits[living[half:]] = np.array([1, 1, 1, 1], dtype=np.int8)
    sim.st.wealth[: sim.st.n] = np.linspace(0, 1000, sim.st.n)  # lopsided prestige
    for _ in range(50):
        sim._interact()
        values = np.unique(sim.pop.traits[sim.pop.living()])
        assert set(values.tolist()) <= {0, 1}
        rows = sim.pop.traits[sim.pop.living()]
        assert ((rows == 0).all(axis=1) | (rows == 1).all(axis=1)).all()


def test_prestige_biases_which_side_of_a_partial_overlap_wins():
    """with some overlap, the high-prestige settlement should pull harder."""

    def drift_toward_leader(prestige_weight: float) -> float:
        cfg = tiny_config(
            6, 6, 6, 6, 6, 6,
            prestige_weight=prestige_weight,
            mutation_rate=0.0,
            inheritance_drift=0.0,
            foreign_contact_rate=1.0,
        )
        sim = Simulation(cfg)
        living = sim.pop.living()
        home = sim.pop.settlement[living]
        leader, follower = 0, 1
        # both camps share four of six dimensions, so they can interact
        base = np.array([0, 0, 0, 0, 0, 0], dtype=np.int8)
        rival = np.array([0, 0, 0, 0, 1, 1], dtype=np.int8)
        sim.pop.traits[living[home == leader]] = base
        sim.pop.traits[living[home == follower]] = rival
        sim.st.wealth[leader] = 5000.0
        sim.st.victories[leader] = 40
        for _ in range(120):
            sim._interact()
        living = sim.pop.living()
        followers = living[sim.pop.settlement[living] == follower]
        return float((sim.pop.traits[followers] == base).mean())

    assert drift_toward_leader(1.0) > drift_toward_leader(0.0)


def test_conquest_shifts_culture_gradually_not_instantly():
    cfg = tiny_config(6, 6, 6, 6, 6, 6, mutation_rate=0.0, inheritance_drift=0.0)
    sim = Simulation(cfg)
    living = sim.pop.living()
    home = sim.pop.settlement[living]
    winner, loser = 0, 1
    sim.pop.traits[living[home == winner]] = np.array([0, 0, 0, 0, 0, 0], dtype=np.int8)
    sim.pop.traits[living[home == loser]] = np.array([0, 0, 0, 1, 1, 1], dtype=np.int8)
    sim._resolve_conquest(winner, loser)
    assert sim.st.conqueror[loser] == winner
    assert sim.st.subjugated_until[loser] > sim.year

    def alignment() -> float:
        alive = sim.pop.living()
        subjects = alive[sim.pop.settlement[alive] == loser]
        return float((sim.pop.traits[subjects] == 0).mean())

    right_after = alignment()
    assert right_after < 0.75, "conquest must not overwrite culture on the spot"
    for _ in range(80):
        sim._interact()
    assert alignment() > right_after, "subjugation should pull the culture over time"


def test_events_are_emitted_for_the_history_log():
    sim = Simulation(tiny_config(5, 5, 5))
    seen = {"births": 0, "deaths": 0, "foundings": 0}
    for _ in range(300):
        e = sim.step()
        seen["births"] += e.births
        seen["deaths"] += e.deaths
        seen["foundings"] += len(e.foundings)
    assert seen["births"] > 0
    assert seen["deaths"] > 0
    assert seen["foundings"] > 0, "settlements should be founding daughters by 300 years"


def test_daughter_settlements_record_their_parent():
    sim = Simulation(tiny_config(5, 5, 5))
    sim.run(300)
    live = sim.st.living()
    daughters = live[sim.st.parent[live] >= 0]
    assert daughters.size > 0
    assert (sim.st.founded[daughters] > 0).all()


def test_measure_reports_a_boundary():
    sim = Simulation(tiny_config(6, 6, 6, 6, 6, 6))
    sim.run(300)
    r = measure(sim, rng=np.random.default_rng(0))
    assert r.agents > 0
    assert r.settlements > 0
    assert 0.0 <= r.largest_share <= 1.0
    assert r.within_overlap >= r.between_overlap
