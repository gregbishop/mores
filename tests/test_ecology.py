from dataclasses import replace
import copy
import json

import numpy as np

from mores import ecology
from mores.config import EcologyCfg
from mores.engine import Simulation, YearEvents
from .conftest import tiny_config


def living_sim(**settings):
    cfg = tiny_config(3, 4)
    cfg = replace(cfg, ecology=EcologyCfg(enabled=True, grid_side=16, **settings))
    return Simulation(cfg)


def test_deterministic_living_grid_without_human_random_draws():
    sim = living_sim()
    initial = ecology.payload(sim)
    assert initial['enabled'] and initial['model'] == 'living-v1'
    before_rng = copy.deepcopy(sim.rng.bit_generator.state)
    for year in range(1, 7):
        sim.year = year
        ecology.advance(sim)
    assert sim.rng.bit_generator.state == before_rng
    assert ecology.payload(sim)['layers'] != initial['layers']
    twin = living_sim()
    for year in range(1, 7):
        twin.year = year
        ecology.advance(twin)
    assert ecology.payload(twin) == ecology.payload(sim)
    frozen = copy.deepcopy(vars(sim.ecology))
    ecology.payload(sim)
    assert json.dumps(ecology.payload(sim), allow_nan=False)
    for name in frozen['layers']:
        np.testing.assert_array_equal(frozen['layers'][name], sim.ecology.layers[name])


def test_shared_withdrawal_never_duplicates_neighboring_stock():
    stock = np.array([2., 3.])
    taken = ecology._withdraw(stock, np.array([[4., 1.], [4., 5.]]))
    np.testing.assert_allclose(taken.sum(axis=0), [2., 3.])
    np.testing.assert_allclose(stock, [0., 0.])
    assert (taken >= 0).all()


def test_agriculture_food_reserves_and_habitat_survive_extinction():
    sim = living_sim()
    sim.step()
    record = ecology.settlement_details(sim, 0)
    assert set(record['crops']) == {'cereals', 'roots', 'legumes', 'orchards'}
    assert all(value > 0 for value in record['crops'].values())
    assert record['harvest'] > 0 and record['livestock'] > 0
    assert len(record['seasonal_harvest']) == 4
    assert 0 <= record['food_reserves'] <= record['population'] * sim.cfg.ecology.storage_years
    sim.pop.alive[:] = False
    sim.st.alive[:] = False
    before = sim.ecology.layers['trees'].copy()
    for _ in range(15):
        sim.step()
        ecology.validate_state(sim)
    assert not np.array_equal(before, sim.ecology.layers['trees'])
    assert np.all(sim.ecology.layers['fish'][sim.ecology.land & ~sim.ecology.water] == 0)
    for layer in ('trees', 'grass', 'flowers', 'herbivores', 'predators', 'crops', 'pasture'):
        assert np.all(sim.ecology.layers[layer][~sim.ecology.land] == 0)


def test_food_capacity_uses_ecology_once_instead_of_double_weather():
    sim = living_sim()
    ids = sim.st.living()
    sim._capacity_mult = np.full(sim.st.n, .4)
    np.testing.assert_allclose(sim._capacity(ids),
        sim.cfg.settlements.carrying_capacity * ecology.food_multiplier(sim, ids))


def test_harvest_failure_causes_recorded_food_shortage_and_hysteresis():
    sim = living_sim(harvest_pressure=0, storage_years=0, livestock_per_person=0)
    sim.ecology.moisture[:] = .001
    for row in sim.ecology.settlements.values():
        row['food_reserves'] = 0
    sim.year = 1
    sim.events = YearEvents(year=1)
    ecology.advance(sim)
    failure = next(e for e in sim.events.ecology if e['type'] == 'harvest_failure')
    shortage = next(e for e in sim.events.ecology
                    if e['type'] == 'food_shortage' and e['settlement'] == failure['settlement'])
    assert shortage['detail']['links'][0]['source_key'] == failure['detail']['key']
    assert shortage['detail']['drivers']
    sim.year = 2
    sim.events = YearEvents(year=2)
    ecology.advance(sim)
    assert not any(e['type'] == 'harvest_failure' for e in sim.events.ecology)


def test_shared_harvest_pressure_depletes_stocks_and_releases_recovery():
    used = living_sim(harvest_pressure=4, woodcutting_pressure=1)
    rested = living_sim(harvest_pressure=0, woodcutting_pressure=0)
    for year in range(1, 16):
        for sim in (used, rested):
            sim.year = year
            ecology.advance(sim)
            ecology.validate_state(sim)
    assert used.ecology.layers['trees'].sum() < rested.ecology.layers['trees'].sum()
    assert used.ecology.layers['herbivores'].sum() < rested.ecology.layers['herbivores'].sum()
    used.pop.alive[:] = False
    used.st.alive[:] = False
    before = used.ecology.layers['trees'].sum()
    for year in range(16, 36):
        used.year = year
        ecology.advance(used)
    assert used.ecology.layers['trees'].sum() > before


def test_food_balance_accounts_for_consumption_spoilage_and_storage_limit():
    sim = living_sim(storage_years=.1)
    before = {sid: row['food_reserves'] for sid, row in sim.ecology.settlements.items()}
    sim.year = 1
    ecology.advance(sim)
    for sid, row in sim.ecology.settlements.items():
        assert np.isclose(before[sid] + row['food_produced'],
                          row['food_consumed'] + row['food_spoiled'] + row['food_reserves'])
        assert np.isclose(row['harvest'], sum(season['food'] for season in row['seasonal_harvest']))
        assert np.isclose(row['food_consumed'] + row['food_unmet'], row['population'])


def test_pollinators_and_seasonal_drought_change_real_crop_yields():
    healthy = living_sim()
    no_pollinators = living_sim(wildlife_recovery=0)
    no_pollinators.ecology.layers['pollinators'][:] = 0
    drought = living_sim()
    drought.ecology.moisture[:] = .03
    for sim in (healthy, no_pollinators, drought):
        sim.st.y[0] = sim.cfg.world.height * .2  # northern seasonal assertion
        sim.year = 1
        ecology.advance(sim)
    total = lambda sim: sum(row['harvest'] for row in sim.ecology.settlements.values())
    assert total(healthy) > total(no_pollinators)
    assert total(drought) < total(healthy) * .4
    row = healthy.ecology.settlements[0]
    assert row['seasonal_harvest'][0]['food'] == 0
    assert row['seasonal_harvest'][2]['food'] > row['seasonal_harvest'][1]['food']


def test_coarse_water_bins_keep_thin_native_rivers():
    cfg = tiny_config(3)
    cfg = replace(cfg, ecology=EcologyCfg(enabled=True, grid_side=8),
                  terrain=replace(cfg.terrain, generator='elevation'))
    sim = Simulation(cfg)
    from mores.terrain import _RIVER
    sim.field.sea[:] = False
    sim.field.kinds[:] = 5
    sim.field.kinds[:, 1] = _RIVER
    state = ecology.initialize(sim)
    assert state.width == 8
    assert (state.water_fraction > 0).sum() == 8
    assert np.isclose(state.water_fraction.mean(), .12 / 32)
    assert np.all(state.land[state.water])


def test_new_settlement_receives_transferred_stocks_without_creating_food():
    sim = living_sim()
    prior_reserves = sum(row['food_reserves'] for row in sim.ecology.settlements.values())
    prior_livestock = sum(row['livestock'] for row in sim.ecology.settlements.values())
    child = sim.st.add(3., 3., parent=0, year=sim.year)
    migrants = sim.pop.living()[sim.pop.settlement[sim.pop.living()] == 0][:5]
    sim.pop.settlement[migrants] = child
    ecology.settlement_founded(sim, child)
    assert ecology.settlement_details(sim, child)['food_reserves'] > 0
    assert np.isclose(prior_reserves, sum(row['food_reserves'] for row in sim.ecology.settlements.values()))
    assert np.isclose(prior_livestock, sum(row['livestock'] for row in sim.ecology.settlements.values()))
    ecology.validate_state(sim)


def test_end_year_population_is_current_and_food_balance_keeps_its_denominator():
    sim = living_sim()
    initial = sim.settlement_counts().copy()
    sim.step()
    current = sim.settlement_counts()
    for sid, row in sim.ecology.settlements.items():
        assert row['population'] == current[sid]
        assert row['food_population'] == initial[sid]
        assert np.isclose(row['food_consumed'] + row['food_unmet'], row['food_population'])


def test_end_year_extinction_clears_stocks_and_accounts_for_abandoned_food():
    sim = living_sim()
    before = sim.ecology.settlements[0]['food_reserves']
    members = sim.pop.living()[sim.pop.settlement[sim.pop.living()] == 0]
    sim.pop.alive[members] = False
    sim.st.alive[0] = False
    ecology.finish_year(sim)
    row = sim.ecology.settlements[0]
    assert row['population'] == row['food_reserves'] == row['livestock'] == row['food_support'] == 0
    assert row['food_spoiled'] == before


def test_harvest_and_food_recovery_are_threshold_events_with_hysteresis():
    sim = living_sim(harvest_pressure=0, storage_years=0, livestock_per_person=0,
                     crop_area_per_person=.05)
    sim.ecology.moisture[:] = .001
    sim.ecology.temperature[:] = .6
    sim.year = 1
    ecology.advance(sim)
    assert any(event['type'] == 'food_shortage' for event in sim.events.ecology)
    sim.ecology.moisture[:] = .65
    sim.year = 2
    sim.events = YearEvents(year=2)
    ecology.advance(sim)
    types = {event['type'] for event in sim.events.ecology}
    assert {'harvest_recovered', 'food_recovered'} <= types


def test_starving_predators_decline_even_when_recovery_is_disabled():
    sim = living_sim(wildlife_recovery=0)
    sim.ecology.layers['herbivores'][:] = 0
    sim.ecology.layers['small_game'][:] = 0
    before = sim.ecology.layers['predators'].sum()
    sim.year = 1
    ecology.advance(sim)
    assert sim.ecology.layers['predators'].sum() < before


def test_living_ecology_keeps_native_terrain_and_human_seed_stream_untouched():
    plain = Simulation(tiny_config(3, 4))
    living = living_sim()
    assert plain.rng.bit_generator.state == living.rng.bit_generator.state
    cfg = replace(living.cfg, terrain=replace(living.cfg.terrain, generator='elevation'))
    sim = Simulation(cfg)
    original = {name: getattr(sim.field, name).copy()
                for name in ('sea', 'kinds', 'labels', 'elevation', 'moisture')}
    for _ in range(10):
        sim.step()
    for name, values in original.items():
        np.testing.assert_array_equal(values, getattr(sim.field, name))


def test_standing_crops_survive_winter_until_the_next_harvest():
    sim = living_sim()
    sim.year = 1
    ecology.advance(sim)
    assert sum(values.sum() for values in sim.ecology.crop_growth.values()) > 0
    carried = copy.deepcopy(sim)
    for values in sim.ecology.crop_growth.values():
        values[:] = 0
    for world in (sim, carried):
        world.year = 2
        ecology.advance(world)
    assert sum(row['harvest'] for row in carried.ecology.settlements.values()) > sum(
        row['harvest'] for row in sim.ecology.settlements.values())
