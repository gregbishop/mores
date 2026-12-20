"""Deterministic aggregate ecology and farming, not a calibrated forecast.

Cover is a fraction of a coarse cell. Fauna are bounded biomass indices, never
individual animal counts. Food is measured in person-years; crop/pasture area in
world square units. Four seasonal steps regrow plants, feed animals and grow
crops. All settlements share finite cell stocks, including overlapping ranges.
No operation consumes the human random stream or alters terrain/path costs.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import copy

import numpy as np
from . import subsistence

MODEL = 'living-v1'
SEASONS = ('spring', 'summer', 'autumn', 'winter')
CROP_NAMES = ('cereals', 'roots', 'legumes', 'orchards')
CROP_MIX = np.array([.43, .27, .18, .12])
PLANTS = ('trees', 'grass', 'flowers')
ANIMALS = ('herbivores', 'small_game', 'predators', 'pollinators')
LAYERS = (*PLANTS, *ANIMALS, 'fish', 'crops', 'pasture', 'soil_fertility')


@dataclass
class EcologyState:
    year: int
    width: int
    height: int
    land: np.ndarray
    water: np.ndarray
    land_fraction: np.ndarray
    water_fraction: np.ndarray
    moisture: np.ndarray
    temperature: np.ndarray
    layers: dict[str, np.ndarray]
    crop_growth: dict[str, np.ndarray] = field(default_factory=dict)
    settlements: dict[int, dict] = field(default_factory=dict)
    episodes: dict[int, dict[str, str]] = field(default_factory=dict)
    baselines: dict[int, dict[str, float]] = field(default_factory=dict)
    society: dict | None = None
    biodiversity: dict | None = None


def _aggregate(values, height, width):
    """Area-bin means preserve narrow waterways when reducing native terrain."""
    h, w = values.shape
    rows = np.maximum(1, np.floor(np.linspace(0, h, height + 1)).astype(int))
    cols = np.maximum(1, np.floor(np.linspace(0, w, width + 1)).astype(int))
    rows[0] = cols[0] = 0
    out = np.empty((height, width))
    for r in range(height):
        top, bottom = min(rows[r], h - 1), min(max(rows[r + 1], rows[r] + 1), h)
        for c in range(width):
            left, right = min(cols[c], w - 1), min(max(cols[c + 1], cols[c] + 1), w)
            out[r, c] = np.mean(values[top:bottom, left:right])
    return out.ravel()


def _centers(sim, state):
    xs = (np.arange(state.width) + .5) / state.width * sim.cfg.world.width
    ys = (np.arange(state.height) + .5) / state.height * sim.cfg.world.height
    x, y = np.meshgrid(xs, ys)
    return x.ravel(), y.ravel()


def initialize(sim):
    if not sim.cfg.ecology.enabled:
        return None
    side = sim.cfg.ecology.grid_side
    longest = max(sim.cfg.world.width, sim.cfg.world.height)
    width = max(8, round(side * sim.cfg.world.width / longest))
    height = max(8, round(side * sim.cfg.world.height / longest))
    size = width * height
    latitude = np.repeat(1 - 2 * (np.arange(height) + .5) / height, width)
    if sim.field is not None:
        from .terrain import _RIVER
        native = sim.field
        land = _aggregate((~native.sea).astype(float), height, width)
        rivers = native.kinds == _RIVER
        if 'river_map' in native.layers:
            rivers = rivers | (native.layers['river_map'] > 0)
        # Rivers occupy a small aquatic fraction in otherwise terrestrial cells.
        water = _aggregate(np.where(native.sea, 1., .12 * rivers), height, width)
        moisture = _aggregate(native.moisture, height, width)
        if 'temperature' in native.layers:
            temp = _aggregate(np.clip(native.layers['temperature'], 0, 1), height, width)
        else:
            temp = np.clip(.85 - .7 * np.abs(latitude)
                           - .35 * _aggregate(np.maximum(native.elevation - native.sea_level, 0), height, width), 0, 1)
    else:
        from .terrain import _layout, _region_at
        regions = _layout(sim.cfg.run.seed, sim.cfg.world, sim.cfg.terrain)
        by_id = {row['id']: row['kind'] for row in regions}
        xs = (np.arange(width) + .5) * sim.cfg.world.width / width
        ys = (np.arange(height) + .5) * sim.cfg.world.height / height
        kinds = [by_id[_region_at(regions, x, y, sim.cfg.world)] for y in ys for x in xs]
        wetness = {'forest': .7, 'marsh': .85, 'river_valley': .8, 'plain': .5, 'uplands': .35, 'coast': .6}
        moisture = np.array([wetness[kind] for kind in kinds])
        land = np.ones(size)
        water = np.array([.15 if kind in ('river_valley', 'coast') else 0. for kind in kinds])
        temp = np.clip(.85 - .7 * np.abs(latitude), 0, 1)
    trees = land * (.12 + .5 * moisture)
    grass = land * (.58 - .25 * moisture)
    flowers = land * (.025 + .08 * moisture)
    layers = {
        'trees': trees, 'grass': grass, 'flowers': flowers,
        'herbivores': land * (.12 + .35 * grass),
        'small_game': land * (.1 + .25 * trees),
        'predators': land * .055, 'pollinators': land * (.12 + flowers),
        'fish': water * .65, 'crops': np.zeros(size), 'pasture': np.zeros(size),
        'soil_fertility': land * (.45 + .4 * moisture),
    }
    total_cover = trees + grass + flowers
    cover_scale = np.minimum(1., np.divide(land, total_cover, out=np.ones_like(land), where=total_cover > 0))
    for name in PLANTS:
        layers[name] *= cover_scale
    state = EcologyState(sim.year, width, height, land > 0, water > 0,
                         land, water, moisture, temp, layers,
                         crop_growth={name: np.zeros(size) for name in CROP_NAMES})
    counts = sim.settlement_counts()
    for sid in range(sim.st.n):
        state.settlements[sid] = _new_settlement(sim, state, sid, int(counts[sid]))
    ids = sim.st.living()
    crop_claim, pasture_claim, _ = _land_use(sim, state, ids, counts[ids].astype(float),
        np.array([state.settlements[int(sid)]['livestock'] for sid in ids], dtype=float))
    area = sim.cfg.world.width * sim.cfg.world.height / size
    for i, sid in enumerate(ids):
        row = state.settlements[int(sid)]
        row['crop_area'] = float(crop_claim[i].sum() * area)
        row['pasture_area'] = float(pasture_claim[i].sum() * area)
        row['crops'] = {name: row['crop_area'] * float(CROP_MIX[c]) for c, name in enumerate(CROP_NAMES)}
    if getattr(sim.cfg.ecology, 'society_enabled', False):
        state.society = subsistence.initialize(sim, state)
    if getattr(sim.cfg.ecology, 'biodiversity_enabled', False):
        from . import biota
        state.biodiversity = biota.initialize(sim, state)
    return state


def _catchments(sim, state, ids):
    x, y = _centers(sim, state)
    radius = max(3., min(sim.cfg.world.width, sim.cfg.world.height) * .12)
    dist = np.hypot(x[None, :] - sim.st.x[ids, None], y[None, :] - sim.st.y[ids, None])
    weights = np.maximum(0., 1 - dist / radius)
    # Tiny islands still have an accessible nearest tile.
    if len(ids):
        empty = weights.sum(axis=1) == 0
        weights[np.flatnonzero(empty), np.argmin(dist[empty], axis=1)] = 1.
    return weights


def _mean(values, weights):
    return (weights @ values) / np.maximum(weights.sum(axis=1), 1e-12)


def _new_settlement(sim, state, sid, population):
    weights = _catchments(sim, state, np.array([sid]))
    woodland = float(_mean(state.layers['trees'], weights)[0])
    wildlife = float(_mean(sum(state.layers[name] for name in ('herbivores', 'small_game', 'predators')), weights)[0])
    state.baselines[sid] = {'woodland': woodland, 'wildlife': wildlife}
    return {
        'id': int(sid), 'year': sim.year, 'population': population, 'food_population': population,
        'crops': dict.fromkeys(CROP_NAMES, 0.), 'crop_area': 0., 'pasture_area': 0.,
        'livestock': population * sim.cfg.ecology.livestock_per_person,
        'food_reserves': population * min(.35, sim.cfg.ecology.storage_years),
        'food_support': 1. if population else 0., 'harvest': 0., 'harvest_adequacy': 1.,
        'foraging': 0., 'hunting': 0., 'fishing': 0., 'livestock_food': 0.,
        'food_consumed': 0., 'food_spoiled': 0., 'food_unmet': 0., 'food_produced': 0.,
        'woodland': woodland, 'wildlife': wildlife, 'pollinators': float(_mean(state.layers['pollinators'], weights)[0]),
        'soil_fertility': float(_mean(state.layers['soil_fertility'], weights)[0]),
        'wood_harvest': 0., 'orchard_maturity': .5,
        'standing_crop_food': 0.,
        'food_sent': 0., 'food_received': 0., 'livestock_sent': 0., 'livestock_received': 0.,
        'seasonal_harvest': [{'name': name, 'food': 0.} for name in SEASONS],
    }


def settlement_founded(sim, sid):
    """Founders carry a share of stores/herds; new colonies create no food."""
    state = getattr(sim, 'ecology', None)
    if state is None or sid in state.settlements:
        return
    counts = sim.settlement_counts()
    population = int(counts[sid])
    row = _new_settlement(sim, state, sid, population)
    row.update(food_reserves=0., livestock=0., orchard_maturity=0., food_population=0)
    parent = int(sim.st.parent[sid])
    if parent in state.settlements:
        source = state.settlements[parent]
        share = population / max(1, population + int(counts[parent]))
        for stock, sent, received in (('food_reserves', 'food_sent', 'food_received'),
                                      ('livestock', 'livestock_sent', 'livestock_received')):
            moved = source[stock] * share
            source[stock] -= moved
            source[sent] += moved
            row[stock] = moved
            row[received] = moved
        row['food_support'] = source['food_support']
    state.settlements[sid] = row
    subsistence.settlement_added(sim, state, sid)


def finish_year(sim):
    """Keep census people current while retaining the annual food denominator."""
    state = getattr(sim, 'ecology', None)
    if state is None:
        return
    counts = sim.settlement_counts()
    for sid in range(sim.st.n):
        if sid not in state.settlements:
            settlement_founded(sim, sid)
        row = state.settlements[sid]
        row['population'] = int(counts[sid])
        if getattr(sim, 'life', None) is not None:
            from .construction import effects
            for key in ('aid_imports', 'aid_exports', 'aid_transport_loss', 'construction_timber',
                        'storage_capacity', 'project_irrigation_water'):
                row.setdefault(key, 0.)
            bonus = float(effects(sim, np.array([sid]))['storage_years_bonus'][0])
            capacity = float(counts[sid]) * (sim.cfg.ecology.storage_years + bonus)
            overflow = max(0., row['food_reserves'] - capacity)
            row['food_spoiled'] += overflow
            row['food_reserves'] -= overflow
            row['storage_capacity'] = capacity
        if counts[sid] == 0:
            row['food_spoiled'] += row['food_reserves']
            row.update(food_reserves=0., livestock=0., food_support=0.)
    if getattr(sim.cfg.ecology, 'society_enabled', False) or getattr(sim.cfg.ecology, 'biodiversity_enabled', False):
        # Enhanced worlds keep abandoned settlement habitat readings current.
        ids = np.arange(sim.st.n)
        weights = _catchments(sim, state, ids) * state.land_fraction
        values = {'woodland': state.layers['trees'], 'wildlife': sum(state.layers[name]
                  for name in ('herbivores', 'small_game', 'predators')),
                  'pollinators': state.layers['pollinators'], 'soil_fertility': state.layers['soil_fertility']}
        for name, grid in values.items():
            for sid, value in enumerate(_mean(grid, weights)):
                state.settlements[sid][name] = float(value)
        if getattr(state, 'biodiversity', None) is not None:
            from . import biota
            biota.refresh_local(sim, state)


def _withdraw(stock, requests):
    """Proportional, simultaneous claims against ONE shared finite stock."""
    total = requests.sum(axis=0)
    scale = np.minimum(1., np.divide(stock, total, out=np.ones_like(stock), where=total > 0))
    taken = requests * scale
    stock -= taken.sum(axis=0)
    np.maximum(stock, 0., out=stock)
    return taken


def _distribute(demand, weights):
    return demand[:, None] * weights / np.maximum(weights.sum(axis=1, keepdims=True), 1e-12)


def _land_use(sim, state, ids, population, herd):
    cfg, a = sim.cfg.ecology, state.layers
    area = sim.cfg.world.width * sim.cfg.world.height / (state.width * state.height)
    land_weights = _catchments(sim, state, ids) * state.land_fraction
    crop_claim = _distribute(population * cfg.crop_area_per_person / area, land_weights)
    pasture_claim = _distribute(herd * .14 / area, land_weights)
    available = .7 * state.land_fraction
    requested = crop_claim.sum(axis=0) + pasture_claim.sum(axis=0)
    allocation = np.minimum(1., np.divide(available, requested, out=np.ones_like(available), where=requested > 0))
    crop_claim *= allocation
    pasture_claim *= allocation
    previous_crops = a['crops']
    next_crops = crop_claim.sum(axis=0)
    retained = np.minimum(1., np.divide(next_crops, previous_crops,
                          out=np.zeros_like(next_crops), where=previous_crops > 0))
    for stock in state.crop_growth.values():
        if state.society is None:
            stock *= retained
    a['crops'] = next_crops
    a['pasture'] = pasture_claim.sum(axis=0)
    wild = np.maximum(0., state.land_fraction - a['crops'] - a['pasture'])
    plant_total = sum(a[name] for name in PLANTS)
    clearance = np.minimum(1., np.divide(wild, plant_total, out=np.ones_like(wild), where=plant_total > 0))
    for name in PLANTS:
        a[name] *= clearance
    return crop_claim, pasture_claim, land_weights


def _seasons(sim, state):
    if sim.weather_on and sim.cfg.weather.regional:
        x, y = _centers(sim, state)
        records = sim.weather_at(x, y)
        temperature = np.array([[s['temperature_index'] for s in row['seasons']] for row in records])
        moisture = np.array([[s['moisture'] for s in row['seasons']] for row in records])
        return temperature, moisture
    latitude = np.repeat(1 - 2 * (np.arange(state.height) + .5) / state.height, state.width)
    phase = np.array([0., 1., 0., -1.])[None, :] * np.sign(latitude)[:, None]
    shift = sim.cfg.weather.amplitude * sim.climate_index(sim.year) * .5 if sim.weather_on else 0.
    temperature = np.clip(state.temperature[:, None] + .16 * np.abs(latitude[:, None]) * phase, 0, 1)
    moisture = np.clip(state.moisture[:, None] + shift - .07 * phase, 0, 1)
    return temperature, moisture


def _natural_quarter(state, cfg, temperature, moisture, legumes=None):
    a = state.layers
    wild = np.maximum(0, state.land_fraction - a['crops'] - a['pasture'])
    growth = np.clip((temperature - .06) / .4, 0, 1) * np.clip(moisture / .5, 0, 1.25)
    targets = {'trees': wild * (.16 + .54 * moisture),
               'grass': wild * (.64 - .28 * moisture), 'flowers': wild * (.04 + .1 * moisture)}
    total_target = sum(targets.values())
    scale = np.minimum(1., np.divide(wild, total_target, out=np.ones_like(wild), where=total_target > 0))
    targets = {name: value * scale for name, value in targets.items()}
    for name, speed in (('trees', .35), ('grass', 1.5), ('flowers', 1.8)):
        # Seed banks permit recovery from zero, at the configured rate.
        a[name] += cfg.plant_regrowth / 4 * speed * growth * (targets[name] - a[name])
        a[name] *= 1 - .025 * np.clip((.15 - moisture) / .15, 0, 1)
    total_cover = sum(a[name] for name in PLANTS)
    cover_scale = np.minimum(1., np.divide(wild, total_cover, out=np.ones_like(wild), where=total_cover > 0))
    for name in PLANTS:
        a[name] *= cover_scale
    grazing_need = a['herbivores'] * .12 / 4
    grazed = np.minimum(a['grass'], grazing_need)
    a['grass'] -= grazed
    herb_food = np.divide(grazed, grazing_need, out=np.ones_like(grazed), where=grazing_need > 0)
    small_need = a['small_game'] * .04 / 4
    browsing = np.minimum(a['flowers'], small_need)
    a['flowers'] -= browsing
    small_grass = np.minimum(a['grass'], small_need - browsing)
    a['grass'] -= small_grass
    small_food = np.divide(browsing + small_grass, small_need,
                           out=np.ones_like(small_need), where=small_need > 0)
    prey = a['herbivores'] + a['small_game']
    predator_need = a['predators'] * .22 / 4
    predation = np.minimum(prey, predator_need)
    share = np.divide(a['herbivores'], prey, out=np.zeros_like(prey), where=prey > 0)
    a['herbivores'] -= predation * share
    a['small_game'] -= predation * (1 - share)
    predator_food = np.divide(predation, predator_need, out=np.ones_like(predation), where=predator_need > 0)
    capacity = {
        'herbivores': np.minimum(state.land_fraction, 1.2 * a['grass'] + .1 * a['trees']),
        'small_game': np.minimum(state.land_fraction, .55 * a['trees'] + a['flowers']),
        'predators': np.minimum(state.land_fraction, .22 * prey),
        'pollinators': np.minimum(state.land_fraction, .06 * wild + 2.3 * a['flowers'] + .25 * a['crops']),
        'fish': state.water_fraction * (.4 + .4 * moisture),
    }
    a['herbivores'] *= 1 - .12 * (1 - herb_food)
    a['small_game'] *= 1 - .1 * (1 - small_food)
    a['predators'] *= 1 - .15 * (1 - predator_food)
    for name, target in capacity.items():
        a[name] += cfg.wildlife_recovery / 4 * (target - a[name])
    soil = a['soil_fertility']
    soil += .015 / 4 * (state.land_fraction - soil) * (a['trees'] + a['grass'])
    soil -= a['crops'] * .018 / 4
    if legumes is None:
        soil += a['crops'] * CROP_MIX[2] * .045 / 4  # legumes restore fertility
    else:
        soil += legumes * .045 / 4
    np.clip(soil, .05 * state.land_fraction, state.land_fraction, out=soil)


def advance(sim):
    state = getattr(sim, 'ecology', None)
    if state is None:
        return
    cfg, a = sim.cfg.ecology, state.layers
    area = sim.cfg.world.width * sim.cfg.world.height / (state.width * state.height)
    counts = sim.settlement_counts()
    ids = sim.st.living()
    for sid in range(sim.st.n):
        if sid not in state.settlements:
            settlement_founded(sim, sid)
    weights = _catchments(sim, state, ids)
    population = counts[ids].astype(float)
    old = {int(sid): copy.deepcopy(state.settlements[int(sid)]) for sid in ids}
    herd = np.array([old[int(sid)]['livestock'] for sid in ids], dtype=float)
    crop_claim, pasture_claim, land_weights = _land_use(sim, state, ids, population, herd)
    crop_area = crop_claim.sum(axis=1) * area
    temperature, moisture = _seasons(sim, state)
    society_on = getattr(cfg, 'society_enabled', False)
    biodiversity_on = getattr(cfg, 'biodiversity_enabled', False)
    policies = None
    life_on = getattr(sim, 'life', None) is not None
    works = None
    if life_on:
        from . import construction, obligations
        works = construction.effects(sim, ids)
    project_water = np.zeros(len(ids))
    crop_conversion = np.zeros(sim.st.n)
    if society_on:
        previous_ids = np.array([sid for sid, row in state.settlements.items() if row['crop_area'] > 0], dtype=int)
        previous_weights = _catchments(sim, state, previous_ids) * state.land_fraction
        previous_claims = _distribute(np.array([state.settlements[int(sid)]['food_population']
                                    for sid in previous_ids], dtype=float), previous_weights)
        previous_mix = np.array([state.settlements[int(sid)]['policy']['crop_mix'] for sid in previous_ids], dtype=float).reshape(-1, 4)
        policies = subsistence.prepare(sim, state, ids, old, weights, temperature, moisture, crop_claim)
        crop_moisture = policies['moisture']
        crop_covers = [(crop_claim * policies['mix'][:, c, None]).sum(axis=0) for c in range(4)]
        crop_shares = [np.divide(crop_claim * policies['mix'][:, c, None], crop_covers[c][None, :],
                       out=np.zeros_like(crop_claim), where=crop_covers[c][None, :] > 0) for c in range(4)]
        for c, name in enumerate(CROP_NAMES):
            previous_cover = state.society['crop_cover'][name]
            keep = np.minimum(1., np.divide(crop_covers[c], previous_cover,
                              out=np.zeros_like(previous_cover), where=previous_cover > 0))
            lost = state.crop_growth[name] * (1 - keep)
            prior_crop = previous_claims * previous_mix[:, c, None]
            prior_share = np.divide(prior_crop, prior_crop.sum(axis=0)[None, :],
                                   out=np.zeros_like(prior_crop), where=prior_crop.sum(axis=0)[None, :] > 0)
            crop_conversion[previous_ids] += prior_share @ lost
            state.crop_growth[name] *= keep
            state.society['crop_cover'][name] = crop_covers[c].copy()
    else:
        crop_moisture = moisture
        crop_covers = None
        crop_shares = None
        if life_on and sim.cfg.life.construction_enabled:
            crop_moisture, project_water = subsistence.irrigation_supply(sim, state, weights, moisture,
                crop_claim, works['irrigation_level'])
    breeding_on = getattr(sim, 'community', None) is not None and sim.cfg.community.breeding_enabled
    breeding = None
    if breeding_on:
        from . import community_economy
        breeding = community_economy.prepare(sim, state, ids, old, temperature, crop_moisture)
        if society_on:
            policies['cost'] += breeding['cost']
            for i, policy in enumerate(policies['policy']):
                policy['labor_penalty'] = float(min(1., policy['labor_penalty'] + breeding['labor'][i]))
    if biodiversity_on:
        from . import biota
        biota.prepare(sim, state, temperature, crop_moisture)
    pest_loss, disease_loss = np.zeros(len(ids)), np.zeros(len(ids))
    harvest = np.zeros(len(ids))
    seasonal = np.zeros((len(ids), 4))
    # Shared standing crop stocks carry through winter and checkpoints. Southern
    # cells harvest six months after northern cells on the shared calendar.
    southern = np.repeat(np.arange(state.height) + .5 >= state.height / 2, state.width)
    claim_share = np.divide(crop_claim, a['crops'][None, :], out=np.zeros_like(crop_claim),
                            where=a['crops'][None, :] > 0)
    herd_food = np.zeros(len(ids))
    selected_harvest = np.zeros((len(ids), 4)) if breeding_on else None
    herd_before = herd.copy() if breeding_on else None
    maturity = np.array([min(1., old[int(sid)]['orchard_maturity'] + .1) for sid in ids])
    orchard_maturity = ((crop_shares[3] if society_on else claim_share) * maturity[:, None]).sum(axis=0)
    for season in range(4):
        temp, wet = temperature[:, season], moisture[:, season]
        _natural_quarter(state, cfg, temp, wet, crop_covers[2] if society_on else None)
        # Managed pasture regrows each season; excess herd pressure consumes wild
        # grass from the same catchment, then causes livestock losses.
        pasture_food = pasture_claim @ (np.clip(wet / .5, 0, 1.2) * np.clip((temp - .06) / .35, 0, 1)) * area * 3 / 4
        feed_need = herd * .35 / 4
        if breeding_on:
            feed_need *= breeding['feed']
        extra_need = np.maximum(0., feed_need - pasture_food)
        grass_stock = a['grass'] * area
        extra = _withdraw(grass_stock, _distribute(extra_need, land_weights)).sum(axis=1)
        a['grass'] = grass_stock / area
        feed_ratio = np.minimum(1., np.divide(pasture_food + extra, feed_need, out=np.ones_like(herd), where=feed_need > 0))
        herd *= 1 - .18 * (1 - feed_ratio)
        desired = population * cfg.livestock_per_person
        herd += np.maximum(desired - herd, 0) * cfg.wildlife_recovery / 4 * feed_ratio * (herd > 0)
        products = herd * .6 / 4 * feed_ratio
        if breeding_on:
            products *= breeding['products']
        herd_food += products
        water_response = np.clip((crop_moisture[:, season] if life_on else wet) / .45, 0, 1.15)
        fertility = np.divide(a['soil_fertility'], state.land_fraction,
                              out=np.zeros_like(wet), where=state.land_fraction > 0)
        bloom = np.divide(a['pollinators'], np.maximum(state.land_fraction, 1e-12))
        for crop, optimum in enumerate((.6, .47, .58, .62)):
            thermal = np.clip(1 - np.abs(temp - optimum) / .5, 0, 1)
            pollination = .45 + .55 * np.clip(bloom / .25, 0, 1) if crop in (2, 3) else 1.
            if society_on:
                water_response = np.clip(crop_moisture[:, season] / (.45, .35, .42, .5)[crop], 0, 1.15)
            productivity = water_response * thermal * (.45 + .55 * fertility) * pollination
            if breeding_on:
                response = community_economy.crop_response(sim, ids, crop, temp, crop_moisture[:, season],
                                                          crop_shares[crop] if society_on else claim_share)
                productivity = response * (.45 + .55 * fertility) * pollination
            rate = (crop_covers[crop] * productivity * area * 48 if society_on else
                    a['crops'] * productivity * area * CROP_MIX[crop] * 48)
            if crop == 3:
                rate *= orchard_maturity
            stock = state.crop_growth[CROP_NAMES[crop]]
            # Standing crops lose a small share to weather/pests each quarter.
            stock *= .98
            stock += rate / 4
            if biodiversity_on:
                losses = biota.crop_losses(state, season, crop, stock)
                stock -= losses['pests'] + losses['crop_disease']
                state.biodiversity['losses']['pests'] += losses['pests']
                state.biodiversity['losses']['crop_disease'] += losses['crop_disease']
                allocation = crop_shares[crop] if society_on else claim_share
                pest_loss += allocation @ losses['pests']
                disease_loss += allocation @ losses['crop_disease']
            harvest_season = np.where(southern, 0, 2)
            fraction = (harvest_season == season).astype(float)
            if crop == 1:
                fraction *= .75
                fraction = np.maximum(fraction, (np.where(southern, 1, 3) == season).astype(float))
            if crop == 3:
                fraction = np.maximum(fraction, .3 * (np.where(southern, 3, 1) == season))
            amount = stock * fraction
            seasonal[:, season] += (crop_shares[crop] if society_on else claim_share) @ amount
            if breeding_on:
                selected_harvest[:, crop] += (crop_shares[crop] if society_on else claim_share) @ amount
            stock -= amount
    harvest = seasonal.sum(axis=1)
    def gather(layer, need, conversion, access):
        stock = a[layer] * area * conversion
        taken = _withdraw(stock, _distribute(need, access)).sum(axis=1)
        a[layer] = stock / (area * conversion)
        return taken
    foraged = gather('grass', population * .16 * cfg.harvest_pressure, 4., land_weights)
    hunt_pressure = cfg.harvest_pressure * policies['hunt'] if society_on else cfg.harvest_pressure
    hunted = gather('herbivores', population * .09 * hunt_pressure, 3., land_weights)
    hunted += gather('small_game', population * .04 * hunt_pressure, 2., land_weights)
    fished = gather('fish', population * .14 * cfg.harvest_pressure, 5., weights * state.water_fraction)
    wood_pressure = cfg.woodcutting_pressure * policies['wood'] if society_on else cfg.woodcutting_pressure
    wood = gather('trees', population * wood_pressure * .035, 1., land_weights)
    wildlife = sum(a[name] for name in ('herbivores', 'small_game', 'predators'))
    means = {name: _mean(value, land_weights) for name, value in
             [('woodland', a['trees']), ('wildlife', wildlife), ('pollinators', a['pollinators']),
              ('soil_fertility', a['soil_fertility'])]}
    spoilage = np.full(len(ids), .18)
    timber = np.zeros(len(ids))
    if life_on:
        spoilage *= works['spoilage_multiplier']
        timber = construction.receive_materials(sim, ids, wood)
    if society_on or life_on:
        available = np.array([old[int(sid)]['food_reserves'] * ((1. - spoilage[i]) if life_on else .82) for i, sid in enumerate(ids)])
        available += harvest + foraged + hunted + fished + herd_food
        if society_on:
            exchange = subsistence.exchange(sim, state, ids, available, population)
            available = exchange['available']
        if life_on:
            aid = obligations.exchange(sim, ids, available, population)
            available = aid['available']
    for i, sid_raw in enumerate(ids):
        sid = int(sid_raw)
        prior = old[sid]
        produced = float(harvest[i] + foraged[i] + hunted[i] + fished[i] + herd_food[i])
        spoiled = float(prior['food_reserves'] * spoilage[i])
        available_food = prior['food_reserves'] - spoiled + produced
        requirement = float(population[i])
        if society_on or life_on:
            available_food = float(available[i])
        if society_on:
            requirement *= 1 - policies['policy'][i]['rationing']
        consumed = min(requirement, available_food)
        remaining = max(0., available_food - consumed)
        storage = float(cfg.storage_years + (works['storage_years_bonus'][i] if life_on else 0.))
        reserves = min(remaining, float(population[i]) * storage)
        spoiled += remaining - reserves  # finite storage: surplus cannot hide
        row = {
            'id': sid, 'year': int(sim.year), 'population': int(population[i]), 'food_population': int(population[i]),
            'crops': {name: float(crop_area[i] * CROP_MIX[c]) for c, name in enumerate(CROP_NAMES)},
            'crop_area': float(crop_area[i]), 'pasture_area': float(pasture_claim[i].sum() * area),
            'livestock': float(herd[i]), 'food_reserves': reserves,
            'food_support': min(1.6, available_food / max(1., float(population[i]))),
            'harvest': float(harvest[i]), 'harvest_adequacy': float(harvest[i] / max(1e-12, crop_area[i] * 27.)),
            'foraging': float(foraged[i]), 'hunting': float(hunted[i]), 'fishing': float(fished[i]),
            'livestock_food': float(herd_food[i]), 'food_consumed': consumed, 'food_spoiled': spoiled,
            'food_unmet': max(0., float(population[i]) - consumed), 'food_produced': produced,
            'wood_harvest': float(wood[i]), 'orchard_maturity': float(maturity[i]),
            'standing_crop_food': float(claim_share[i] @ sum(state.crop_growth.values())),
            'food_sent': 0., 'food_received': 0., 'livestock_sent': 0., 'livestock_received': 0.,
            'seasonal_harvest': [{'name': name, 'food': float(seasonal[i, q])} for q, name in enumerate(SEASONS)],
            **{name: float(value[i]) for name, value in means.items()},
        }
        if society_on:
            rationed = max(0., min(float(population[i]), available_food) - consumed)
            row.update(policy=subsistence.public_policy(state, sid),
                       labor_penalty=float(policies['policy'][i]['labor_penalty']),
                       food_imports=float(exchange['imports'][i]), food_exports=float(exchange['exports'][i]),
                       trade_spent=float(exchange['spent'][i]), trade_earned=float(exchange['earned'][i]),
                       transport_loss=float(exchange['losses'][i]), trade=exchange['trades'][i],
                       trade_status=exchange['status'][i], food_requirement=requirement, rationed_food=rationed,
                       irrigation_water=float(policies['water'][i]), policy_cost=float(policies['cost'][i]),
                       crop_conversion_loss=float(crop_conversion[sid]))
            row['food_support'] = max(0., row['food_support'] - .5 * rationed / max(1., float(population[i])))
            row['crops'] = {name: float(crop_area[i] * policies['mix'][i, c]) for c, name in enumerate(CROP_NAMES)}
            row['standing_crop_food'] = float(sum(crop_shares[c][i] @ state.crop_growth[name]
                                                for c, name in enumerate(CROP_NAMES)))
        if life_on:
            row.update(food_sent=float(aid['exports'][i]), food_received=float(aid['imports'][i]),
                aid_imports=float(aid['imports'][i]), aid_exports=float(aid['exports'][i]),
                aid_transport_loss=float(aid['losses'][i]), construction_timber=float(timber[i]),
                storage_capacity=float(population[i])*storage,
                project_irrigation_water=float(project_water[i]) if not society_on else 0.)
        if biodiversity_on:
            row.update(pest_loss=float(pest_loss[i]), disease_loss=float(disease_loss[i]),
                       crop_loss=float(pest_loss[i] + disease_loss[i]))
        state.settlements[sid] = row
        if not society_on and not biodiversity_on:
            _events(sim, state, sid, prior, row, float(_mean(moisture.mean(axis=1), land_weights[i:i + 1])[0]))
    for sid, row in state.settlements.items():
        if sid not in ids:
            row.update(year=int(sim.year), population=0, food_population=0, crop_area=0., pasture_area=0., livestock=0.,
                       harvest=0., food_reserves=0., food_support=0., food_consumed=0., food_unmet=0.,
                       food_produced=0., food_spoiled=0., foraging=0., hunting=0., fishing=0., livestock_food=0.,
                       wood_harvest=0., standing_crop_food=0.)
            row.update(food_sent=0., food_received=0., livestock_sent=0., livestock_received=0.)
            row['crops'] = dict.fromkeys(CROP_NAMES, 0.)
            row['seasonal_harvest'] = [{'name': name, 'food': 0.} for name in SEASONS]
            state.episodes.pop(sid, None)
            if life_on:
                row.update(dict.fromkeys(('aid_imports', 'aid_exports', 'aid_transport_loss',
                    'construction_timber', 'storage_capacity', 'project_irrigation_water'), 0.))
            if society_on:
                row.update(subsistence.defaults(row), policy=subsistence.public_policy(state, sid))
                row['crop_conversion_loss'] = float(crop_conversion[sid])
            if biodiversity_on:
                row.update(pest_loss=0., disease_loss=0., crop_loss=0.)
    if biodiversity_on:
        biota.finish(sim, state)
    if society_on or biodiversity_on:
        for i, sid in enumerate(ids):
            _events(sim, state, int(sid), old[int(sid)], state.settlements[int(sid)],
                    float(_mean(moisture.mean(axis=1), land_weights[i:i + 1])[0]))
    if breeding_on:
        community_economy.finish(sim, ids, selected_harvest, herd_before, herd)
    state.year = sim.year


def _events(sim, state, sid, before, after, moisture):
    episodes = state.episodes.setdefault(sid, {})
    def driver(kind, label, value, unit):
        return {'kind': kind, 'label': label, 'value': float(value), 'unit': unit}
    def crossing(kind, recovery, old_value, value, low, high, drivers, links=()):
        active = kind in episodes
        event_type = kind if value < low and not active else recovery if value > high and active else None
        if event_type is None:
            return
        if event_type == recovery and (sim.cfg.ecology.society_enabled or sim.cfg.ecology.biodiversity_enabled):
            links = [{'source_key': episodes[kind], 'relationship': 'recovered_from',
                      'mechanism': 'The recorded measure crossed the recovery threshold for this earlier crisis.'}]
        key = f'ecology:{sim.year}:{sid}:{event_type}'
        detail = {'key': key, 'before': float(old_value), 'after': float(value),
                  'drivers': drivers, 'links': list(links), 'model': MODEL, 'unit': 'ratio',
                  'threshold': float(low if event_type == kind else high)}
        sim.events.ecology.append({'year': sim.year, 'type': event_type,
                                   'settlement': sid, 'other': None, 'detail': detail})
        if event_type == kind:
            episodes[kind] = key
        else:
            episodes.pop(kind, None)
    if after['crop_area'] > 0:
        drivers = [driver('weather', 'Growing-season moisture', moisture, 'index'),
                  driver('soil', 'Soil fertility', after['soil_fertility'], 'index'),
                  driver('pollination', 'Local pollinator abundance', after['pollinators'], 'biomass index'),
                  driver('harvest', 'Harvested food', after['harvest'], 'person-years')]
        links = []
        if getattr(sim.cfg.ecology, 'biodiversity_enabled', False) and after.get('crop_loss', 0) > 0:
            from . import biota
            drivers += biota.drivers(state, sid)
            links += biota.links(state, sid)
        crossing('harvest_failure', 'harvest_recovered', before['harvest_adequacy'], after['harvest_adequacy'], .55, .75,
                 drivers, links)
    missing_harvest = max(0., after['crop_area'] * 27. - after['harvest'])
    links = []
    # Only a current harvest deficit actually used by this food balance can cite
    # its active episode; chronological proximity alone never makes a link.
    if missing_harvest > 0 and after['food_unmet'] > 0 and 'harvest_failure' in episodes:
        links.append({'source_key': episodes['harvest_failure'], 'relationship': 'contributed_to',
                      'mechanism': 'The crop deficit reduced food entering this year’s consumption and reserve balance.',
                      'contribution': min(missing_harvest, after['food_unmet']), 'unit': 'person-years'})
    crossing('food_shortage', 'food_recovered', before['food_support'], after['food_support'], .85, 1.05,
             [driver('harvest', 'Harvested food', after['harvest'], 'person-years'),
              driver('reserves', 'Reserves entering the year', before['food_reserves'], 'person-years'),
              driver('consumption', 'Annual food requirement', after['population'], 'person-years'),
              driver('shortfall', 'Unmet food requirement', after['food_unmet'], 'person-years')], links)
    target_herd = after['population'] * sim.cfg.ecology.livestock_per_person
    if target_herd > 0:
        crossing('livestock_loss', 'livestock_recovered', before['livestock'] / target_herd,
                 after['livestock'] / target_herd, .6, .85,
                 [driver('grazing', 'Remaining livestock biomass', after['livestock'], 'livestock biomass units')])
    for metric, kind, recovered in (('woodland', 'woodland_depletion', 'woodland_recovered'),
                                    ('wildlife', 'wildlife_depletion', 'wildlife_recovered')):
        base = max(.01, state.baselines[sid][metric])
        crossing(kind, recovered, before[metric] / base, after[metric] / base, .45, .7,
                 [driver('habitat', f'Local {metric} abundance', after[metric], 'index'),
                  driver('land_use', 'Cultivated area', after['crop_area'], 'world square units'),
                  driver('human_harvest', 'Wood withdrawal' if metric == 'woodland' else 'Hunting withdrawal',
                         after['wood_harvest'] if metric == 'woodland' else after['hunting'],
                         'woodland biomass units' if metric == 'woodland' else 'person-years')])


def food_multiplier(sim, ids):
    state = getattr(sim, 'ecology', None)
    ids = np.asarray(ids, dtype=int)
    if state is None:
        return np.ones(ids.shape)
    support = np.array([state.settlements.get(int(sid), {}).get('food_support', 1.) for sid in ids.flat]).reshape(ids.shape)
    dependence = sim.cfg.ecology.food_dependence
    return np.clip((1 - dependence) + dependence * support, .08, 1.6)


def resource_yield(sim, ids):
    state = getattr(sim, 'ecology', None)
    ids = np.asarray(ids, dtype=int)
    if state is None:
        return np.zeros(ids.shape)
    return np.array([max(0., state.settlements.get(int(sid), {}).get('wood_harvest', 0.)
                     - state.settlements.get(int(sid), {}).get('construction_timber', 0.))
                     for sid in ids.flat]).reshape(ids.shape) * sim.cfg.ecology.resource_wealth_gain


def attraction(sim, x, y):
    state = getattr(sim, 'ecology', None)
    if state is None:
        return 0.
    c = min(state.width - 1, max(0, int(x / sim.cfg.world.width * state.width)))
    r = min(state.height - 1, max(0, int(y / sim.cfg.world.height * state.height)))
    cell = r * state.width + c
    return float(state.layers['soil_fertility'][cell] + .4 * state.layers['grass'][cell]
                 + .2 * state.layers['herbivores'][cell])


def settlement_details(sim, sid):
    state = getattr(sim, 'ecology', None)
    return None if state is None or sid not in state.settlements else copy.deepcopy(state.settlements[sid])


def payload(sim):
    state = getattr(sim, 'ecology', None)
    if state is None:
        return {'enabled': False, 'model': MODEL, 'year': int(sim.year), 'source': 'simulation'}
    units = {name: 'cell cover fraction' for name in (*PLANTS, 'crops', 'pasture', 'land_fraction', 'water_fraction')}
    units.update({name: 'aggregate biomass index' for name in (*ANIMALS, 'wildlife', 'fish')})
    units.update({'soil_fertility': 'fertility index [0,1]', 'width': 'cells', 'height': 'cells',
                  'world_width': 'world units', 'world_height': 'world units', 'year': 'simulation years',
                  'id': 'settlement identifier', 'population': 'people at year end',
                  'food_population': 'people fed during the annual food calculation', 'crop_area': 'world square units',
                  'pasture_area': 'world square units', 'settlement.crops': 'world square units per crop',
                  'livestock': 'aggregate livestock biomass units', 'food_support': 'available food / annual need ratio',
                  'harvest_adequacy': 'harvest / normal potential ratio', 'woodland': 'cell cover fraction',
                  'wood_harvest': 'woodland biomass world square units', 'orchard_maturity': 'maturity fraction'})
    units.update({name: 'person-years' for name in ('food_reserves', 'harvest', 'foraging', 'hunting', 'fishing',
        'livestock_food', 'food_consumed', 'food_spoiled', 'food_unmet', 'food_produced', 'food_sent',
        'food_received', 'standing_crop_food', 'seasonal_harvest.food')})
    units.update(livestock_sent='aggregate livestock biomass units', livestock_received='aggregate livestock biomass units')
    layers = {name: values.tolist() for name, values in state.layers.items()}
    layers['wildlife'] = sum(state.layers[name] for name in ('herbivores', 'small_game', 'predators')).tolist()
    layers['land_fraction'] = state.land_fraction.tolist()
    layers['water_fraction'] = state.water_fraction.tolist()
    area = sim.cfg.world.width * sim.cfg.world.height / (state.width * state.height)
    summary = {name: float(np.mean(values)) for name, values in state.layers.items()}
    summary.update(land_area=float(state.land_fraction.sum() * area),
                   water_area=float(state.water_fraction.sum() * area),
                   food_reserves=float(sum(row['food_reserves'] for row in state.settlements.values())),
                   food_produced=float(sum(row['food_produced'] for row in state.settlements.values())),
                   standing_crop_food=float(sum(values.sum() for values in state.crop_growth.values())),
                   livestock=float(sum(row['livestock'] for row in state.settlements.values())))
    units.update({'land_area': 'world square units', 'water_area': 'aquatic habitat world square units',
                  'summary': 'layer means; food/livestock totals; area totals'})
    result = {'enabled': True, 'model': MODEL, 'year': int(state.year), 'source': 'simulation',
            'width': state.width, 'height': state.height, 'world_width': sim.cfg.world.width,
            'world_height': sim.cfg.world.height, 'units': units, 'layers': layers,
            'summary': summary, 'settlements': [copy.deepcopy(state.settlements[sid]) for sid in sorted(state.settlements)]}
    if getattr(state, 'society', None) is not None:
        result['society'] = {'enabled': True, 'model': subsistence.MODEL, 'year': int(state.society['year'])}
        for name in ('food_imports', 'food_exports', 'transport_loss', 'rationed_food', 'food_requirement', 'crop_conversion_loss'):
            units[name] = 'person-years'
            summary[name] = float(sum(row.get(name, 0.) for row in state.settlements.values()))
        for name in ('trade_spent', 'trade_earned', 'policy_cost'):
            units[name] = 'wealth units'
        units.update(irrigation_water='freshwater availability index × world square units',
                     labor_penalty='fraction of annual production forgone',
                     policy='recorded decision with fractional intervention levels',
                     **{'policy.since': 'simulation years', 'policy.shortage_years': 'consecutive years',
                        'policy.crop_mix': 'area fractions in cereals/roots/legumes/orchards order',
                        'policy.irrigation': 'maintained irrigation fraction', 'policy.rationing': 'ration reduction fraction',
                        'policy.protection': 'habitat protection fraction',
                        'trade.food': 'person-years sent or received', 'trade.price': 'wealth per person-year sent',
                        'trade.cost': 'terrain path cost', 'trade.capacity': 'person-years per year',
                        'trade.transport_loss': 'person-years', 'trade.other': 'settlement identifier'})
    if getattr(sim, 'life', None) is not None:
        units.update({name: 'person-years of food' for name in
                      ('aid_imports', 'aid_exports', 'aid_transport_loss', 'storage_capacity')})
        units.update(construction_timber='woodland biomass world square units',
                     project_irrigation_water='freshwater availability index × world square units')
        for name in ('aid_imports', 'aid_exports', 'aid_transport_loss', 'construction_timber', 'project_irrigation_water'):
            summary[name] = float(sum(row.get(name, 0.) for row in state.settlements.values()))
    if getattr(state, 'biodiversity', None) is not None:
        from . import biota
        result['biodiversity'] = biota.payload(state)
        for name in ('pests', 'crop_disease'):
            layers[name] = state.biodiversity[name].tolist()
            units[name] = 'crop-host burden fraction'
        for name in ('pest_loss', 'disease_loss', 'crop_loss'):
            units[name] = 'person-years of standing crops lost'
            summary[name] = float(sum(row.get(name, 0.) for row in state.settlements.values()))
    return result


def validate_state(sim):
    state = getattr(sim, 'ecology', None)
    if state is None:
        if sim.cfg.ecology.enabled:
            raise ValueError('enabled ecology is missing its state')
        return
    if not sim.cfg.ecology.enabled or not isinstance(state, EcologyState):
        raise ValueError('ecology state does not match configuration')
    if type(state.year) is not int or state.year != sim.year:
        raise ValueError('ecology year does not match simulation')
    if any(type(value) is not int or not 8 <= value <= 64 for value in (state.width, state.height)):
        raise ValueError('ecology dimensions must be in [8,64]')
    longest = max(sim.cfg.world.width, sim.cfg.world.height)
    expected = (max(8, round(sim.cfg.ecology.grid_side * sim.cfg.world.width / longest)),
                max(8, round(sim.cfg.ecology.grid_side * sim.cfg.world.height / longest)))
    if (state.width, state.height) != expected:
        raise ValueError('ecology grid does not match configuration')
    size = state.width * state.height
    for name in ('land', 'water', 'land_fraction', 'water_fraction', 'moisture', 'temperature'):
        values = getattr(state, name)
        if not isinstance(values, np.ndarray) or values.shape != (size,) or not np.isfinite(values).all():
            raise ValueError(f'invalid ecology {name} grid')
        if name not in ('land', 'water') and values.dtype.kind != 'f':
            raise ValueError(f'ecology {name} must be a floating grid')
        if np.any(values < 0) or np.any(values > 1):
            raise ValueError(f'out-of-bounds ecology {name}')
    if state.land.dtype != bool or state.water.dtype != bool:
        raise ValueError('ecology habitat masks must be boolean')
    if not np.array_equal(state.land, state.land_fraction > 0) or not np.array_equal(state.water, state.water_fraction > 0):
        raise ValueError('ecology habitat masks disagree with fractions')
    if set(state.layers) != set(LAYERS):
        raise ValueError('ecology layers are incomplete')
    for name, values in state.layers.items():
        limit = state.water_fraction if name == 'fish' else state.land_fraction
        if not isinstance(values, np.ndarray) or values.shape != (size,) or not np.isfinite(values).all():
            raise ValueError(f'invalid ecology {name} layer')
        if values.dtype.kind != 'f':
            raise ValueError(f'ecology {name} must be a floating stock')
        if np.any(values < -1e-10) or np.any(values > limit + 1e-10):
            raise ValueError(f'out-of-bounds ecology {name} stock')
    if np.any(sum(state.layers[name] for name in (*PLANTS, 'crops', 'pasture')) > state.land_fraction + 1e-8):
        raise ValueError('ecology vegetation exceeds available land')
    if not isinstance(state.crop_growth, dict) or set(state.crop_growth) != set(CROP_NAMES):
        raise ValueError('ecology standing crops are incomplete')
    subsistence.validate(sim, state)
    if getattr(sim.cfg.ecology, 'biodiversity_enabled', False) or getattr(state, 'biodiversity', None) is not None:
        from . import biota
        biota.validate(sim, state)
    area = sim.cfg.world.width * sim.cfg.world.height / size
    for i, name in enumerate(CROP_NAMES):
        values = state.crop_growth[name]
        if not isinstance(values, np.ndarray) or values.shape != (size,) or values.dtype.kind != 'f' or not np.isfinite(values).all():
            raise ValueError('invalid ecology standing crop grid')
        crop_cover = (state.society['crop_cover'][name] if getattr(sim.cfg.ecology, 'society_enabled', False)
                      else state.layers['crops'] * CROP_MIX[i])
        if np.any(values < 0) or np.any(values > crop_cover * area * 72 + 1e-8):
            raise ValueError('out-of-bounds ecology standing crops')
    def finite(value):
        if isinstance(value, dict):
            return all(finite(item) for item in value.values())
        if isinstance(value, list):
            return all(finite(item) for item in value)
        return not isinstance(value, (int, float)) or (np.isfinite(value) and value >= 0)
    if not isinstance(state.settlements, dict) or set(state.settlements) != set(range(sim.st.n)) or not finite(state.settlements):
        raise ValueError('invalid ecology settlement records')
    required_numeric = {'crop_area', 'pasture_area', 'livestock', 'food_reserves', 'food_support',
        'harvest', 'harvest_adequacy', 'foraging', 'hunting', 'fishing', 'livestock_food', 'food_consumed',
        'food_spoiled', 'food_unmet', 'food_produced', 'woodland', 'wildlife', 'pollinators', 'soil_fertility',
        'wood_harvest', 'orchard_maturity', 'standing_crop_food', 'food_sent', 'food_received', 'livestock_sent', 'livestock_received'}
    for sid, row in state.settlements.items():
        if not isinstance(row, dict) or not required_numeric <= set(row) or any(type(row[name]) not in (int, float) for name in required_numeric):
            raise ValueError('incomplete ecology settlement metrics')
        if row.get('id') != sid or row.get('year') != sim.year or set(row.get('crops', {})) != set(CROP_NAMES):
            raise ValueError('invalid ecology settlement identity or crops')
        if any(type(row.get(name)) is not int or row[name] < 0 for name in ('population', 'food_population')):
            raise ValueError('invalid ecology settlement population')
        if any(type(value) not in (int, float) for value in row['crops'].values()):
            raise ValueError('invalid ecology cultivated areas')
        seasons = row.get('seasonal_harvest')
        if not isinstance(seasons, list) or len(seasons) != 4 or any(
            not isinstance(season, dict) or season.get('name') != name or type(season.get('food')) not in (int, float)
            for season, name in zip(seasons, SEASONS)):
            raise ValueError('invalid ecology seasonal harvest')
        if not 0 <= row['food_support'] <= 1.6 or not 0 <= row['orchard_maturity'] <= 1:
            raise ValueError('out-of-bounds ecology settlement support')
    if not isinstance(state.baselines, dict) or set(state.baselines) != set(state.settlements):
        raise ValueError('ecology settlement baselines are incomplete')
    for baseline in state.baselines.values():
        if not isinstance(baseline, dict) or set(baseline) != {'woodland', 'wildlife'} or any(
            type(value) not in (int, float) or not np.isfinite(value) or not 0 <= value <= 3
            for value in baseline.values()):
            raise ValueError('invalid ecology settlement baseline')
    if not isinstance(state.episodes, dict):
        raise ValueError('invalid ecology active episodes')
    for sid, episodes in state.episodes.items():
        if sid not in state.settlements or not isinstance(episodes, dict):
            raise ValueError('invalid ecology active episodes')
        for kind, key in episodes.items():
            parts = key.split(':') if isinstance(key, str) else []
            if len(parts) != 4 or parts[0] != 'ecology' or not parts[1].isdigit() or not 0 <= int(parts[1]) <= sim.year or parts[2] != str(sid) or parts[3] != kind:
                raise ValueError('invalid ecology source key')
