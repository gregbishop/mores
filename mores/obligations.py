"""Finite grain aid and settlement-owned claims, measured in food person-years."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import math

import numpy as np

MODEL = 'obligations-v1'
CLOSED_LIMIT = 128
LEDGER = ('imports', 'exports', 'losses', 'gifts_received', 'gifts_sent', 'loans_received',
          'loans_sent', 'repayments_received', 'repayments_sent')
OPEN = {'active', 'overdue', 'defaulted'}


def _enabled(sim):
    cfg = getattr(sim.cfg, 'life', None)
    return bool(cfg and cfg.enabled and cfg.obligations_enabled)


def _state(sim):
    root = getattr(sim, 'life', None)
    return root.get('obligations') if root is not None else None


def _row(sim, sid):
    token = hashlib.sha256(f'obligations:{sim.cfg.run.seed}:{sid}'.encode()).digest()
    return {'aid_kind': 'gift' if token[0] < 102 else 'loan', 'forgive': token[1] < 128,
            'year': int(sim.year), 'event_key': None, **dict.fromkeys(LEDGER, 0.)}


def initialize(sim):
    if not _enabled(sim) or getattr(sim, 'life', None) is None:
        return None
    return {'model': MODEL, 'year': int(sim.year), 'next_id': 0, 'last_exchange_year': None,
            'debts': [], 'settlements': {sid: _row(sim, sid) for sid in range(sim.st.n)}}


def refresh(sim):
    value = _state(sim)
    if value is None:
        return
    value['year'] = int(sim.year)
    for sid in range(sim.st.n):
        if sid not in value['settlements']:
            value['settlements'][sid] = _row(sim, sid)


def _emit(sim, sid, kind, detail, *, phase='after_harvest', other=None):
    from .life import emit
    return emit(sim, sid, kind, detail, phase=phase, other=other)


def _link(key, mechanism):
    return [{'source_key': key, 'relationship': 'contributed_to', 'mechanism': mechanism}] if key else []


def _routes(sim, ids, population):
    """Immutable route costs, or declared short-distance access when routes are off."""
    positions = {int(sid): i for i, sid in enumerate(ids)}
    n = len(ids)
    cost = np.full((n, n), np.inf)
    if sim.cfg.trade.enabled:
        for route in getattr(sim, '_trade_routes', []):
            if route['a'] in positions and route['b'] in positions:
                i, j = positions[route['a']], positions[route['b']]
                cost[i, j] = cost[j, i] = min(cost[i, j], float(route['cost']))
    else:
        points = np.column_stack((sim.st.x[ids], sim.st.y[ids]))
        cost = np.linalg.norm(points[:, None] - points[None, :], axis=2)
    capacity, loss = np.zeros((n, n)), np.zeros((n, n))
    distance = sim.cfg.life.aid_distance
    for i in range(n):
        for j in range(i + 1, n):
            if not sim.st.alive[ids[i]] or not sim.st.alive[ids[j]]:
                continue
            effects = {'cost_multiplier': 1., 'loss_multiplier': 1.}
            root = getattr(sim, 'life', None)
            if root is not None and root.get('construction') is not None:
                from .construction import route_effects
                effects = route_effects(sim, int(ids[i]), int(ids[j]))
            effective = cost[i, j] * effects['cost_multiplier']
            if not np.isfinite(effective) or not 0 <= effective <= distance:
                continue
            ratio = effective / distance
            cap = min(population[i], population[j]) * sim.cfg.life.aid_capacity / (1 + ratio)
            capacity[i, j] = capacity[j, i] = max(0., cap)
            loss[i, j] = loss[j, i] = (.02 + .08 * ratio) * effects['loss_multiplier']
    return capacity, loss


def _allocate(requests, supply, donor_budget, capacity, loss, needs=None):
    sent = requests.sum(axis=1)
    requests *= np.minimum(1., np.divide(np.minimum(supply, donor_budget), sent,
                        out=np.ones(len(sent)), where=sent > 0))[:, None]
    for i in range(len(sent)):
        for j in range(i + 1, len(sent)):
            total = requests[i, j] + requests[j, i]
            if total > capacity[i, j] and total > 0:
                factor = capacity[i, j] / total
                requests[i, j] *= factor
                requests[j, i] *= factor
    if needs is not None:
        received = (requests * (1 - loss)).sum(axis=0)
        requests *= np.minimum(1., np.divide(needs, received, out=np.ones(len(sent)), where=received > 0))[None, :]
    return requests


def _age_claims(sim, value, available, population, positions, *, observe_surplus=True):
    for debt in value['debts']:
        if debt['status'] not in OPEN:
            continue
        sid, other = debt['debtor'], debt['creditor']
        status = ('defaulted' if sim.year >= debt['due'] + sim.cfg.life.debt_grace
                  else 'overdue' if sim.year >= debt['due'] else 'active')
        if ('active','overdue','defaulted').index(status) > ('active','overdue','defaulted').index(debt['status']):
            previous = debt['event_key']
            debt['status'] = status
            debt['status_year'] = int(sim.year)
            debt['event_key'] = _emit(sim, sid, 'debt_' + status,
                {'debt_id': debt['id'], 'creditor': other, 'debtor': sid, 'balance': debt['balance'],
                 'unit': 'person-years', 'links': _link(previous, 'This unpaid grain claim reached its recorded deadline.')}, other=other)
            if status == 'defaulted':
                debt['default_key'] = debt['event_key']
        index = positions.get(sid)
        no_surplus = index is None or available[index] <= population[index]
        forgiving = value['settlements'][other]['forgive'] or not sim.st.alive[sid]
        if (debt['status'] == 'defaulted' and sim.year >= debt['status_year'] + sim.cfg.life.debt_grace
                and observe_surplus and sim.st.alive[other] and forgiving and no_surplus):
            amount = debt['balance']
            previous = debt['event_key']
            debt.update(status='forgiven', status_year=int(sim.year), balance=0., forgiven=debt['forgiven'] + amount)
            debt['event_key'] = _emit(sim, other, 'debt_forgiven', {'debt_id': debt['id'],
                'creditor': other, 'debtor': sid, 'forgiven': amount, 'unit': 'person-years',
                'mechanism': 'The creditor wrote off an unpaid claim after default; no food moved.',
                'links': _link(previous, 'The defaulted claim was explicitly forgiven.')}, other=sid)


def advance_without_food(sim):
    """Dates still matter when ecology is off; unobserved grain cannot be paid."""
    value = _state(sim)
    if value is None or not _enabled(sim) or getattr(sim,'ecology',None) is not None:
        return
    if value['last_exchange_year']==sim.year:
        return
    refresh(sim)
    value['last_exchange_year']=int(sim.year)
    for row in value['settlements'].values():
        row.update(year=int(sim.year),**dict.fromkeys(LEDGER,0.))
    _age_claims(sim,value,np.zeros(0),np.zeros(0),{},observe_surplus=False)


def exchange(sim, ids, available, population):
    ids = np.asarray(ids, dtype=int)
    food, people = np.asarray(available, dtype=float).copy(), np.asarray(population, dtype=float)
    n = len(ids)
    if (ids.shape != (n,) or food.shape != (n,) or people.shape != (n,) or len(set(ids.tolist())) != n
            or np.any(ids < 0) or np.any(ids >= sim.st.n) or not np.isfinite(food).all()
            or not np.isfinite(people).all() or np.any(food < 0) or np.any(people < 0)):
        raise ValueError('Invalid aid participants or food stocks')
    result = {'available': food, **{key: np.zeros(n) for key in LEDGER}, 'transfers': []}
    value = _state(sim)
    if value is None or not _enabled(sim):
        return result
    if value['last_exchange_year'] == sim.year:
        raise ValueError('Annual grain exchange has already been accounted')
    refresh(sim)
    value['last_exchange_year'] = int(sim.year)
    for row in value['settlements'].values():
        row.update(year=int(sim.year), **dict.fromkeys(LEDGER, 0.))
    positions = {int(sid): i for i, sid in enumerate(ids)}
    capacity, losses = _routes(sim, ids, people)
    donor_budget = people * sim.cfg.life.aid_capacity
    _age_claims(sim, value, food, people, positions)

    def transfer(i, j, sent, kind, debt=None):
        source, target = int(ids[i]), int(ids[j])
        delivered, lost = float(sent * (1 - losses[i, j])), float(sent * losses[i, j])
        prefix = {'gift': 'gifts', 'loan': 'loans', 'repayment': 'repayments'}[kind]
        result['exports'][i] += sent; result['imports'][j] += delivered; result['losses'][j] += lost
        result[prefix + '_sent'][i] += sent; result[prefix + '_received'][j] += delivered
        food[i] -= sent; food[j] += delivered
        donor_budget[i] = max(0., donor_budget[i] - sent)
        capacity[i, j] = capacity[j, i] = max(0., capacity[i, j] - sent)
        if kind == 'loan':
            debt = {'id': value['next_id'], 'creditor': source, 'debtor': target,
                    'issued': int(sim.year), 'due': int(sim.year + sim.cfg.life.loan_term),
                    'principal': delivered, 'balance': delivered, 'paid': 0., 'forgiven': 0.,
                    'status': 'active', 'status_year': int(sim.year), 'source_key': None, 'event_key': None,
                    'default_key': None}
            value['next_id'] += 1
            value['debts'].append(debt)
        previous = debt['event_key'] if debt is not None else None
        if kind == 'repayment':
            delivered = min(delivered, debt['balance'])
            debt['paid'] += delivered
            debt['balance'] = max(0., debt['principal'] - debt['paid'] - debt['forgiven'])
            if debt['balance'] <= 1e-10:
                debt['paid'] += debt['balance']; debt['balance'] = 0.
                debt.update(status='paid', status_year=int(sim.year))
        record = {'source': source, 'target': target, 'kind': kind, 'sent': float(sent),
                  'received': delivered, 'loss': lost, 'unit': 'person-years',
                  'debt_id': debt['id'] if debt is not None else None,
                  'creditor': debt['creditor'] if debt is not None else source,
                  'debtor': debt['debtor'] if debt is not None else target,
                  'links': _link(previous, 'Delivered repayment reduced this exact outstanding grain claim.')}
        event_key = _emit(sim, target, {'gift': 'grain_gift', 'loan': 'grain_loan', 'repayment': 'grain_repaid'}[kind],
                          record, other=source)
        if debt is not None:
            debt['event_key'] = event_key
            if debt['source_key'] is None:
                debt['source_key'] = event_key
        record['event_key'] = event_key
        result['transfers'].append(record)
        value['settlements'][source]['event_key'] = value['settlements'][target]['event_key'] = event_key

    requests = np.zeros((n, n)); claims = {}
    for debt in value['debts']:
        if debt['status'] not in OPEN or debt['debtor'] not in positions or debt['creditor'] not in positions:
            continue
        i, j = positions[debt['debtor']], positions[debt['creditor']]
        if capacity[i, j] > 0:
            requests[i, j] = debt['balance'] / (1 - losses[i, j])
            claims[i, j] = debt
    _allocate(requests, np.maximum(0., food - people), donor_budget, capacity, losses)
    for i, j in zip(*np.nonzero(requests > 1e-10)):
        transfer(i, j, float(requests[i, j]), 'repayment', claims[i, j])

    supply, need = np.maximum(0., food - people), np.maximum(0., people - food)
    requests = np.zeros((n, n)); kinds = {}
    active = {(d['creditor'], d['debtor']) for d in value['debts'] if d['status'] in OPEN}
    for i, source in enumerate(ids):
        for j, target in enumerate(ids):
            if capacity[i, j] <= 0 or supply[i] <= 0 or need[j] <= 0:
                continue
            kind = value['settlements'][int(source)]['aid_kind']
            if kind == 'loan' and (int(source), int(target)) in active:
                continue
            requests[i, j] = min(supply[i], need[j] / (1 - losses[i, j]), capacity[i, j])
            kinds[i, j] = kind
    _allocate(requests, supply, donor_budget, capacity, losses, need)
    for i, j in zip(*np.nonzero(requests > 1e-10)):
        transfer(i, j, float(requests[i, j]), kinds[i, j])
    np.maximum(food, 0., out=food)
    for i, sid in enumerate(ids):
        value['settlements'][int(sid)].update({key: float(result[key][i]) for key in LEDGER})
    closed = [d for d in value['debts'] if d['status'] not in OPEN]
    keep = {d['id'] for d in sorted(closed, key=lambda d: (d['status_year'], d['id']))[-CLOSED_LIMIT:]}
    value['debts'] = [d for d in value['debts'] if d['status'] in OPEN or d['id'] in keep]
    return result


def settlement_details(sim, sid):
    value = _state(sim)
    if value is None or sid not in value['settlements']:
        return None
    row = value['settlements'][sid]
    debts = []
    for debt in value['debts']:
        if sid not in (debt['creditor'], debt['debtor']):
            continue
        debts.append({**deepcopy(debt), 'label': 'Grain loan', 'year': debt['status_year'],
                      'facts': [{'label': label, 'value': debt[field], 'unit': 'person-years'}
                                for field, label in (('principal', 'Grain delivered'), ('balance', 'Outstanding'),
                                                     ('paid', 'Repaid'), ('forgiven', 'Forgiven'))]})
    return {'id': int(sid), 'label': 'Aid and grain obligations', 'year': int(sim.year),
            'status': row['aid_kind'], 'event_key': row['event_key'], 'source_key': row['event_key'],
            'debts': debts, 'aid_kind': row['aid_kind'],
            'facts': [{'label': key.replace('_', ' ').capitalize(), 'value': row[key], 'unit': 'person-years'} for key in LEDGER]}


def validate(sim):
    value = _state(sim)
    if not _enabled(sim):
        if value is not None: raise ValueError('Disabled grain obligations remain active')
        return
    if (not isinstance(value, dict) or set(value) != {'model','year','next_id','last_exchange_year','debts','settlements'}
            or value['model'] != MODEL or type(value['year']) is not int or value['year'] != sim.year
            or type(value['next_id']) is not int or value['next_id'] < 0):
        raise ValueError('Invalid grain obligation state')
    when = value['last_exchange_year']
    if when is not None and (type(when) is not int or not 0 <= when <= sim.year):
        raise ValueError('Invalid grain exchange chronology')
    if not isinstance(value['settlements'], dict) or set(value['settlements']) != set(range(sim.st.n)):
        raise ValueError('Invalid grain policy coverage')
    for sid, row in value['settlements'].items():
        if (type(sid) is not int or not isinstance(row, dict) or set(row) != set(_row(sim,sid))
                or row['aid_kind'] not in {'gift','loan'} or type(row['forgive']) is not bool
                or type(row['year']) is not int or not 0 <= row['year'] <= sim.year):
            raise ValueError('Invalid grain aid policy')
        if any(type(row[key]) not in (int,float) or not math.isfinite(row[key]) or row[key] < 0 for key in LEDGER):
            raise ValueError('Invalid grain exchange ledger')
        if row['event_key'] is not None and not _source(row['event_key'],sim,{'grain_gift','grain_loan','grain_repaid'}):
            raise ValueError('Invalid grain policy source')
        if (not math.isclose(row['imports'],sum(row[k] for k in ('gifts_received','loans_received','repayments_received')),abs_tol=1e-8)
                or not math.isclose(row['exports'],sum(row[k] for k in ('gifts_sent','loans_sent','repayments_sent')),abs_tol=1e-8)):
            raise ValueError('Grain exchange classifications differ')
    rows=value['settlements'].values()
    if not math.isclose(sum(r['exports'] for r in rows),sum(r['imports']+r['losses'] for r in rows),abs_tol=1e-8):
        raise ValueError('Grain exchange does not conserve food')
    if not isinstance(value['debts'],list): raise ValueError('Invalid grain claims')
    seen, active, closed = set(), set(), 0
    fields = {'id','creditor','debtor','issued','due','principal','balance','paid','forgiven','status','status_year','source_key','event_key','default_key'}
    for debt in value['debts']:
        if not isinstance(debt,dict) or set(debt) != fields: raise ValueError('Incomplete grain claim')
        if type(debt['id']) is not int or not 0 <= debt['id'] < value['next_id'] or debt['id'] in seen:
            raise ValueError('Invalid grain claim identity')
        seen.add(debt['id'])
        if (any(type(debt[k]) is not int or not 0 <= debt[k] < sim.st.n for k in ('creditor','debtor'))
                or debt['creditor'] == debt['debtor']): raise ValueError('Invalid grain claim parties')
        if (any(type(debt[k]) is not int for k in ('issued','due','status_year'))
                or not 0 <= debt['issued'] < debt['due'] or not debt['issued'] <= debt['status_year'] <= sim.year):
            raise ValueError('Invalid grain claim chronology')
        if any(type(debt[k]) not in (int,float) or not math.isfinite(debt[k]) or debt[k] < 0
               for k in ('principal','balance','paid','forgiven')):
            raise ValueError('Invalid grain claim amount')
        if debt['principal']<=0 or not math.isclose(debt['principal'], debt['balance']+debt['paid']+debt['forgiven'], abs_tol=1e-8):
            raise ValueError('Grain claim accounting differs')
        if not _source(debt['source_key'],sim,{'grain_loan'},debt['debtor'],debt['issued']):
            raise ValueError('Grain claim lacks recorded evidence')
        latest=debt['event_key']
        if not _source(latest,sim,{'grain_loan','grain_repaid','debt_overdue','debt_defaulted','debt_forgiven'}):
            raise ValueError('Invalid grain claim update source')
        _,date,owner,kind,_=latest.split(':')
        expected=debt['creditor'] if kind in {'grain_repaid','debt_forgiven'} else debt['debtor']
        if int(owner)!=expected or int(date)<debt['issued']:
            raise ValueError('Grain claim update identity differs')
        if debt['default_key'] is not None and not _source(debt['default_key'],sim,{'debt_defaulted'},debt['debtor']):
            raise ValueError('Invalid grain default source')
        if debt['status'] in {'defaulted','forgiven'} and debt['default_key'] is None:
            raise ValueError('Grain default evidence missing')
        if debt['status'] in {'overdue','defaulted'} and debt['status_year']<debt['due']:
            raise ValueError('Grain deadline precedes due date')
        pair = (debt['creditor'],debt['debtor'])
        if debt['status'] in OPEN:
            if debt['balance'] <= 0 or pair in active: raise ValueError('Repeated or empty active grain claim')
            active.add(pair)
        elif debt['status'] in {'paid','forgiven'}:
            closed += 1
            if debt['balance'] != 0: raise ValueError('Closed grain claim remains outstanding')
        else: raise ValueError('Invalid grain claim status')
    if closed > CLOSED_LIMIT: raise ValueError('Unbounded closed grain claim history')


def _source(key,sim,kinds,sid=None,year=None):
    if not isinstance(key,str): return False
    parts=key.split(':')
    if len(parts)!=5 or parts[0]!='life' or parts[3] not in kinds or not all(parts[i].isdigit() for i in (1,2,4)):
        return False
    when,owner=int(parts[1]),int(parts[2])
    return (0<=when<=sim.year and 0<=owner<sim.st.n and (sid is None or owner==sid)
            and (year is None or when==year))
