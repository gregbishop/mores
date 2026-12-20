"""Finite food exchanges and costly, recorded responses to local shortages."""
from dataclasses import replace
import hashlib
import json
import copy
from pathlib import Path

import numpy as np

from mores import checkpoint, ecology, subsistence
from mores.config import EcologyCfg
from mores.engine import Simulation, YearEvents
from .conftest import assert_legacy_facts, tiny_config


def society_sim(**settings):
    cfg = tiny_config(3, 4)
    cfg = replace(cfg, ecology=EcologyCfg(enabled=True, grid_side=16,
                                         society_enabled=True, **settings))
    return Simulation(cfg)


def test_existing_living_world_retains_pre_society_computations():
    cfg = replace(tiny_config(3, 4), ecology=EcologyCfg(enabled=True, grid_side=16))
    sim = Simulation(cfg)
    sim.run(12)
    facts = {'ecology': ecology.payload(sim), 'pop': checkpoint.encode(sim.pop),
             'st': checkpoint.encode(sim.st), 'rng': checkpoint.encode(sim.rng),
             'events': checkpoint.encode(sim.events.ecology)}
    digest = hashlib.sha256(json.dumps(facts, sort_keys=True, separators=(',', ':'),
                                      allow_nan=False).encode()).hexdigest()
    expected = json.loads((Path(__file__).parent / 'fixtures/living-v1.json').read_text())['pre_society']
    assert_legacy_facts({'sha256': digest, 'record': facts}, expected)


def test_trade_shares_finite_surplus_and_conserves_food_and_wealth():
    sim = society_sim()
    sim.cfg = replace(sim.cfg, trade=replace(sim.cfg.trade, enabled=True))
    sim._trade_routes = [{'a': 0, 'b': 1, 'cost': 2.}, {'a': 0, 'b': 2, 'cost': 4.}]
    sim.st.wealth[:sim.st.n] = [10., .1, 10., 10.]
    ids = np.arange(4)
    food = np.array([30., 0., 0., 0.])
    need = np.array([20., 20., 20., 20.])
    wealth = sim.st.wealth.sum()
    before_rng = copy.deepcopy(sim.rng.bit_generator.state)
    result = subsistence.exchange(sim, sim.ecology, ids, food, need)
    assert result['available'][0] >= 21.
    assert result['imports'][1] > 0 and result['imports'][2] > 0
    assert result['imports'][3] == 0  # no reachable route
    assert result['spent'][1] <= .1 + 1e-12
    assert np.isclose(wealth, sim.st.wealth.sum())
    assert np.isclose(food.sum(), result['available'].sum() + result['losses'].sum())
    assert np.isclose(result['exports'].sum(), result['imports'].sum() + result['losses'].sum())
    assert sim.rng.bit_generator.state == before_rng


def test_disabled_or_unaffordable_trade_moves_nothing():
    sim = society_sim()
    sim._trade_routes = [{'a': 0, 'b': 1, 'cost': 1.}]
    food, need = np.array([100., 0.]), np.array([20., 20.])
    for enabled in (False, True):
        sim.cfg = replace(sim.cfg, trade=replace(sim.cfg.trade, enabled=enabled))
        result = subsistence.exchange(sim, sim.ecology, np.array([0, 1]), food, need)
        np.testing.assert_allclose(result['available'], food)


def test_rationing_preserves_food_but_records_nutrition_and_labor_cost():
    sim = society_sim()
    for sid, row in sim.ecology.settlements.items():
        row['food_support'] = .6
        sim.ecology.episodes[sid] = {'food_shortage': f'ecology:0:{sid}:food_shortage'}
    sim.year = 1
    ecology.advance(sim)
    row = sim.ecology.settlements[0]
    assert row['policy']['rationing'] > 0
    assert row['food_requirement'] < row['food_population']
    assert row['policy']['labor_penalty'] > 0
    assert np.isclose(row['food_consumed'] + row['food_unmet'], row['food_population'])
    event = next(e for e in sim.events.subsistence if e['type'] == 'rationing_started')
    assert event['detail']['links'][0]['source_key'].startswith('ecology:0:')


def test_irrigation_cannot_use_seawater_or_exceed_shared_freshwater():
    sim = society_sim()
    sim.st.wealth[:sim.st.n] = 100
    for row in sim.ecology.settlements.values():
        row['food_support'] = .4
    sim.ecology.moisture[:] = .15
    sim.ecology.water_fraction[:] = 0
    sim.ecology.society['freshwater_fraction'][:] = 0
    sim.year = 1
    ecology.advance(sim)
    assert all(row['irrigation_water'] == 0 for row in sim.ecology.settlements.values())
    sim.ecology.water_fraction[:] = .1  # shared inland freshwater habitat
    sim.ecology.society['freshwater_fraction'][:] = .1
    sim.ecology.water[:] = True
    before = sim.st.wealth.sum()
    sim.year = 2
    ecology.advance(sim)
    assert sum(row['irrigation_water'] for row in sim.ecology.settlements.values()) > 0
    assert sim.st.wealth.sum() < before
    assert sum(row['irrigation_water'] for row in sim.ecology.settlements.values()) <= sim.cfg.world.width * sim.cfg.world.height * .1


def test_policy_adaptation_changes_crop_mix_and_protection_reduces_extraction():
    sim = society_sim()
    sim.st.wealth[:sim.st.n] = 100
    sim.ecology.temperature[:] = .25
    sim.ecology.moisture[:] = .5
    sim.ecology.water_fraction[:] = 0
    sim.ecology.society['freshwater_fraction'][:] = 0
    for row in sim.ecology.settlements.values():
        row['food_support'] = .6
    sim.year = 1
    ecology.advance(sim)
    row = sim.ecology.settlements[0]
    assert not np.allclose(row['policy']['crop_mix'], ecology.CROP_MIX)
    assert row['policy']['crop_mix'][1] > ecology.CROP_MIX[1]
    assert np.isclose(sum(row['crops'].values()), row['crop_area'])
    for sid, row in sim.ecology.settlements.items():
        row['wildlife'] = 0
        row['woodland'] = 0
    sim.year = 2
    ecology.advance(sim)
    assert any(row['policy']['protection'] > 0 for row in sim.ecology.settlements.values())


def test_enhanced_year_food_balance_includes_trade_and_reserve_transfers():
    sim = society_sim()
    for _ in range(8):
        prior = {sid: row['food_reserves'] for sid, row in sim.ecology.settlements.items()}
        sim.step()
        ecology.validate_state(sim)
        for sid, row in sim.ecology.settlements.items():
            assert np.isclose(prior.get(sid, 0) + row['food_produced'] + row['food_imports']
                              + row['food_received'] - row['food_exports'] - row['food_sent'],
                              row['food_consumed'] + row['food_spoiled'] + row['food_reserves'])


def test_painted_coasts_cannot_supply_freshwater_irrigation():
    sim = society_sim()
    from mores.terrain import _layout, _region_at
    regions = _layout(sim.cfg.run.seed, sim.cfg.world, sim.cfg.terrain)
    kinds = {row['id']: row['kind'] for row in regions}
    xs, ys = ecology._centers(sim, sim.ecology)
    coast = np.array([kinds[_region_at(regions, x, y, sim.cfg.world)] == 'coast' for x, y in zip(xs, ys)])
    assert coast.any()
    assert (sim.ecology.water_fraction[coast] > 0).all()
    assert (sim.ecology.society['freshwater_fraction'][coast] == 0).all()


def test_unaffordable_ended_policy_no_longer_claims_to_be_current():
    sim = society_sim()
    policy = sim.ecology.society['settlements'][0]
    policy.update(choice='irrigation', label='Maintain irrigation', irrigation=.6)
    sim.st.wealth[0] = 0
    sim.year = 1
    ecology.advance(sim)
    row = sim.ecology.settlements[0]['policy']
    assert row['irrigation'] == 0
    assert row['choice'] == 'none'
    assert 'lacked' in row['reason']
    assert any(e['type'] == 'irrigation_ended' for e in sim.events.subsistence)


def test_integrated_enhanced_world_conserves_food_and_refreshes_new_founders():
    sim = society_sim(biodiversity_enabled=True, food_conflict_pressure=0)
    # Initialize ecology and reachable routes from the same real geography.
    sim = Simulation(replace(sim.cfg, terrain=replace(sim.cfg.terrain, generator='elevation'),
                             trade=replace(sim.cfg.trade, enabled=True, range=40),
                             war=replace(sim.cfg.war, rate=0),
                             settlements=replace(sim.cfg.settlements, founding_rate=0)))
    for _ in range(20):
        prior = {sid: row['food_reserves'] for sid, row in sim.ecology.settlements.items()}
        sim.step()
        ecology.validate_state(sim)
        for sid, row in sim.ecology.settlements.items():
            assert np.isclose(prior.get(sid, 0) + row['food_produced'] + row['food_imports']
                              + row['food_received'] - row['food_exports'] - row['food_sent'],
                              row['food_consumed'] + row['food_spoiled'] + row['food_reserves'])
            assert np.isclose(row['crop_loss'], row['pest_loss'] + row['disease_loss'])
    previous_n = sim.st.n
    sim.cfg = replace(sim.cfg, settlements=replace(sim.cfg.settlements,
                       founding_rate=1, founding_threshold=.1, founding_party=2))
    sim.step()
    assert sim.st.n > previous_n
    ecology.validate_state(sim)
    for sid in range(previous_n, sim.st.n):
        row = sim.ecology.settlements[sid]
        assert row['policy']['since'] == sim.year
        assert row['pest_loss'] == row['disease_loss'] == row['crop_loss'] == 0
        assert row['biodiversity']['species']
        assert sid in sim.ecology.biodiversity['settlements']
    restored, _, _ = checkpoint.loads(checkpoint.dumps(sim))
    assert checkpoint.encode(sim.step()) == checkpoint.encode(restored.step())


def test_enhanced_abandoned_habitat_readings_follow_the_current_grid():
    sim = society_sim(biodiversity_enabled=True)
    members = sim.pop.living()[sim.pop.settlement[sim.pop.living()] == 0]
    sim.pop.alive[members] = False
    sim.st.alive[0] = False
    sim.ecology.layers['trees'] *= .1
    from mores import biota
    biota.finish(sim, sim.ecology)
    ecology.finish_year(sim)
    weights = ecology._catchments(sim, sim.ecology, np.array([0])) * sim.ecology.land_fraction
    expected = ecology._mean(sim.ecology.layers['trees'], weights)[0]
    assert np.isclose(sim.ecology.settlements[0]['woodland'], expected)
    ecology.validate_state(sim)


def test_converting_all_cropland_records_loss_against_its_previous_owners():
    sim = society_sim()
    sim.step()
    standing = sum(values.sum() for values in sim.ecology.crop_growth.values())
    assert standing > 0
    sim.cfg = replace(sim.cfg, ecology=replace(sim.cfg.ecology, crop_area_per_person=0))
    sim.step()
    assert np.isclose(sum(row['crop_conversion_loss'] for row in sim.ecology.settlements.values()), standing)
    assert sum(values.sum() for values in sim.ecology.crop_growth.values()) == 0


def test_recorded_pest_rates_are_subtracted_once_from_standing_crops():
    sim = society_sim(biodiversity_enabled=True)
    sim.ecology.moisture[:] = 0
    sim.ecology.temperature[:] = .65
    sim.weather_on = True
    sim.cfg = replace(sim.cfg, weather=replace(sim.cfg.weather, enabled=True, amplitude=.8))
    sim.year = 1
    period = sim.cfg.weather.period_years
    sim._climate_phases = (.75 - sim.year / period, .75 - sim.year / (period / 2.7))
    north = np.arange(sim.ecology.width * sim.ecology.height) < sim.ecology.width * (sim.ecology.height // 2)
    cover = sim.ecology.society['crop_cover']['cereals']
    cell = int(np.argmax(cover * north))
    initial = float(cover[cell] * 10)
    assert initial > 0
    sim.ecology.crop_growth['cereals'][cell] = initial
    ecology.advance(sim)
    # Drought eliminates all new crop growth. The northern cereal stock remains
    # through spring/summer, then is harvested in autumn after three loss steps.
    expected = initial
    expected_loss = 0.
    for season in range(3):
        expected *= .98
        rates = sim.ecology.biodiversity['rates']
        fraction = float(rates['pests'][season, 0, cell] + rates['crop_disease'][season, 0, cell])
        expected_loss += expected * fraction
        expected *= 1 - fraction
    assert expected_loss > 0
    assert np.isclose(sum(row['harvest'] for row in sim.ecology.settlements.values()), expected)
    assert np.isclose(sum(row['crop_loss'] for row in sim.ecology.settlements.values()), expected_loss)
