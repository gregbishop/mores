"""Sparse personal ties and recorded choices; all randomness is identity-scoped.

Trust and grievance are directed model states, not dialogue or proof of motives.
Partnership is reciprocal; parentage remains the population's recorded parentage.
"""
from __future__ import annotations

from copy import deepcopy
import math
import re

import numpy as np

from .life import emit, roll

MODEL = 'relationships-v1'
MEMORY_LIMIT = 6
STATUSES = {'acquaintance', 'friend', 'rival', 'partner', 'remembered'}
MEMORY_KINDS = {'help', 'harm', 'protection', 'conquest_association', 'loss'}


def enabled(sim):
    return bool(sim.cfg.life.enabled and sim.cfg.life.relationships_enabled)


def _state(sim):
    return (getattr(sim, 'life', None) or {}).get('relationships') if enabled(sim) else None


def _valid_person(sim, person):
    return type(person) is int and 0 <= person < sim.pop.n


def _key(a, b):
    return f'{a}:{b}'


def tie(sim, person, other):
    state = _state(sim)
    return state['ties'].get(_key(int(person), int(other))) if state else None


def partner(sim, person):
    state = _state(sim)
    return state['partners'].get(int(person)) if state else None


def _link(key, mechanism):
    return [{'source_key': key, 'relationship': 'contributed_to', 'mechanism': mechanism}] if key else []


def _emit(sim, person, other, kind, detail, *, phase='end'):
    sid = int(sim.pop.settlement[person])
    destination = int(sim.pop.settlement[other])
    return emit(sim, sid, kind, {'person': person, 'other_person': other,
        'agents': [person, other], 'relationship_model': MODEL, **detail},
        other=destination if destination != sid else None, phase=phase)


def initialize(sim):
    return {'model': MODEL, 'year': int(sim.year), 'activated_at': int(sim.year),
        'last_advanced': int(sim.year)-1, 'last_decay': int(sim.year),
        'ties': {}, 'partners': {}, 'release_choices': {}}


def _evict(sim, person):
    state = _state(sim)
    rows = [row for row in state['ties'].values() if row['person'] == person
            and partner(sim, person) != row['other_person']]
    if not rows:
        return False
    row = min(rows, key=lambda r: (bool(r['memories']), abs(r['trust']) + r['affection'] + r['grievance'],
                                  r['last_contact'], r['other_person']))
    del state['ties'][_key(person, row['other_person'])]
    return True


def _ensure(sim, person, other, *, priority=False):
    if not _valid_person(sim, person) or not _valid_person(sim, other) or person == other:
        raise ValueError('invalid relationship person identity')
    if not sim.pop.alive[person]:
        return None
    state = _state(sim)
    if state is None:
        return None
    key = _key(person, other)
    if key in state['ties']:
        return state['ties'][key]
    count = sum(row['person'] == person for row in state['ties'].values())
    if count >= sim.cfg.life.relationship_capacity and not (priority and _evict(sim, person)):
        return None
    row = {'person': person, 'other_person': other, 'since': int(sim.year),
        'last_contact': int(sim.year), 'trust': 0., 'affection': 0., 'grievance': 0.,
        'status': 'acquaintance', 'event_key': None, 'bond_key': None,
        'partnership_key': None, 'partner_since': None, 'memories': []}
    state['ties'][key] = row
    return row


def contact(sim, a, b):
    """Only actual co-residents meet; this does not invent an earlier friendship."""
    if not _valid_person(sim, a) or not _valid_person(sim, b) or a == b:
        raise ValueError('invalid relationship contact')
    if not (sim.pop.alive[a] and sim.pop.alive[b]) or sim.pop.settlement[a] != sim.pop.settlement[b]:
        return
    rows = [_ensure(sim, a, b), _ensure(sim, b, a)]
    fresh = [r for r in rows if r is not None and r['event_key'] is None]
    if fresh:
        key = _emit(sim, a, b, 'relationship_observed', {'basis': 'observed co-resident encounter',
            'mechanism': 'These named people met as actual co-residents; no earlier friendship or kinship is inferred.'})
        for row in fresh:
            row['event_key'] = key
    for row in rows:
        if row is not None:
            row['last_contact'] = int(sim.year)


def _ancestors(sim, person):
    result, frontier = {person}, {person}
    for _ in range(2):
        frontier = {int(parent) for pid in frontier for parent in (sim.pop.mother[pid], sim.pop.father[pid])
                    if 0 <= parent < sim.pop.n} - result
        result.update(frontier)
    return result


def close_kin(sim, a, b):
    """Self, direct ancestors, siblings and shared grandparents are excluded."""
    return bool(_ancestors(sim, a) & _ancestors(sim, b))


def _adult(sim, person):
    return bool(sim.pop.alive[person] and sim.pop.age[person] >= max(18, sim.cfg.life.adult_age))


def remember(sim, person, other, kind, source_key, *, trust=0., affection=0., grievance=0., basis=None):
    if kind not in MEMORY_KINDS or not isinstance(source_key, str) or not _source_year(source_key, sim.year):
        raise ValueError('invalid relationship memory source or kind')
    if any(type(delta) not in (int,float) or not math.isfinite(delta) for delta in (trust,affection,grievance)):
        raise ValueError('invalid relationship memory change')
    row = _ensure(sim, person, other, priority=True)
    if row is None or any(m['source_key'] == source_key and m['kind'] == kind for m in row['memories']):
        return
    before = {field: row[field] for field in ('trust', 'affection', 'grievance')}
    for field, delta in [('trust', trust), ('affection', affection), ('grievance', grievance)]:
        if not math.isfinite(delta):
            raise ValueError('invalid relationship memory change')
        row[field] = float(np.clip(row[field] + delta, -1. if field == 'trust' else 0., 1.))
    fact = {'kind': kind, 'year': int(sim.year), 'person': person, 'other_person': other,
        'source_key': source_key, 'expires': int(sim.year + sim.cfg.life.relationship_memory_years),
        'basis': basis or 'a directly recorded action', 'before': before,
        'after': {field: row[field] for field in before},
        'epistemic_status': 'personal model response',
        'links': _link(source_key, 'This recorded event changed the observer’s personal tie; it does not prove an unrecorded intention.')}
    fact['event_key'] = _emit(sim, person, other, 'personal_memory', fact)
    row['memories'].append(fact)
    row['memories'] = row['memories'][-MEMORY_LIMIT:]
    row['event_key'] = fact['event_key']


def _source_year(key, year):
    if not isinstance(key, str):
        return False
    match = re.match(r'^(?:life|conquest|founding|ecology|community):(\d+):', key)
    return bool(match and int(match[1]) <= year)


def _end_partnership(sim, a, b, reason):
    state = _state(sim)
    state['partners'].pop(a, None); state['partners'].pop(b, None)
    alive = [person for person in (a, b) if sim.pop.alive[person]]
    if not alive:
        return
    actor = alive[0]; other = b if actor == a else a
    row = tie(sim, actor, other)
    key = _emit(sim, actor, other, 'partnership_ended', {'reason': reason,
        'links': _link(row.get('partnership_key') if row else None, 'This observation ends the recorded partnership.')})
    for left, right in ((a, b), (b, a)):
        record = tie(sim, left, right)
        if record:
            record.update(status='remembered' if not sim.pop.alive[right] else 'acquaintance',
                          event_key=key, partnership_key=None, partner_since=None)
    if reason == 'death':
        remember(sim, actor, other, 'loss', key, basis='the recorded death of a partner')


def begin_year(sim):
    state = _state(sim)
    if state is None:
        return
    state['year'] = int(sim.year)
    state['release_choices'] = {}
    if state['last_decay'] == sim.year:
        return
    factor = (1. - sim.cfg.life.relationship_decay) ** max(0, sim.year - state['last_decay'])
    for row in state['ties'].values():
        for field in ('trust', 'affection', 'grievance'):
            row[field] *= factor
        row['memories'] = [m for m in row['memories'] if m['expires'] > sim.year]
    state['last_decay'] = int(sim.year)


def _observe_actions(sim):
    for event in list(sim.events.life):
        detail = event['detail']; kind = event['type']
        if kind == 'personal_aid':
            remember(sim, detail['other_person'], detail['person'], 'help', detail['key'],
                     trust=.24, affection=.12, grievance=-.1, basis='a finite share of the helper’s actual annual ration')
        elif kind == 'household_return_blocked' and type(detail.get('decision_maker')) is int:
            for person in detail.get('adults', []):
                if person == detail['decision_maker']:
                    continue
                remember(sim, person, detail['decision_maker'], 'harm', detail['key'], trust=-.4,
                         grievance=.4, basis='the named leader’s recorded refusal of an otherwise feasible return')
        elif kind == 'loyalty_choice' and detail.get('decision') == 'homecoming' and detail.get('chosen') == 'release':
            for person in detail.get('beneficiaries', []):
                remember(sim, person, detail['person'], 'protection', detail['key'], trust=.2, affection=.12,
                         basis='the named leader’s recorded permission to leave funded public work')
    for event in sim.events.conquests:
        detail = event.get('detail', {}); ruler = detail.get('observed_winner_leader')
        if type(ruler) is not int or not detail.get('key'):
            continue
        for raw in detail.get('observed_residents',[]):
            person = int(raw)
            if sim.pop.alive[person] and person != ruler:
                remember(sim, person, ruler, 'conquest_association', detail['key'], trust=-.35, grievance=.35,
                    basis='personal blame associated with the recorded ruler of the conqueror; command responsibility is unproven')


def _update_status(sim, row):
    person, other = row['person'], row['other_person']
    before = row['status']
    after = ('remembered' if not sim.pop.alive[other] else 'partner' if partner(sim, person) == other
             else 'rival' if row['trust'] <= -.25 or row['grievance'] >= .35
             else 'friend' if row['trust'] >= .4 and row['affection'] >= .25 else 'acquaintance')
    if after == before:
        return
    row['status'] = after
    kind = ('rivalry_started' if after == 'rival' else 'rivalry_ended' if before == 'rival'
            else 'friendship_formed' if after == 'friend' else 'friendship_faded' if before == 'friend' else None)
    if kind:
        key = _emit(sim, person, other, kind, {'before': before, 'after': after,
            'trust': row['trust'], 'affection': row['affection'], 'grievance': row['grievance'],
            'basis': 'directed personal model state',
            'links': _link(row['event_key'], 'The observed tie or remembered action preceded this personal change.')})
        row['event_key'] = row['bond_key'] = key


def advance(sim):
    state = _state(sim)
    if state is None or state['last_advanced'] == sim.year:
        return
    state['year'] = int(sim.year)
    state['last_advanced'] = int(sim.year)
    _observe_actions(sim)
    for a, b in sorted(list(state['partners'].items())):
        if a >= b:
            continue
        if not sim.pop.alive[a] or not sim.pop.alive[b]:
            _end_partnership(sim, a, b, 'death')
        elif not sim.cfg.life.romance_enabled or not (_adult(sim,a) and _adult(sim,b)) or close_kin(sim,a,b):
            _end_partnership(sim, a, b, 'changed eligibility')
        elif any(tie(sim,x,y)['trust'] < -.25 or tie(sim,x,y)['grievance'] >= .6 for x,y in ((a,b),(b,a))):
            _end_partnership(sim, a, b, 'broken trust')
    state['ties'] = {key: row for key, row in state['ties'].items() if sim.pop.alive[row['person']]}
    residents = {}
    for raw in sim.pop.living():
        person = int(raw)
        residents.setdefault(int(sim.pop.settlement[person]), []).append(person)
    for peers in residents.values():
        if len(peers) < 2:
            continue
        for person in peers:
            if roll(sim, MODEL, 'meet', person, sim.year) < sim.cfg.life.relationship_formation:
                offset = int(roll(sim, MODEL, 'peer', person, sim.year) * len(peers))
                other = peers[offset]
                if other == person:
                    other = peers[(offset+1) % len(peers)]
                contact(sim, person, other)
    for row in state['ties'].values():
        a, b = row['person'], row['other_person']
        if sim.pop.alive[b] and sim.pop.settlement[a] == sim.pop.settlement[b]:
            row['last_contact'] = int(sim.year)
            similarity = float(np.mean(sim.pop.traits[a] == sim.pop.traits[b]))
            compatibility = .65*similarity + .35*roll(sim, MODEL, 'compatibility', min(a,b), max(a,b))
            row['trust'] = float(np.clip(row['trust'] + (.065 if compatibility >= .35 else -.025), -1., 1.))
            row['affection'] = float(np.clip(row['affection'] + (.06 if compatibility >= .35 else -.015), 0., 1.))
            row['grievance'] = max(0., row['grievance'] - .005)
        _update_status(sim, row)
    if not sim.cfg.life.romance_enabled:
        return
    for row in list(state['ties'].values()):
        a, b = row['person'], row['other_person']
        if (a >= b or partner(sim,a) is not None or partner(sim,b) is not None
                or not (_adult(sim,a) and _adult(sim,b)) or sim.pop.settlement[a] != sim.pop.settlement[b]
                or close_kin(sim,a,b)):
            continue
        reverse = tie(sim,b,a)
        if reverse is None or min(row['affection'],reverse['affection']) < .6 or min(row['trust'],reverse['trust']) < .4:
            continue
        if roll(sim, MODEL, 'partnership', a, b, sim.year) >= sim.cfg.life.relationship_romance_rate:
            continue
        links = _link(row['event_key'], 'This person’s recorded affection preceded the mutual partnership.')
        if reverse['event_key'] != row['event_key']:
            links += _link(reverse['event_key'], 'The other adult’s recorded affection also preceded the partnership.')
        key = _emit(sim,a,b,'partnership_formed',{'ages':[int(sim.pop.age[a]),int(sim.pop.age[b])],
            'close_kin':False,'links':links,'mechanism':'Two unrelated adult co-residents with mutual recorded trust and affection formed a partnership.'})
        state['partners'].update({a:b,b:a})
        for item in (row,reverse):
            item.update(status='partner',partner_since=int(sim.year),partnership_key=key,event_key=key)


def reconcile(sim):
    if not enabled(sim):
        sim.life.pop('relationships', None)
        return
    if _state(sim) is None:
        sim.life['relationships'] = initialize(sim)
        return
    state = _state(sim)
    for a,b in sorted(list(state['partners'].items())):
        if a < b and (not sim.cfg.life.romance_enabled or not (_adult(sim,a) and _adult(sim,b)) or close_kin(sim,a,b)):
            _end_partnership(sim,a,b,'changed eligibility')
    for person in sorted({r['person'] for r in state['ties'].values()}):
        while sum(r['person'] == person for r in state['ties'].values()) > sim.cfg.life.relationship_capacity:
            if not _evict(sim,person):
                raise ValueError('relationship capacity cannot preserve partners')


def settlement_details(sim, sid):
    state = _state(sim)
    if state is None:
        return None
    people=[]; by_person={}
    for row in state['ties'].values():
        by_person.setdefault(row['person'],[]).append(row)
    for raw in sim.pop.living():
        person=int(raw)
        if sim.pop.settlement[person] != sid:
            continue
        rows=deepcopy(by_person.get(person,[]))
        if rows:
            people.append({'person':person,'age':int(sim.pop.age[person]),'partner':partner(sim,person),
                'ties':sorted(rows,key=lambda r:(r['status']!='partner',-abs(r['trust']),r['other_person']))})
    return {'model':MODEL,'year':int(sim.year),'activated_at':state['activated_at'],
            'capacity':sim.cfg.life.relationship_capacity,'people':people}


def score(sim, person, other):
    row=tie(sim,person,other)
    if row is None:
        return 0.
    return float(np.clip(.65*row['trust']+.35*row['affection']-.5*row['grievance']
                         +(.15 if partner(sim,person)==other else 0.),-1.,1.))


def redistribute_rations(sim, sid, agents, per_person):
    """Move already allocated food between actual co-residents; no second debit."""
    amounts=np.full(len(agents),per_person,dtype=float)
    state=_state(sim); homes=(getattr(sim,'life',None) or {}).get('households')
    if state is None or homes is None or sim.cfg.life.relationship_influence==0:
        return amounts
    indices={int(person):i for i,person in enumerate(agents)}
    nutrition=homes['nutrition']
    for raw in agents:
        giver=int(raw)
        if not _adult(sim,giver) or nutrition[giver]<.5:
            continue
        options=[]
        for receiver in indices:
            if receiver==giver or nutrition[receiver]+.15>=nutrition[giver] or amounts[indices[receiver]]>=1.:
                continue
            weight=score(sim,giver,receiver)
            if weight>0:
                options.append((weight, -float(nutrition[receiver]), -receiver, receiver))
        if not options:
            continue
        weight,_,_,receiver=max(options)
        probability=weight*sim.cfg.life.relationship_influence
        draw=roll(sim,MODEL,'ration_help',giver,receiver,sim.year)
        if draw>=probability:
            continue
        gi,ri=indices[giver],indices[receiver]
        before_source,before_target=float(amounts[gi]),float(amounts[ri])
        amount=min(.1, .2*before_source, 1.-before_target)
        if amount<=0:
            continue
        amounts[gi]-=amount;amounts[ri]+=amount
        _emit(sim,giver,receiver,'personal_aid',{'amount':amount,'unit':'person-years',
            'source_before':before_source,'source_after':float(amounts[gi]),
            'recipient_before':before_target,'recipient_after':float(amounts[ri]),
            'draw':draw,'probability':probability,'ordinary_amount':0.,
            'links':_link(tie(sim,giver,receiver)['event_key'],'This helper’s existing personal tie changed a finite ration allocation.'),
            'mechanism':'An adult gave part of an already allocated annual ration to a more deprived co-resident. Total consumed food is unchanged.'},phase='after_harvest')
    return amounts


def ballot(sim, person, preferences):
    options=[]
    for candidate,base in preferences.items():
        row=tie(sim,person,candidate)
        bonus=sim.cfg.life.relationship_influence*score(sim,person,candidate)
        options.append({'person':candidate,'base':float(base),'personal':bonus,'total':float(base+bonus),
                        'source_key':row['event_key'] if row and bonus else None})
    ordinary=max(options,key=lambda o:(o['base'],-o['person']))['person']
    before=max(options,key=lambda o:(o['total'],-o['person']))['person']
    information=None
    if sim.cfg.life.knowledge_enabled:
        from .knowledge import preference
        sources=[]
        for option in options:
            adjustment, evidence=preference(sim,person,option['person'])
            option.update(without_knowledge=option['total'],knowledge_adjustment=adjustment,
                          knowledge_sources=evidence,total=option['total']+adjustment)
            sources.extend(evidence)
        information={'ordinary':before,'sources':sources}
    chosen=max(options,key=lambda o:(o['total'],-o['person']))['person']
    result={'person':person,'ordinary':ordinary,'chosen':chosen,'options':options}
    if information is not None:
        result['knowledge']={**information,'chosen':chosen,'changed':before!=chosen}
    return result


def choose_refuge(sim, agents, targets, base_key):
    ordered=sorted(targets,key=base_key,reverse=True)
    ordinary=ordered[0]
    if _state(sim) is None or sim.cfg.life.relationship_influence==0:
        return ordinary,None
    adults=[int(p) for p in agents if _adult(sim,int(p))]
    if not adults:
        return ordinary,None
    state=_state(sim); by_person={}
    for row in state['ties'].values():
        if row['person'] in adults and sim.pop.alive[row['other_person']]:
            by_person.setdefault(row['person'],[]).append(row)
    options=[]
    for rank,sid in enumerate(ordered):
        preferences=[]; sources=[]
        for person in adults:
            rows=[r for r in by_person.get(person,[]) if sim.pop.settlement[r['other_person']]==sid]
            row=max(rows,key=lambda r:abs(score(sim,person,r['other_person']))) if rows else None
            preferences.append(score(sim,person,row['other_person']) if row else 0.)
            if row and preferences[-1]:sources.append(row['event_key'])
        base=1.-min(.9,.1*rank)
        personal=sim.cfg.life.relationship_influence*sum(preferences)/len(adults)
        options.append({'settlement':sid,'base':base,'personal':personal,'total':base+personal,
                        'source_keys':sorted(set(sources))})
    chosen=max(options,key=lambda row:(row['total'],-ordered.index(row['settlement'])))
    destination=chosen['settlement']
    if destination==ordinary:
        return ordinary,None
    sources=sorted({key for row in options if row['settlement'] in (ordinary,destination) for key in row['source_keys']})
    links=[link for key in sources for link in _link(key,'An existing personal tie changed the ranking of already reachable, adequately supplied refuges.')]
    key=_emit(sim,adults[0],adults[-1],'loyalty_choice',{'decision':'refuge','agents':list(map(int,agents)),
        'ordinary_destination':ordinary,'destination':destination,'changed':True,'options':options,'links':links,
        'mechanism':'The ordinary feasibility and household ranking were retained. Personal ties changed the final choice among those feasible destinations.'})
    return destination,key


def leader(sim, sid):
    row=((getattr(sim,'life',None) or {}).get('governance') or {}).get('settlements',{}).get(sid,{})
    person=row.get('leader')
    return person if _valid_person(sim,person) and sim.pop.alive[person] and sim.pop.settlement[person]==sid else None


def consider_release(sim, household, agents, host, home, restriction):
    state=_state(sim); ruler=leader(sim,host)
    result={'release':False,'decision_maker':ruler,'event_key':None}
    if state is None or ruler is None or not _adult(sim,ruler) or sim.cfg.life.relationship_influence == 0:
        return result
    adults=[int(p) for p in agents if _adult(sim,int(p)) and int(p)!=ruler]
    if not adults:
        return result
    def allegiance(person):
        kin=ruler in (sim.pop.mother[person],sim.pop.father[person]) or person in (sim.pop.mother[ruler],sim.pop.father[ruler])
        return min(1.,score(sim,ruler,person)+(.25 if kin else 0.))
    beneficiary=max(adults,key=lambda p:(allegiance(p),-p))
    preference=allegiance(beneficiary)
    if preference<=0:
        return result
    personal=sim.cfg.life.relationship_influence*preference
    duty=.25+.5*float(restriction['labor_fraction'])
    draw=roll(sim,MODEL,'release',household,host,home,restriction.get('event_key'))
    threshold=duty+.15*draw
    release=personal>threshold
    row=tie(sim,ruler,beneficiary)
    links=_link(restriction['event_key'],'An actual funded unfinished project created this obligation to retain workers.')
    personal_refs=_link(row['event_key'] if row else None,'The leader’s recorded personal tie competed with the funded labor obligation.')
    detail={'decision':'homecoming','household':household,'home':home,'beneficiaries':adults,
        'ordinary':'retain','chosen':'release' if release else 'retain','changed':release,
        'personal_score':personal,'public_duty':duty,'threshold':threshold,'draw':draw,
        'kinship_basis':'recorded parent-child link' if beneficiary in (sim.pop.mother[ruler],sim.pop.father[ruler])
            or ruler in (sim.pop.mother[beneficiary],sim.pop.father[beneficiary]) else None,
        'links':links+(personal_refs if release else []),
        'references':[{**ref, 'relationship': 'site_history'} for ref in personal_refs] if not release else [],
        'mechanism':'A living leader weighed a personal tie against actual funded public work. Release changes the feasible homecoming decision; future labor follows the residents who actually remain.'}
    key=_emit(sim,ruler,beneficiary,'loyalty_choice',detail)
    result.update(release=release,event_key=key)
    if release:
        state['release_choices'][f'{household}:{home}']={'year':int(sim.year),'event_key':key,'person':ruler}
    return result


def release_source(sim, household, home):
    state=_state(sim)
    row=state['release_choices'].get(f'{household}:{home}') if state else None
    return row['event_key'] if row and row['year']==sim.year else None


def loyalty_preference(sim, person, ruler, resistance, draw):
    personal=sim.cfg.life.relationship_influence*score(sim,person,ruler)
    knowledge_detail={}
    if sim.cfg.life.knowledge_enabled:
        from .knowledge import preference
        adjustment,sources=preference(sim,person,ruler)
        base_resistance=float(np.clip(resistance-.35*personal,0.,.95))
        base_collaboration=float(np.clip(.8-.2*personal,0.,1.))
        without='resist' if draw<base_resistance else 'collaborate' if draw>base_collaboration else 'neutral'
        knowledge_detail={'knowledge':{'ordinary':without,'adjustment':adjustment,
            'sources':sources,'without_resistance':base_resistance,'without_collaboration':base_collaboration}}
        personal=float(np.clip(personal+adjustment,-1.,1.))
    threshold=float(np.clip(resistance-.35*personal,0.,.95))
    collaborate=float(np.clip(.8-.2*personal,0.,1.))
    role=lambda resist,collab:'resist' if draw<resist else 'collaborate' if draw>collab else 'neutral'
    if knowledge_detail:
        knowledge_detail['knowledge'].update(chosen=role(threshold,collaborate),
            changed=knowledge_detail['knowledge']['ordinary']!=role(threshold,collaborate))
    row=tie(sim,person,ruler)
    return {'person':person,'other_person':ruler,'draw':draw,'ordinary_resistance':resistance,
        'resistance':threshold,'collaboration_threshold':collaborate,'personal_score':personal,
        'ordinary':role(resistance,.8),'chosen':role(threshold,collaborate),
        'source_key':row['event_key'] if row and personal else None,**knowledge_detail}


def coparents(sim, bearing, ordinary, fertile):
    """Existing partnerships guide local parent choice, preserving actual parent IDs."""
    if _state(sim) is None or sim.cfg.life.relationship_influence == 0:
        return ordinary
    eligible=set(map(int,fertile));result=ordinary.copy()
    for index,raw in enumerate(bearing):
        person=int(raw);mate=partner(sim,person)
        if mate is not None:
            result[index]=mate if mate in eligible and sim.pop.alive[mate] and sim.pop.settlement[mate]==sim.pop.settlement[person] else -1
    return result


def validate(sim):
    state = (getattr(sim,'life',None) or {}).get('relationships')
    if not enabled(sim):
        if state is not None:
            raise ValueError('disabled relationships have state')
        return
    if not isinstance(state,dict) or state.get('model') != MODEL or type(state.get('year')) is not int or state['year'] != sim.year:
        raise ValueError('invalid relationship state identity or year')
    for key in ('activated_at','last_advanced','last_decay'):
        if type(state.get(key)) is not int or not -1 <= state[key] <= sim.year:
            raise ValueError('invalid relationship observation year')
    if not isinstance(state.get('ties'),dict) or not isinstance(state.get('partners'),dict) or not isinstance(state.get('release_choices'),dict):
        raise ValueError('invalid relationship stores')
    if state['activated_at'] < 0 or state['last_advanced'] < state['activated_at']-1 or state['last_decay'] < state['activated_at']:
        raise ValueError('invalid relationship activation chronology')
    for key, choice in state['release_choices'].items():
        if (not isinstance(key,str) or not re.fullmatch(r'\d+:\d+',key) or not isinstance(choice,dict)
                or type(choice.get('year')) is not int or choice['year'] != sim.year
                or not _valid_person(sim,choice.get('person')) or not _source_year(choice.get('event_key'),sim.year)):
            raise ValueError('invalid relationship release choice')
    counts={}
    for key,row in state['ties'].items():
        if not isinstance(row,dict):
            raise ValueError('invalid relationship row')
        a,b=row.get('person'),row.get('other_person')
        if not _valid_person(sim,a) or not _valid_person(sim,b) or a==b or not sim.pop.alive[a] or key != _key(a,b):
            raise ValueError('invalid relationship identity or living observer')
        counts[a]=counts.get(a,0)+1
        if counts[a]>sim.cfg.life.relationship_capacity or row.get('status') not in STATUSES:
            raise ValueError('invalid relationship capacity or status')
        for field in ('trust','affection','grievance'):
            value=row.get(field)
            if type(value) not in (int,float) or not math.isfinite(value) or not (-1. if field=='trust' else 0.)<=value<=1.:
                raise ValueError('invalid relationship feeling')
        if (type(row.get('since')) is not int or type(row.get('last_contact')) is not int
                or not state['activated_at'] <= row['since'] <= row['last_contact'] <= sim.year):
            raise ValueError('invalid relationship contact year')
        for field in ('event_key','bond_key','partnership_key'):
            if row.get(field) is not None and not _source_year(row[field],sim.year):
                raise ValueError('invalid relationship source year')
        memories=row.get('memories')
        if not isinstance(memories,list) or len(memories)>MEMORY_LIMIT:
            raise ValueError('invalid relationship memory capacity')
        seen=set()
        for memory in memories:
            if not isinstance(memory,dict) or type(memory.get('year')) is not int:
                raise ValueError('invalid relationship memory record')
            ident=(memory.get('kind'),memory.get('source_key'))
            if (memory.get('person')!=a or memory.get('other_person')!=b or memory.get('kind') not in MEMORY_KINDS
                    or not state['activated_at']<=memory.get('year',-1)<=sim.year
                    or not _source_year(memory.get('source_key'),memory['year'])
                    or not _source_year(memory.get('event_key'),memory['year']) or ident in seen
                    or type(memory.get('expires')) is not int or memory['expires']<=memory['year']):
                raise ValueError('invalid relationship memory identity or chronology')
            seen.add(ident)
            for position in ('before','after'):
                feelings=memory.get(position)
                if not isinstance(feelings,dict) or set(feelings) != {'trust','affection','grievance'}:
                    raise ValueError('invalid relationship memory feelings')
                for field,value in feelings.items():
                    if type(value) not in (int,float) or not math.isfinite(value) or not (-1. if field=='trust' else 0.)<=value<=1.:
                        raise ValueError('invalid relationship memory feeling')
        if (row['status']=='partner') != (state['partners'].get(a)==b):
            raise ValueError('relationship status disagrees with partnership')
        if row['status']=='partner':
            if (type(row.get('partner_since')) is not int or not row['since']<=row['partner_since']<=sim.year
                    or not _source_year(row.get('partnership_key'),row['partner_since'])):
                raise ValueError('invalid relationship partnership record')
        elif row.get('partnership_key') is not None or row.get('partner_since') is not None:
            raise ValueError('inactive relationship has active partnership record')
    for a,b in state['partners'].items():
        if (not _valid_person(sim,a) or not _valid_person(sim,b) or not (_adult(sim,a) and _adult(sim,b))
                or a==b or state['partners'].get(b)!=a or close_kin(sim,a,b)
                or not sim.cfg.life.romance_enabled or tie(sim,a,b) is None or tie(sim,b,a) is None):
            raise ValueError('invalid relationship partnership eligibility or reciprocity')
