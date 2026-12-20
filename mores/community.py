"""Consequential collective beliefs and observances, separate from factual history.

No helper consumes the demographic random stream. Beliefs are bounded public
accounts held by communities, not a claim to model each person's inner life.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import math
import re

import numpy as np

MODEL = 'community-v1'
MAX_MEMORIES = 6
RETELL_YEARS = 40


def enabled(sim):
    return bool(getattr(getattr(sim.cfg, 'community', None), 'enabled', False))


def _row(sim, sid, *, foundation_key=None):
    rituals = []
    if sim.cfg.community.rituals_enabled:
        rituals.append({'id': f'ritual:{sid}:founding', 'kind': 'founding_observance',
            'label': 'Gathering of the founding households', 'since': int(sim.year),
            'interval': sim.cfg.community.festival_interval, 'source_key': foundation_key,
            'last_held': None})
    return {'memories': [], 'rituals': rituals, 'last_festival': None,
            'ritual_labor': 0., 'observance_year': None}


def initialize(sim):
    if not enabled(sim):
        return None
    from . import community_economy, ruins
    value = {'model': MODEL, 'year': int(sim.year), 'settlements': {
        sid: _row(sim, sid, foundation_key=f'founding:0:{sid}' if sim.year == 0 else None)
        for sid in range(sim.st.n)}}
    sim.community = value
    value['economy'] = community_economy.initialize(sim)
    value['sites'] = ruins.initialize(sim)
    return value


def reconcile(sim):
    if not enabled(sim):
        sim.community = None
        if getattr(sim, 'ecology', None) is not None:
            for row in sim.ecology.settlements.values():
                row.pop('festival_food_spent', None)
        return
    if getattr(sim, 'community', None) is None:
        sim.community = initialize(sim)
        return
    for sid, row in sim.community['settlements'].items():
        if not sim.cfg.community.memories_enabled:
            row['memories'] = []
        if not sim.cfg.community.rituals_enabled:
            row.update(rituals=[], last_festival=None, ritual_labor=0., observance_year=None)
        elif not row['rituals']:
            row['rituals'] = _row(sim, sid)['rituals']
    from . import community_economy
    community_economy.refresh(sim)


def emit(sim, sid, kind, detail, *, phase='start', other=None):
    if not getattr(sim, 'community', None):
        return None
    if not hasattr(sim.events, 'community'):
        sim.events.community = []
    key = f'community:{sim.year}:{sid}:{kind}:{len(sim.events.community)}'
    value = deepcopy(detail)
    value.update(key=key, model=MODEL)
    sim.events.community.append({'year': int(sim.year), 'settlement': int(sid),
        'other': int(other) if other is not None else None, 'type': kind,
        'phase': phase, 'detail': value})
    return key


def _reference(event_ref, relationship='interprets', mechanism='The account interprets this recorded event.'):
    return {'source_key': event_ref, 'relationship': relationship, 'mechanism': mechanism}


def _remember(sim, sid, source, *, target, valence, interpretation, text, fact):
    if not sim.cfg.community.memories_enabled or sid not in sim.community['settlements']:
        return None
    row = sim.community['settlements'][sid]
    identity = f'account:{sid}:{source}'
    if any(memory['id'] == identity for memory in row['memories']):
        return None
    memory = {'id': identity, 'holder': int(sid), 'source_key': source,
        'source_year': int(fact['year']), 'recorded_year': int(sim.year),
        'target': int(target) if target is not None else None, 'valence': valence,
        'salience': 1., 'last_recalled': int(sim.year), 'retell_count': 0,
        'claim': {'epistemic_status': 'belief', 'interpretation': interpretation,
                  'text': text, 'claimed_losses': float(fact.get('killed', 0))},
        'fact': deepcopy(fact), 'event_key': None}
    memory['event_key'] = emit(sim, sid, 'memory_formed', {
        'claim': memory['claim'], 'fact': memory['fact'], 'account_id': identity,
        'references': [_reference(source)], 'before': 0., 'after': 1.,
        'unit': 'memory salience',
        'mechanism': 'The community formed an attributed account; its interpretation does not alter the recorded event.'},
        phase='end', other=target)
    row['memories'].append(memory)
    row['memories'].sort(key=lambda item: (-item['salience'], -item['source_year'], item['id']))
    del row['memories'][MAX_MEMORIES:]
    if sim.cfg.community.rituals_enabled and valence in {'grievance', 'pride'}:
        ritual = {'id': f'ritual:{sid}:{source}', 'kind': 'remembrance',
            'label': 'Remembrance of the lost' if valence == 'grievance' else 'Commemoration of deliverance',
            'since': int(sim.year), 'interval': sim.cfg.community.festival_interval,
            'source_key': source, 'last_held': None}
        row['rituals'].append(ritual)
        del row['rituals'][1:max(1, len(row['rituals']) - 2)]
    return memory


def begin_year(sim):
    value = getattr(sim, 'community', None)
    if not value:
        return
    from . import community_economy
    elapsed = max(0, int(sim.year) - int(value['year']))
    value['year'] = int(sim.year)
    community_economy.refresh(sim)
    for sid, row in value['settlements'].items():
        row['ritual_labor'] = 0.
        if getattr(sim, 'ecology', None) is not None and sid in sim.ecology.settlements:
            sim.ecology.settlements[sid]['festival_food_spent'] = 0.
        if not sim.cfg.community.memories_enabled:
            continue
        for memory in row['memories']:
            memory['salience'] *= .5 ** (elapsed / sim.cfg.community.memory_half_life)
            if not sim.st.alive[sid] or sim.year - memory['last_recalled'] < RETELL_YEARS:
                continue
            previous = memory['event_key']
            memory['retell_count'] += 1
            memory['last_recalled'] = int(sim.year)
            token = hashlib.sha256(f"{sim.cfg.run.seed}:{memory['id']}:{memory['retell_count']}".encode()).digest()[0]
            magnitude = .1 + token / 255 * .35
            sign = 1 if memory['valence'] == 'grievance' else -1
            memory['claim']['claimed_losses'] = max(0., float(memory['fact'].get('killed', 0)) * (1 + sign * magnitude))
            memory['claim']['retelling'] = 'Losses grow in the telling.' if sign > 0 else 'The telling diminishes the cost.'
            refs = [_reference(memory['source_key'])]
            if previous:
                refs.append(_reference(previous, 'transmitted_from', 'This retelling descends from the earlier attributed account.'))
            memory['event_key'] = emit(sim, sid, 'memory_retold', {
                'account_id': memory['id'], 'claim': memory['claim'], 'fact': memory['fact'],
                'references': refs, 'mechanism': 'A later generation retold the account; the factual source remains unchanged.'},
                other=memory['target'])


def after_harvest(sim):
    value = getattr(sim, 'community', None)
    if not value or not sim.cfg.community.rituals_enabled:
        return
    from . import community_economy
    living = sim.pop.living()
    for raw in sim.st.living():
        sid = int(raw); row = value['settlements'][sid]
        if row['observance_year'] == sim.year:
            continue
        due = [ritual for ritual in row['rituals']
               if sim.year > ritual['since'] and (sim.year - ritual['since']) % ritual['interval'] == 0]
        if not due:
            continue
        ritual = min(due, key=lambda item: (item['last_held'] if item['last_held'] is not None else -1, item['id']))
        row['observance_year'] = int(sim.year)
        members = living[(sim.pop.settlement[living] == sid) & (sim.pop.age[living] >= sim.cfg.community.adult_age)]
        if not members.size:
            continue
        eco = sim.ecology.settlements.get(sid) if getattr(sim, 'ecology', None) is not None else None
        food_before = float(eco['food_reserves']) if eco else 0.
        wealth_before = float(sim.st.wealth[sid])
        food_fee = float(members.size * sim.cfg.community.festival_food_per_person) if eco else 0.
        wealth_fee = float(members.size * sim.cfg.community.festival_wealth_per_person)
        feasible = food_before >= food_fee and wealth_before >= wealth_fee
        proposals = [
            {'id': 'observe', 'feasible': feasible, 'scores': {
                'agrarian': 2. if food_before >= food_fee * 3 else .5,
                'trade': 1.4 if wealth_before >= wealth_fee * 3 else .5, 'ritual': 3.}},
            {'id': 'conserve', 'feasible': True, 'scores': {'agrarian': 1., 'trade': 1., 'ritual': 0.}},
        ]
        if sim.cfg.community.factions_enabled:
            decision = community_economy.choose(sim, sid, proposals)
        else:
            decision = {'selected': proposals[0] if feasible else proposals[1], 'vote': None}
        selected = decision['selected']
        if selected is None or selected['id'] != 'observe':
            emit(sim, sid, 'ritual_deferred', {'ritual_id': ritual['id'], 'label': ritual['label'],
                'vote': decision['vote'], 'food_available': food_before, 'wealth_available': wealth_before,
                'food_required': food_fee, 'wealth_required': wealth_fee,
                'mechanism': 'The scheduled observance was deferred because its cost was unaffordable or the civic vote favored keeping resources.'}, phase='after_harvest')
            continue
        if eco:
            eco['food_reserves'] -= food_fee
            eco['festival_food_spent'] = eco.get('festival_food_spent', 0.) + food_fee
        sim.st.wealth[sid] -= wealth_fee
        row['ritual_labor'] = .02 * members.size / max(1, int(sim.settlement_counts()[sid]))
        memory = next((item for item in row['memories'] if item['source_key'] == ritual['source_key']), None)
        before_salience = memory['salience'] if memory else None
        if memory:
            memory['salience'] = min(1., memory['salience'] + .15)
        festival = {'year': int(sim.year), 'ritual_id': ritual['id'], 'kind': ritual['kind'],
            'label': ritual['label'], 'attendees': members.tolist(), 'food_spent': food_fee,
            'wealth_spent': wealth_fee, 'food_before': food_before, 'food_after': food_before - food_fee,
            'wealth_before': wealth_before, 'wealth_after': wealth_before - wealth_fee,
            'labor_penalty': row['ritual_labor'], 'remembered_account': memory['id'] if memory else None,
            'memory_before': before_salience, 'memory_after': memory['salience'] if memory else None,
            'vote': decision['vote'], 'references': [_reference(ritual['source_key'], 'commemorates',
                'The observance commemorates this record.')] if ritual['source_key'] else [],
            'mechanism': 'Residents held the observance using remaining food and wealth; attendance reduced this year’s productive labor and reinforced its remembered account.'}
        festival['event_key'] = emit(sim, sid, 'ritual_held', festival, phase='after_harvest')
        row['last_festival'] = festival
        ritual['last_held'] = int(sim.year)


def finish_year(sim):
    value = getattr(sim, 'community', None)
    if not value:
        return
    from . import community_economy
    value['year'] = int(sim.year)
    community_economy.refresh(sim)
    if not sim.cfg.community.memories_enabled:
        return
    for event in sim.events.conquests:
        source = event.get('detail', {}).get('key')
        if not source:
            continue
        winner, loser = int(event['winner']), int(event['loser'])
        fact = {'type': 'settlement_conquered', 'year': int(event['year']),
                'winner': winner, 'loser': loser, 'killed': int(event['killed'])}
        _remember(sim, winner, source, target=loser, valence='pride',
            interpretation='deliverance', text=f'Our victory over settlement {loser} is remembered as the deliverance of our people.', fact=fact)
        _remember(sim, loser, source, target=winner, valence='grievance',
            interpretation='unjust_defeat', text=f'The victory of settlement {winner} is remembered as an injustice to our people.', fact=fact)
    for event in list(getattr(sim.events, 'community', [])):
        if event['type'] != 'settlement_resettled':
            continue
        detail = event['detail']; source = detail['key']; child = int(event['settlement'])
        fact = {'type': 'settlement_resettled', 'year': int(sim.year),
                'settlement': child, 'site_id': detail.get('site_id')}
        for claimant in detail.get('claimants', []):
            sid = int(claimant['settlement'] if isinstance(claimant, dict) else claimant)
            if sid == child or sid == detail.get('parent'):
                continue
            _remember(sim, sid, source, target=child, valence='grievance',
                interpretation='ancestral_claim', text=f'The return of settlement {child} is remembered as a challenge to our community’s ancestral claim.', fact=fact)


def _carry(sim, source, destination, agents):
    if not sim.cfg.community.memories_enabled or source == destination:
        return
    old = sim.community['settlements'].get(int(source)); new = sim.community['settlements'].get(int(destination))
    if not old or not new or not old['memories']:
        return
    origin = max(old['memories'], key=lambda item: (item['salience'], item['id']))
    if any(item['source_key'] == origin['source_key'] for item in new['memories']):
        return
    memory = deepcopy(origin)
    memory.update(id=f"account:{destination}:{origin['source_key']}", holder=int(destination),
                  recorded_year=int(sim.year), inherited_from=int(source))
    memory['event_key'] = emit(sim, destination, 'memory_carried', {
        'account_id': memory['id'], 'claim': memory['claim'], 'fact': memory['fact'],
        'carriers': [int(agent) for agent in agents],
        'references': [_reference(origin['source_key']),
                       _reference(origin['event_key'], 'transmitted_from', 'Moving residents carried this community account.')],
        'mechanism': 'Actual residents brought an existing attributed memory to their destination.'}, phase='end', other=source)
    new['memories'].append(memory)
    new['memories'].sort(key=lambda item: (-item['salience'], -item['source_year'], item['id']))
    del new['memories'][MAX_MEMORIES:]


def settlement_founded(sim, child, parent, agents, *, resettles=None):
    if not getattr(sim, 'community', None):
        return
    from . import community_economy
    sim.community['settlements'][int(child)] = _row(sim, int(child), foundation_key=f'founding:{sim.year}:{child}')
    community_economy.settlement_founded(sim, int(child), int(parent), agents)
    _carry(sim, int(parent), int(child), agents)


def people_moved(sim, agents, origins, destinations):
    if not getattr(sim, 'community', None):
        return
    from . import community_economy
    community_economy.refresh(sim)
    agents, origins, destinations = map(np.asarray, (agents, origins, destinations))
    for source, target in sorted(set(zip(origins.tolist(), destinations.tolist()))):
        selected = agents[(origins == source) & (destinations == target)]
        _carry(sim, int(source), int(target), selected)


def settlement_abandoned(sim, sid, event):
    if getattr(sim, 'community', None):
        from . import ruins
        ruins.record_abandonment(sim, int(sid), event)


def war_pressure(sim, instigator, target):
    value = getattr(sim, 'community', None)
    if not value or not sim.cfg.community.memories_enabled:
        return None
    matches = [memory for memory in value['settlements'].get(int(instigator), {}).get('memories', [])
               if memory['target'] == target and memory['valence'] == 'grievance' and memory['event_key']]
    if not matches:
        return None
    memory = max(matches, key=lambda item: (item['salience'], item['id']))
    pressure = sim.cfg.community.memory_war_pressure * memory['salience']
    return {'pressure': pressure, 'source_key': memory['event_key'], 'account_id': memory['id'],
            'mechanism': 'A recorded community grievance increased the chance of attacking its remembered rival; the grievance is an attributed belief.'} if pressure > 0 else None


def labor_penalty(sim, ids):
    value = getattr(sim, 'community', None)
    if not value:
        return np.zeros(len(ids))
    return np.array([value['settlements'].get(int(sid), {}).get('ritual_labor', 0.) for sid in ids])


def _public(value):
    if isinstance(value, np.ndarray): return value.tolist()
    if isinstance(value, np.generic): return value.item()
    if isinstance(value, dict): return {key: _public(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)): return [_public(item) for item in value]
    return value


def settlement_details(sim, sid):
    if not getattr(sim, 'community', None) or sid not in sim.community['settlements']:
        return None
    from . import community_economy
    row = deepcopy(sim.community['settlements'][sid])
    row.update(id=int(sid), year=int(sim.year), population=int(sim.settlement_counts()[sid]),
               alive=bool(sim.st.alive[sid]), economy=community_economy.settlement_details(sim, sid))
    return _public(row)


def payload(sim):
    if not getattr(sim, 'community', None):
        return None
    flags = sim.cfg.community
    features = {key: bool(getattr(flags, key + '_enabled'))
                for key in ('memories', 'factions', 'rituals', 'breeding', 'resettlement')}
    features['breeding'] &= getattr(sim, 'ecology', None) is not None
    sites = sim.community['sites'].get('records', {})
    return {'enabled': True, 'model': MODEL, 'year': int(sim.year), 'features': features,
            'settlements': [settlement_details(sim, sid) for sid in sorted(sim.community['settlements'])],
            'sites': _public(list(sites.values()))}


def validate(sim):
    value = getattr(sim, 'community', None)
    if not enabled(sim):
        if value is not None: raise ValueError('Disabled community state must be absent')
        return
    if not isinstance(value, dict) or value.get('model') != MODEL or type(value.get('year')) is not int or value['year'] != sim.year:
        raise ValueError('Enabled community state is missing or stale')
    rows = value.get('settlements')
    if not isinstance(rows, dict) or set(rows) != set(range(sim.st.n)):
        raise ValueError('Community settlement identities differ from the world')
    for sid, row in rows.items():
        if not isinstance(row, dict) or not {'memories', 'rituals', 'last_festival', 'ritual_labor', 'observance_year'} <= row.keys():
            raise ValueError('Incomplete community settlement state')
        if not isinstance(row, dict) or not isinstance(row.get('memories'), list) or len(row['memories']) > MAX_MEMORIES:
            raise ValueError('Invalid bounded memory inventory')
        if not isinstance(row.get('rituals'), list) or len(row['rituals']) > 3:
            raise ValueError('Invalid ritual inventory')
        for memory in row['memories']:
            if not isinstance(memory, dict) or memory.get('holder') != sid or memory.get('valence') not in {'grievance', 'pride'}:
                raise ValueError('Invalid memory holder or stance')
            if type(memory.get('salience')) not in (int, float) or not 0 <= memory['salience'] <= 1:
                raise ValueError('Invalid memory salience')
            for key in ('source_year', 'recorded_year', 'last_recalled', 'retell_count'):
                if type(memory.get(key)) is not int or memory[key] < 0 or (key != 'retell_count' and memory[key] > sim.year):
                    raise ValueError('Invalid memory chronology')
            if memory['source_year'] > memory['recorded_year']:
                raise ValueError('Memory precedes its source')
            if not isinstance(memory.get('claim'), dict) or memory['claim'].get('epistemic_status') != 'belief' or not isinstance(memory.get('fact'), dict):
                raise ValueError('Memory must separate belief from factual reference')
            if any(not isinstance(memory.get(key), str) or not memory[key] for key in ('id', 'source_key', 'event_key')):
                raise ValueError('Memory lacks exact source identity')
            _validate_memory(sim, sid, memory)
            target = memory.get('target')
            if target is not None and (type(target) is not int or not 0 <= target < sim.st.n):
                raise ValueError('Memory target is not a recorded settlement')
        if not sim.cfg.community.memories_enabled and row['memories']:
            raise ValueError('Disabled memories remain active')
        if not sim.cfg.community.rituals_enabled and (row['rituals'] or row.get('last_festival')):
            raise ValueError('Disabled rituals remain active')
        if type(row.get('ritual_labor')) not in (int, float) or not 0 <= row['ritual_labor'] <= .02:
            raise ValueError('Invalid observance labor cost')
        for ritual in row['rituals']:
            if not isinstance(ritual, dict) or not {'id', 'kind', 'label', 'since', 'interval', 'source_key', 'last_held'} <= ritual.keys():
                raise ValueError('Incomplete ritual state')
            if type(ritual.get('since')) is not int or not 0 <= ritual['since'] <= sim.year or type(ritual.get('interval')) is not int or ritual['interval'] < 1:
                raise ValueError('Invalid ritual chronology')
            _validate_ritual(sim, sid, ritual)
        if len({memory['id'] for memory in row['memories']}) != len(row['memories']) or len({ritual['id'] for ritual in row['rituals']}) != len(row['rituals']):
            raise ValueError('Repeated community identity')
        observed = row.get('observance_year')
        if observed is not None and (type(observed) is not int or not int(sim.st.founded[sid]) <= observed <= sim.year):
            raise ValueError('Invalid observance year')
        festival = row.get('last_festival')
        if festival is not None:
            if not isinstance(festival, dict):
                raise ValueError('Invalid observance record')
            year = festival.get('year')
            if type(year) is not int or not int(sim.st.founded[sid]) <= year <= sim.year:
                raise ValueError('Invalid observance chronology')
            _event_key(sim, festival.get('event_key'), sid, {'ritual_held'}, year, year)
            _ritual_identity(sim, sid, festival.get('ritual_id'), year)
            attendees = festival.get('attendees')
            if not isinstance(attendees, list) or not attendees or any(type(pid) is not int or not 0 <= pid < sim.pop.n for pid in attendees) or len(set(attendees)) != len(attendees):
                raise ValueError('Invalid observance participants')
            if any(sim.pop.born[pid] > year or (sim.pop.died[pid] >= 0 and sim.pop.died[pid] < year) for pid in attendees):
                raise ValueError('Observance participants were not alive at its year')
            if type(festival.get('labor_penalty')) not in (int, float) or not 0 <= festival['labor_penalty'] <= .02:
                raise ValueError('Invalid observance labor ledger')
            for before, after, spent in (('food_before', 'food_after', 'food_spent'), ('wealth_before', 'wealth_after', 'wealth_spent')):
                if any(type(festival.get(key)) not in (int, float) or not math.isfinite(festival[key]) or festival[key] < -1e-9 for key in (before, after, spent)):
                    raise ValueError('Invalid observance resource ledger')
                if not math.isclose(festival[before] - festival[spent], festival[after], abs_tol=1e-8):
                    raise ValueError('Observance ledger does not conserve resources')
    from . import community_economy, ruins
    community_economy.validate(sim)
    ruins.validate(sim)


def _event_key(sim, key, sid, kinds, earliest, latest):
    match = re.fullmatch(r'community:(\d+):(\d+):([a-z_]+):(\d+)', str(key))
    if not match or int(match[2]) != sid or match[3] not in kinds or not earliest <= int(match[1]) <= latest:
        raise ValueError('Invalid exact community event identity')


def _source_key(sim, key, latest):
    match = re.fullmatch(r'(founding|conquest):(\d+):(\d+)(?::(\d+))?', str(key))
    if match:
        ids = [int(match[3])] + ([int(match[4])] if match[4] is not None else [])
        if (len(ids) != (2 if match[1] == 'conquest' else 1)
                or not 0 <= int(match[2]) <= latest
                or any(not 0 <= sid < sim.st.n or int(sim.st.founded[sid]) > int(match[2]) for sid in ids)
                or (match[1] == 'conquest' and ids[0] == ids[1])):
            raise ValueError('Invalid factual source identity')
        return
    match = re.fullmatch(r'resettlement:(\d+):(\d+)', str(key))
    if not match or not 0 <= int(match[1]) <= latest or not 0 <= int(match[2]) < sim.st.n or int(sim.st.founded[int(match[2])]) > int(match[1]):
        raise ValueError('Unknown factual source identity')


def _validate_memory(sim, sid, memory):
    source = memory['source_key']; fact = memory['fact']; claim = memory['claim']
    _source_key(sim, source, memory['recorded_year'])
    if memory['id'] != f'account:{sid}:{source}' or memory['last_recalled'] < memory['source_year']:
        raise ValueError('Invalid account identity or chronology')
    _event_key(sim, memory['event_key'], sid, {'memory_formed', 'memory_retold', 'memory_carried'}, memory['recorded_year'], sim.year)
    if type(fact.get('year')) is not int or fact['year'] != memory['source_year']:
        raise ValueError('Memory source year differs from factual record')
    if fact.get('type') == 'settlement_conquered':
        if any(type(fact.get(key)) is not int or not 0 <= fact[key] < sim.st.n for key in ('winner', 'loser')) or type(fact.get('killed')) is not int or fact['killed'] < 0:
            raise ValueError('Invalid remembered conquest facts')
        if source != f"conquest:{fact['year']}:{fact['winner']}:{fact['loser']}":
            raise ValueError('Remembered conquest differs from exact source identity')
    elif fact.get('type') == 'settlement_resettled':
        if type(fact.get('settlement')) is not int or source != f"resettlement:{fact['year']}:{fact['settlement']}" or fact.get('site_id') not in sim.community['sites']['records']:
            raise ValueError('Invalid remembered return facts')
    else:
        raise ValueError('Unsupported remembered fact')
    if not isinstance(claim, dict) or claim.get('interpretation') not in {'deliverance', 'unjust_defeat', 'ancestral_claim'} or not isinstance(claim.get('text'), str) or not claim['text'] or type(claim.get('claimed_losses')) not in (int, float) or not math.isfinite(claim['claimed_losses']) or claim['claimed_losses'] < 0:
        raise ValueError('Invalid attributed claim')


def _ritual_identity(sim, sid, identity, year):
    prefix = f'ritual:{sid}:'
    if not isinstance(identity, str) or not identity.startswith(prefix):
        raise ValueError('Invalid ritual identity')
    suffix = identity[len(prefix):]
    if suffix != 'founding':
        _source_key(sim, suffix, year)


def _validate_ritual(sim, sid, ritual):
    _ritual_identity(sim, sid, ritual.get('id'), ritual['since'])
    source = ritual.get('source_key')
    if source is not None:
        _source_key(sim, source, ritual['since'])
        if ritual.get('kind') == 'founding_observance' and source != f'founding:{int(sim.st.founded[sid])}:{sid}':
            raise ValueError('Founding ritual commemorates a different settlement')
        expected = f'ritual:{sid}:founding' if ritual.get('kind') == 'founding_observance' else f'ritual:{sid}:{source}'
        if ritual['id'] != expected:
            raise ValueError('Ritual differs from its factual source')
    if ritual.get('kind') not in {'founding_observance', 'remembrance'} or not isinstance(ritual.get('label'), str) or not ritual['label']:
        raise ValueError('Invalid ritual description')
    held = ritual.get('last_held')
    if held is not None and (type(held) is not int or not ritual['since'] < held <= sim.year):
        raise ValueError('Invalid last observance year')
