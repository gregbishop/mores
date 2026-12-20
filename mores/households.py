"""Persistent co-resident households, personal nutrition and actual movement.

Initial co-residence is a modeled domestic grouping, never invented parentage.
Food is an allocation of ecology's already consumed annual supply. This module
does not debit that food again. Migration transfers only remaining stores.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import hashlib
import math
import re

import numpy as np

MODEL = 'households-v1'
_ARRAYS = {'membership': (-1, np.int64), 'nutrition': (1., np.float64),
           'deficit_years': (0, np.int32), 'last_fed_year': (-1, np.int32),
           'food_ratio': (1., np.float64), 'observed_home': (-1, np.int32),
           'refuge_origin': (-1, np.int32), 'displaced_since': (-1, np.int32),
           'last_move_year': (-1, np.int32), 'last_move_destination': (-1, np.int32),
           'impaired': (False, np.bool_)}


def enabled(sim):
    cfg = getattr(sim.cfg, 'life', None)
    return bool(cfg and cfg.enabled and cfg.households_enabled)


def _state(sim):
    return (getattr(sim, 'life', None) or {}).get('households') if enabled(sim) else None


def _draw(sim, purpose, *identity):
    value = ':'.join(map(str, (sim.cfg.run.seed, MODEL, sim.year, purpose, *identity)))
    return int.from_bytes(hashlib.blake2b(value.encode(), digest_size=8).digest(), 'big') / 2**64


def _emit(sim, sid, kind, detail, *, other=None, phase='end'):
    from .life import emit
    return emit(sim, sid, kind, detail, other=other, phase=phase)


def _link(key, mechanism):
    return [{'source_key': key, 'relationship': 'contributed_to', 'mechanism': mechanism}] if key else []


def _group(state, sid, year, formation):
    hid = state['next_id']
    state['next_id'] += 1
    state['groups'][hid] = {'id': hid, 'formed_year': int(year), 'formation': formation,
        'home': int(sid), 'locations': [int(sid)], 'separated_since': None,
        'separation_key': None, 'hunger_keys': {}, 'flight_keys': {}, 'blocked_returns': {},
        'last_move_key': None, 'last_return_key': None, 'last_reunion_key': None,
        'return_blocked_key': None, 'last_move': None}
    return hid


def initialize(sim):
    if not enabled(sim):
        return None
    value = {'model': MODEL, 'year': int(sim.year), 'activated_at': int(sim.year),
             'next_id': 0, 'groups': {}, 'food_year': -1, 'allocations': {}}
    for name, (default, dtype) in _ARRAYS.items():
        value[name] = np.full(sim.pop.n, default, dtype=dtype)
    living = sim.pop.living()
    # Preserve recorded, co-resident parent/child ties if enabled on a branch.
    parents = {int(pid): int(pid) for pid in living}

    def root(pid):
        while parents[pid] != pid:
            parents[pid] = parents[parents[pid]]
            pid = parents[pid]
        return pid

    for pid in living:
        for parent in (sim.pop.mother[pid], sim.pop.father[pid]):
            if int(parent) in parents and sim.pop.settlement[parent] == sim.pop.settlement[pid]:
                a, b = root(int(pid)), root(int(parent))
                parents[max(a, b)] = min(a, b)
    components = {}
    for pid in living:
        components.setdefault(root(int(pid)), []).append(int(pid))
    singles = {}
    for members in components.values():
        sid = int(sim.pop.settlement[members[0]])
        if len(members) == 1:
            singles.setdefault(sid, []).extend(members)
        else:
            hid = _group(value, sid, sim.year, 'recorded_kin')
            value['membership'][members] = hid
    # Unrelated founders are explicitly co-residents, in bounded groups of four.
    for sid, members in sorted(singles.items()):
        for index in range(0, len(members), 4):
            hid = _group(value, sid, sim.year, 'co_resident')
            value['membership'][members[index:index + 4]] = hid
    value['observed_home'][living] = sim.pop.settlement[living]
    return value


def reconcile(sim):
    if not getattr(sim, 'life', None):
        return
    if not enabled(sim):
        sim.life['households'] = None
    elif sim.life.get('households') is None:
        sim.life['households'] = initialize(sim)
    else:
        _sync(sim)


def _sync(sim):
    state = _state(sim)
    if state is None:
        return
    old = len(state['membership'])
    for name, (default, dtype) in _ARRAYS.items():
        if sim.pop.n > old:
            state[name] = np.concatenate((state[name], np.full(sim.pop.n - old, default, dtype=dtype)))
    for pid_raw in sim.pop.living():
        pid = int(pid_raw)
        if state['membership'][pid] >= 0:
            continue
        mother = int(sim.pop.mother[pid])
        if 0 <= mother < len(state['membership']) and state['membership'][mother] >= 0:
            state['membership'][pid] = state['membership'][mother]
            state['refuge_origin'][pid] = state['refuge_origin'][mother]
            state['displaced_since'][pid] = state['displaced_since'][mother]
        else:
            sid = int(sim.pop.settlement[pid])
            state['membership'][pid] = _group(state, sid, sim.year, 'co_resident')
        state['observed_home'][pid] = sim.pop.settlement[pid]
    state['year'] = int(sim.year)


def _members(sim):
    state = _state(sim)
    result = {}
    for pid in sim.pop.living():
        result.setdefault(int(state['membership'][pid]), []).append(int(pid))
    return {hid: np.array(ids, dtype=np.int64) for hid, ids in result.items()}


def _food_source(sim, sid):
    ecology = getattr(sim, 'ecology', None)
    return ecology.episodes.get(sid, {}).get('food_shortage') if ecology is not None else None


def after_harvest(sim):
    state = _state(sim)
    if state is None:
        return
    _sync(sim)
    eco = getattr(sim, 'ecology', None)
    if eco is None:
        state['food_year'], state['allocations'] = -1, {}
        return
    if state['food_year'] == sim.year:
        return
    state['food_year'] = int(sim.year)
    state['allocations'] = {}
    living = sim.pop.living()
    cfg = sim.cfg.life
    for sid_raw in sim.st.living():
        sid = int(sid_raw)
        agents = living[sim.pop.settlement[living] == sid]
        row = eco.settlements.get(sid)
        if not len(agents) or row is None:
            continue
        supplied = max(0., float(row['food_consumed']))
        denominator = int(row['food_population'])
        food = min(1., supplied / max(1, denominator, len(agents)))
        personal_food = None
        if cfg.relationships_enabled:
            from .relationships import redistribute_rations
            personal_food = redistribute_rations(sim, sid, agents, food)
        allocated = float(food * len(agents))
        state['allocations'][sid] = {'year': int(sim.year), 'food_population': denominator,
            'recipients': agents.tolist(), 'food_consumed': supplied, 'food_allocated': allocated,
            'unallocated': max(0., supplied - allocated), 'food_per_person': food}
        state['last_fed_year'][agents] = sim.year
        state['food_ratio'][agents] = food
        if personal_food is not None:
            state['food_ratio'][agents] = personal_food
            insufficient = agents[personal_food < 1.-1e-12]
            sufficient = agents[personal_food >= 1.-1e-12]
            state['deficit_years'][insufficient] += 1
            state['deficit_years'][sufficient] = 0
            state['nutrition'][insufficient] = np.maximum(0., state['nutrition'][insufficient] - cfg.nutrition_decline*(1.-state['food_ratio'][insufficient]))
            state['nutrition'][sufficient] = np.minimum(1., state['nutrition'][sufficient] + cfg.nutrition_recovery)
            state['allocations'][sid]['personal_allocations'] = [
                {'person':int(person),'food':float(amount)} for person,amount in zip(agents,personal_food)]
        elif food < 1. - 1e-12:
            state['deficit_years'][agents] += 1
            state['nutrition'][agents] = np.maximum(0., state['nutrition'][agents] - cfg.nutrition_decline * (1. - food))
        else:
            state['deficit_years'][agents] = 0
            state['nutrition'][agents] = np.minimum(1., state['nutrition'][agents] + cfg.nutrition_recovery)
        newly_impaired = agents[(state['deficit_years'][agents] >= 2) & (state['nutrition'][agents] < .85)]
        state['impaired'][newly_impaired] = True
        healed = agents[(state['nutrition'][agents] >= .85) & (state['deficit_years'][agents] == 0)]
        state['impaired'][healed] = False
    for hid, members in _members(sim).items():
        group = state['groups'][hid]
        for sid_raw in np.unique(sim.pop.settlement[members]):
            sid = int(sid_raw)
            agents = members[sim.pop.settlement[members] == sid]
            nutrition = float(state['nutrition'][agents].mean())
            deprived = agents[(state['deficit_years'][agents] >= 2) & (state['nutrition'][agents] < .85)]
            if len(deprived) and sid not in group['hunger_keys']:
                group['hunger_keys'][sid] = _emit(sim, sid, 'household_hunger', {
                    'household': hid, 'agents': agents.tolist(), 'affected': deprived.tolist(),
                    'nutrition': nutrition, 'deficit_years': int(state['deficit_years'][agents].max()),
                    'food_per_person': float(state['food_ratio'][agents].mean()),
                    'links': _link(_food_source(sim, sid), 'Recorded food shortage left household members below their annual food need.')}, phase='after_harvest')
            elif sid in group['hunger_keys'] and nutrition >= .85 and np.all(state['food_ratio'][agents] >= 1. - 1e-12):
                key = group['hunger_keys'].pop(sid)
                _emit(sim, sid, 'household_recovered', {'household': hid, 'agents': agents.tolist(),
                    'nutrition': nutrition, 'links': _link(key, 'Adequate recorded consumption restored the household after this hunger episode.')}, phase='after_harvest')
            vulnerable = agents[(state['deficit_years'][agents] >= 2) &
                                (state['nutrition'][agents] <= cfg.starvation_threshold)]
            dead, risks = [], []
            for pid in vulnerable:
                probability = cfg.starvation_risk * max(0., 1. - state['nutrition'][pid] / max(cfg.starvation_threshold, 1e-12))
                draw = _draw(sim, 'starvation', int(pid))
                if draw < probability:
                    dead.append(int(pid))
                    risks.append({'person': int(pid), 'nutrition': float(state['nutrition'][pid]),
                                  'deficit_years': int(state['deficit_years'][pid]), 'probability': float(probability), 'draw': draw})
            if dead:
                sim._record_deaths(np.array(dead, dtype=np.int64))
                _emit(sim, sid, 'starvation_deaths', {'household': hid, 'agents': dead, 'killed': len(dead),
                    'risks': risks, 'links': _link(group['hunger_keys'].get(sid),
                    'Sustained insufficient consumption reduced these recorded people to the starvation threshold.')}, phase='after_harvest')


def _person_multiplier(sim, ids):
    state = _state(sim)
    ids = np.asarray(ids, dtype=np.int64)
    if state is None or getattr(sim, 'ecology', None) is None:
        return np.ones(ids.shape)
    _sync(sim)
    nutrition = state['nutrition'][ids]
    return np.where(state['impaired'][ids], np.maximum(.25, nutrition), 1.)


def fertility_multiplier(sim, person_ids):
    return _person_multiplier(sim, person_ids)


def nutrition_multiplier(sim, settlement_ids):
    ids = np.asarray(settlement_ids, dtype=np.int64)
    result = np.ones(ids.shape)
    if _state(sim) is None:
        return result
    living = sim.pop.living()
    multipliers = _person_multiplier(sim, living)
    for index, sid in np.ndenumerate(ids):
        held = sim.pop.settlement[living] == sid
        if held.any():
            result[index] = float(multipliers[held].mean())
    return result


def _support(sim, sid):
    eco = getattr(sim, 'ecology', None)
    if eco is None:
        return 1.
    return float(eco.settlements.get(sid, {}).get('food_support', 0.))


def _occupied(sim, sid):
    return 0 <= sid < sim.st.n and bool(sim.st.alive[sid]) and bool(np.any(sim.pop.alive[:sim.pop.n] & (sim.pop.settlement[:sim.pop.n] == sid)))


def _safe(sim, sid):
    return _occupied(sim, sid) and sim.st.conqueror[sid] < 0 and _support(sim, sid) >= .85


def _reachable(sim, origin, destination, distance, cache):
    if origin == destination or not _occupied(sim, destination):
        return False
    if math.hypot(sim.st.x[origin] - sim.st.x[destination], sim.st.y[origin] - sim.st.y[destination]) > distance:
        return False
    if sim.field is None:
        return True
    # Use the existing deterministic travel costs; a straight line across a
    # mountain/sea is not evidence of a reachable refuge. Cache only this call.
    from .trade import _search, route
    cfg = replace(sim.cfg.trade, range=float(distance))
    start = (float(sim.st.x[origin]), float(sim.st.y[origin]))
    end = (float(sim.st.x[destination]), float(sim.st.y[destination]))
    key = (origin, distance)
    if key not in cache:
        cache[key] = _search(sim.field, sim.field.cell_of(*start), cfg)
    found = route(sim.field, start, end, cfg, search=cache[key])
    return found is not None and found['cost'] <= distance


def _transfer(sim, origin, destination, count, population):
    proportion = min(1., count / max(1, population))
    result = {}
    before_source, before_target = float(sim.st.wealth[origin]), float(sim.st.wealth[destination])
    amount = max(0., before_source * proportion)
    sim.st.wealth[origin] -= amount
    sim.st.wealth[destination] += amount
    result['wealth'] = {'amount': amount, 'unit': 'wealth units', 'source_before': before_source,
        'source_after': float(sim.st.wealth[origin]), 'recipient_before': before_target,
        'recipient_after': float(sim.st.wealth[destination])}
    eco = getattr(sim, 'ecology', None)
    if eco is not None:
        source, target = eco.settlements[origin], eco.settlements[destination]
        for stock, name, unit in (('food_reserves', 'food', 'person-years'),
                                  ('livestock', 'livestock', 'aggregate livestock biomass units')):
            before_source, before_target = float(source[stock]), float(target[stock])
            amount = max(0., before_source * proportion)
            if name == 'food':
                current_count = int(sim.settlement_counts()[destination])
                future_count = current_count + count
                storage_years = sim.cfg.ecology.storage_years
                works = (getattr(sim, 'life', None) or {}).get('construction')
                if works is not None:
                    from .construction import effects
                    bonus = float(effects(sim, np.array([destination]))['storage_years_bonus'][0])
                    capacity = works['settlements'][destination]['structures']['granary']['capacity']
                    before_share = min(1., capacity / max(1, current_count))
                    after_share = min(1., capacity / max(1, future_count))
                    storage_years += bonus * after_share / before_share if before_share else 0.
                amount = min(amount, max(0., future_count * storage_years - before_target))
            source[stock] -= amount
            target[stock] += amount
            source[name + '_sent'] += amount
            target[name + '_received'] += amount
            result[name] = {'amount': float(amount), 'unit': unit, 'source_before': before_source,
                'source_after': float(source[stock]), 'recipient_before': before_target,
                'recipient_after': float(target[stock])}
    return result


def _move(sim, hid, agents, origin, destination, reason, links, *, decision=None):
    from .engine import MigrationBatch, ACQUIRED_MIGRATION
    state = _state(sim)
    group = state['groups'][hid]
    population = int(sim.settlement_counts()[origin])
    transfers = _transfer(sim, origin, destination, len(agents), population)
    origins = np.full(len(agents), origin, dtype=np.int32)
    destinations = np.full(len(agents), destination, dtype=np.int32)
    sim.pop.settlement[agents] = destination
    sim.pop.acquired[agents, :] = ACQUIRED_MIGRATION
    sim.events.migrations += len(agents)
    sim.events.moved.append(MigrationBatch(agents=agents.copy(), origin=origins, destination=destinations))
    state['last_move_year'][agents] = sim.year
    state['last_move_destination'][agents] = destination
    kind = 'household_returned' if reason == 'homecoming' else 'household_fled' if reason in ('hunger', 'occupation') else 'household_moved'
    key = _emit(sim, origin, kind, {'household': hid, 'agents': agents.tolist(),
        'origin': origin, 'destination': destination, 'home': group['home'], 'reason': reason,
        'nutrition': float(state['nutrition'][agents].mean()), 'transfers': transfers, 'links': links,
        **({'occupation_decision': decision} if decision is not None else {})}, other=destination)
    group['last_move_key'] = key
    group['last_move'] = {'year': int(sim.year), 'origin': origin, 'destination': destination,
                         'reason': reason, 'agents': agents.tolist(), 'event_key': key}
    if kind == 'household_fled':
        new_refugees = agents[state['refuge_origin'][agents] < 0]
        state['refuge_origin'][new_refugees] = origin
        state['displaced_since'][new_refugees] = sim.year
        group['flight_keys'][origin] = key
        from . import homecoming
        homecoming.adopt(sim, hid, new_refugees, origin, key)
    elif reason == 'homecoming':
        group['last_return_key'] = key
        from . import homecoming
        homecoming.record_return(sim, hid, agents, destination, key)
        returned = agents[state['refuge_origin'][agents] == destination]
        state['refuge_origin'][returned] = -1
        state['displaced_since'][returned] = -1
    if getattr(sim, 'community', None) is not None:
        from .community import people_moved
        people_moved(sim, agents, origins, destinations)


def _departure_restriction(sim, origin, agents):
    if (getattr(sim, 'life', None) or {}).get('construction') is None:
        return None
    from .construction import departure_restriction
    return departure_restriction(sim, origin, agents)


def _return_blocked(sim, hid, agents, host, home, *, episode=None):
    """One finite refusal per displacement episode; no invented extra work."""
    group = _state(sim)['groups'][hid]
    flight = episode['flight_key'] if episode is not None else group['flight_keys'].get(home)
    refusals = episode['blocked_returns'] if episode is not None else group['blocked_returns']
    refusal = refusals.get(home)
    restriction = _departure_restriction(sim, host, agents)
    if not restriction:
        return False
    identity = restriction.get('project_key') or restriction.get('source_key')
    if refusal is not None and refusal['flight_key'] == flight:
        return sim.year < refusal['blocked_until'] and refusal['host'] == host and refusal['project_identity'] == identity
    adults = agents[sim.pop.age[agents] >= sim.cfg.life.adult_age]
    duration = min(2, max(0, int(restriction['remaining_years'])))
    labor = float(restriction['labor_fraction'])
    source = restriction.get('event_key') or restriction.get('source_key')
    if not len(adults) or duration <= 0 or labor <= 0. or not source:
        return False
    record = {'household': hid, 'agents': agents.tolist(), 'adults': adults.tolist(),
        'host': host, 'home': home, 'since': int(sim.year), 'blocked_until': int(sim.year + duration),
        'flight_key': flight, 'project_key': source, 'project_identity': identity, 'labor_fraction': labor,
        'remaining_years': duration, 'reason': restriction['reason'],
        'consequence': 'An otherwise feasible homecoming is delayed; retained adults remain subject to the host project’s actual funded labor. No extra labor is charged here.',
        'links': _link(source, 'The host retained these displaced adults for its recorded unfinished construction project.')}
    if sim.cfg.life.relationships_enabled:
        from .relationships import consider_release
        choice = consider_release(sim, hid, agents, host, home, {**restriction, 'event_key': source})
        if choice['release']:
            return False
        record['decision_maker'] = choice['decision_maker']
        if choice['event_key']:
            record['links'] += _link(choice['event_key'], 'The leader retained the funded labor obligation after considering a personal tie.')
    record['event_key'] = _emit(sim, host, 'household_return_blocked', record, other=home)
    group['blocked_returns'][home] = record
    refusals[home] = record
    group['return_blocked_key'] = record['event_key']
    return True


def _occupation_source(sim, sid):
    governance = (getattr(sim, 'life', None) or {}).get('governance')
    if governance:
        occupation = governance.get('settlements', {}).get(sid, {}).get('occupation')
        return (occupation or {}).get('event_key')
    return None


def _occupation_decision(sim, hid, origin, agents):
    occupier = int(sim.st.conqueror[origin])
    if occupier < 0:
        return None
    governance = (getattr(sim, 'life', None) or {}).get('governance') or {}
    occupation = governance.get('settlements', {}).get(origin, {}).get('occupation') or {}
    actual = set(map(int, agents))
    resisters = sorted(actual.intersection(occupation.get('resisters', [])))
    collaborators = sorted(actual.intersection(occupation.get('collaborators', [])))
    adults = max(1, int(np.sum(sim.pop.age[agents] >= sim.cfg.life.adult_age)))
    shortfall = max(0., 1. - min(1., _support(sim, origin)))
    probability = float(np.clip(.2 + .55 * len(resisters) / adults - .35 * len(collaborators) / adults + .45 * shortfall, 0., .8))
    source = occupation.get('event_key')
    # Stable within an occupation: annual rerolls must not inexorably empty
    # every conquered place. Actual hunger and loyalty can change the threshold.
    episode = source or f'conquests:{int(sim.st.wars[origin])}'
    identity = ':'.join(map(str, (sim.cfg.run.seed, MODEL, 'occupation_flight', hid, origin, occupier, episode)))
    draw = int.from_bytes(hashlib.blake2b(identity.encode(), digest_size=8).digest(), 'big') / 2**64
    return {'occupier': occupier, 'source_key': source, 'probability': probability, 'draw': draw,
            'resisters': resisters, 'collaborators': collaborators, 'food_shortfall': shortfall,
            'mechanism': 'A stable household decision is compared with pressure from its recorded loyalties and food shortfall; safe refuge must also be reachable.'}


def movement(sim):
    state = _state(sim)
    if state is None:
        return
    _sync(sim)
    from . import homecoming
    homecoming.prepare(sim)
    cache = {}
    blocked = set()
    for hid, members in _members(sim).items():
        group = state['groups'][hid]
        for origin_raw in np.unique(sim.pop.settlement[members]):
            origin = int(origin_raw)
            agents = members[(sim.pop.settlement[members] == origin) & (state['last_move_year'][members] != sim.year)]
            if not len(agents):
                continue
            if homecoming.enabled(sim):
                blocked.update(homecoming.pursue(sim, hid, agents, origin, cache))
            # Homecoming is a return to a still occupied identity. Abandoned
            # sites require the engine's separate new-ID founding mechanism.
            for home_raw in np.unique(state['refuge_origin'][agents]):
                home = int(home_raw)
                party = agents[(state['refuge_origin'][agents] == home) &
                               (sim.year - state['displaced_since'][agents] >= sim.cfg.life.return_years)]
                if homecoming.enabled(sim):
                    owned = {pid for goal in sim.life['homecoming']['goals'].values()
                             if goal['status'] == 'active' for pid in goal['agents']}
                    party = party[~np.isin(party, list(owned))]
                if home >= 0 and len(party) and _safe(sim, home) and _reachable(sim, origin, home, sim.cfg.life.refuge_distance, cache):
                    if not _return_blocked(sim, hid, party, origin, home):
                        links = _link(group['flight_keys'].get(home), 'Recovery at their recorded origin made this displaced household’s return possible.')
                        refusal = group['blocked_returns'].get(home)
                        if sim.cfg.life.relationships_enabled:
                            from .relationships import release_source
                            links += _link(release_source(sim,hid,home), 'The leader’s actual permission allowed this homecoming despite funded work.')
                        if refusal and refusal['flight_key'] == group['flight_keys'].get(home):
                            links += _link(refusal['event_key'], 'The bounded host restriction ended before this actual homecoming.')
                        _move(sim, hid, party, origin, home, 'homecoming', links)
                    else:
                        blocked.update(party.tolist())
            agents = agents[state['last_move_year'][agents] != sim.year]
            agents = agents[~np.isin(agents, list(blocked))]
            if not len(agents):
                continue
            # Founding and diplomatic moves may separate relatives without a
            # refugee episode. They can later join their actual co-residents.
            if group['separated_since'] is not None and sim.year - group['separated_since'] >= sim.cfg.life.return_years:
                locations = set(int(sid) for sid in sim.pop.settlement[members])
                candidates = [sid for sid in locations if _safe(sim, sid)]
                if candidates:
                    home = max(candidates, key=lambda sid: (sid == group['home'], int(np.sum(sim.pop.settlement[members] == sid)), -sid))
                    party = agents[state['refuge_origin'][agents] < 0]
                    if len(party) and home != origin and _reachable(sim, origin, home, sim.cfg.life.refuge_distance, cache):
                        _move(sim, hid, party, origin, home, 'family_reunion', _link(group['separation_key'], 'Separated household members could again reach their actual co-residents.'))
            agents = agents[state['last_move_year'][agents] != sim.year]
            if not len(agents):
                continue
            hungry = bool(np.mean(state['nutrition'][agents]) < sim.cfg.life.refuge_threshold and np.any(state['deficit_years'][agents] >= 2))
            decision = _occupation_decision(sim, hid, origin, agents)
            occupied = bool(decision is not None and decision['draw'] < decision['probability'])
            voluntary = _draw(sim, 'voluntary_move', hid, origin) < min(1., sim.cfg.migration.rate * float(sim._wander[origin]))
            if not hungry and not occupied and not voluntary:
                continue
            distance = sim.cfg.life.refuge_distance if hungry or occupied else sim.cfg.migration.range
            targets = [int(sid) for sid in sim.st.living() if _safe(sim, int(sid)) and _reachable(sim, origin, int(sid), distance, cache)]
            if not targets:
                continue
            kin_homes = set(int(sid) for sid in sim.pop.settlement[members] if sid != origin)
            base_key = lambda sid: (sid in kin_homes, min(1.6, _support(sim, sid)),
                -math.hypot(sim.st.x[sid] - sim.st.x[origin], sim.st.y[sid] - sim.st.y[origin]), -sid)
            personal_source = None
            if sim.cfg.life.relationships_enabled:
                from .relationships import choose_refuge
                target, personal_source = choose_refuge(sim,agents,targets,base_key)
            else:
                target = max(targets,key=base_key)
            reason = 'hunger' if hungry else 'occupation' if occupied else 'voluntary'
            key = group['hunger_keys'].get(origin) or _food_source(sim, origin) if hungry else None
            links = _link(key, 'Sustained personal hunger prompted the household to seek an occupied place with adequate food.')
            if occupied and not hungry:
                links = _link(_occupation_source(sim, origin), 'The household left this recorded occupation for an occupied place outside subjugation.')
            links += _link(personal_source, 'Personal ties changed the chosen destination among these feasible refuges.')
            _move(sim, hid, agents, origin, target, reason, links, decision=decision if reason == 'occupation' else None)
    sim._cull_empty_settlements()
    finish_year(sim)


def finish_year(sim):
    state = _state(sim)
    if state is None:
        return
    _sync(sim)
    living = _members(sim)
    for hid, group in state['groups'].items():
        members = living.get(hid, np.array([], dtype=np.int64))
        locations = sorted(set(int(sid) for sid in sim.pop.settlement[members]))
        previous = group['locations']
        # Foundings, diplomatic marriages and secessions also move real people.
        # Observe those facts without repeating their already handled transfers.
        external = members[(state['observed_home'][members] != sim.pop.settlement[members]) &
            ((state['last_move_year'][members] != sim.year) |
             (state['last_move_destination'][members] != sim.pop.settlement[members]))]
        pairs = sorted(set((int(state['observed_home'][pid]), int(sim.pop.settlement[pid])) for pid in external))
        for origin, destination in pairs:
            party = external[(state['observed_home'][external] == origin) & (sim.pop.settlement[external] == destination)]
            founding = next((event for event in sim.events.foundings if event.get('settlement') == destination and event.get('parent') == origin), None)
            source = (founding or {}).get('detail', {}).get('key')
            reason = 'founding' if founding else 'existing_movement'
            returned = party[state['refuge_origin'][party] == destination]
            kind = 'household_returned' if len(returned) == len(party) else 'household_moved'
            key = _emit(sim, origin, kind, {'household': hid, 'agents': party.tolist(), 'origin': origin,
                'destination': destination, 'home': group['home'], 'reason': reason,
                'movement_basis': 'existing_engine', 'transfers': {},
                'links': _link(source, 'These actual household members moved in this recorded founding.') +
                         (_link(group['flight_keys'].get(destination), 'This movement returned displaced members to their recorded origin.')
                          if kind == 'household_returned' else [])}, other=destination)
            group['last_move_key'] = key
            group['last_move'] = {'year': int(sim.year), 'origin': origin, 'destination': destination,
                                  'reason': reason, 'agents': party.tolist(), 'event_key': key}
            if kind == 'household_returned':
                group['last_return_key'] = key
                from . import homecoming
                homecoming.record_return(sim, hid, returned, destination, key)
            state['refuge_origin'][returned] = -1
            state['displaced_since'][returned] = -1
            state['last_move_year'][party] = sim.year
            state['last_move_destination'][party] = destination
        if len(locations) > 1 and len(previous) <= 1:
            group['separated_since'] = int(sim.year)
            group['separation_key'] = _emit(sim, locations[0], 'household_separated', {
                'household': hid, 'agents': members.tolist(), 'locations': locations,
                'home': group['home'], 'links': _link(group['last_move_key'], 'This actual movement left household members living in different places.')
                if group['last_move'] and group['last_move']['year'] == sim.year else []})
        elif len(locations) == 1 and len(previous) > 1:
            # A death which leaves one branch is not a reunion. Some actual
            # surviving member must have moved since the previous observation.
            moved = members[state['observed_home'][members] != sim.pop.settlement[members]]
            if len(moved):
                group['last_reunion_key'] = _emit(sim, locations[0], 'household_reunited', {'household': hid,
                    'agents': members.tolist(), 'moved': moved.tolist(), 'locations': locations,
                    'links': _link(group['separation_key'], 'Previously separated surviving members now actually live together.') +
                             _link(group['last_move_key'], 'This actual movement brought the surviving household members together.')})
            group['separated_since'], group['separation_key'] = None, None
        elif not locations:
            group['separated_since'], group['separation_key'] = None, None
        group['locations'] = locations
        group['hunger_keys'] = {sid: key for sid, key in group['hunger_keys'].items() if sid in locations}
    ids = sim.pop.living()
    state['observed_home'][ids] = sim.pop.settlement[ids]
    from . import homecoming
    homecoming.finish_year(sim)


def settlement_details(sim, sid):
    state = _state(sim)
    if state is None:
        return None
    residents = sim.pop.living()
    residents = residents[sim.pop.settlement[residents] == sid]
    groups = []
    for hid in sorted(set(int(value) for value in state['membership'][residents])):
        members = residents[state['membership'][residents] == hid]
        group = state['groups'][hid]
        groups.append({'id': hid, 'formation': group['formation'], 'formed_year': group['formed_year'],
            'home': group['home'], 'current': int(sid), 'locations': list(group['locations']),
            'members': members.tolist(), 'nutrition': float(state['nutrition'][members].mean()),
            'deficit_years': int(state['deficit_years'][members].max()),
            'displaced': int(np.sum(state['refuge_origin'][members] >= 0)),
            'people': [{'id': int(pid), 'mother': int(sim.pop.mother[pid]), 'father': int(sim.pop.father[pid]),
                'nutrition': float(state['nutrition'][pid]), 'deficit_years': int(state['deficit_years'][pid]),
                'origin': int(state['refuge_origin'][pid]) if state['refuge_origin'][pid] >= 0 else None,
                'displaced_since': int(state['displaced_since'][pid]) if state['displaced_since'][pid] >= 0 else None}
                for pid in members], 'hunger_key': group['hunger_keys'].get(sid),
            'flight_keys': {str(origin): key for origin, key in group['flight_keys'].items()},
            'separation_key': group['separation_key']})
        groups[-1]['blocked_returns'] = {str(home): deepcopy(refusal) for home, refusal in group['blocked_returns'].items()}
        for key in ('last_move_key', 'last_return_key', 'last_reunion_key', 'return_blocked_key', 'last_move'):
            groups[-1][key] = deepcopy(group[key])
    return {'enabled': True, 'model': MODEL, 'year': int(sim.year), 'population': len(residents),
        'nutrition': float(state['nutrition'][residents].mean()) if len(residents) else 1.,
        'hungry': int(np.sum((state['deficit_years'][residents] >= 2) & (state['nutrition'][residents] < .85))),
        'displaced': int(np.sum(state['refuge_origin'][residents] >= 0)), 'groups': groups,
        'allocation': deepcopy(state['allocations'].get(int(sid)))}


def payload(sim):
    state = _state(sim)
    if state is None:
        return None
    return {'enabled': True, 'model': MODEL, 'year': int(sim.year),
            'settlements': [{'id': int(sid), **settlement_details(sim, int(sid))} for sid in sim.st.living()]}


def validate(sim):
    raw = (getattr(sim, 'life', None) or {}).get('households')
    if not enabled(sim):
        if raw is not None:
            raise ValueError('disabled households have stored state')
        return
    if not isinstance(raw, dict) or raw.get('model') != MODEL:
        raise ValueError('enabled households require their recorded state')
    state = raw
    required = {'model', 'year', 'activated_at', 'next_id', 'groups', 'food_year', 'allocations', *_ARRAYS}
    if set(state) != required:
        raise ValueError('incomplete household state')
    if type(state.get('year')) is not int or state['year'] != sim.year:
        raise ValueError('household year must match simulation')
    if type(state.get('activated_at')) is not int or not 0 <= state['activated_at'] <= sim.year:
        raise ValueError('invalid household activation year')
    groups = state.get('groups')
    if not isinstance(groups, dict) or type(state.get('next_id')) is not int or set(groups) != set(range(state['next_id'])):
        raise ValueError('invalid household identities')
    for name, (_, dtype) in _ARRAYS.items():
        value = state.get(name)
        if not isinstance(value, np.ndarray) or value.shape != (sim.pop.n,) or value.dtype != np.dtype(dtype):
            raise ValueError(f'invalid household {name} array')
    for name in ('nutrition', 'food_ratio'):
        if not np.all(np.isfinite(state[name])) or np.any((state[name] < 0.) | (state[name] > 1.)):
            raise ValueError(f'invalid household {name}')
    if np.any((state['membership'] < -1) | (state['membership'] >= state['next_id'])):
        raise ValueError('unknown household membership')
    living = sim.pop.living()
    if np.any(state['membership'][living] < 0) or np.any(state['observed_home'][living] != sim.pop.settlement[living]):
        raise ValueError('living household membership does not match actual residents')
    if np.any(~sim.st.alive[sim.pop.settlement[living]]):
        raise ValueError('household residents cannot occupy abandoned identities')
    if np.any((state['deficit_years'] < 0) | (state['deficit_years'] > sim.year - state['activated_at'] + 1)):
        raise ValueError('invalid duration of household deprivation')
    for name in ('last_fed_year', 'last_move_year', 'displaced_since'):
        if np.any((state[name] < -1) | (state[name] > sim.year) | ((state[name] >= 0) & (state[name] < state['activated_at']))):
            raise ValueError(f'invalid household {name}')
    if np.any((state['refuge_origin'] < -1) | (state['refuge_origin'] >= sim.st.n)) or np.any((state['refuge_origin'] < 0) != (state['displaced_since'] < 0)):
        raise ValueError('invalid household displacement origin')
    if np.any((state['last_move_destination'] < -1) | (state['last_move_destination'] >= sim.st.n)) or np.any((state['last_move_year'] < 0) != (state['last_move_destination'] < 0)):
        raise ValueError('invalid recorded household destination')

    def source(key, kinds=None, sid=None):
        found = re.fullmatch(r'life:(\d+):(\d+):([a-z_]+):(\d+)', key) if isinstance(key, str) else None
        return bool(found and state['activated_at'] <= int(found[1]) <= sim.year and 0 <= int(found[2]) < sim.st.n
                    and (kinds is None or found[3] in kinds) and (sid is None or int(found[2]) == sid))

    for hid, group in groups.items():
        if type(hid) is not int or not isinstance(group, dict) or group.get('id') != hid:
            raise ValueError('invalid household identity')
        if not {'id', 'formed_year', 'formation', 'home', 'locations', 'separated_since', 'separation_key', 'hunger_keys', 'flight_keys', 'blocked_returns',
                'last_move_key', 'last_return_key', 'last_reunion_key', 'return_blocked_key', 'last_move'} <= group.keys():
            raise ValueError('missing required household fields')
        if group.get('formation') not in {'co_resident', 'recorded_kin'} or type(group.get('formed_year')) is not int or not state['activated_at'] <= group['formed_year'] <= sim.year:
            raise ValueError('invalid household formation')
        if type(group.get('home')) is not int or not 0 <= group['home'] < sim.st.n:
            raise ValueError('invalid household home')
        members = living[state['membership'][living] == hid]
        locations = sorted(set(int(sid) for sid in sim.pop.settlement[members]))
        if group.get('locations') != locations:
            raise ValueError('household locations differ from actual members')
        for name in ('hunger_keys', 'flight_keys', 'blocked_returns'):
            if not isinstance(group.get(name), dict):
                raise ValueError(f'invalid household {name}')
        kinds = {'last_move_key': {'household_moved', 'household_returned', 'household_fled'},
                 'last_return_key': {'household_returned'}, 'last_reunion_key': {'household_reunited'},
                 'return_blocked_key': {'household_return_blocked'}}
        for field, allowed in kinds.items():
            if group[field] is not None and not source(group[field], allowed):
                raise ValueError(f'invalid household {field} source')
        move = group['last_move']
        if (move is None) != (group['last_move_key'] is None):
            raise ValueError('household movement evidence missing')
        if move is not None:
            if not isinstance(move, dict) or set(move) != {'year', 'origin', 'destination', 'reason', 'agents', 'event_key'}:
                raise ValueError('invalid last household movement')
            if type(move['year']) is not int or not state['activated_at'] <= move['year'] <= sim.year or move['event_key'] != group['last_move_key']:
                raise ValueError('invalid household movement source year')
            if any(type(move[field]) is not int or not 0 <= move[field] < sim.st.n for field in ('origin', 'destination')) or move['origin'] == move['destination']:
                raise ValueError('invalid household movement places')
            if not source(move['event_key'], kinds['last_move_key'], move['origin']) or not move['event_key'].startswith(f'life:{move["year"]}:'):
                raise ValueError('household movement source identity differs')
            if move['reason'] not in {'homecoming', 'hunger', 'occupation', 'voluntary', 'family_reunion', 'founding', 'existing_movement'}:
                raise ValueError('invalid household movement reason')
            agents = move['agents']
            if not isinstance(agents, list) or not agents or len(set(agents)) != len(agents) or any(type(pid) is not int or not 0 <= pid < sim.pop.n or state['membership'][pid] != hid for pid in agents):
                raise ValueError('invalid household movement people')
        for name in ('hunger_keys', 'flight_keys'):
            for sid, key in group[name].items():
                kind = 'household_hunger' if name == 'hunger_keys' else 'household_fled'
                match = re.fullmatch(rf'life:(\d+):{sid}:{kind}:(\d+)', key) if isinstance(key, str) else None
                if type(sid) is not int or not 0 <= sid < sim.st.n or not match or not state['activated_at'] <= int(match[1]) <= sim.year:
                    raise ValueError(f'invalid household {name} source')
        for home, refusal in group['blocked_returns'].items():
            required = {'household', 'agents', 'adults', 'host', 'home', 'since', 'blocked_until',
                        'flight_key', 'project_key', 'project_identity', 'labor_fraction', 'remaining_years', 'reason', 'consequence', 'links', 'event_key'}
            if type(home) is not int or not 0 <= home < sim.st.n or not isinstance(refusal, dict) or not required <= refusal.keys():
                raise ValueError('invalid household return refusal')
            if refusal['home'] != home or refusal['household'] != hid or type(refusal['host']) is not int or not 0 <= refusal['host'] < sim.st.n:
                raise ValueError('invalid household return refusal identity')
            since, until = refusal['since'], refusal['blocked_until']
            if type(since) is not int or type(until) is not int or not state['activated_at'] <= since <= sim.year or not since < until <= since + 2 or refusal['remaining_years'] != until - since:
                raise ValueError('invalid household return refusal duration')
            if type(refusal['labor_fraction']) not in (int, float) or not math.isfinite(refusal['labor_fraction']) or not 0 < refusal['labor_fraction'] <= 1:
                raise ValueError('invalid household return refusal labor')
            for name in ('agents', 'adults'):
                values = refusal[name]
                if not isinstance(values, list) or not values or any(type(pid) is not int or not 0 <= pid < sim.pop.n or state['membership'][pid] != hid for pid in values) or len(set(values)) != len(values):
                    raise ValueError('invalid household return refusal people')
            if not set(refusal['adults']) <= set(refusal['agents']) or not isinstance(refusal['project_key'], str) or not re.fullmatch(r'life:\d+:\d+:project_\w+:\d+', refusal['project_key']):
                raise ValueError('invalid household return refusal project')
            if not isinstance(refusal['event_key'], str) or not re.fullmatch(rf'life:{since}:{refusal["host"]}:household_return_blocked:\d+', refusal['event_key']):
                raise ValueError('invalid household return refusal source')
            if not source(refusal['project_identity'], {'project_started'}, refusal['host']) or not source(refusal['project_key'], {'project_started', 'project_progressed'}, refusal['host']):
                raise ValueError('invalid household return refusal project identity')
            if not source(refusal['flight_key'], {'household_fled'}, home):
                raise ValueError('invalid household return refusal displacement source')
        separated = group.get('separated_since')
        key = group.get('separation_key')
        if len(locations) > 1:
            if type(separated) is not int or not state['activated_at'] <= separated <= sim.year or not isinstance(key, str) or not re.fullmatch(rf'life:{separated}:\d+:household_separated:\d+', key):
                raise ValueError('invalid household separation')
        elif separated is not None or key is not None:
            raise ValueError('household separation without separated residents')
    if type(state.get('food_year')) is not int or state['food_year'] not in (-1, sim.year):
        raise ValueError('invalid household food year')
    if not isinstance(state.get('allocations'), dict):
        raise ValueError('invalid household food allocations')
    recipients = set()
    for sid, row in state['allocations'].items():
        if type(sid) is not int or not 0 <= sid < sim.st.n or not isinstance(row, dict) or row.get('year') != state['food_year']:
            raise ValueError('invalid household allocation identity')
        ids = row.get('recipients')
        if not isinstance(ids, list) or any(type(pid) is not int or not 0 <= pid < sim.pop.n for pid in ids) or len(set(ids)) != len(ids) or recipients.intersection(ids):
            raise ValueError('duplicate or invalid household food recipients')
        recipients.update(ids)
        if type(row.get('food_population')) is not int or row['food_population'] < 0:
            raise ValueError('invalid household food population')
        for name in ('food_consumed', 'food_allocated', 'unallocated', 'food_per_person'):
            value = row.get(name)
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise ValueError(f'invalid household {name}')
        if row['food_per_person'] > 1. or not math.isclose(row['food_allocated'], len(ids) * row['food_per_person'], abs_tol=1e-9) or not math.isclose(row['food_allocated'] + row['unallocated'], row['food_consumed'], abs_tol=1e-9):
            raise ValueError('household food is not conserved')
        if 'personal_allocations' in row:
            personal = row['personal_allocations']
            if (not isinstance(personal,list) or len(personal)!=len(ids)
                    or any(not isinstance(item,dict) or type(item.get('person')) is not int for item in personal)
                    or [item['person'] for item in personal]!=ids):
                raise ValueError('invalid personal food recipients')
            amounts=[item.get('food') for item in personal]
            if (any(type(amount) not in (int,float) or not math.isfinite(amount) or not 0<=amount<=1 for amount in amounts)
                    or not math.isclose(sum(amounts),row['food_allocated'],abs_tol=1e-9)):
                raise ValueError('personal food is not conserved')
