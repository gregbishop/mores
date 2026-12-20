"""Named regional species and crop threats for the fictional world model.

Species partition the ecological feeding-group stocks: naming deer cannot create
extra herbivore biomass. Habitat preferences and outbreak rates are explicit game
rules, not calibrated biological forecasts. Nothing consumes the human RNG.
"""
from __future__ import annotations

import copy
import numpy as np

MODEL = 'regional-species-v1'


def _species(ident, label, guild, temperature, moisture, *, zone='land'):
    habitat = 'water' if guild == 'fish' else 'land'
    return {'id': ident, 'label': label, 'guild': guild, 'habitat': habitat,
            'unit': 'cell cover fraction' if guild in ('trees', 'grass', 'flowers') else 'aggregate biomass index',
            'description': 'A regional population within the world’s shared habitat stocks.',
            'temperature': temperature, 'moisture': moisture, 'zone': zone}


SPECIES = (
    _species('oak', 'Oak', 'trees', .6, .65),
    _species('pine', 'Pine', 'trees', .28, .4),
    _species('birch', 'Birch', 'trees', .35, .72),
    _species('acacia', 'Acacia', 'trees', .85, .25),
    _species('meadow_grass', 'Meadow grass', 'grass', .55, .6),
    _species('dry_grass', 'Dryland grass', 'grass', .8, .25),
    _species('sedges', 'Sedges', 'grass', .45, .9),
    _species('clover', 'Clover', 'flowers', .52, .6),
    _species('poppy', 'Wild poppy', 'flowers', .65, .35),
    _species('iris', 'Wild iris', 'flowers', .55, .85),
    _species('deer', 'Deer', 'herbivores', .5, .6),
    _species('wild_goat', 'Wild goat', 'herbivores', .45, .28),
    _species('antelope', 'Antelope', 'herbivores', .78, .3),
    _species('hare', 'Hare', 'small_game', .5, .4),
    _species('wood_mouse', 'Wood mouse', 'small_game', .55, .75),
    _species('quail', 'Quail', 'small_game', .75, .35),
    _species('wolf', 'Wolf', 'predators', .35, .45),
    _species('fox', 'Fox', 'predators', .55, .5),
    _species('wildcat', 'Wildcat', 'predators', .8, .28),
    _species('bumblebee', 'Bumblebee', 'pollinators', .45, .65),
    _species('honeybee', 'Honeybee', 'pollinators', .65, .5),
    _species('butterfly', 'Butterfly', 'pollinators', .8, .6),
    _species('trout', 'Trout', 'fish', .3, .65, zone='freshwater'),
    _species('carp', 'Carp', 'fish', .7, .75, zone='freshwater'),
    _species('herring', 'Herring', 'fish', .4, .5, zone='marine'),
)
PUBLIC_KEYS = ('id', 'label', 'guild', 'habitat', 'unit', 'description')
GROUPS = tuple(sorted({row['guild'] for row in SPECIES}))
THREATS = ('pests', 'crop_disease')


def _preferences(state, temperature, moisture):
    fresh = state.biodiversity['freshwater_fraction']
    marine = state.water_fraction - fresh
    result = {}
    for row in SPECIES:
        habitat = marine if row['zone'] == 'marine' else fresh if row['zone'] == 'freshwater' else state.land_fraction
        fit = np.exp(-2 * (((temperature - row['temperature']) / .4) ** 2
                           + ((moisture - row['moisture']) / .45) ** 2))
        result[row['id']] = habitat * (.001 + fit)
    return result


def _partition(state, temperature, moisture, turnover):
    populations = state.biodiversity['populations']
    preferences = _preferences(state, temperature, moisture)
    for guild in GROUPS:
        ids = [row['id'] for row in SPECIES if row['guild'] == guild]
        target = np.array([preferences[sid] for sid in ids])
        target = np.divide(target, target.sum(axis=0), out=np.zeros_like(target), where=target.sum(axis=0) > 0)
        old = np.array([populations.get(sid, np.zeros_like(state.land_fraction)) for sid in ids])
        previous = np.divide(old, old.sum(axis=0), out=target.copy(), where=old.sum(axis=0) > 0)
        shares = previous * (1 - turnover) + target * turnover
        if guild == 'fish':
            fresh = state.biodiversity['freshwater_fraction']
            for zone, habitat in (('marine', state.water_fraction - fresh), ('freshwater', fresh)):
                indices = [i for i, sid in enumerate(ids) if next(row['zone'] for row in SPECIES if row['id'] == sid) == zone]
                relative = shares[indices]
                relative = np.divide(relative, relative.sum(axis=0), out=np.zeros_like(relative), where=relative.sum(axis=0) > 0)
                share = np.divide(habitat, state.water_fraction, out=np.zeros_like(habitat), where=state.water_fraction > 0)
                shares[indices] = relative * share
        for index, sid in enumerate(ids):
            populations[sid] = shares[index] * state.layers[guild]


def initialize(sim, state):
    if not sim.cfg.ecology.biodiversity_enabled:
        return None
    size = state.width * state.height
    from .subsistence import freshwater
    result = {'model': MODEL, 'year': int(sim.year), 'populations': {},
              'pests': np.zeros(size), 'crop_disease': np.zeros(size),
              'rates': {kind: np.zeros((4, 4, size)) for kind in THREATS},
              'losses': {kind: np.zeros(size) for kind in THREATS},
              'episodes': {}, 'settlements': {},
              'freshwater_fraction': freshwater(sim, state),
              'temperature': state.temperature.copy(), 'moisture': state.moisture.copy()}
    # The initializer returns state and never changes human simulation facts.
    previous = getattr(state, 'biodiversity', None)
    state.biodiversity = result
    for row in state.settlements.values():
        for metric in ('pest_loss', 'disease_loss', 'crop_loss'):
            row.setdefault(metric, 0.)
    _partition(state, state.temperature, state.moisture, 1.)
    _local_values(sim, state, events=False)
    state.biodiversity = previous
    return result


def disable(state):
    state.biodiversity = None
    for row in state.settlements.values():
        for key in ('biodiversity', 'pest_loss', 'disease_loss', 'crop_loss'):
            row.pop(key, None)


def prepare(sim, state, temperature, moisture):
    bio = getattr(state, 'biodiversity', None)
    if bio is None:
        return
    cfg = sim.cfg.ecology
    bio['year'] = int(sim.year)
    bio['temperature'] = np.mean(temperature, axis=1)
    bio['moisture'] = np.mean(moisture, axis=1)
    for loss in bio['losses'].values():
        loss.fill(0.)
    host = np.divide(state.layers['crops'], state.land_fraction, out=np.zeros_like(state.land_fraction), where=state.land)
    cells = np.arange(host.size)
    cycle = .5 + .5 * np.sin(sim.year * .77 + cells * .37 + (sim.cfg.run.seed % 1009) * .013)
    # Wild habitat supports natural enemies; greater cultivated concentration
    # creates connected host habitat. Existing burden also survives between years.
    enemies = np.clip((state.layers['small_game'] + state.layers['predators']) / np.maximum(state.land_fraction, 1e-12), 0, 1)
    temperature_fit = np.clip(1 - np.abs(bio['temperature'] - .68) / .55, 0, 1)
    pest_target = np.clip(cfg.pest_pressure * (host > 0) * temperature_fit
                          * (.2 + 1.2 * cycle + host) * (1 - .6 * enemies), 0, .9)
    disease_target = np.clip(cfg.crop_disease_pressure * (host > 0)
                             * bio['moisture'] * temperature_fit * (.4 + cycle + host), 0, .9)
    bio['pests'] = np.where(host > 0, .35 * bio['pests'] + .65 * pest_target, 0.) if cfg.pest_pressure else np.zeros_like(host)
    bio['crop_disease'] = np.where(host > 0, .5 * bio['crop_disease'] + .5 * disease_target, 0.) if cfg.crop_disease_pressure else np.zeros_like(host)
    pest_susceptibility = (.8, .45, .55, .65)
    disease_susceptibility = (.7, .6, .4, .55)
    for season in range(4):
        warmth = np.clip(1 - np.abs(temperature[:, season] - .65) / .5, 0, 1)
        damp = np.clip(moisture[:, season], 0, 1)
        for crop in range(4):
            bio['rates']['pests'][season, crop] = bio['pests'] * warmth * pest_susceptibility[crop] * .3
            bio['rates']['crop_disease'][season, crop] = bio['crop_disease'] * damp * warmth * disease_susceptibility[crop] * .3


def crop_losses(state, season, crop, stock):
    bio = getattr(state, 'biodiversity', None)
    if bio is None:
        return {kind: np.zeros_like(stock) for kind in THREATS}
    rates = {kind: bio['rates'][kind][season, crop] for kind in THREATS}
    total = sum(rates.values())
    scale = np.maximum(total, 1.)
    return {kind: np.maximum(stock, 0.) * rate / scale for kind, rate in rates.items()}


def _local_values(sim, state, *, events):
    from .ecology import _catchments, _mean
    bio = state.biodiversity
    ids = np.arange(sim.st.n, dtype=int)
    weights = _catchments(sim, state, ids)
    host_weights = weights * (state.layers['crops'] > 0)
    local = {kind: _mean(bio[kind], host_weights) for kind in THREATS}
    species = {row['id']: _mean(bio['populations'][row['id']], weights) for row in SPECIES}
    alive = set(sim.st.living().tolist())
    for index, sid in enumerate(ids):
        sid = int(sid)
        before = bio['settlements'].get(sid, {})
        current = {'species': [{**{key: row[key] for key in ('id', 'label', 'unit')},
                               'value': float(species[row['id']][index])} for row in SPECIES],
                   **{kind: float(local[kind][index]) for kind in THREATS}}
        bio['settlements'][sid] = current
        if sid in state.settlements:
            state.settlements[sid]['biodiversity'] = copy.deepcopy(current)
        if sid not in alive:
            bio['episodes'].pop(sid, None)
            continue
        if not events:
            continue
        episodes = bio['episodes'].setdefault(sid, {})
        row = state.settlements.get(sid, {})
        for kind, outbreak, recovered, metric in (
                ('pests', 'pest_outbreak', 'pests_receded', 'pest_loss'),
                ('crop_disease', 'crop_disease_outbreak', 'crop_disease_receded', 'disease_loss')):
            old, value = before.get(kind, 0.), current[kind]
            damage = float(row.get(metric, 0.))
            event_type = outbreak if value > .17 and damage > 0 and kind not in episodes else recovered if value < .075 and kind in episodes else None
            if event_type is None:
                continue
            key = f'biota:{sim.year}:{sid}:{event_type}'
            links = ([{'source_key': episodes[kind], 'relationship': 'recovered_from',
                       'mechanism': 'The recorded crop threat receded below its recovery threshold.'}]
                     if event_type == recovered else [])
            detail = {'key': key, 'model': MODEL, 'before': float(old), 'after': value,
                      'unit': 'crop-host burden fraction', 'threshold': .17 if event_type == outbreak else .075,
                      'drivers': [{'kind': kind, 'label': 'Crop pest burden' if kind == 'pests' else 'Crop disease burden',
                                   'value': value, 'unit': 'crop-host burden fraction'},
                                  {'kind': 'crop_loss', 'label': 'Food lost from standing crops', 'value': damage, 'unit': 'person-years'}],
                      'links': links}
            sim.events.biota.append({'year': sim.year, 'type': event_type, 'settlement': sid, 'other': None, 'detail': detail})
            if event_type == outbreak:
                episodes[kind] = key
            else:
                episodes.pop(kind, None)


def finish(sim, state):
    bio = getattr(state, 'biodiversity', None)
    if bio is None:
        return
    bio['year'] = int(sim.year)
    _partition(state, bio['temperature'], bio['moisture'], sim.cfg.ecology.species_turnover)
    _local_values(sim, state, events=True)


def refresh_local(sim, state):
    """Refresh census habitat and new founders without emitting annual events."""
    if getattr(state, 'biodiversity', None) is None:
        return
    for row in state.settlements.values():
        for metric in ('pest_loss', 'disease_loss', 'crop_loss'):
            row.setdefault(metric, 0.)
    _local_values(sim, state, events=False)


def drivers(state, sid):
    if getattr(state, 'biodiversity', None) is None:
        return []
    row = state.settlements.get(int(sid), {})
    return [{'kind': key, 'label': label, 'value': float(row[key]), 'unit': 'person-years'}
            for key, label in (('pest_loss', 'Food lost to crop pests'), ('disease_loss', 'Food lost to crop disease'))
            if float(row.get(key, 0.)) > 0]


def links(state, sid):
    bio = getattr(state, 'biodiversity', None)
    if bio is None:
        return []
    row = state.settlements.get(int(sid), {})
    episodes = bio['episodes'].get(int(sid), {})
    return [{'source_key': episodes[kind], 'relationship': 'contributed_to',
             'mechanism': 'Recorded crop damage reduced food available for the harvest.'}
            for kind, metric in (('pests', 'pest_loss'), ('crop_disease', 'disease_loss'))
            if kind in episodes and float(row.get(metric, 0.)) > 0]


def payload(state):
    bio = getattr(state, 'biodiversity', None)
    if bio is None:
        return {'enabled': False}
    return {'enabled': True, 'model': MODEL, 'year': bio['year'],
            'species': [{key: row[key] for key in PUBLIC_KEYS} for row in SPECIES],
            'populations': {sid: values.tolist() for sid, values in bio['populations'].items()},
            'summary': {row['id']: float(bio['populations'][row['id']].sum()
                        / max(1e-12, (state.water_fraction if row['habitat'] == 'water' else state.land_fraction).sum()))
                        for row in SPECIES}}


def validate(sim, state):
    bio = getattr(state, 'biodiversity', None)
    if bio is None:
        if sim.cfg.ecology.biodiversity_enabled:
            raise ValueError('enabled biodiversity is missing')
        return
    if (not isinstance(bio, dict) or not sim.cfg.ecology.biodiversity_enabled
            or bio.get('model') != MODEL or type(bio.get('year')) is not int or bio['year'] != sim.year):
        raise ValueError('biodiversity identity does not match')
    required = {'model', 'year', 'populations', 'rates', 'losses', 'episodes', 'settlements',
                'pests', 'crop_disease', 'temperature', 'moisture', 'freshwater_fraction'}
    if set(bio) != required or any(not isinstance(bio[key], dict)
                                  for key in ('populations', 'rates', 'losses', 'episodes', 'settlements')):
        raise ValueError('invalid biodiversity state fields')
    if set(bio['rates']) != set(THREATS) or set(bio['losses']) != set(THREATS):
        raise ValueError('invalid biodiversity threat fields')
    size = state.width * state.height
    if set(bio['populations']) != {row['id'] for row in SPECIES}:
        raise ValueError('regional species are incomplete')
    def array(values, shape, upper=None):
        if (not isinstance(values, np.ndarray) or values.shape != shape or values.dtype.kind != 'f'
                or not np.isfinite(values).all() or np.any(values < 0)
                or (upper is not None and np.any(values > upper + 1e-10))):
            raise ValueError('invalid biodiversity grid')
    for name in ('pests', 'crop_disease', 'temperature', 'moisture'):
        array(bio[name], (size,), 1.)
    from .subsistence import freshwater
    array(bio['freshwater_fraction'], (size,), state.water_fraction)
    if not np.allclose(bio['freshwater_fraction'], freshwater(sim, state), atol=1e-10, rtol=1e-10):
        raise ValueError('biodiversity freshwater habitat disagrees with terrain')
    for kind in THREATS:
        array(bio['rates'][kind], (4, 4, size), 1.)
        array(bio['losses'][kind], (size,))
    for row in SPECIES:
        fresh = bio['freshwater_fraction']
        habitat = state.water_fraction - fresh if row['zone'] == 'marine' else fresh if row['zone'] == 'freshwater' else state.land_fraction
        array(bio['populations'][row['id']], (size,), habitat)
    for guild in GROUPS:
        if not np.allclose(sum(bio['populations'][row['id']] for row in SPECIES if row['guild'] == guild), state.layers[guild], atol=1e-9, rtol=1e-9):
            raise ValueError('regional species do not conserve guild stocks')
    for sid, episodes in bio['episodes'].items():
        if type(sid) is not int or sid not in state.settlements or not isinstance(episodes, dict):
            raise ValueError('invalid biodiversity episode')
        for kind, key in episodes.items():
            parts = key.split(':') if isinstance(key, str) else []
            expected = 'pest_outbreak' if kind == 'pests' else 'crop_disease_outbreak'
            if (kind not in THREATS or len(parts) != 4 or parts[0] != 'biota'
                    or not parts[1].isdigit() or not 0 <= int(parts[1]) <= sim.year
                    or parts[2] != str(sid) or parts[3] != expected):
                raise ValueError('invalid biodiversity source key')
    if set(bio['settlements']) != set(state.settlements):
        raise ValueError('incomplete local biodiversity')
    for sid, local in bio['settlements'].items():
        if type(sid) is not int or sid not in state.settlements or not isinstance(local, dict):
            raise ValueError('invalid local biodiversity')
        species = local.get('species')
        if not isinstance(species, list) or len(species) != len(SPECIES):
            raise ValueError('invalid local species catalog')
        for row, expected in zip(species, SPECIES):
            if (not isinstance(row, dict) or any(row.get(key) != expected[key] for key in ('id', 'label', 'unit'))
                    or type(row.get('value')) not in (int, float)
                    or not np.isfinite(row['value']) or not 0 <= row['value'] <= 1 + 1e-10):
                raise ValueError('invalid local species value')
        for kind in THREATS:
            if type(local.get(kind)) not in (int, float) or not np.isfinite(local[kind]) or not 0 <= local[kind] <= 1:
                raise ValueError('invalid local crop threat')
        if state.settlements[sid].get('biodiversity') != local:
            raise ValueError('local biodiversity disagrees with the census')
