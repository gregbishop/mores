"""Food pressure can trigger a risky war; the instigator need not win it."""
from dataclasses import replace

import numpy as np
import pytest

from mores.engine import Simulation, YearEvents
from mores.narrative import NarrativeTracker
from .test_ecology_checkpoint import ecological_config


class Draws:
    def __init__(self, initiation, outcome=.99):
        self.initiation, self.outcome = initiation, outcome
        self.calls = []

    def random(self, size=None):
        self.calls.append(size)
        return np.full(size, self.initiation) if size is not None else self.outcome


def conflict_sim(*, base_rate=0., pressure=1., enabled=True, draw=.01, outcome=.99):
    cfg = ecological_config()
    cfg = replace(cfg, ecology=replace(cfg.ecology, society_enabled=enabled, food_conflict_pressure=pressure),
                  war=replace(cfg.war, rate=base_rate, losses=0.))
    sim = Simulation(cfg)
    sim.year = 2
    sim.events = YearEvents(year=2)
    sim._war_pairs = (np.array([0]), np.array([1]))
    sim.rng = Draws(draw, outcome)
    needy, rival = sim.ecology.settlements[0], sim.ecology.settlements[1]
    needy.update(food_unmet=20., food_population=25, food_requirement=25., food_reserves=0.)
    rival.update(food_unmet=0., food_population=25, food_requirement=25., food_reserves=30.)
    sim.ecology.episodes[0] = {'food_shortage': 'ecology:1:0:food_shortage'}
    return sim


def test_shortage_can_initiate_war_but_losing_instigator_is_not_the_conqueror():
    sim = conflict_sim()
    sim._war()
    assert len(sim.events.conquests) == 1
    conquest = sim.events.conquests[0]
    assert conquest['winner'] == 1 and conquest['loser'] == 0
    detail = conquest['detail']
    assert detail['instigator'] == 0 and detail['intended_target'] == 1
    assert detail['base_rate'] == 0 and detail['augmented_rate'] > detail['initiation_draw']
    assert detail['shortage_contributed'] is True
    assert detail['links'][0]['source_key'] == 'ecology:1:0:food_shortage'
    assert sim.rng.calls == [1, None]


@pytest.mark.parametrize('reason', ['disabled', 'sufficient_food', 'empty_rival', 'zero_pressure', 'alliance', 'unlucky_draw', 'no_recorded_shortage'])
def test_shortage_war_remains_conditional(reason):
    sim = conflict_sim(enabled=reason != 'disabled', pressure=0. if reason == 'zero_pressure' else 1.,
                       draw=.99 if reason == 'unlucky_draw' else .01)
    if reason == 'sufficient_food':
        sim.ecology.settlements[0]['food_unmet'] = 0.
    elif reason == 'empty_rival':
        sim.ecology.settlements[1]['food_reserves'] = 0.
    elif reason == 'alliance':
        sim.st.ally[0], sim.st.ally[1] = 1, 0
        sim.cfg = replace(sim.cfg, alliance=replace(sim.cfg.alliance, war_suppression=0.))
    elif reason == 'no_recorded_shortage':
        sim.ecology.episodes.clear()
    sim._war()
    assert not sim.events.conquests
    assert sim.rng.calls == [1]


def test_baseline_war_does_not_claim_shortage_caused_its_initiation():
    sim = conflict_sim(base_rate=1.)
    sim._war()
    detail = sim.events.conquests[0]['detail']
    assert detail['shortage_contributed'] is False and detail['links'] == []


def test_loot_transfers_existing_reserves_and_respects_winner_storage_room():
    sim = conflict_sim(outcome=0.)
    winner, loser = sim.ecology.settlements[0], sim.ecology.settlements[1]
    capacity = sim.settlement_counts()[0] * sim.cfg.ecology.storage_years
    winner['food_reserves'] = capacity - 1.
    before = winner['food_reserves'] + loser['food_reserves']
    sent, received = loser['food_sent'], winner['food_received']
    sim._war()
    detail = sim.events.conquests[0]['detail']
    assert detail['food_loot'] == 1.
    assert winner['food_reserves'] == capacity
    assert winner['food_reserves'] + loser['food_reserves'] == before
    assert loser['food_sent'] == sent + 1. and winner['food_received'] == received + 1.


def test_conquest_narrative_preserves_intent_and_exact_causal_identity():
    sim = conflict_sim()
    sim._war()
    tracker = NarrativeTracker(sim.cfg)
    event = next(e for e in tracker.observe(sim, sim.events) if e.type == 'settlement_conquered')
    assert event.detail['instigator'] == 0 and event.detail['intended_target'] == 1
    assert event.detail['links'][0]['source_key'] == 'ecology:1:0:food_shortage'
    assert event.participants == (1, 0)


def test_policy_labor_cost_reduces_food_adjusted_production_once():
    sim = conflict_sim()
    sim._war_pairs = (np.zeros(0, dtype=int), np.zeros(0, dtype=int))
    sim.cfg = replace(sim.cfg, settlements=replace(sim.cfg.settlements, wealth_decay=0., trade_rate=0.))
    row = sim.ecology.settlements[0]
    row.update(food_support=1., labor_penalty=.3, wood_harvest=0.)
    before = sim.st.wealth[0]
    expected = sim.settlement_counts()[0] * sim.cfg.settlements.wealth_per_capita * sim._ind[0] * .7
    sim._economy()
    assert sim.st.wealth[0] - before == pytest.approx(expected)
