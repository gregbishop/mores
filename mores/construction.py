"""Costly public works with finite material stores and maintained service capacity."""
from __future__ import annotations

from copy import deepcopy
import math

import numpy as np

MODEL = 'construction-v1'
KINDS = ('granary', 'irrigation', 'road', 'defenses')
LABELS = {'granary': 'Granary', 'irrigation': 'Irrigation works', 'road': 'Maintained road', 'defenses': 'Defensive works'}
STAGE_WEALTH = .02
STAGE_MATERIAL = .0003
MATERIAL_PRICE = 100.
MATERIAL_STORAGE = .02
DECAY = .05


def _enabled(sim):
    cfg = getattr(sim.cfg, 'life', None)
    return bool(cfg and cfg.enabled and cfg.construction_enabled)


def _state(sim):
    root = getattr(sim, 'life', None)
    return root.get('construction') if root is not None else None


def _row(sim):
    return {'year': int(sim.year), 'materials': 0., 'materials_year': None,
            'structures': {kind: {'condition': 0., 'capacity': 0., 'completed': None,
                                   'event_key': None} for kind in KINDS},
            'project': None, 'wealth_spent': 0., 'materials_spent': 0., 'materials_received': 0.,
            'materials_purchased': 0., 'labor_penalty': 0., 'event_key': None}


def initialize(sim):
    if not _enabled(sim) or getattr(sim, 'life', None) is None:
        return None
    return {'model': MODEL, 'year': int(sim.year), 'last_begun_year': None,
            'settlements': {sid: _row(sim) for sid in range(sim.st.n)}, 'restrictions': []}


def refresh(sim):
    value = _state(sim)
    if value is None:
        return
    value['year'] = int(sim.year)
    for sid in range(sim.st.n):
        if sid not in value['settlements']:
            value['settlements'][sid] = _row(sim)


def _emit(sim, sid, kind, detail, *, phase='start', other=None):
    from .life import emit
    return emit(sim, sid, kind, detail, phase=phase, other=other)


def _links(key, mechanism):
    return [{'source_key': key, 'relationship': 'contributed_to', 'mechanism': mechanism}] if key else []


def _has_freshwater(sim, sid):
    state = getattr(sim, 'ecology', None)
    if state is None:
        return False
    from .ecology import _catchments
    from .subsistence import freshwater
    weights = _catchments(sim, state, np.array([sid]))
    return bool((weights @ freshwater(sim, state))[0] > 0)


def _choose(sim, sid, row):
    if getattr(sim, 'ecology', None) is not None:
        candidates = ['granary', 'irrigation', 'road', 'defenses']
    else:
        candidates = ['road', 'defenses']
    for kind in candidates:
        if row['structures'][kind]['condition'] > .25:
            continue
        if kind == 'irrigation' and not _has_freshwater(sim, sid):
            continue
        if kind == 'road' and np.count_nonzero(sim.st.alive[:sim.st.n]) < 2:
            continue
        return kind
    return None


def _purchase(sim, sid, row, material, fee):
    material, fee = float(material), float(fee)
    short = max(0., material - row['materials'])
    procurement = short * MATERIAL_PRICE if getattr(sim, 'ecology', None) is None else 0.
    if short > 1e-12 and getattr(sim, 'ecology', None) is not None:
        return False
    if sim.st.wealth[sid] + 1e-12 < fee + procurement:
        return False
    sim.st.wealth[sid] = max(0., sim.st.wealth[sid] - fee - procurement)
    row['wealth_spent'] += fee + procurement
    row['materials_purchased'] += short
    row['materials'] = max(0., row['materials'] + short - material)
    row['materials_spent'] += material
    return True


def _access(sim, value):
    obligations = (getattr(sim, 'life', None) or {}).get('obligations')
    defaults = {(d['creditor'], d['debtor']): d for d in (obligations or {}).get('debts', [])
                if d['status'] == 'defaulted' and sim.st.alive[d['creditor']] and sim.st.alive[d['debtor']]}
    previous = {(r['owner'], r['other']): r for r in value['restrictions']}
    active = []
    for pair, debt in sorted(defaults.items()):
        owner, other = pair
        if value['settlements'][owner]['structures']['road']['condition'] <= 0 and pair not in previous:
            continue
        record = previous.pop(pair, None)
        if record is None:
            record = {'owner': owner, 'other': other, 'kind': 'road', 'since': int(sim.year),
                      'debt_id': debt['id'], 'source_key': debt.get('default_key') or debt['event_key']}
            record['event_key'] = _emit(sim, owner, 'access_restricted', {**record,
                'mechanism': 'The creditor withheld its maintained-road benefit from a defaulting borrower; travel uses ordinary route costs.',
                'links': _links(record['source_key'], 'This actual default triggered the road-access restriction.')}, other=other)
        active.append(record)
    for (owner, other), record in previous.items():
        if not (sim.st.alive[owner] and sim.st.alive[other]) or _service(sim,owner,'road')<=0:
            continue
        _emit(sim, owner, 'access_restored', {'owner': owner, 'other': other, 'kind': 'road',
            'mechanism': 'The recorded default restriction ended; any maintained road benefit is available again.',
            'links': _links(record['event_key'], 'This restriction has ended.')}, other=other)
    value['restrictions'] = active


def begin_year(sim):
    value = _state(sim)
    if value is None or not _enabled(sim):
        return
    if value['last_begun_year'] == sim.year:
        return
    refresh(sim)
    value['last_begun_year'] = int(sim.year)
    counts = sim.settlement_counts()
    for sid, row in value['settlements'].items():
        row.update(year=int(sim.year), wealth_spent=0., materials_spent=0., materials_received=0.,
                   materials_purchased=0., labor_penalty=0.)
        alive = bool(sim.st.alive[sid] and counts[sid] > 0)
        for kind, building in row['structures'].items():
            before = building['condition']
            if before <= 0:
                continue
            fee = building['capacity'] * sim.cfg.life.maintenance * before
            material = building['capacity'] * .00001 * before
            maintained = alive and _purchase(sim, sid, row, material, fee)
            if not maintained:
                building['condition'] = max(0., before - DECAY)
                after = building['condition']
                if any(after <= mark < before for mark in (.75, .5, .25, 0.)):
                    row['event_key'] = _emit(sim, sid, 'structure_decayed', {'kind': kind,
                        'before': before, 'after': after, 'unit': 'condition fraction',
                        'mechanism': 'Unfunded upkeep reduced the structure’s actual service capacity.',
                        'links': _links(building['event_key'], 'This completed structure deteriorated.')})
        if not alive:
            continue
        if row['project'] is None:
            kind = _choose(sim, sid, row)
            if kind is None:
                continue
            size = float(counts[sid])
            material = size * STAGE_MATERIAL
            possible = (row['materials'] >= material or getattr(sim, 'ecology', None) is None)
            quote = size * STAGE_WEALTH + (max(0., material-row['materials']) * MATERIAL_PRICE
                                              if getattr(sim, 'ecology', None) is None else 0.)
            if not possible or sim.st.wealth[sid] < quote:
                continue
            project = {'kind': kind, 'started': int(sim.year), 'stages': 0.,
                       'total_stages': int(sim.cfg.life.project_years), 'size': size,
                       'wealth_spent': 0., 'materials_spent': 0., 'labor_spent': 0.,
                       'status': 'active', 'funded_year': None, 'source_key': None, 'event_key': None}
            project['source_key'] = _emit(sim, sid, 'project_started', {'kind': kind,
                'stages_required': project['total_stages'], 'service_population': size,
                'mechanism': 'The community began an affordable public work; effects require completed funded stages.'})
            project['event_key'] = project['source_key']
            row['project'] = project
        project = row['project']
        work = float(min(1., counts[sid] / project['size'], project['total_stages'] - project['stages']))
        material, fee = project['size'] * STAGE_MATERIAL * work, project['size'] * STAGE_WEALTH * work
        paid_before = row['wealth_spent']
        if not _purchase(sim, sid, row, material, fee):
            if project['status'] != 'stalled':
                project['event_key'] = _emit(sim, sid, 'project_stalled', {'kind': project['kind'],
                    'stages': project['stages'], 'wealth_required': fee, 'materials_required': material,
                    'mechanism': 'The unfinished project lacked actual funds or stored materials.',
                    'links': _links(project['event_key'], 'Work on this recorded project stalled.')})
            project['status'] = 'stalled'
            row['event_key'] = project['event_key']
            continue
        project['stages'] += work
        project['wealth_spent'] += row['wealth_spent'] - paid_before
        project['materials_spent'] += material
        labor = sim.cfg.life.construction_labor * project['size'] * work / counts[sid]
        project['labor_spent'] += float(counts[sid] * labor)
        project.update(status='active', funded_year=int(sim.year))
        row['labor_penalty'] = float(labor)
        complete = project['stages'] >= project['total_stages'] - 1e-10
        key = _emit(sim, sid, 'project_completed' if complete else 'project_progressed',
            {'kind': project['kind'], 'stages': float(project['stages']), 'total_stages': project['total_stages'],
             'wealth_spent': float(row['wealth_spent']-paid_before), 'materials_spent': float(material),
             'labor_people_years': float(counts[sid]*labor), 'labor_fraction': float(labor),
             'material_basis': 'harvested woodland biomass' if getattr(sim,'ecology',None) is not None else 'paid aggregate material procurement',
             'links': _links(project['event_key'], 'Paid work advanced this exact construction project.')})
        project['event_key'] = key
        row['event_key'] = key
        if complete:
            row['structures'][project['kind']] = {'condition': 1., 'capacity': project['size'],
                                                 'completed': int(sim.year), 'event_key': key}
            row['project'] = None
    _access(sim, value)


def receive_materials(sim, ids, wood_harvest):
    ids, wood = np.asarray(ids, dtype=int), np.asarray(wood_harvest, dtype=float)
    if (wood.shape != ids.shape or ids.ndim != 1 or len(set(ids.tolist()))!=len(ids)
            or np.any(ids<0) or np.any(ids>=sim.st.n) or np.any(wood < 0) or not np.isfinite(wood).all()):
        raise ValueError('Invalid construction material delivery')
    diverted = np.zeros(len(ids))
    value = _state(sim)
    if value is None or not _enabled(sim):
        return diverted
    refresh(sim)
    counts = sim.settlement_counts()
    for i, raw in enumerate(ids):
        sid = int(raw)
        row = value['settlements'][sid]
        if not sim.st.alive[sid] or row['materials_year'] == sim.year:
            continue
        amount = min(wood[i] * .5, max(0., counts[sid] * MATERIAL_STORAGE - row['materials']))
        row['materials'] += float(amount)
        row['materials_received'] += float(amount)
        row['materials_year'] = int(sim.year)
        diverted[i] = amount
    return diverted


def _service(sim, sid, kind):
    value = _state(sim)
    if value is None or sid not in value['settlements'] or not sim.st.alive[sid]:
        return 0.
    building = value['settlements'][sid]['structures'][kind]
    population = sim.settlement_counts()[sid]
    return building['condition'] * min(1., building['capacity'] / max(1., population)) if population else 0.


def effects(sim, ids):
    ids = np.asarray(ids, dtype=int)
    result = {key: np.zeros(len(ids)) for key in ('storage_years_bonus', 'irrigation_level', 'labor_penalty')}
    result.update(spoilage_multiplier=np.ones(len(ids)), defense_multiplier=np.ones(len(ids)))
    value = _state(sim)
    if value is None or not _enabled(sim):
        return result
    for i, raw in enumerate(ids):
        sid = int(raw)
        grain = _service(sim, sid, 'granary')
        result['storage_years_bonus'][i] = .5 * grain
        result['spoilage_multiplier'][i] = 1 - .4 * grain
        result['irrigation_level'][i] = .3 * _service(sim, sid, 'irrigation')
        result['defense_multiplier'][i] = 1 + .2 * _service(sim, sid, 'defenses')
        row = value['settlements'].get(sid)
        if row is not None and row['year'] == sim.year and sim.st.alive[sid]:
            result['labor_penalty'][i] = row['labor_penalty']
    return result


def route_effects(sim, a, b):
    result = {'cost_multiplier': 1., 'loss_multiplier': 1.}
    value = _state(sim)
    if value is None or not _enabled(sim) or a == b:
        return result
    restricted = {(r['owner'],r['other']) for r in value['restrictions']}
    left = 0. if (a,b) in restricted else _service(sim,a,'road')
    right = 0. if (b,a) in restricted else _service(sim,b,'road')
    service = (left + right) / 2
    return {'cost_multiplier': 1 - .15 * service, 'loss_multiplier': 1 - .4 * service}


def route_sources(sim, a, b):
    """Only completed roads whose service this particular journey may use."""
    value = _state(sim)
    if value is None or not _enabled(sim) or a == b:
        return []
    restricted = {(r['owner'],r['other']) for r in value['restrictions']}
    return [value['settlements'][sid]['structures']['road']['event_key']
            for sid,other in ((a,b),(b,a)) if (sid,other) not in restricted and _service(sim,sid,'road')>0]


def departure_restriction(sim, origin, agents):
    value = _state(sim)
    if value is None or not _enabled(sim) or origin not in value['settlements']:
        return None
    project = value['settlements'][origin]['project']
    if project is None or project['status'] != 'active' or project['funded_year'] != sim.year:
        return None
    agents = np.asarray(agents, dtype=int)
    if not len(agents) or not hasattr(sim,'pop'):
        return None
    members = agents[(agents>=0)&(agents<sim.pop.n)]
    members = members[sim.pop.alive[members] & (sim.pop.settlement[members]==origin)
                      & (sim.pop.age[members]>=sim.cfg.life.adult_age)]
    if not len(members):
        return None
    return {'source_key': project['event_key'], 'project_key': project['source_key'],
            'reason': 'The host retained workers committed to this funded unfinished public work.',
            'remaining_years': min(2, max(1, math.ceil(project['total_stages']-project['stages']))),
            'labor_fraction': value['settlements'][origin]['labor_penalty'], 'people': int(len(set(members.tolist()))),
            'project': project['kind']}


def settlement_details(sim, sid):
    value = _state(sim)
    if value is None or sid not in value['settlements']:
        return None
    row = value['settlements'][sid]
    project = deepcopy(row['project'])
    if project:
        project.update(id=f"project:{sid}:{project['started']}:{project['kind']}", label=LABELS[project['kind']],
                       year=int(sim.year), facts=[{'label':'Funded stages','value':project['stages'],'unit':'work-years'},
                                                 {'label':'Required stages','value':project['total_stages'],'unit':'work-years'}])
    structures = [{'id':kind,'label':LABELS[kind],'status':'maintained' if building['condition']>.75 else 'deteriorated',
                   'year':int(sim.year),'source_key':building['event_key'], **deepcopy(building),
                   'facts':[{'label':'Condition','value':building['condition'],'unit':'fraction'},
                            {'label':'Service capacity','value':building['capacity'],'unit':'people equivalent'}]}
                  for kind,building in row['structures'].items() if building['completed'] is not None]
    return {'id':int(sid),'label':'Shared construction','status':project['status'] if project else 'no active project',
            'year':int(sim.year),'source_key':row['event_key'],'event_key':row['event_key'],
            'project':project,'structures':structures,
            'restrictions':[deepcopy(r) for r in value['restrictions'] if sid in (r['owner'],r['other'])],
            'facts':[{'label':key.replace('_',' ').capitalize(),'value':row[key],'unit':unit}
                     for key,unit in (('materials','material units'),('wealth_spent','wealth units'),
                                      ('materials_spent','material units'),('labor_penalty','production fraction'))]}


def validate(sim):
    from .obligations import _source
    value = _state(sim)
    if not _enabled(sim):
        if value is not None: raise ValueError('Disabled construction remains active')
        return
    if (not isinstance(value,dict) or set(value)!={'model','year','last_begun_year','settlements','restrictions'}
            or value['model']!=MODEL or type(value['year']) is not int or value['year']!=sim.year):
        raise ValueError('Invalid construction identity')
    def number(value,low=0,high=float('inf')):
        return type(value) in (int,float) and math.isfinite(value) and low<=value<=high
    def year(value): return value is None or (type(value) is int and 0<=value<=sim.year)
    if not year(value['last_begun_year']) or not isinstance(value['settlements'],dict) or set(value['settlements'])!=set(range(sim.st.n)):
        raise ValueError('Invalid construction coverage or year')
    for sid,row in value['settlements'].items():
        if type(sid) is not int or not isinstance(row,dict) or set(row)!=set(_row(sim)) or type(row['year']) is not int or not year(row['year']) or not year(row['materials_year']):
            raise ValueError('Incomplete construction account')
        if any(not number(row[key]) for key in ('materials','wealth_spent','materials_spent','materials_received','materials_purchased')) or not number(row['labor_penalty'],0,1):
            raise ValueError('Invalid construction resource account')
        if not isinstance(row['structures'],dict) or set(row['structures'])!=set(KINDS):
            raise ValueError('Incomplete public works inventory')
        for building in row['structures'].values():
            if (not isinstance(building,dict) or set(building)!={'condition','capacity','completed','event_key'}
                    or not number(building['condition'],0,1) or not number(building['capacity']) or not year(building['completed'])
                    or (building['completed'] is None and (building['condition'] or building['capacity'] or building['event_key']))
                    or (building['completed'] is not None and (building['capacity']<=0 or not _source(building['event_key'],sim,{'project_completed'},sid,building['completed'])))):
                raise ValueError('Invalid maintained structure')
        project=row['project']
        if project is not None:
            fields={'kind','started','stages','total_stages','size','wealth_spent','materials_spent','labor_spent','status','funded_year','source_key','event_key'}
            if (not isinstance(project,dict) or set(project)!=fields or project['kind'] not in KINDS
                    or type(project['started']) is not int or not year(project['started'])
                    or type(project['total_stages']) is not int or project['total_stages']<1
                    or not number(project['stages'],0,project['total_stages']) or project['stages']>=project['total_stages']
                    or not number(project['size']) or project['size']<=0 or project['status'] not in {'active','stalled'}
                    or not year(project['funded_year']) or any(not number(project[key]) for key in ('wealth_spent','materials_spent','labor_spent'))
                    or not _source(project['source_key'],sim,{'project_started'},sid,project['started'])
                    or not _source(project['event_key'],sim,{'project_progressed','project_stalled'},sid)):
                raise ValueError('Invalid funded construction project')
            if (project['stages']<=0 or project['funded_year'] is None or project['funded_year']<project['started']
                    or not math.isclose(project['materials_spent'],project['size']*project['stages']*STAGE_MATERIAL,abs_tol=1e-10)
                    or project['wealth_spent']+1e-10<project['size']*project['stages']*STAGE_WEALTH):
                raise ValueError('Construction stages lack paid resources')
    if not isinstance(value['restrictions'],list): raise ValueError('Invalid road-access restrictions')
    seen=set()
    for record in value['restrictions']:
        if (not isinstance(record,dict) or set(record)!={'owner','other','kind','since','debt_id','source_key','event_key'}
                or any(type(record[key]) is not int or not 0<=record[key]<sim.st.n for key in ('owner','other'))
                or record['owner']==record['other'] or record['kind']!='road' or type(record['since']) is not int or not year(record['since'])
                or type(record['debt_id']) is not int or record['debt_id']<0
                or not _source(record['source_key'],sim,{'debt_defaulted'},record['other'])
                or not _source(record['event_key'],sim,{'access_restricted'},record['owner'],record['since'])):
            raise ValueError('Invalid public-road restriction')
        pair=(record['owner'],record['other'])
        if pair in seen: raise ValueError('Duplicate road-access restriction')
        seen.add(pair)
