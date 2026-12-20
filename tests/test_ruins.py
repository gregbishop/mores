"""A return reuses a place, never an extinct identity or abandoned stores."""
from dataclasses import replace

import numpy as np
import pytest

from mores.engine import Simulation, YearEvents
from .conftest import tiny_config


def site_sim():
    from mores import ruins
    cfg = tiny_config(3)
    cfg = replace(cfg, community=replace(cfg.community, enabled=True, return_min_years=2,
                  return_distance=32.), settlements=replace(cfg.settlements, min_separation=1.))
    sim = Simulation(cfg)
    sim.st.x[:4], sim.st.y[:4] = [2., 10., 20., 28.], [2., 2., 20., 28.]
    sim.community['sites'] = ruins.initialize(sim)
    return sim


def abandon(sim, sid=1):
    ids = sim.pop.living()
    sim.pop.alive[ids[sim.pop.settlement[ids] == sid]] = False
    sim.year = 3
    sim.events = YearEvents(year=3)
    sim._cull_empty_settlements()


def test_return_requires_elapsed_abandonment_and_preserves_fact_source():
    from mores import ruins
    sim = site_sim()
    abandon(sim)
    assert ruins.candidate(sim, 0) is None
    sim.year = 5
    site = ruins.candidate(sim, 0)
    assert site['former_settlement'] == 1
    assert site['abandonment_key'] == 'abandonment:3:1'
    assert site['abandoned_year'] == 3
    assert not sim.st.alive[1]


def test_branch_observation_does_not_invent_an_abandonment_date():
    from mores import ruins
    sim = site_sim()
    abandon(sim)
    sim.year = 20
    sim.community['sites'] = ruins.initialize(sim)
    row = sim.community['sites']['records'][1]
    assert row['abandoned_year'] is None and row['abandonment_key'] is None
    assert row['observed_abandoned_at'] == 20
    assert ruins.candidate(sim, 0) is None
    sim.year = 22
    assert ruins.candidate(sim, 0)['former_settlement'] == 1


def test_return_records_new_identity_real_parent_and_finite_source_people():
    from mores import ruins
    sim = site_sim()
    abandon(sim)
    sim.year = 5
    site = ruins.candidate(sim, 0)
    ids = sim.pop.living()
    party = ids[sim.pop.settlement[ids] == 0][:4]
    child = sim.st.add(site['x'], site['y'], parent=0, year=sim.year)
    sim.pop.settlement[party] = child
    ruins.record_return(sim, child, 0, site, party)
    row = sim.community['sites']['records'][1]
    assert child != 1 and sim.st.parent[child] == 0 and not sim.st.alive[1]
    assert row['occupants'] == [1, child] and row['current_settlement'] == child
    assert ruins.candidate(sim, 0) is None
    event = sim.events.community[-1]
    assert event['type'] == 'settlement_resettled' and event['detail']['party'] == 4
    assert event['detail']['references'][0]['source_key'] == 'abandonment:3:1'
    ruins.validate(sim)


@pytest.mark.parametrize('damage', ['occupancy', 'identity', 'date', 'coordinate'])
def test_malformed_site_state_rejected(damage):
    from mores import ruins
    sim = site_sim()
    row = sim.community['sites']['records'][0]
    if damage == 'occupancy': row['current_settlement'] = 1
    elif damage == 'identity': row['occupants'] = [9999]
    elif damage == 'date': row['abandoned_year'] = sim.year + 1
    else: row['x'] = float('nan')
    with pytest.raises(ValueError):
        ruins.validate(sim)


def test_engine_founding_returns_new_people_to_the_site_and_transfers_only_sender_stores():
    from mores import community, ecology, ruins
    sim = site_sim()
    sim.cfg = replace(sim.cfg, ecology=replace(sim.cfg.ecology, enabled=True, grid_side=8),
        settlements=replace(sim.cfg.settlements, founding_rate=1., founding_threshold=.01, max_settlements=4))
    sim.ecology = ecology.initialize(sim)
    abandon(sim)
    sim.year = 5
    sim.events = YearEvents(year=5)
    sim.st.wealth[0], sim.st.wealth[1] = 100., 900.
    parent = sim.ecology.settlements[0]
    parent.update(food_reserves=10., livestock=3.)
    before_people, before_wealth = sim.pop.living().size, sim.st.wealth[:sim.st.n].sum()
    sim._found()
    child = sim.st.n - 1
    event = sim.events.foundings[0]
    assert event['settlement'] == child and event['parent'] == 0
    assert event['detail']['resettles'] == 1
    assert sim.st.parent[child] == 0 and not sim.st.alive[1]
    assert sim.pop.living().size == before_people
    assert sim.st.wealth[:sim.st.n].sum() == pytest.approx(before_wealth)
    assert sim.st.wealth[1] == 900.
    assert parent['food_reserves'] + sim.ecology.settlements[child]['food_reserves'] == pytest.approx(10.)
    assert parent['livestock'] + sim.ecology.settlements[child]['livestock'] == pytest.approx(3.)
    ruins.validate(sim)


def test_departure_of_last_residents_records_the_site_abandonment_that_year():
    sim = site_sim()
    sim.cfg = replace(sim.cfg, migration=replace(sim.cfg.migration, rate=1.))
    sim.year = 4
    sim.events = YearEvents(year=4)
    sim._migrate_to = (np.ones((sim.st.capacity, 1), dtype=int), np.ones(sim.st.capacity, dtype=int))
    sim._migrate()
    assert sim.settlement_counts()[0] == 0
    assert sim.community['sites']['records'][0]['abandoned_year'] == 4
    assert not sim.st.alive[0]


@pytest.mark.parametrize('key', ['abandoned_year', 'observed_abandoned_at', 'abandonment_key', 'former_settlement'])
def test_site_validator_rejects_missing_required_legacy_observation_fields(key):
    from mores import ruins
    sim = site_sim()
    sim.community['sites']['records'][0].pop(key)
    with pytest.raises(ValueError): ruins.validate(sim)
