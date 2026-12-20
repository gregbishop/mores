"""Conserved food exchange and costly settlement responses to food pressure.

Choices are bounded deterministic rules, not optimal planning or individual AI.
Trade uses only existing reachable routes. Irrigation allocates a shared annual
freshwater budget; it cannot irrigate from open sea. No human RNG is consumed.
"""
from __future__ import annotations

import copy
import numpy as np

MODEL = 'subsistence-v1'
CROPS = ('cereals', 'roots', 'legumes', 'orchards')
BASE_MIX = np.array([.43, .27, .18, .12])
LABELS = {'none': 'No additional response', 'irrigation': 'Maintain irrigation',
          'rationing': 'Ration stored food', 'crop_adaptation': 'Adapt the crop mix',
          'habitat_protection': 'Protect woodland and wildlife'}


def _policy(year):
    return {'choice': 'none', 'label': LABELS['none'],
            'reason': 'No recorded shortage response has been needed.', 'since': int(year),
            'shortage_years': 0, 'irrigation': 0., 'rationing': 0., 'protection': 0.,
            'crop_mix': BASE_MIX.tolist(), 'labor_penalty': 0.,
            'choice_source_key': None, 'choice_event_key': None}


def initialize(sim, state):
    if not getattr(sim.cfg.ecology, 'society_enabled', False):
        return None
    value = {'model': MODEL, 'year': int(sim.year),
            'settlements': {sid: _policy(sim.year) for sid in state.settlements},
            'crop_cover': {name: state.layers['crops'].copy() * BASE_MIX[i]
                           for i, name in enumerate(CROPS)}}
    value['freshwater_fraction'] = freshwater(sim, state)
    for sid, row in state.settlements.items():
        row.update(defaults(row), policy=copy.deepcopy(value['settlements'][sid]))
    return value


def freshwater(sim, state):
    """Painted coastal habitat is saline; only river valleys supply irrigation."""
    fresh = np.maximum(0., state.water_fraction - (1 - state.land_fraction))
    if sim.field is None:
        from .ecology import _centers
        from .terrain import _layout, _region_at
        regions = _layout(sim.cfg.run.seed, sim.cfg.world, sim.cfg.terrain)
        kinds = {row['id']: row['kind'] for row in regions}
        xs, ys = _centers(sim, state)
        river = np.array([kinds[_region_at(regions, float(x), float(y), sim.cfg.world)] == 'river_valley'
                          for x, y in zip(xs, ys)])
        fresh *= river
    return fresh


def defaults(row):
    return {**dict.fromkeys(('food_imports', 'food_exports', 'trade_spent', 'trade_earned',
        'transport_loss', 'rationed_food', 'irrigation_water', 'policy_cost', 'labor_penalty', 'crop_conversion_loss'), 0.),
        'food_requirement': float(row.get('food_population', 0)), 'trade': [],
        'trade_status': 'No food purchase has been evaluated.'}


def disable(state):
    state.society = None
    for row in state.settlements.values():
        for name in (*defaults(row), 'policy'):
            row.pop(name, None)


def settlement_added(sim, state, sid):
    if state.society is not None:
        policy = state.society['settlements'].setdefault(sid, _policy(sim.year))
        state.settlements[sid].update(defaults(state.settlements[sid]), policy=copy.deepcopy(policy))


def _driver(kind, label, value, unit):
    return {'kind': kind, 'label': label, 'value': float(value), 'unit': unit}


def _event(sim, state, sid, kind, before, after, reason, drivers, *, other=None, source=None, extra_links=()):
    suffix = f':{other}' if other is not None else ''
    key = f'subsistence:{sim.year}:{sid}:{kind}{suffix}'
    links = [] if source is None else [{'source_key': source, 'relationship': 'contributed_to',
                                        'mechanism': reason}]
    links.extend(extra_links)
    sim.events.subsistence.append({'year': int(sim.year), 'type': kind,
        'settlement': int(sid), 'other': other,
        'detail': {'key': key, 'model': MODEL, 'before': float(before), 'after': float(after),
                   'unit': 'person-years' if kind == 'food_trade' else 'policy index',
                   'mechanism': reason, 'drivers': drivers, 'links': links}})
    return key


def prepare(sim, state, ids, old, weights, temperature, moisture, crop_claim):
    """Apply recorded decisions; return managed crop climate and harvest costs."""
    from .ecology import _distribute, _mean, _withdraw
    society = state.society
    society['year'] = int(sim.year)
    area = sim.cfg.world.width * sim.cfg.world.height / (state.width * state.height)
    population = sim.settlement_counts()[ids].astype(float)
    # Open water and freshwater channels can coexist within a coastal coarse tile.
    fresh = society['freshwater_fraction']
    source_weights = weights * fresh
    local_water = source_weights.sum(axis=1) * area
    local_temp = _mean(temperature.mean(axis=1), weights * state.land_fraction)
    local_wet = _mean(moisture.mean(axis=1), weights * state.land_fraction)
    mixes = np.empty((len(ids), 4))
    irrigation = np.zeros(len(ids))
    costs = np.zeros(len(ids))
    hunt = np.ones(len(ids))
    wood = np.ones(len(ids))
    for i, raw in enumerate(ids):
        sid = int(raw)
        policy = society['settlements'].setdefault(sid, _policy(sim.year))
        prior = old[sid]
        short = prior['food_support'] < .9
        policy['shortage_years'] = policy['shortage_years'] + 1 if short else 0
        source = state.episodes.get(sid, {}).get('food_shortage') if short else None
        budget = float(max(0., sim.st.wealth[sid]))
        maintenance = getattr(sim.cfg.ecology, 'irrigation_cost', .03) * population[i]
        before_irr = policy['irrigation']
        # Infrastructure needs annual maintenance; an unaffordable system decays.
        irrigation_fee = maintenance * before_irr
        if before_irr and (budget < irrigation_fee or local_water[i] <= 0):
            policy['irrigation'] = 0.
            reason = 'Irrigation lacked affordable maintenance or accessible freshwater.'
            ended_key = _event(sim, state, sid, 'irrigation_ended', before_irr, 0., reason,
                   [_driver('maintenance', 'Available wealth', budget, 'wealth units')])
            if policy['choice'] == 'irrigation':
                policy.update(choice='none', label=LABELS['none'], reason=reason, since=int(sim.year),
                              choice_source_key=None, choice_event_key=ended_key)
        else:
            budget -= irrigation_fee
            costs[i] += irrigation_fee
        protection_fee = population[i] * .005 * policy['protection']
        reference = state.baselines[sid]
        habitat_ratio = min(prior['woodland'] / max(.01, reference['woodland']),
                            prior['wildlife'] / max(.01, reference['wildlife']))
        if policy['protection'] and (budget < protection_fee or (not short and habitat_ratio > .85)):
            before = policy['protection']
            policy['protection'] = 0.
            reason = 'The habitat recovered or the settlement could no longer fund protection.'
            ended_key = _event(sim, state, sid, 'protection_ended', before, 0., reason,
                   [_driver('habitat', 'Habitat relative to its initial reference', habitat_ratio, 'ratio')])
            if policy['choice'] == 'habitat_protection':
                policy.update(choice='none', label=LABELS['none'], reason=reason, since=int(sim.year),
                              choice_source_key=None, choice_event_key=ended_key)
        else:
            budget -= protection_fee
            costs[i] += protection_fee
        civic = getattr(sim, 'community', None) is not None and sim.cfg.community.factions_enabled
        decision = None
        permitted = None
        if civic:
            from . import community_economy
            old_mix = np.asarray(policy['crop_mix'])
            thermal = np.clip(1 - np.abs(local_temp[i] - np.array([.6, .47, .58, .62])) / .5, 0, 1)
            water = np.clip(local_wet[i] / np.array([.45, .35, .42, .5]), 0, 1.15)
            score = thermal * water
            preferred = np.exp(6 * score)
            preferred = .05 + .8 * preferred / preferred.sum()
            candidate_mix = .65 * old_mix + .35 * preferred
            decision = community_economy.choose(sim, sid, [
                {'id': 'habitat_protection', 'feasible': bool(habitat_ratio < .55 and not policy['protection']
                    and budget >= population[i] * .01), 'scores': {'agrarian': 1., 'trade': .2, 'ritual': 3.}},
                {'id': 'irrigation', 'feasible': bool(short and local_wet[i] < .35 and local_water[i] > 0
                    and not policy['irrigation'] and budget >= maintenance * 2),
                    'scores': {'agrarian': 3., 'trade': .5, 'ritual': .5}},
                {'id': 'crop_adaptation', 'feasible': bool(short and budget >= population[i] * .02
                    and (sim.year - policy['since'] >= 5 or policy['choice'] in ('none', 'rationing'))
                    and candidate_mix @ score > old_mix @ score + .005),
                    'scores': {'agrarian': 2., 'trade': .8, 'ritual': .2}},
                {'id': 'retain_resources', 'feasible': True, 'scores': {'agrarian': .1, 'trade': 1., 'ritual': .1}}])
            permitted = decision['selected']['id'] if decision['selected'] is not None else 'none'
        choice, kind, before, after, reason = None, None, 0., 0., ''
        if habitat_ratio < .55 and not policy['protection'] and budget >= population[i] * .01 and permitted in (None, 'habitat_protection'):
            fee = population[i] * .01
            policy['protection'] = .6
            choice, kind, after = 'habitat_protection', 'habitat_protected', .6
            source = (state.episodes.get(sid, {}).get('woodland_depletion')
                      or state.episodes.get(sid, {}).get('wildlife_depletion') or source)
            reason = 'Depleted local habitat led to funded limits on hunting and woodcutting.'
        elif short and local_wet[i] < .35 and local_water[i] > 0 and not policy['irrigation'] and budget >= maintenance * 2 and permitted in (None, 'irrigation'):
            fee = maintenance * 2
            policy['irrigation'] = .6
            choice, kind, after = 'irrigation', 'irrigation_started', .6
            reason = 'Food pressure and dry crops led to irrigation using accessible freshwater and paid labor.'
        elif short and budget >= population[i] * .02 and (
                sim.year - policy['since'] >= 5 or policy['choice'] in ('none', 'rationing')) and permitted in (None, 'crop_adaptation'):
            old_mix = np.asarray(policy['crop_mix'])
            thermal = np.clip(1 - np.abs(local_temp[i] - np.array([.6, .47, .58, .62])) / .5, 0, 1)
            water = np.clip(local_wet[i] / np.array([.45, .35, .42, .5]), 0, 1.15)
            score = thermal * water
            preferred = np.exp(6 * score)
            preferred = .05 + .8 * preferred / preferred.sum()
            new_mix = .65 * old_mix + .35 * preferred
            before, after = float(old_mix @ score), float(new_mix @ score)
            if after > before + .005:
                fee = population[i] * .02
                policy['crop_mix'] = new_mix.tolist()
                choice, kind = 'crop_adaptation', 'crops_adapted'
                reason = 'Persistent food pressure led to a paid shift toward crops better suited to local temperature and moisture.'
        if choice:
            budget -= fee
            costs[i] += fee
            policy.update(choice=choice, label=LABELS[choice], reason=reason, since=int(sim.year),
                          choice_source_key=source)
            policy['choice_event_key'] = _event(sim, state, sid, kind, before, after, reason,
                [_driver('food', 'Previous food support', prior['food_support'], 'ratio'),
                 _driver('cost', 'Implementation cost', fee, 'wealth units'),
                 _driver('weather', 'Local growing moisture', local_wet[i], 'index')], source=source)
            if civic:
                from .community import emit
                decision_key = emit(sim, sid, 'faction_decision', {'choice': choice, 'vote': decision['vote'],
                    'cost': float(fee), 'unit': 'wealth units',
                    'mechanism': 'Living adult civic affiliations selected this affordable intervention; its cost was paid once.'})
                sim.events.subsistence[-1]['detail']['links'].append({'source_key': decision_key,
                    'relationship': 'contributed_to', 'mechanism': 'The recorded vote selected the funded intervention.'})
        ration = .12 if short else 0.
        if ration != policy['rationing']:
            kind = 'rationing_started' if ration else 'rationing_ended'
            reason = ('Food pressure led to smaller rations, preserving stores at a nutritional and labor cost.'
                      if ration else 'Food support recovered enough to restore full rations.')
            key = _event(sim, state, sid, kind, policy['rationing'], ration, reason,
                [_driver('food', 'Previous food support', prior['food_support'], 'ratio'),
                 _driver('ration', 'Share of the full ration withheld', ration, 'fraction')],
                 source=state.episodes.get(sid, {}).get('food_shortage') if short else None)
            policy['rationing'] = ration
            if not choice and short:
                policy.update(choice='rationing', label=LABELS['rationing'], reason=reason,
                              since=int(sim.year), choice_source_key=source, choice_event_key=key)
        if not short and policy['choice'] == 'rationing':
            policy.update(choice='none', label=LABELS['none'], reason='Full rations have resumed.', since=int(sim.year))
        policy['labor_penalty'] = min(.3, .08 * policy['irrigation'] + .08 * policy['protection'] + .5 * policy['rationing'])
        sim.st.wealth[sid] = max(0., budget)
        irrigation[i] = policy['irrigation']
        mixes[i] = policy['crop_mix']
        hunt[i] = wood[i] = 1 - .75 * policy['protection']
    if getattr(sim, 'life', None) is not None:
        from .construction import effects
        irrigation = np.minimum(1., irrigation + effects(sim, ids)['irrigation_level'])
    managed, drawn = irrigation_supply(sim, state, weights, moisture, crop_claim, irrigation)
    return {'mix': mixes, 'moisture': managed, 'hunt': hunt, 'wood': wood,
            'water': drawn, 'cost': costs,
            'policy': [society['settlements'][int(sid)] for sid in ids]}


def irrigation_supply(sim, state, weights, moisture, crop_claim, irrigation):
    """Policy and constructed farms share one finite annual freshwater renewal."""
    from .ecology import _distribute, _withdraw
    fresh = state.society['freshwater_fraction'] if state.society is not None else freshwater(sim, state)
    area = sim.cfg.world.width * sim.cfg.world.height / (state.width * state.height)
    source_weights = weights * fresh
    water_stock = fresh * area * np.clip(moisture.mean(axis=1) + .2, 0, 1)
    desired = crop_claim.sum(axis=1) * area * .6 * irrigation
    drawn = _withdraw(water_stock, _distribute(desired, source_weights)).sum(axis=1)
    application = _distribute(drawn, crop_claim)
    crop_cover = crop_claim.sum(axis=0)
    boost = np.divide(application.sum(axis=0), crop_cover * area * 4,
                      out=np.zeros_like(crop_cover), where=crop_cover > 0)
    return np.clip(moisture + boost[:, None], 0, 1), drawn


def exchange(sim, state, ids, available_food, population):
    """Simultaneous route-limited exchanges, capped by supply, need and wealth."""
    n = len(ids)
    available = np.asarray(available_food, dtype=float).copy()
    initial = available.copy()
    result = {'available': available, **{name: np.zeros(n) for name in
        ('imports', 'exports', 'spent', 'earned', 'losses')}, 'trades': [[] for _ in ids],
        'status': ['No purchase needed.' if available[i] >= population[i] else
                   'Food transport is disabled.' for i in range(n)]}
    if not sim.cfg.trade.enabled or n == 0:
        return result
    positions = {int(sid): i for i, sid in enumerate(ids)}
    surplus = np.maximum(0., available - population * 1.05)
    need = np.maximum(0., population - available)
    requests, prices, loss_rates, capacities = (np.zeros((n, n)) for _ in range(4))
    cost_grid = np.zeros((n, n))
    roads = {}
    for route in sim._trade_routes:
        if route['a'] not in positions or route['b'] not in positions:
            continue
        a, b = positions[route['a']], positions[route['b']]
        cost = float(route['cost'])
        loss_multiplier = 1.
        if getattr(sim, 'life', None) is not None:
            from .construction import route_effects, route_sources
            service = route_effects(sim, int(route['a']), int(route['b']))
            cost *= service['cost_multiplier']
            loss_multiplier = service['loss_multiplier']
            roads[a,b] = roads[b,a] = route_sources(sim,int(route['a']),int(route['b']))
        if not np.isfinite(cost) or not 0 < cost <= sim.cfg.trade.range:
            continue
        ratio = cost / sim.cfg.trade.range
        capacity = min(population[a], population[b]) * getattr(sim.cfg.ecology, 'food_trade_capacity', .18) / (1 + ratio)
        price = getattr(sim.cfg.ecology, 'food_trade_price', .06) * (1 + .5 * ratio)
        loss = (.02 + .1 * ratio) * loss_multiplier
        for buyer, seller in ((a, b), (b, a)):
            if need[buyer] <= 0 or surplus[seller] <= 0:
                continue
            requests[buyer, seller] = min(capacity, need[buyer] / (1 - loss), surplus[seller])
            prices[buyer, seller], loss_rates[buyer, seller] = price, loss
            capacities[buyer, seller], cost_grid[buyer, seller] = capacity, cost
    supplied = requests.sum(axis=0)
    requests *= np.minimum(1., np.divide(surplus, supplied, out=np.ones(n), where=supplied > 0))[None, :]
    delivered = (requests * (1 - loss_rates)).sum(axis=1)
    requests *= np.minimum(1., np.divide(need, delivered, out=np.ones(n), where=delivered > 0))[:, None]
    cost = (requests * prices).sum(axis=1)
    wallet = np.maximum(0., sim.st.wealth[ids])
    possible = requests.sum(axis=1)
    requests *= np.minimum(1., np.divide(wallet, cost, out=np.ones(n), where=cost > 0))[:, None]
    payments = requests * prices
    received = requests * (1 - loss_rates)
    result['exports'] = requests.sum(axis=0)
    result['imports'] = received.sum(axis=1)
    result['losses'] = (requests * loss_rates).sum(axis=1)
    result['spent'] = payments.sum(axis=1)
    result['earned'] = payments.sum(axis=0)
    result['available'] += result['imports'] - result['exports']
    sim.st.wealth[ids] += result['earned'] - result['spent']
    np.maximum(sim.st.wealth, 0., out=sim.st.wealth)
    for i in range(n):
        if need[i] <= 0:
            result['status'][i] = 'No purchase needed.'
        elif result['imports'][i] > 0:
            result['status'][i] = ('Purchased enough food to meet the annual requirement.'
                if result['available'][i] >= population[i] - 1e-8 else
                'Purchased available food; route capacity, seller surplus or wealth left a shortfall.')
        elif possible[i] > 0:
            result['status'][i] = 'Reachable surplus was available, but no purchase was affordable.'
        else:
            result['status'][i] = 'No reachable partner offered surplus beyond its own food requirement and buffer.'
    for buyer, seller in zip(*np.nonzero(requests > 1e-10)):
        sid, other = int(ids[buyer]), int(ids[seller])
        source = state.episodes.get(sid, {}).get('food_shortage')
        reason = 'A reachable trade route carried purchased surplus food; transport losses and payment reduced what arrived and what the buyer could afford.'
        key = _event(sim, state, sid, 'food_trade', initial[buyer], result['available'][buyer], reason,
            [_driver('import', 'Food delivered', received[buyer, seller], 'person-years'),
             _driver('payment', 'Payment to supplier', payments[buyer, seller], 'wealth units'),
             _driver('transport', 'Food lost in transit', requests[buyer, seller] - received[buyer, seller], 'person-years')],
            other=other, source=source,
            extra_links=[{'source_key': road, 'relationship': 'contributed_to',
                'mechanism': 'This completed maintained road reduced the actual cost and loss rate used for this food transfer.'}
                for road in roads.get((buyer,seller),[])])
        common = {'price': float(prices[buyer, seller]), 'cost': float(cost_grid[buyer, seller]),
                  'capacity': float(capacities[buyer, seller]),
                  'transport_loss': float(requests[buyer, seller] - received[buyer, seller]), 'source_key': key}
        result['trades'][buyer].append({**common, 'other': other, 'direction': 'import', 'food': float(received[buyer, seller])})
        result['trades'][seller].append({**common, 'other': sid, 'direction': 'export', 'food': float(requests[buyer, seller])})
    return result


def public_policy(state, sid):
    return copy.deepcopy(state.society['settlements'][sid])


def validate(sim, state):
    society = getattr(state, 'society', None)
    enabled = getattr(sim.cfg.ecology, 'society_enabled', False)
    if not enabled:
        if society is not None:
            raise ValueError('disabled subsistence has state')
        return
    if not isinstance(society, dict) or society.get('model') != MODEL or society.get('year') != sim.year:
        raise ValueError('invalid subsistence state or year')
    rows = society.get('settlements')
    if not isinstance(rows, dict) or set(rows) != set(state.settlements):
        raise ValueError('incomplete subsistence policies')
    for sid, row in rows.items():
        if not isinstance(row, dict) or row.get('choice') not in LABELS:
            raise ValueError('invalid subsistence policy')
        for name in ('irrigation', 'rationing', 'protection', 'labor_penalty'):
            if type(row.get(name)) not in (int, float) or not np.isfinite(row[name]) or not 0 <= row[name] <= 1:
                raise ValueError('invalid subsistence policy level')
        for name in ('since', 'shortage_years'):
            if type(row.get(name)) is not int or not 0 <= row[name] <= sim.year:
                raise ValueError('invalid subsistence policy timeline')
        mix = row.get('crop_mix')
        if not isinstance(mix, list) or len(mix) != 4 or any(type(v) not in (int, float) or not np.isfinite(v) or not .01 <= v <= 1 for v in mix) or not np.isclose(sum(mix), 1):
            raise ValueError('invalid subsistence crop mix')
        if any(not isinstance(row.get(name), str) for name in ('label', 'reason')):
            raise ValueError('invalid subsistence policy explanation')
        for name in ('choice_source_key', 'choice_event_key'):
            if row.get(name) is not None and not isinstance(row[name], str):
                raise ValueError('invalid subsistence policy source')
    covers = society.get('crop_cover')
    if not isinstance(covers, dict) or set(covers) != set(CROPS):
        raise ValueError('invalid subsistence crop cover')
    for values in covers.values():
        if not isinstance(values, np.ndarray) or values.shape != state.land_fraction.shape or values.dtype.kind != 'f' or not np.isfinite(values).all() or np.any(values < 0) or np.any(values > state.land_fraction + 1e-10):
            raise ValueError('invalid subsistence crop cover grid')
    if not np.allclose(sum(covers.values()), state.layers['crops'], atol=1e-10):
        raise ValueError('subsistence crop allocations disagree with cultivated cover')
    fresh = society.get('freshwater_fraction')
    if not isinstance(fresh, np.ndarray) or fresh.shape != state.land_fraction.shape or fresh.dtype.kind != 'f' or not np.isfinite(fresh).all() or np.any(fresh < 0) or np.any(fresh > state.water_fraction + 1e-10):
        raise ValueError('invalid subsistence freshwater habitat')
    for sid, row in state.settlements.items():
        numeric = set(defaults(row)) - {'trade', 'trade_status'}
        if any(type(row.get(name)) not in (int, float) or not np.isfinite(row[name]) or row[name] < 0 for name in numeric):
            raise ValueError('invalid subsistence settlement accounting')
        if row.get('policy') != rows[sid] or not isinstance(row.get('trade_status'), str):
            raise ValueError('subsistence policy record disagrees with its state')
        trades = row.get('trade')
        if not isinstance(trades, list):
            raise ValueError('invalid subsistence exchange records')
        for trade in trades:
            if not isinstance(trade, dict) or trade.get('direction') not in ('import', 'export') or type(trade.get('other')) is not int or trade['other'] not in rows:
                raise ValueError('invalid subsistence exchange partner')
            for name in ('food', 'price', 'cost', 'capacity', 'transport_loss'):
                if type(trade.get(name)) not in (int, float) or not np.isfinite(trade[name]) or trade[name] < 0:
                    raise ValueError('invalid subsistence exchange quantity')
            if not isinstance(trade.get('source_key'), str):
                raise ValueError('invalid subsistence exchange source')
