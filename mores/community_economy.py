"""Civic affiliations and inherited crop/herd selection, in aggregate game units.

Affiliations are explicit interests, not inferred professions. Varieties alter
stress responses with a peak-output cost; they never create crops or livestock.
All choices are deterministic and consume none of the human simulation RNG.
"""
from __future__ import annotations

import copy
import hashlib

import numpy as np

MODEL = 'community-economy-v1'
GROUPS = ('agrarian', 'trade', 'ritual')
LABELS = ('Agrarian interests', 'Trade interests', 'Ritual interests')
CROPS = ('cereals', 'roots', 'legumes', 'orchards')
OPTIMUM = (.6, .47, .58, .62)
WATER = (.45, .35, .42, .5)
SELECTION_LABOR = .03
SELECTION_INTERVAL = 5


def _state(sim):
    community = getattr(sim, 'community', None)
    return community.get('economy') if community is not None else None


def _roll(sim, person, purpose):
    raw = f'community-economy:{sim.cfg.run.seed}:{person}:{purpose}'.encode()
    return int.from_bytes(hashlib.blake2b(raw, digest_size=8).digest(), 'big') / 2**64


def _new_row(sim, sid):
    temperature, moisture = .5, .5
    if getattr(sim, 'ecology', None) is not None:
        from .ecology import _catchments, _mean
        state = sim.ecology
        weights = _catchments(sim, state, np.array([sid])) * state.land_fraction
        temperature = float(_mean(state.temperature, weights)[0])
        moisture = float(_mean(state.moisture, weights)[0])
    return {'factions': {}, 'crops': {name: {'origin': int(sid),
                'thermal_shift': float(np.clip((temperature - .5) * .08, -.04, .04)),
                'dry_tolerance': float(np.clip((.5 - moisture) * .3, 0, .15)),
                'generation': 0} for name in CROPS},
            'herd': {'origin': int(sid), 'hardiness': float(np.clip((.5 - moisture) * .3, 0, .15)), 'generation': 0},
            'last_decision': None, 'selection_cost': 0., 'selection_labor': 0.,
            'selection_year': None, 'last_selection_year': None, 'last_selection_key': None,
            'selection_decision_key': None,
            'founding_inherited': False,
            'target_temperature': temperature, 'target_moisture': moisture}


def _sync(sim, value):
    old = value['memberships']
    if len(old) < sim.pop.n:
        value['memberships'] = np.pad(old, (0, sim.pop.n - len(old)), constant_values=-1)
    memberships = value['memberships']
    if not sim.cfg.community.factions_enabled:
        memberships[:] = -1
    if sim.cfg.community.factions_enabled:
        for person in np.flatnonzero(memberships < 0):
            parents = [int(p) for p in (sim.pop.mother[person], sim.pop.father[person])
                       if 0 <= p < person and memberships[p] >= 0]
            if parents and _roll(sim, int(person), 'inherit') < sim.cfg.community.faction_inheritance:
                parent = parents[min(len(parents) - 1, int(_roll(sim, int(person), 'parent') * len(parents)))]
                memberships[person] = memberships[parent]
            else:
                draw = _roll(sim, int(person), 'affiliation')
                memberships[person] = 0 if draw < .6 else 1 if draw < .85 else 2
    value['year'] = int(sim.year)
    living = sim.pop.living()
    adults = living[sim.pop.age[living] >= sim.cfg.community.adult_age]
    for sid in range(sim.st.n):
        if sid not in value['settlements']:
            value['settlements'][sid] = _new_row(sim, sid)
        row = value['settlements'][sid]
        local = adults[sim.pop.settlement[adults] == sid]
        factions = {}
        for group, name in enumerate(GROUPS):
            members = local[memberships[local] == group]
            speaker = int(members[np.argmax(sim.pop.age[members])]) if len(members) else None
            factions[name] = {'members': int(len(members)), 'speaker': speaker}
        row['factions'] = factions


def initialize(sim):
    if getattr(sim, 'community', None) is None or not sim.cfg.community.enabled:
        return None
    value = {'model': MODEL, 'year': int(sim.year), 'memberships': np.full(sim.pop.n, -1, dtype=np.int8),
             'settlements': {sid: _new_row(sim, sid) for sid in range(sim.st.n)}}
    _sync(sim, value)
    return value


def refresh(sim):
    value = _state(sim)
    if value is not None:
        _sync(sim, value)


def choose(sim, sid, proposals):
    """One ballot per living adult; a vote never spends caller-owned resources."""
    value = _state(sim)
    if value is None:
        return {'selected': None, 'vote': None}
    refresh(sim)
    if len({p['id'] for p in proposals}) != len(proposals):
        raise ValueError('duplicate community proposal')
    options = sorted(copy.deepcopy(proposals), key=lambda p: p['id'])
    for option in options:
        if (not isinstance(option['id'], str) or type(option['feasible']) is not bool
                or set(option['scores']) != set(GROUPS)
                or any(type(s) not in (int, float) or not np.isfinite(s) for s in option['scores'].values())):
            raise ValueError('invalid community proposal')
    row = value['settlements'][sid]
    counts = {name: row['factions'][name]['members'] for name in GROUPS}
    feasible = [p for p in options if p['feasible']]
    support = dict.fromkeys((p['id'] for p in options), 0)
    for name, count in counts.items():
        if feasible:
            preferred = max(feasible, key=lambda p: (p['scores'][name], -options.index(p)))
            support[preferred['id']] += count
    weights = counts if sim.cfg.community.factions_enabled else dict.fromkeys(GROUPS, 1)
    scored = [{**{k: p[k] for k in ('id', 'feasible', 'scores')}, 'support': support[p['id']],
               'weighted_score': float(sum(weights[g] * p['scores'][g] for g in GROUPS))} for p in options]
    eligible = sum(counts.values())
    candidates = [p for p in scored if p['feasible']]
    winner = (max(candidates, key=lambda p: (p['support'], p['weighted_score'], -scored.index(p)))['id']
              if candidates and (eligible or not sim.cfg.community.factions_enabled) else None)
    vote = {'year': int(sim.year), 'settlement': int(sid), 'eligible': eligible, 'counts': counts,
            'representatives': {g: row['factions'][g]['speaker'] for g in GROUPS},
            'proposals': scored, 'winner': winner}
    row['last_decision'] = copy.deepcopy(vote)
    return {'selected': next((p for p in options if p['id'] == winner), None), 'vote': vote}


def _emit(sim, sid, kind, detail, *, phase='start'):
    from .community import emit
    return emit(sim, sid, kind, detail, phase=phase)


def prepare(sim, state, ids, old, temperature, moisture):
    """Fund selection before production; traits remain unchanged until finish."""
    result = {'cost': np.zeros(len(ids)), 'labor': np.zeros(len(ids)),
              'feed': np.ones(len(ids)), 'products': np.ones(len(ids))}
    value = _state(sim)
    if value is None:
        return result
    refresh(sim)
    from .ecology import _catchments, _mean
    weights = _catchments(sim, state, ids) * state.land_fraction
    local_temp = _mean(temperature.mean(axis=1), weights)
    local_wet = _mean(moisture.mean(axis=1), weights)
    for i, raw in enumerate(ids):
        sid = int(raw)
        row = value['settlements'][sid]
        row.update(selection_cost=0., selection_labor=0., selection_year=None, selection_decision_key=None,
                   target_temperature=float(local_temp[i]), target_moisture=float(local_wet[i]))
        if not sim.cfg.community.breeding_enabled:
            continue
        hardiness = row['herd']['hardiness']
        result['feed'][i] = 1 - .2 * hardiness
        result['products'][i] = 1 - .12 * hardiness
        population = old[sid]['population']
        fee = population * sim.cfg.community.breeding_cost
        stock = old[sid]['crop_area'] > 0 or old[sid]['livestock'] > 0
        due = row['last_selection_year'] is None or sim.year - row['last_selection_year'] >= SELECTION_INTERVAL
        feasible = bool(stock and due and population > 0 and sim.st.wealth[sid] >= fee
                        and sim.cfg.community.breeding_rate > 0)
        decision = choose(sim, sid, [
            {'id': 'select_varieties', 'feasible': feasible, 'scores': {'agrarian': 2., 'trade': .2, 'ritual': .3}},
            {'id': 'retain_resources', 'feasible': True, 'scores': {'agrarian': .2, 'trade': 1., 'ritual': 1.}}])
        if decision['selected'] is None or decision['selected']['id'] != 'select_varieties':
            continue
        sim.st.wealth[sid] -= fee
        row.update(selection_cost=float(fee), selection_labor=SELECTION_LABOR, selection_year=int(sim.year))
        result['cost'][i], result['labor'][i] = fee, SELECTION_LABOR
        # Selection effort lowers this year's products, not an existing stock.
        result['products'][i] *= 1 - SELECTION_LABOR
        row['selection_decision_key'] = _emit(sim, sid, 'faction_decision', {'choice': 'select_varieties', 'vote': decision['vote'],
              'cost': float(fee), 'unit': 'wealth units', 'labor': SELECTION_LABOR,
              'mechanism': 'The recorded decision funded selection labor and husbandry from available wealth.'})
    return result


def crop_response(sim, ids, crop, temperature, moisture, shares):
    """Pure plot-weighted thermal/water response; shared plots retain one stock."""
    value = _state(sim)
    result = np.zeros_like(temperature, dtype=float)
    for i, raw in enumerate(ids):
        row = value['settlements'][int(raw)]
        strain = row['crops'][CROPS[crop]]
        thermal = np.clip(1 - np.abs(temperature - (OPTIMUM[crop] + strain['thermal_shift'])) / .5, 0, 1)
        water = np.clip(moisture / (WATER[crop] * (1 - .2 * strain['dry_tolerance'])), 0, 1.15)
        peak = 1 - .12 * strain['dry_tolerance'] - .08 * abs(strain['thermal_shift']) / .12
        labor = row['selection_labor'] if row['selection_year'] == sim.year else 0.
        result += shares[i] * thermal * water * peak * (1 - labor)
    return result


def finish(sim, ids, harvest_by_crop, herd_before, herd_after):
    value = _state(sim)
    if value is None or not sim.cfg.community.breeding_enabled:
        return
    rate = sim.cfg.community.breeding_rate
    for i, raw in enumerate(ids):
        sid = int(raw)
        row = value['settlements'][sid]
        if row['selection_year'] != sim.year:
            continue
        row['last_selection_year'] = int(sim.year)
        changes = []
        for c, name in enumerate(CROPS):
            if harvest_by_crop[i, c] <= 0:
                continue
            strain = row['crops'][name]
            before = copy.deepcopy(strain)
            shift = float(np.clip(row['target_temperature'] - OPTIMUM[c], -.12, .12))
            dry = float(np.clip((.5 - row['target_moisture']) / .4, 0, 1))
            strain['thermal_shift'] += rate * (shift - strain['thermal_shift'])
            strain['dry_tolerance'] += rate * (dry - strain['dry_tolerance'])
            if strain != before:
                strain['generation'] += 1
                changes.append({'stock': name, 'before': before, 'after': copy.deepcopy(strain)})
        if herd_before[i] > 0 and herd_after[i] > herd_before[i]:
            strain = row['herd']
            before = copy.deepcopy(strain)
            target = float(np.clip((.6 - row['target_moisture']) / .5, 0, 1))
            strain['hardiness'] += rate * (target - strain['hardiness'])
            if strain != before:
                strain['generation'] += 1
                changes.append({'stock': 'livestock', 'before': before, 'after': copy.deepcopy(strain)})
        if changes:
            row['last_selection_key'] = _emit(sim, sid, 'breeding_selected',
                {'changes': changes, 'cost': row['selection_cost'], 'unit': 'wealth units',
                 'links': [{'source_key': row['selection_decision_key'], 'relationship': 'contributed_to',
                            'mechanism': 'The funded selection effort produced these inherited changes.'}],
                 'mechanism': 'Paid selection among harvested crops or a reproducing herd changes inherited stress responses next year, with peak-output tradeoffs.'},
                phase='after_harvest')


def settlement_founded(sim, child, parent, agents):
    value = _state(sim)
    if value is None:
        return
    refresh(sim)
    if (value['settlements'][child]['founding_inherited'] or parent not in value['settlements']
            or getattr(sim, 'ecology', None) is None):
        return
    source = sim.ecology.settlements.get(parent, {})
    received = sim.ecology.settlements.get(child, {})
    if not len(agents) or any(sim.pop.settlement[int(agent)] != child for agent in agents):
        return
    row, origin = value['settlements'][child], value['settlements'][parent]
    row['founding_inherited'] = True
    for name in CROPS:
        # Seed varieties travel among the finite provisions actually received.
        if received.get('food_received', 0.) > 0 and source.get('crops', {}).get(name, 0.) > 0:
            row['crops'][name] = copy.deepcopy(origin['crops'][name])
    if received.get('livestock_received', 0.) > 0:
        row['herd'] = copy.deepcopy(origin['herd'])


def settlement_details(sim, sid):
    value = _state(sim)
    if value is None or sid not in value['settlements']:
        return None
    row = value['settlements'][sid]
    result = {}
    if sim.cfg.community.factions_enabled:
        result['factions'] = [{'id': name, 'label': LABELS[i], **copy.deepcopy(row['factions'][name])}
                              for i, name in enumerate(GROUPS)]
        result['faction_decision'] = copy.deepcopy(row['last_decision'])
    if sim.cfg.community.breeding_enabled:
        result['breeding'] = {'crops': [{'id': name, 'label': name.capitalize(), **copy.deepcopy(row['crops'][name])} for name in CROPS],
            'herd': copy.deepcopy(row['herd']), 'selection_cost': row['selection_cost'],
            'selection_labor': row['selection_labor'], 'last_selection_year': row['last_selection_year']}
        result['breeding']['last_selection_key'] = row['last_selection_key']
    return result


def _validate_vote(sim, sid, vote):
    if vote is None:
        return
    keys = {'year', 'settlement', 'eligible', 'counts', 'representatives', 'proposals', 'winner'}
    if (not isinstance(vote, dict) or set(vote) != keys or type(vote['year']) is not int
            or not 0 <= vote['year'] <= sim.year or type(vote['settlement']) is not int or vote['settlement'] != sid
            or type(vote['eligible']) is not int or not 0 <= vote['eligible'] <= sim.pop.n):
        raise ValueError('invalid civic ballot identity')
    for field in ('counts', 'representatives'):
        if not isinstance(vote[field], dict) or set(vote[field]) != set(GROUPS):
            raise ValueError('invalid civic ballot constituencies')
    if any(type(n) is not int or n < 0 for n in vote['counts'].values()) or sum(vote['counts'].values()) != vote['eligible']:
        raise ValueError('invalid civic ballot population')
    for group, person in vote['representatives'].items():
        if ((vote['counts'][group] == 0 and person is not None)
                or (vote['counts'][group] > 0 and (type(person) is not int or not 0 <= person < sim.pop.n))):
            raise ValueError('invalid civic ballot representative')
    proposals = vote['proposals']
    if not isinstance(proposals, list):
        raise ValueError('invalid civic ballot proposals')
    for proposal in proposals:
        if (not isinstance(proposal, dict) or set(proposal) != {'id', 'feasible', 'scores', 'support', 'weighted_score'}
                or not isinstance(proposal['id'], str) or not proposal['id'] or type(proposal['feasible']) is not bool
                or not isinstance(proposal['scores'], dict) or set(proposal['scores']) != set(GROUPS)
                or any(type(n) not in (int, float) or not np.isfinite(n) for n in proposal['scores'].values())
                or type(proposal['support']) is not int or not 0 <= proposal['support'] <= vote['eligible']
                or type(proposal['weighted_score']) not in (int, float) or not np.isfinite(proposal['weighted_score'])):
            raise ValueError('invalid civic ballot proposal')
    names = [p['id'] for p in proposals]
    if len(set(names)) != len(names) or names != sorted(names):
        raise ValueError('invalid civic ballot ordering')
    feasible = [p for p in proposals if p['feasible']]
    expected = dict.fromkeys(names, 0)
    for group, count in vote['counts'].items():
        if feasible:
            preferred = max(feasible, key=lambda p: (p['scores'][group], -names.index(p['id'])))
            expected[preferred['id']] += count
    if any(p['support'] != expected[p['id']] for p in proposals):
        raise ValueError('civic support differs from the ballots')
    for proposal in proposals:
        total = sum(vote['counts'][g] * proposal['scores'][g] for g in GROUPS)
        balanced = sum(proposal['scores'].values())
        if not np.isclose(proposal['weighted_score'], total) and not (vote['eligible'] == 0 and np.isclose(proposal['weighted_score'], balanced)):
            raise ValueError('invalid civic preference score')
    winner = (max(feasible, key=lambda p: (p['support'], p['weighted_score'], -names.index(p['id'])))['id']
              if feasible else None)
    if vote['winner'] != winner and not (vote['eligible'] == 0 and vote['winner'] is None):
        raise ValueError('civic winner differs from its ballots')


def _valid_source(sim, sid, key, kind, year):
    if key is None:
        return True
    if not isinstance(key, str) or year is None:
        return False
    parts = key.split(':')
    return (len(parts) == 5 and parts[0] == 'community' and parts[1].isdigit()
            and 0 <= int(parts[1]) <= year <= sim.year and parts[2] == str(sid)
            and parts[3] == kind and parts[4].isdigit())


def validate(sim):
    value = _state(sim)
    if value is None:
        if getattr(sim, 'community', None) is not None:
            raise ValueError('community economy is missing')
        return
    if (not isinstance(value, dict) or set(value) != {'model', 'year', 'memberships', 'settlements'}
            or value['model'] != MODEL or type(value['year']) is not int or value['year'] != sim.year):
        raise ValueError('invalid community economy identity')
    memberships = value['memberships']
    allowed = (0, 1, 2) if sim.cfg.community.factions_enabled else (-1,)
    if (not isinstance(memberships, np.ndarray) or memberships.shape != (sim.pop.n,)
            or memberships.dtype != np.dtype('int8') or not np.isin(memberships, allowed).all()):
        raise ValueError('invalid community affiliation')
    if not isinstance(value['settlements'], dict) or set(value['settlements']) != set(range(sim.st.n)):
        raise ValueError('incomplete community economy settlements')
    expected = set(_new_row(sim, 0)) if sim.st.n else set()
    for sid, row in value['settlements'].items():
        if (type(sid) is not int or not isinstance(row, dict) or set(row) != expected
                or not isinstance(row['crops'], dict) or set(row['crops']) != set(CROPS)):
            raise ValueError('invalid community breeding fields')
        for name, strain in [*row['crops'].items(), ('herd', row['herd'])]:
            keys = {'origin', 'generation', 'hardiness'} if name == 'herd' else {'origin', 'generation', 'thermal_shift', 'dry_tolerance'}
            if (not isinstance(strain, dict) or set(strain) != keys or type(strain['origin']) is not int
                    or not 0 <= strain['origin'] < sim.st.n or type(strain['generation']) is not int or strain['generation'] < 0):
                raise ValueError('invalid community variety ancestry')
            bounds = {'hardiness': (0, 1)} if name == 'herd' else {'thermal_shift': (-.12, .12), 'dry_tolerance': (0, 1)}
            for field, (lo, hi) in bounds.items():
                if type(strain[field]) not in (int, float) or not np.isfinite(strain[field]) or not lo <= strain[field] <= hi:
                    raise ValueError('invalid community breeding trait')
        for field in ('selection_cost', 'selection_labor', 'target_temperature', 'target_moisture'):
            if type(row[field]) not in (int, float) or not np.isfinite(row[field]) or row[field] < 0:
                raise ValueError('invalid selection cost or climate')
        if row['selection_labor'] > SELECTION_LABOR or max(row['target_temperature'], row['target_moisture']) > 1:
            raise ValueError('selection exceeds bounds')
        for field in ('selection_year', 'last_selection_year'):
            if row[field] is not None and (type(row[field]) is not int or not 0 <= row[field] <= sim.year):
                raise ValueError('invalid selection year')
        if (not _valid_source(sim, sid, row['last_selection_key'], 'breeding_selected', row['last_selection_year'])
                or not _valid_source(sim, sid, row['selection_decision_key'], 'faction_decision', row['selection_year'])):
            raise ValueError('invalid selection source')
        if row['selection_year'] is not None and (row['selection_decision_key'] is None
                or not row['selection_decision_key'].startswith(f"community:{row['selection_year']}:{sid}:faction_decision:")
                or row['selection_labor'] != SELECTION_LABOR):
            raise ValueError('funded selection lacks its decision source')
        if row['selection_year'] is None and (row['selection_cost'] or row['selection_labor'] or row['selection_decision_key']):
            raise ValueError('selection costs lack their funded year')
        if row['last_selection_key'] is None and any(strain['origin'] == sid and strain['generation'] > 0
                                                   for strain in [*row['crops'].values(), row['herd']]):
            raise ValueError('local selected generations lack their recorded source')
        if type(row['founding_inherited']) is not bool:
            raise ValueError('invalid founding ancestry status')
        _validate_vote(sim, sid, row['last_decision'])
        if not isinstance(row['factions'], dict) or set(row['factions']) != set(GROUPS):
            raise ValueError('invalid community factions')
        for index, name in enumerate(GROUPS):
            group = row['factions'][name]
            members = np.flatnonzero(sim.pop.alive[:sim.pop.n] & (sim.pop.settlement[:sim.pop.n] == sid)
                & (sim.pop.age[:sim.pop.n] >= sim.cfg.community.adult_age) & (memberships == index))
            speaker = int(members[np.argmax(sim.pop.age[members])]) if len(members) else None
            if (not isinstance(group, dict) or set(group) != {'members', 'speaker'}
                    or type(group['members']) is not int or group['members'] != len(members)
                    or group['speaker'] != speaker or (speaker is not None and type(group['speaker']) is not int)):
                raise ValueError('community faction differs from its people')
