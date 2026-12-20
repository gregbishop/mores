"""Regional species divide actual habitat stocks; crop losses are conserved."""
from copy import deepcopy
from dataclasses import replace

import numpy as np
import pytest

from mores import biota, ecology
from mores.engine import Simulation, YearEvents
from .conftest import tiny_config


def world():
    cfg = tiny_config(3)
    cfg = replace(cfg, ecology=replace(cfg.ecology, enabled=True, biodiversity_enabled=True, grid_side=8),
                  terrain=replace(cfg.terrain, generator='elevation'))
    sim = Simulation(cfg)
    sim.ecology.biodiversity = biota.initialize(sim, sim.ecology)
    return sim


def test_species_partition_existing_guild_stocks_and_preserve_random_stream():
    sim = world()
    state = sim.ecology
    before = deepcopy(sim.rng.bit_generator.state)
    payload = biota.payload(state)
    assert payload['enabled'] and len(payload['species']) >= 20
    for guild in {row['guild'] for row in biota.SPECIES}:
        ids = [row['id'] for row in biota.SPECIES if row['guild'] == guild]
        np.testing.assert_allclose(sum(state.biodiversity['populations'][sid] for sid in ids), state.layers[guild])
    assert sim.rng.bit_generator.state == before
    assert {row['habitat'] for row in payload['species']} == {'land', 'water'}


def test_landscape_exports_actual_crop_threat_grids_with_their_units():
    sim = world()
    sim.step()
    published = ecology.payload(sim)
    for name in ('pests', 'crop_disease'):
        assert published['layers'][name] == sim.ecology.biodiversity[name].tolist()
        assert published['units'][name] == 'crop-host burden fraction'
    assert len(published['layers']['pests']) == published['width'] * published['height']


def test_region_changes_species_mix_instead_of_copying_uniform_catalog():
    sim = world()
    state = sim.ecology
    state.temperature[:32] = .15
    state.temperature[32:] = .9
    state.moisture[:] = .5
    state.layers['trees'][:] = state.land_fraction * .4
    state.biodiversity = biota.initialize(sim, state)
    populations = state.biodiversity['populations']
    cold = populations['pine'][:32].sum() / max(1e-9, populations['acacia'][:32].sum())
    warm = populations['pine'][32:].sum() / max(1e-9, populations['acacia'][32:].sum())
    assert cold > warm * 2


def test_freshwater_fish_cannot_fill_marine_or_mixed_coastal_habitat():
    sim = world()
    state = sim.ecology
    state.land_fraction[:] = .5
    state.water_fraction[:] = .51
    state.layers['fish'][:] = .5
    state.biodiversity = biota.initialize(sim, state)
    populations = state.biodiversity['populations']
    assert np.all(populations['trout'] + populations['carp'] <= .01 + 1e-10)
    np.testing.assert_allclose(sum(populations[row['id']] for row in biota.SPECIES if row['guild'] == 'fish'), .5)
    # A forged checkpoint preserves total fish while putting it in wrong water.
    populations['trout'] += populations['herring']
    populations['herring'][:] = 0
    with pytest.raises(ValueError, match='grid'):
        biota.validate(sim, state)


def test_painted_coasts_have_marine_fish_and_rivers_have_freshwater_fish():
    from mores.terrain import _layout, _region_at
    cfg = tiny_config(3)
    sim = Simulation(replace(cfg, ecology=replace(cfg.ecology, enabled=True,
                                                biodiversity_enabled=True, grid_side=8)))
    state = sim.ecology
    regions = _layout(sim.cfg.run.seed, sim.cfg.world, sim.cfg.terrain)
    kinds = {row['id']: row['kind'] for row in regions}
    xs, ys = ecology._centers(sim, state)
    local = np.array([kinds[_region_at(regions, float(x), float(y), sim.cfg.world)]
                      for x, y in zip(xs, ys)])
    coast, river = local == 'coast', local == 'river_valley'
    assert coast.any() and river.any()
    populations = state.biodiversity['populations']
    assert np.all(populations['trout'][coast] + populations['carp'][coast] == 0)
    np.testing.assert_allclose(populations['herring'][coast], state.layers['fish'][coast])
    assert np.all(populations['herring'][river] == 0)
    np.testing.assert_allclose((populations['trout'] + populations['carp'])[river], state.layers['fish'][river])
    biota.validate(sim, state)
    state.biodiversity['freshwater_fraction'][coast] = state.water_fraction[coast]
    with pytest.raises(ValueError, match='freshwater'):
        biota.validate(sim, state)


def test_crop_losses_are_finite_bounded_nonmutating_and_follow_pest_controls():
    sim = world()
    state = sim.ecology
    size = state.width * state.height
    state.layers['crops'] = state.land_fraction * .2
    temperature, moisture = np.full((size, 4), .65), np.full((size, 4), .8)
    sim.year = state.year = 1
    biota.prepare(sim, state, temperature, moisture)
    stock = np.ones(size)
    original = stock.copy()
    losses = biota.crop_losses(state, 2, 0, stock)
    assert set(losses) == {'pests', 'crop_disease'}
    total = sum(losses.values())
    assert total.sum() > 0 and (total >= 0).all() and (total <= stock).all()
    np.testing.assert_array_equal(stock, original)
    assert np.all(total[~state.land] == 0)
    cfg = replace(sim.cfg.ecology, pest_pressure=0, crop_disease_pressure=0)
    sim.cfg = replace(sim.cfg, ecology=cfg)
    biota.prepare(sim, state, temperature, moisture)
    assert sum(biota.crop_losses(state, 2, 0, stock).values()).sum() == 0


def test_biota_events_record_loss_evidence_and_recovery_source_keys():
    sim = world()
    state = sim.ecology
    sim.year = state.year = 1
    sim.events = YearEvents(year=1)
    size = state.width * state.height
    state.layers['crops'] = state.land_fraction * .2
    biota.prepare(sim, state, np.full((size, 4), .65), np.full((size, 4), .8))
    state.biodiversity['pests'] = state.land_fraction * .8
    state.biodiversity['losses']['pests'] = state.land_fraction * 4
    for row in state.settlements.values():
        row['pest_loss'] = row['crop_loss'] = 4.
    biota.finish(sim, state)
    outbreak = next(event for event in sim.events.biota if event['type'] == 'pest_outbreak')
    assert outbreak['detail']['drivers']
    assert biota.links(state, outbreak['settlement'])
    sim.year = state.year = 2
    sim.events = YearEvents(year=2)
    state.biodiversity['pests'][:] = 0
    state.biodiversity['losses']['pests'][:] = 0
    for row in state.settlements.values():
        row['pest_loss'] = row['crop_loss'] = 0.
    biota.finish(sim, state)
    recovery = next(event for event in sim.events.biota if event['type'] == 'pests_receded' and event['settlement'] == outbreak['settlement'])
    assert recovery['detail']['links'][0]['source_key'] == outbreak['detail']['key']


@pytest.mark.parametrize('damage', ['negative', 'duplicate_stock', 'missing_species', 'bad_year',
                                  'missing_nested', 'wrong_source', 'nan_local', 'missing_local', 'stale_local'])
def test_malformed_biodiversity_is_rejected(damage):
    sim = world()
    state = sim.ecology
    if damage == 'negative': state.biodiversity['pests'][0] = -1
    elif damage == 'duplicate_stock': state.biodiversity['populations']['pine'] += 1
    elif damage == 'missing_species': state.biodiversity['populations'].pop('pine')
    elif damage == 'bad_year': state.biodiversity['year'] += 1
    elif damage == 'missing_nested': state.biodiversity.pop('rates')
    elif damage == 'wrong_source': state.biodiversity['episodes'][0] = {'pests': 'biota:1:9:pest_outbreak'}
    elif damage == 'nan_local': state.biodiversity['settlements'][0]['species'][0]['value'] = float('nan')
    elif damage == 'missing_local': state.biodiversity['settlements'].pop(0)
    else: state.biodiversity['settlements'][0]['pests'] = .9
    with pytest.raises(ValueError):
        biota.validate(sim, state)
