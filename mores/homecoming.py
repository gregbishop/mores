"""Persistent, evidence-backed household intentions; no model or random draws."""
from copy import deepcopy
import re

import numpy as np

MODEL = 'homecoming-v1'
STATUSES = {'active', 'returned', 'settled', 'ended'}
CHOICES = {'wait', 'return', 'settle'}
REASONS = {
    'recovering': 'The household is allowing time to recover before travelling home.',
    'unsafe_home': 'Home cannot yet support a safe return.',
    'lost_home': 'The original home is no longer an inhabited settlement.',
    'unreachable': 'No feasible route home is available within the travel limit.',
    'funded_work': 'An actual funded project temporarily prevents departure.',
    'feasible': 'Home is safe and reachable and the recovery wait is over.',
    'safe_exile': 'After prolonged exile, these members accept their safe host as home.',
    'home_priority': 'Returning home outweighs the measured food and connection advantages of remaining.',
    'food_priority': 'Food is the strongest advantage of remaining in this comparison.',
    'connection_priority': 'Nearby family or recorded positive ties are the strongest advantage of remaining.',
}


def enabled(sim):
    return sim.cfg.life.enabled and sim.cfg.life.households_enabled and sim.cfg.life.homecoming_enabled


def _state(sim):
    return (getattr(sim, 'life', None) or {}).get('homecoming') if enabled(sim) else None


def initialize(sim):
    return {'model': MODEL, 'activated_at': int(sim.year), 'goals': {}}


def _link(key, mechanism):
    return {'source_key': key, 'relationship': 'contributed_to', 'mechanism': mechanism}


def _emit(sim, goal, sid, kind, detail, links):
    from .life import emit
    return emit(sim, sid, kind, {'goal_id': goal['id'], 'household': goal['household'],
        'home': goal['home'], 'homecoming_model': MODEL, **detail, 'links': links}, other=goal['home'])


def adopt(sim, hid, agents, home, flight_key):
    state = _state(sim)
    if state is None or not len(agents) or flight_key in state['goals']:
        return
    # A preserved source identifies the actual displacement, including on a branch.
    if not isinstance(flight_key, str) or not re.fullmatch(rf'life:\d+:{home}:household_fled:\d+', flight_key):
        return
    goal = {'id': flight_key, 'household': int(hid), 'home': int(home),
        'agents': sorted(map(int, agents)), 'adopted': int(sim.year), 'updated': int(sim.year),
        'flight_key': flight_key, 'status': 'active', 'returned': [], 'settled': [], 'lost': [],
        'decisions': [], 'last_decisions': {}, 'return_keys': [], 'blocked_returns': {}, 'outcome_key': None}
    sid = int(sim.pop.settlement[agents[0]])
    from .competing_goals import reconcile_goal
    reconcile_goal(sim, goal)
    goal['started_key'] = _emit(sim, goal, sid, 'homecoming_started',
        {'agents': goal['agents'], 'adopted': goal['adopted'],
         **({'competing': deepcopy(goal['competing'])} if 'competing' in goal else {})},
        [_link(flight_key, 'These actually displaced members adopted an intention to return to their recorded home.')])
    state['goals'][flight_key] = goal


def prepare(sim):
    state = _state(sim)
    if state is None:
        return
    from . import households
    homes = sim.life['households']
    covered = {pid for goal in state['goals'].values() if goal['status'] == 'active'
               for pid in goal['agents'] if pid not in goal['returned'] and pid not in goal['settled']}
    for hid, members in households._members(sim).items():
        group = homes['groups'][hid]
        for home in sorted(set(map(int, homes['refuge_origin'][members])) - {-1}):
            key = group['flight_keys'].get(home)
            if not isinstance(key, str):
                continue
            match = re.fullmatch(rf'life:(\d+):{home}:household_fled:\d+', key)
            if not match:
                continue
            agents = np.array([pid for pid in members if pid not in covered
                and homes['refuge_origin'][pid] == home and homes['displaced_since'][pid] == int(match[1])], dtype=np.int64)
            adopt(sim, hid, agents, home, key)
    # Children join the mother's actual displaced household; no ancestry is invented.
    for goal in state['goals'].values():
        from .competing_goals import reconcile_goal
        reconcile_goal(sim, goal)
        if goal['status'] != 'active':
            continue
        additions = [int(pid) for pid in sim.pop.living() if pid not in covered
            and homes['membership'][pid] == goal['household']
            and homes['refuge_origin'][pid] == goal['home']
            and int(sim.pop.mother[pid]) in set(goal['agents']) - set(goal['returned']) - set(goal['settled'])]
        goal['agents'] = sorted(set(goal['agents']) | set(additions))
        covered.update(additions)


def _decision(sim, goal, party, host, choice, reason, ordinary, extra=(), *, tradeoff=None):
    signature = [party.tolist(), choice, reason, ordinary]
    # Only a changed choice or reason adds a decision. Additional observational
    # events would renumber unrelated episode keys used by identity-scoped draws.
    if goal['last_decisions'].get(host, {}).get('signature') == signature:
        return goal['last_decisions'][host]['event_key']
    changed = choice != ordinary
    detail = {'agents': party.tolist(), 'choice': choice, 'reason': reason,
              'ordinary': ordinary, 'changed': changed, 'host': host,
              'mechanism': REASONS[reason]}
    if tradeoff is not None:
        detail['tradeoff'] = deepcopy(tradeoff)
    links = [_link(goal['started_key'], 'The recorded homecoming intention guides this household choice.'), *extra]
    key = _emit(sim, goal, host, 'homecoming_decision', detail, links)
    goal['last_decisions'][host] = {'signature': signature, 'event_key': key}
    goal['decisions'].append({'year': int(sim.year), **detail, 'event_key': key})
    # The complete journal is canonical; a census retains its latest 64 choices.
    goal['decisions'] = goal['decisions'][-64:]
    goal['updated'] = int(sim.year)
    return key


def pursue(sim, hid, agents, host, cache):
    """Return IDs owned by this goal; emergency refuge remains available when unsafe."""
    state = _state(sim)
    if state is None:
        return set()
    from . import households as h
    homes = sim.life['households']
    held = set()
    for goal in list(state['goals'].values()):
        if goal['status'] != 'active' or goal['household'] != hid:
            continue
        home = goal['home']
        pending = set(goal['agents']) - set(goal['returned']) - set(goal['settled'])
        party = agents[np.isin(agents, list(pending)) & (homes['refuge_origin'][agents] == home)]
        if not len(party):
            continue
        age = int(np.min(sim.year - homes['displaced_since'][party]))
        safe = h._safe(sim, home)
        reachable = safe and h._reachable(sim, host, home, sim.cfg.life.refuge_distance, cache)
        ordinary = 'return' if reachable and age >= sim.cfg.life.return_years else 'wait'
        from . import competing_goals
        if competing_goals.enabled(sim):
            held.update(competing_goals.pursue(sim, goal, party, host, age, reachable, ordinary))
            continue
        reason = ('lost_home' if not h._occupied(sim, home) else 'unsafe_home' if not safe
                  else 'unreachable' if not reachable else 'recovering')
        if reachable and age >= sim.cfg.life.homecoming_wait_years:
            if h._return_blocked(sim, hid, party, host, home, episode=goal):
                refusal = goal['blocked_returns'][home]
                _decision(sim, goal, party, host, 'wait', 'funded_work', 'wait',
                    [_link(refusal['event_key'], 'This actual bounded labor restriction delayed departure.')])
                held.update(party.tolist())
                continue
            group = homes['groups'][hid]
            links = [_link(goal['flight_key'], 'Recovery at the recorded origin permits this displaced household’s return.')]
            refusal = goal['blocked_returns'].get(home)
            if refusal and refusal['flight_key'] == goal['flight_key']:
                links.append(_link(refusal['event_key'], 'The bounded host restriction ended before this homecoming.'))
            if sim.cfg.life.relationships_enabled:
                from .relationships import release_source
                release = release_source(sim, hid, home)
                if release and any(e['detail'].get('key') == release for e in getattr(sim.events, 'life', [])):
                    links.append(_link(release, 'The leader allowed this homecoming despite funded work.'))
            key = _decision(sim, goal, party, host, 'return', 'feasible', ordinary, links)
            h._move(sim, hid, party, host, home, 'homecoming',
                [*links, _link(key, 'This recorded choice led to the actual movement home.')])
            held.update(party.tolist())
        elif not reachable and age >= sim.cfg.life.homecoming_patience and h._safe(sim, host):
            _decision(sim, goal, party, host, 'settle', 'safe_exile', ordinary)
            goal['settled'] = sorted(set(goal['settled']) | set(party.tolist()))
            homes['refuge_origin'][party] = -1
            homes['displaced_since'][party] = -1
            held.update(party.tolist())
        else:
            _decision(sim, goal, party, host, 'wait', reason, ordinary)
            if h._safe(sim, host):
                held.update(party.tolist())
    return held


def record_return(sim, hid, agents, home, event_key):
    state = _state(sim)
    if state is None:
        return
    for goal in state['goals'].values():
        if goal['status'] != 'active' or goal['household'] != hid or goal['home'] != home:
            continue
        returned = set(map(int, agents)) & set(goal['agents']) - set(goal['settled']) - set(goal['returned'])
        if returned:
            goal['returned'] = sorted(set(goal['returned']) | returned)
            goal['return_keys'].append({'event_key': event_key, 'agents': sorted(returned)})


def finish_year(sim):
    state = _state(sim)
    if state is None:
        return
    for goal in state['goals'].values():
        if goal['status'] != 'active':
            continue
        alive = [pid for pid in goal['agents'] if sim.pop.alive[pid]]
        goal['lost'] = sorted(set(goal['agents']) - set(alive) - set(goal['returned']) - set(goal['settled']))
        pending = set(alive) - set(goal['returned']) - set(goal['settled'])
        goal['updated'] = int(sim.year)
        if pending:
            continue
        goal['status'] = 'settled' if goal['settled'] else 'returned' if goal['returned'] else 'ended'
        sid = int(sim.pop.settlement[alive[0]]) if alive else goal['home']
        links = [_link(goal['started_key'], 'This closes the recorded homecoming intention.')]
        links += [_link(entry['event_key'], 'These goal participants actually returned home.') for entry in goal['return_keys']]
        links += [_link(step['event_key'], 'This recorded household choice contributed to the outcome.')
                  for step in goal['decisions'] if step['choice'] in {'return', 'settle'}]
        goal['outcome_key'] = _emit(sim, goal, sid, 'homecoming_ended',
            {key: deepcopy(goal[key]) for key in ('agents', 'status', 'returned', 'settled', 'lost')}, links)
    # Active intentions persist. Older closed intentions remain in canonical history.
    closed = {}
    for ident, goal in state['goals'].items():
        if goal['status'] != 'active':
            closed.setdefault(goal['household'], []).append((goal['updated'], ident))
    for values in closed.values():
        for _, ident in sorted(values)[:-8]:
            del state['goals'][ident]


def reconcile(sim):
    if not enabled(sim):
        sim.life.pop('homecoming', None)
    elif 'homecoming' not in sim.life:
        sim.life['homecoming'] = initialize(sim)
    if 'homecoming' in sim.life:
        from .competing_goals import reconcile_goal
        for goal in sim.life['homecoming']['goals'].values():
            reconcile_goal(sim, goal)


def settlement_details(sim, sid):
    state = _state(sim)
    if state is None:
        return None
    return {'model': MODEL, 'goals': [deepcopy(goal) for goal in state['goals'].values()
        if goal['home'] == sid or any(sim.pop.alive[pid] and sim.pop.settlement[pid] == sid for pid in goal['agents'])]}


def validate(sim):
    state = (getattr(sim, 'life', None) or {}).get('homecoming')
    if not enabled(sim):
        if state is not None:
            raise ValueError('disabled homecoming has state')
        return
    if not isinstance(state, dict) or state.get('model') != MODEL or not isinstance(state.get('goals'), dict):
        raise ValueError('invalid homecoming state')
    if type(state.get('activated_at')) is not int or not 0 <= state['activated_at'] <= sim.year:
        raise ValueError('invalid homecoming activation year')
    for ident, goal in state['goals'].items():
        if not isinstance(goal, dict) or goal.get('id') != ident or goal.get('flight_key') != ident:
            raise ValueError('invalid homecoming identity')
        hid, home = goal.get('household'), goal.get('home')
        if type(hid) is not int or hid not in sim.life['households']['groups'] or type(home) is not int or not 0 <= home < sim.st.n:
            raise ValueError('invalid homecoming household or home')
        match = re.fullmatch(rf'life:(\d+):{home}:household_fled:\d+', ident)
        if not match or not int(match[1]) <= goal.get('adopted', -1) <= goal.get('updated', -1) <= sim.year:
            raise ValueError('invalid homecoming source chronology')
        if goal.get('status') not in STATUSES or type(goal.get('adopted')) is not int or goal['adopted'] < state['activated_at']:
            raise ValueError('invalid homecoming status or adoption')
        for field in ('agents', 'returned', 'settled', 'lost'):
            ids = goal.get(field)
            if not isinstance(ids, list) or len(set(ids)) != len(ids) or any(type(pid) is not int or not 0 <= pid < sim.pop.n for pid in ids):
                raise ValueError('invalid homecoming people')
        if not goal['agents'] or any(not set(goal[field]) <= set(goal['agents']) for field in ('returned', 'settled', 'lost')):
            raise ValueError('invalid homecoming outcome people')
        if any(sim.life['households']['membership'][pid] != hid for pid in goal['agents']):
            raise ValueError('homecoming people belong to another household')
        if (set(goal['returned']) & (set(goal['settled']) | set(goal['lost']))
                or set(goal['settled']) & set(goal['lost'])):
            raise ValueError('invalid homecoming overlapping outcomes')
        if not isinstance(goal.get('return_keys'), list) or not isinstance(goal.get('blocked_returns'), dict):
            raise ValueError('invalid homecoming return evidence')
        returned = []
        for entry in goal['return_keys']:
            if (not isinstance(entry, dict) or not isinstance(entry.get('event_key'), str)
                    or not re.fullmatch(r'life:\d+:\d+:household_returned:\d+', entry['event_key'])
                    or not isinstance(entry.get('agents'), list)):
                raise ValueError('invalid homecoming return evidence')
            returned.extend(entry['agents'])
        if sorted(returned) != goal['returned']:
            raise ValueError('homecoming return people differ from evidence')
        for field, kind in (('started_key', 'homecoming_started'), ('outcome_key', 'homecoming_ended')):
            key = goal.get(field)
            if field == 'outcome_key' and goal['status'] == 'active' and key is None:
                continue
            when = goal['adopted'] if field == 'started_key' else goal['updated']
            if not isinstance(key, str) or not re.fullmatch(rf'life:{when}:\d+:{kind}:\d+', key):
                raise ValueError('invalid homecoming event source')
        if not isinstance(goal.get('decisions'), list) or len(goal['decisions']) > 64 or not isinstance(goal.get('last_decisions'), dict):
            raise ValueError('invalid homecoming decisions')
        for step in goal['decisions']:
            if (not isinstance(step, dict) or step.get('choice') not in CHOICES or step.get('reason') not in REASONS
                    or type(step.get('year')) is not int or not goal['adopted'] <= step['year'] <= sim.year
                    or not isinstance(step.get('event_key'), str)
                    or not re.fullmatch(rf'life:{step["year"]}:\d+:homecoming_decision:\d+', step['event_key'])):
                raise ValueError('invalid homecoming decision evidence')
            if (step.get('ordinary') not in {'wait', 'return'} or type(step.get('changed')) is not bool
                    or step['changed'] != (step['choice'] != step['ordinary'])
                    or not isinstance(step.get('agents'), list) or not step['agents']
                    or not set(step['agents']) <= set(goal['agents'])):
                raise ValueError('invalid homecoming decision participants or comparison')
        for host, row in goal['last_decisions'].items():
            if (type(host) is not int or not 0 <= host < sim.st.n or not isinstance(row, dict)
                    or not isinstance(row.get('signature'), list) or len(row['signature']) != 4
                    or not isinstance(row.get('event_key'), str)
                    or not re.fullmatch(rf'life:\d+:{host}:homecoming_decision:\d+', row['event_key'])):
                raise ValueError('invalid homecoming latest choice')
        for home, refusal in goal['blocked_returns'].items():
            if (home != goal['home'] or refusal.get('flight_key') != goal['flight_key']
                    or refusal.get('household') != hid or type(refusal.get('since')) is not int
                    or type(refusal.get('blocked_until')) is not int
                    or not goal['adopted'] <= refusal['since'] < refusal['blocked_until'] <= refusal['since'] + 2):
                raise ValueError('invalid homecoming bounded restriction')
        from .competing_goals import validate as validate_competing
        validate_competing(sim, goal)
