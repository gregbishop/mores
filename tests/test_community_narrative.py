"""Recorded accounts follow their factual sources and remain beliefs."""
from dataclasses import replace

import numpy as np
import pytest

from mores import community
from mores.engine import Simulation, YearEvents
from mores.narrative import NarrativeTracker, narrate
from .test_community_checkpoint import community_config
from .test_food_conflict import Draws


def test_competing_accounts_are_persistable_without_rewriting_the_conquest():
    sim = Simulation(community_config())
    tracker = NarrativeTracker(sim.cfg)
    initial = tracker.initial(sim)
    assert all(event.detail['key'] == f'founding:0:{event.settlement}' for event in initial if event.type == 'settlement_founded')
    sim.year = 1
    sim.events = YearEvents(year=1)
    community.begin_year(sim)
    sim._resolve_conquest(0, 1)
    community.finish_year(sim)
    facts = tracker.observe(sim, sim.events)
    conquest = next(event for event in facts if event.type == 'settlement_conquered')
    accounts = [event for event in facts if event.type == 'memory_formed']
    assert conquest.detail['key'] == 'conquest:1:0:1'
    assert len(accounts) == 2
    for event in accounts:
        assert facts.index(conquest) < facts.index(event)
        assert event.detail['references'][0]['source_key'] == conquest.detail['key']
        assert event.detail['claim']['epistemic_status'] == 'belief'
        assert 'links' not in event.detail
        assert event.detail['fact']['killed'] == conquest.detail['killed']
        assert 'recorded belief' in narrate(event)
        assert event.causes == {} and event.detail['cause_basis'] == 'unrecorded'
        assert event.principals
    assert accounts[0].detail['claim']['interpretation'] != accounts[1].detail['claim']['interpretation']


@pytest.mark.parametrize('draw,food,memory,expected', [
    (.03, .04, .04, (False, False)),
    (.06, .04, .04, (True, True)),
    (.03, .04, .00, (True, False)),
    (.03, .00, .04, (False, True)),
])
def test_war_attributes_each_pressure_only_when_removing_it_changes_same_draw(monkeypatch, draw, food, memory, expected):
    sim = Simulation(community_config())
    sim.year = 1
    sim.events = YearEvents(year=1)
    sim._war_pairs = (np.array([0]), np.array([1]))
    sim.cfg = replace(sim.cfg, war=replace(sim.cfg.war, rate=0., losses=0.))
    sim.rng = Draws(draw)
    def context(*args):
        return {'instigator': 0, 'intended_target': 1, 'base_rate': 0.,
            'augmented_rate': food + memory, 'shortage_pressure': food, 'memory_pressure': memory,
            'source_shortage_key': 'ecology:0:0:food_shortage', 'source_memory_key': 'community:0:0:memory_formed:0',
            'memory_mechanism': 'Removing this remembered grievance prevents this same draw from starting war.',
            'drivers': [], 'links': []}
    monkeypatch.setattr(sim, '_community_conflict_context', context)
    sim._war()
    detail = sim.events.conquests[0]['detail']
    assert (detail['shortage_contributed'], detail['memory_contributed']) == expected
    assert len(detail['links']) == sum(expected)
    assert sim.events.conquests[0]['winner'] == 1 and detail['instigator'] == 0
    assert detail['key'] == 'conquest:1:1:0'
    assert 'food_loot' not in detail  # ecology is independently disabled
    assert sim.rng.calls == [1, None]


def test_memory_pressure_is_directional_and_suppressed_by_alliance(monkeypatch):
    sim = Simulation(community_config())
    monkeypatch.setattr(community, 'war_pressure', lambda sim, actor, target:
        {'pressure': .1, 'source_key': 'community:0:1:memory_formed:0', 'mechanism': 'Remembered grievance.'} if actor == 1 else None)
    counts = sim.settlement_counts()
    context = sim._community_conflict_context(0, 1, 0., False, counts)
    assert context['instigator'] == 1 and context['intended_target'] == 0
    assert context['memory_pressure'] > 0
    sim.cfg = replace(sim.cfg, alliance=replace(sim.cfg.alliance, war_suppression=0.))
    assert sim._community_conflict_context(0, 1, 0., True, counts)['memory_pressure'] == 0


def test_ritual_labor_is_charged_once_against_food_and_policy_adjusted_production(monkeypatch):
    from .test_food_conflict import conflict_sim
    sim = conflict_sim()
    sim.cfg = replace(sim.cfg, community=replace(sim.cfg.community, enabled=True),
        settlements=replace(sim.cfg.settlements, wealth_decay=0., trade_rate=0.))
    sim.community = community.initialize(sim)
    sim._war_pairs = (np.zeros(0, dtype=int), np.zeros(0, dtype=int))
    row = sim.ecology.settlements[0]
    row.update(food_support=1., labor_penalty=.3, wood_harvest=0.)
    monkeypatch.setattr(community, 'labor_penalty', lambda sim, ids: np.full(len(ids), .2))
    before = sim.st.wealth[0]
    expected = sim.settlement_counts()[0] * sim.cfg.settlements.wealth_per_capita * sim._ind[0] * .7 * .8
    sim._economy()
    assert sim.st.wealth[0] - before == pytest.approx(expected)


def test_all_enabled_annual_sources_resolve_to_an_earlier_recorded_event():
    sim = Simulation(community_config(ecology=True))
    tracker = NarrativeTracker(sim.cfg)
    known = {}
    for event in tracker.initial(sim):
        if event.detail.get('key'): known[event.detail['key']] = event
    observed = set()
    for _ in range(80):
        for event in tracker.observe(sim, sim.step()):
            for field in ('links', 'references'):
                for link in event.detail.get(field, []):
                    assert link['source_key'] in known, (event.type, event.year, link)
            if event.detail.get('key'):
                assert event.detail['key'] not in known
                known[event.detail['key']] = event
            if event.trigger == 'community': observed.add(event.type)
    assert {'memory_formed', 'memory_carried', 'ritual_held', 'breeding_selected'} <= observed


def test_pressure_removal_reconsiders_both_possible_instigators(monkeypatch):
    sim = Simulation(community_config(ecology=True))
    sim.cfg = replace(sim.cfg, war=replace(sim.cfg.war, rate=0., losses=0.))
    sim._war_pairs = (np.array([0]), np.array([1]))
    sim.rng = Draws(.05)
    def food_context(i, j, rate, allied, counts, *, instigator):
        return {'instigator': instigator, 'intended_target': 1 - instigator,
            'base_rate': 0., 'before': 0., 'shortage_pressure': .1 if instigator == 0 else 0.,
            'source_shortage_key': 'ecology:0:0:food_shortage' if instigator == 0 else None,
            'drivers': [], 'links': []}
    monkeypatch.setattr(sim, '_food_conflict_context', food_context)
    monkeypatch.setattr(sim, '_strengths', lambda i, j, counts: (1., 1.))
    monkeypatch.setattr(community, 'war_pressure', lambda sim, actor, target:
        {'pressure': .18, 'source_key': 'community:0:1:memory_formed:0', 'mechanism': 'Remembered grievance.'} if actor == 1 else None)
    sim._war()
    detail = sim.events.conquests[0]['detail']
    assert detail['instigator'] == 0
    assert detail['without_food_rate'] == pytest.approx(.09)
    assert detail['shortage_contributed'] is False
    assert detail['links'] == []
