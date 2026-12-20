"""Bounded household priorities, measured alternatives, and explicit opportunity costs.

These are deterministic model preferences, not inferred psychology. Food is a
comparison of the last annual supply with population after arrival, not a forecast.
"""
from copy import deepcopy
import math

import numpy as np

MODEL = 'competing-goals-v1'
OBJECTIVES = ['home', 'food', 'connection']
FOOD_BASIS = 'Latest annual food support × people fed / population after arrival; not a harvest forecast.'
COMPARISON = 'Homecoming timing rule in the same conditions, before any funded-work release check.'


def enabled(sim):
    from .homecoming import enabled as homecoming_enabled
    return homecoming_enabled(sim) and sim.cfg.life.competing_goals_enabled


def reconcile_goal(sim, goal):
    if not enabled(sim):
        goal.pop('competing', None)
    elif goal['status'] == 'active' and 'competing' not in goal:
        goal['competing'] = {'model': MODEL, 'activated_at': int(sim.year), 'objectives': OBJECTIVES.copy()}


def _contacts(sim, party):
    """At most 64 directed links to living people outside this travelling party."""
    from . import relationships
    members = set(map(int, party))
    rows = {}
    def add(person, other, basis, strength, source=None):
        if other in members or not 0 <= other < sim.pop.n or not sim.pop.alive[other]:
            return
        key = (person, other)
        row = {'person': person, 'other_person': other, 'settlement': int(sim.pop.settlement[other]),
               'basis': basis, 'strength': strength}
        if source:
            row['source_key'] = source
        if key not in rows or strength > rows[key]['strength']:
            rows[key] = row
    for person in sorted(members):
        for parent in (sim.pop.mother[person], sim.pop.father[person]):
            add(person, int(parent), 'parent', 1.)
    for child in sim.pop.living():
        for parent in {int(sim.pop.mother[child]), int(sim.pop.father[child])} & members:
            add(parent, int(child), 'child', 1.)
    if relationships.enabled(sim):
        for row in sim.life['relationships']['ties'].values():
            person, other = row['person'], row['other_person']
            if person in members:
                strength = relationships.score(sim, person, other)
                if strength > 0 and row.get('event_key'):
                    add(person, other, 'recorded positive tie', strength, row['event_key'])
    return sorted(rows.values(), key=lambda r: (-r['strength'], r['person'], r['other_person']))[:64]


def _food(sim, sid, arriving):
    row = sim.ecology.settlements.get(sid) if sim.ecology is not None else None
    population = int(np.sum(sim.pop.alive & (sim.pop.settlement == sid))) + arriving
    if row is None:
        return {'adequacy': 1., 'observed': False, 'population_after': population,
                'people_fed': 0, 'annual_support': 1.}
    support, fed = float(row['food_support']), int(row['food_population'])
    return {'adequacy': support * fed / max(1, population), 'observed': True,
            'population_after': population, 'people_fed': fed, 'annual_support': support}


def evaluate(sim, goal, party, host, age, reachable):
    from . import households as h
    cfg = sim.cfg.life
    eligible = reachable and age >= cfg.homecoming_wait_years
    safe_host = h._safe(sim, host)
    settling = safe_host and age >= cfg.homecoming_patience
    baseline = 'return' if eligible else 'settle' if not reachable and settling else 'wait'
    children = int(np.sum(sim.pop.age[party] < cfg.adult_age))
    weights = {'home': cfg.goal_home_weight * (1 + min(1., age / cfg.homecoming_patience)),
               'food': cfg.goal_food_weight * (1 + children / len(party)),
               'connection': cfg.goal_connection_weight}
    contacts = _contacts(sim, party)
    total = sum(row['strength'] for row in contacts)
    options = []
    for action, sid, arriving, feasible in [('return', goal['home'], len(party), eligible),
                                          ('stay', host, 0, safe_host)]:
        food = _food(sim, sid, arriving)
        nearby = sum(row['strength'] for row in contacts if row['settlement'] == sid)
        connection = nearby / total if total else 0.
        contributions = {'home': weights['home'] if action == 'return' else 0.,
                         'food': weights['food'] * min(1., food['adequacy']),
                         'connection': weights['connection'] * connection}
        options.append({'action': action, 'settlement': sid, 'feasible': bool(feasible),
                        'food': food, 'nearby_contacts': sum(r['settlement'] == sid for r in contacts),
                        'connection': connection, 'contributions': contributions,
                        'score': sum(contributions.values())})
    returning, staying = options
    # Ties go home; an unsafe host cannot outvote a feasible return.
    prefer_return = eligible and (not safe_host or returning['score'] >= staying['score'])
    choice = 'return' if prefer_return else 'settle' if settling else 'wait'
    if prefer_return:
        reason = 'home_priority' if safe_host else 'feasible'
    elif eligible and safe_host:
        advantages = {key: staying['contributions'][key] - returning['contributions'][key]
                      for key in ('food', 'connection')}
        reason = max(advantages, key=advantages.get) + '_priority'
    else:
        reason = ('lost_home' if not h._occupied(sim, goal['home']) else 'unsafe_home'
                  if not h._safe(sim, goal['home']) else 'unreachable' if not reachable else 'recovering')
        if choice == 'settle':
            reason = 'safe_exile'
    evidence = {'model': MODEL, 'objectives': OBJECTIVES.copy(), 'children': children,
                'weights': weights, 'contacts': contacts, 'options': options,
                'preferred': choice, 'without_competing': baseline,
                'comparison_basis': COMPARISON, 'food_basis': FOOD_BASIS}
    finalize(evidence, choice)
    return choice, reason, evidence


def finalize(evidence, choice):
    """Also called if an actual work restriction delays the preferred return."""
    evidence['chosen'] = choice
    evidence['changed'] = choice != evidence['without_competing']
    returning, staying = evidence['options']
    selected, forgone = (returning, staying) if choice == 'return' else (staying, returning)
    costs = []
    if choice == 'settle':
        costs.append('The household closes its intention to return to the original home.')
    elif choice == 'wait':
        costs.append('Returning to the original home is postponed for these members.')
    if selected['food']['observed'] and forgone['food']['observed'] and selected['food']['adequacy'] < forgone['food']['adequacy']:
        costs.append('This option has a lower estimated food adequacy than the alternative.')
    if selected['nearby_contacts'] < forgone['nearby_contacts']:
        costs.append('This option puts fewer of the recorded outside connections nearby.')
    if not costs:
        costs.append('No loss of food adequacy or nearby recorded connections appears in this comparison.')
    evidence['costs'] = costs


def pursue(sim, goal, party, host, age, reachable, ordinary):
    from . import homecoming as g, households as h
    choice, reason, evidence = evaluate(sim, goal, party, host, age, reachable)
    links = [g._link(row['source_key'], 'This recorded personal tie entered the connection comparison.')
             for row in evidence['contacts'] if row.get('source_key')]
    if choice == 'return':
        home = goal['home']
        if h._return_blocked(sim, goal['household'], party, host, home, episode=goal):
            refusal = goal['blocked_returns'][home]
            choice, reason, ordinary = 'wait', 'funded_work', 'wait'
            evidence['constraint'] = 'funded_work'
            evidence['without_competing'] = 'wait'
            links.append(g._link(refusal['event_key'], 'This actual bounded labor restriction delayed departure.'))
            finalize(evidence, choice)
        else:
            links.append(g._link(goal['flight_key'], 'These members can now return from their recorded displacement.'))
            refusal = goal['blocked_returns'].get(home)
            if refusal and refusal['flight_key'] == goal['flight_key']:
                links.append(g._link(refusal['event_key'], 'The bounded host restriction ended before this return.'))
            if sim.cfg.life.relationships_enabled:
                from .relationships import release_source
                release = release_source(sim, goal['household'], home)
                if release and any(e['detail'].get('key') == release for e in getattr(sim.events, 'life', [])):
                    links.append(g._link(release, 'The leader allowed departure despite funded work.'))
    key = g._decision(sim, goal, party, host, choice, reason, ordinary, links, tradeoff=evidence)
    if choice == 'return':
        h._move(sim, goal['household'], party, host, goal['home'], 'homecoming',
                [*links, g._link(key, 'This recorded comparison led to the actual return.')])
    elif choice == 'settle':
        goal['settled'] = sorted(set(goal['settled']) | set(party.tolist()))
        sim.life['households']['refuge_origin'][party] = -1
        sim.life['households']['displaced_since'][party] = -1
    return set(party.tolist()) if choice == 'return' or h._safe(sim, host) or reason == 'funded_work' else set()


def preference_effects(evidence, *, party_size=None):
    """Read-only score comparisons over recorded facts, never alternate histories.

    Unavailable, unobserved or constrained alternatives cannot support an
    attribution. Party size must come from this decision, not today's household.
    """
    options = evidence.get('options', [])
    if (evidence.get('model') != MODEL or len(options) != 2
            or evidence.get('constraint')
            or evidence.get('preferred') != evidence.get('chosen')
            or evidence.get('preferred') not in {'return', 'wait', 'settle'}):
        return None
    returning, staying = options
    if ([option.get('action') for option in options] != ['return', 'stay']
            or not all(option.get('feasible') and option.get('food', {}).get('observed')
                       for option in options)):
        return None
    preferred = 'return' if evidence['preferred'] == 'return' else 'stay'
    without_food = ('return' if
        sum(returning['contributions'][key] for key in ('home', 'connection')) >=
        sum(staying['contributions'][key] for key in ('home', 'connection')) else 'stay')
    food_changed = preferred != without_food
    target = 'returning home' if preferred == 'return' else 'remaining here'
    notes = ([f'Food changed the preference toward {target} under the recorded conditions.']
             if food_changed else
             [f'Home and personal connections favored {target} even without the food priority.'])
    children = evidence['children']
    without_child, children_changed = None, None
    if children == 0:
        without_child, children_changed = preferred, False
    elif type(party_size) is int and 0 < children <= party_size:
        base_food = evidence['weights']['food'] / (1 + children / party_size)
        def adult_score(option):
            return sum((option['contributions']['home'],
                        base_food * min(1., option['food']['adequacy']),
                        option['contributions']['connection']))
        without_child = 'return' if adult_score(returning) >= adult_score(staying) else 'stay'
        children_changed = preferred != without_child
        members = f"{children} {'child' if children == 1 else 'children'}"
        notes.append(f'The additional food priority for the {members} '
                     + (f'changed the preference toward {target}.' if children_changed
                        else 'did not change the preferred place.'))
    return {'preferred': preferred, 'without_food': without_food,
            'food_changed': food_changed, 'without_child_priority': without_child,
            'children_changed': children_changed, 'notes': notes,
            'food_summary': 'Using the last annual supply, estimated food covered '
                f"{returning['food']['adequacy']:.0%} of annual need at home after arrival "
                f"and {staying['food']['adequacy']:.0%} if they remained.",
            'scope': 'These comparisons hold the recorded circumstances fixed; they do not predict later outcomes.'}


def describe(evidence, *, party_size=None):
    """One shared factual explanation for history, Why, census and Markdown."""
    options = []
    for option in evidence['options']:
        food = option['food']
        adequacy = f"{food['adequacy']:.0%} of annual need" if food['observed'] else 'food unknown (neutral score)'
        label = 'Return home' if option['action'] == 'return' else 'Remain here'
        availability = '' if option['feasible'] else ' (currently unavailable)'
        options.append(f"{label}{availability}: {adequacy}; {option['nearby_contacts']} recorded outside connections nearby.")
    effects = preference_effects(evidence, party_size=party_size)
    comparison = [*effects['notes'], effects['scope']] if effects else []
    return [*options, *comparison, *evidence['costs'], FOOD_BASIS]


def validate(sim, goal):
    marker = goal.get('competing')
    if enabled(sim) and goal['status'] == 'active' and marker is None:
        raise ValueError('missing competing goal activation')
    if marker is not None and (not enabled(sim) or not isinstance(marker, dict) or marker.get('model') != MODEL
            or marker.get('objectives') != OBJECTIVES or type(marker.get('activated_at')) is not int
            or not goal['adopted'] <= marker['activated_at'] <= sim.year):
        raise ValueError('invalid competing goal activation')
    for step in goal['decisions']:
        data = step.get('tradeoff')
        if data is None:
            continue
        try:
            _validate_evidence(sim, step, data)
        except (KeyError, TypeError, AssertionError, ValueError, IndexError) as exc:
            raise ValueError('invalid competing goal evidence') from exc


def _validate_evidence(sim, step, data):
    if not (data['model'] == MODEL and data['objectives'] == OBJECTIVES): raise ValueError("invalid competing evidence field")
    if not (data['chosen'] == step['choice'] and data['preferred'] in {'wait', 'return', 'settle'}): raise ValueError("invalid competing evidence field")
    if not (data['without_competing'] in {'wait', 'return', 'settle'}): raise ValueError("invalid competing evidence field")
    if not (type(data['changed']) is bool and data['changed'] == (step['choice'] != data['without_competing'])): raise ValueError("invalid competing evidence field")
    if not (type(data['children']) is int and 0 <= data['children'] <= len(step['agents'])): raise ValueError("invalid competing evidence field")
    if not (data['comparison_basis'] == COMPARISON and data['food_basis'] == FOOD_BASIS): raise ValueError("invalid competing evidence field")
    if not (set(data['weights']) == set(OBJECTIVES)): raise ValueError("invalid competing evidence field")
    for value in data['weights'].values():
        if not (type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 10): raise ValueError("invalid competing evidence field")
    if not (isinstance(data['contacts'], list) and len(data['contacts']) <= 64): raise ValueError("invalid competing evidence field")
    seen = set()
    for row in data['contacts']:
        pair = row['person'], row['other_person']
        if not (pair not in seen and pair[0] in step['agents'] and pair[1] not in step['agents']): raise ValueError("invalid competing evidence field")
        if not (all(type(pid) is int and 0 <= pid < sim.pop.n for pid in pair)): raise ValueError("invalid competing evidence field")
        if not (type(row['settlement']) is int and 0 <= row['settlement'] < sim.st.n): raise ValueError("invalid competing evidence field")
        if not (row['basis'] in {'parent', 'child', 'recorded positive tie'}): raise ValueError("invalid competing evidence field")
        if not (0 < row['strength'] <= 1 and math.isfinite(row['strength'])): raise ValueError("invalid competing evidence field")
        if row['basis'] == 'parent':
            if not (pair[1] in (sim.pop.mother[pair[0]], sim.pop.father[pair[0]])): raise ValueError("invalid competing evidence field")
        elif row['basis'] == 'child':
            if not (pair[0] in (sim.pop.mother[pair[1]], sim.pop.father[pair[1]])): raise ValueError("invalid competing evidence field")
        else:
            from .relationships import _source_year
            if not (_source_year(row['source_key'], step['year'])): raise ValueError("invalid competing evidence field")
        seen.add(pair)
    if not (len(data['options']) == 2): raise ValueError("invalid competing evidence field")
    total = sum(r['strength'] for r in data['contacts'])
    for action, option in zip(('return', 'stay'), data['options']):
        if not (option['action'] == action and type(option['feasible']) is bool): raise ValueError("invalid competing evidence field")
        if not (type(option['settlement']) is int and 0 <= option['settlement'] < sim.st.n): raise ValueError("invalid competing evidence field")
        food = option['food']
        if not (type(food['observed']) is bool): raise ValueError("invalid competing evidence field")
        if not (all(type(food[k]) is int and food[k] >= 0 for k in ('people_fed', 'population_after'))): raise ValueError("invalid competing evidence field")
        if not (0 <= food['annual_support'] <= 1.6 and math.isfinite(food['adequacy'])): raise ValueError("invalid competing evidence field")
        estimate = food['annual_support'] * food['people_fed'] / max(1, food['population_after']) if food['observed'] else 1.
        if not (math.isclose(food['adequacy'], estimate)): raise ValueError("invalid competing evidence field")
        near = [r for r in data['contacts'] if r['settlement'] == option['settlement']]
        connection = sum(r['strength'] for r in near) / total if total else 0.
        if not (option['nearby_contacts'] == len(near) and math.isclose(option['connection'], connection)): raise ValueError("invalid competing evidence field")
        expected = {'home': data['weights']['home'] if action == 'return' else 0.,
                    'food': data['weights']['food'] * min(1., food['adequacy']),
                    'connection': data['weights']['connection'] * connection}
        if not (set(option['contributions']) == set(expected)): raise ValueError("invalid competing evidence field")
        if not (all(math.isclose(option['contributions'][k], v) for k,v in expected.items())): raise ValueError("invalid competing evidence field")
        if not (math.isclose(option['score'], sum(expected.values()))): raise ValueError("invalid competing evidence field")
    copy = deepcopy(data)
    finalize(copy, step['choice'])
    if not (copy['costs'] == data['costs']): raise ValueError("invalid competing evidence field")
