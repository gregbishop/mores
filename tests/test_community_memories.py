"""Attributed memories and observances change choices without rewriting history."""
from copy import deepcopy
from dataclasses import replace

import numpy as np
import pytest

from mores import community
from mores.engine import Simulation
from .conftest import tiny_config


def world(**changes):
    cfg = tiny_config(3, 4)
    cfg = replace(cfg, community=replace(cfg.community, enabled=True, **changes),
                  ecology=replace(cfg.ecology, enabled=True, society_enabled=True,
                                  biodiversity_enabled=True, grid_side=8))
    sim = Simulation(cfg)
    if getattr(sim, 'community', None) is None:
        sim.community = community.initialize(sim)
    return sim


def conquest(sim):
    sim.year = 10
    sim.events.conquests = [{'year': 10, 'winner': 0, 'loser': 1, 'killed': 7,
                             'tribute': 2., 'detail': {'key': 'conquest:10:0:1'}}]
    community.finish_year(sim)


def test_same_war_has_opposed_attributed_memories_and_unchanged_facts():
    sim = world()
    conquest(sim)
    factual = deepcopy(sim.events.conquests)
    victor, defeated = (sim.community['settlements'][sid]['memories'][0] for sid in (0, 1))
    assert victor['claim']['interpretation'] != defeated['claim']['interpretation']
    assert victor['fact'] == defeated['fact']
    assert victor['source_key'] == defeated['source_key'] == 'conquest:10:0:1'
    assert defeated['claim']['epistemic_status'] == 'belief'
    assert community.war_pressure(sim, 1, 0)['pressure'] > 0
    assert community.war_pressure(sim, 1, 2) is None
    assert sim.events.conquests == factual


def test_retelling_changes_only_the_attributed_account_not_its_source():
    sim = world()
    conquest(sim)
    memory = sim.community['settlements'][1]['memories'][0]
    before = deepcopy(memory)
    sim.year = 90
    community.begin_year(sim)
    assert memory['retell_count'] > 0
    assert memory['claim']['claimed_losses'] != before['claim']['claimed_losses']
    assert memory['fact'] == before['fact']
    assert 0 < memory['salience'] < before['salience']
    assert not next(e for e in sim.events.community if e['type'] == 'memory_retold')['detail'].get('links')


def test_observance_pays_from_actual_surplus_and_does_not_erase_food_need():
    sim = world(factions_enabled=False, festival_interval=2)
    sim.year = 2
    community.begin_year(sim)
    sid = 0; row = sim.ecology.settlements[sid]
    sim.st.wealth[sid] = 100.
    row['food_reserves'] = 50.
    before = deepcopy(row)
    community.after_harvest(sim)
    festival = sim.community['settlements'][sid]['last_festival']
    assert festival and festival['food_spent'] > 0 and festival['wealth_spent'] > 0
    assert row['food_reserves'] == pytest.approx(50. - festival['food_spent'])
    assert sim.st.wealth[sid] == pytest.approx(100. - festival['wealth_spent'])
    assert row['food_consumed'] == before['food_consumed']
    assert row['food_unmet'] == before['food_unmet']
    assert set(festival['attendees']) <= set(sim.pop.living().tolist())
    assert community.labor_penalty(sim, np.array([sid]))[0] > 0
    community.after_harvest(sim)
    assert row['food_reserves'] == pytest.approx(50. - festival['food_spent'])


def test_unaffordable_observance_does_not_create_food_or_spend_wealth():
    sim = world(factions_enabled=False, festival_interval=2)
    sim.year = 2; community.begin_year(sim)
    sim.st.wealth[:] = 0.
    for row in sim.ecology.settlements.values(): row['food_reserves'] = 0.
    community.after_harvest(sim)
    assert all(row['last_festival'] is None for row in sim.community['settlements'].values())
    assert all(row['food_reserves'] == 0 for row in sim.ecology.settlements.values())
    assert not np.any(sim.st.wealth)


def test_memory_reading_and_projection_consume_no_human_random_draws():
    sim = world()
    conquest(sim)
    rng = deepcopy(sim.rng.bit_generator.state)
    community.war_pressure(sim, 1, 0)
    community.payload(sim)
    assert sim.rng.bit_generator.state == rng


def test_missing_and_nonfinite_enabled_memory_state_is_rejected():
    sim = world(); conquest(sim)
    sim.community['settlements'][1]['memories'][0]['salience'] = float('nan')
    with pytest.raises(ValueError): community.validate(sim)


@pytest.mark.parametrize('field,value', [
    ('source_key', 'invented'), ('id', 'account:2:conquest:10:0:1'),
    ('event_key', 'community:99:1:memory_retold:0'),
    ('fact', {'type': 'settlement_conquered', 'year': 10, 'winner': 0, 'loser': 1, 'killed': -1}),
    ('fact', {'type': 'settlement_conquered', 'year': 9, 'winner': 0, 'loser': 1, 'killed': 7}),
    ('claim', {'epistemic_status': 'belief', 'interpretation': 'unjust_defeat', 'text': 'Claim', 'claimed_losses': float('nan')}),
])
def test_memory_checkpoint_rejects_invented_identity_chronology_and_facts(field, value):
    sim = world(); conquest(sim)
    sim.community['settlements'][1]['memories'][0][field] = value
    with pytest.raises(ValueError): community.validate(sim)


@pytest.mark.parametrize('field,value', [('year', 999), ('attendees', [-1]),
    ('attendees', [0, 0]), ('event_key', 'community:2:1:ritual_held:0'),
    ('ritual_id', 'ritual:1:founding')])
def test_festival_checkpoint_rejects_wrong_residents_places_and_dates(field, value):
    sim = world(factions_enabled=False, festival_interval=2)
    sim.year = 2; community.begin_year(sim)
    sim.st.wealth[:] = 100.
    for row in sim.ecology.settlements.values(): row['food_reserves'] = 50.
    community.after_harvest(sim)
    sim.community['settlements'][0]['last_festival'][field] = value
    with pytest.raises(ValueError): community.validate(sim)


@pytest.mark.parametrize('missing', ['observance_year', 'last_held'])
def test_missing_required_observance_fields_are_rejected_before_resume(missing):
    sim = world()
    row = sim.community['settlements'][0]
    del (row if missing == 'observance_year' else row['rituals'][0])[missing]
    with pytest.raises(ValueError): community.validate(sim)


def test_founding_ritual_cannot_claim_another_settlements_founding():
    sim = world()
    sim.community['settlements'][0]['rituals'][0]['source_key'] = 'founding:0:1'
    with pytest.raises(ValueError): community.validate(sim)


def test_observance_cannot_include_a_person_born_after_it():
    sim = world(factions_enabled=False, festival_interval=2)
    sim.year = 2; community.begin_year(sim)
    sim.st.wealth[:] = 100.
    for row in sim.ecology.settlements.values(): row['food_reserves'] = 50.
    community.after_harvest(sim)
    festival = sim.community['settlements'][0]['last_festival']
    sim.pop.born[festival['attendees'][0]] = 3
    with pytest.raises(ValueError): community.validate(sim)
