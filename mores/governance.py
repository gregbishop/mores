"""Living officeholders, disputed succession and finite burdens of occupation."""
from copy import deepcopy
import math

import numpy as np

from .life import emit, roll

MODEL = 'governance-v1'


def _state(sim):
    value = getattr(sim, 'life', None)
    return value.get('governance') if value else None


def _adults(sim, sid):
    living = sim.pop.living()
    return living[(sim.pop.settlement[living] == sid) & (sim.pop.age[living] >= sim.cfg.life.adult_age)]


def _new_row():
    return {'leader':None, 'since':None, 'predecessor':None, 'claims':[], 'eligible':0,
            'event_key':None, 'dispute':None, 'occupation':None, 'last_tribute_year':None}


def _obligations(sim, sid):
    value = sim.life.get('obligations') or {}
    return [debt['id'] for debt in value.get('debts', [])
            if sid in (debt.get('debtor'), debt.get('creditor')) and debt.get('balance', debt.get('outstanding', 0)) > 0]


def _elect(sim, sid, row, *, reason, phase):
    previous = row['leader']
    adults = _adults(sim, sid)
    row.update(leader=None, predecessor=previous, since=None, claims=[], eligible=int(adults.size), dispute=None)
    if not adults.size:
        if previous is not None:
            row['event_key'] = emit(sim, sid, 'leadership_vacant', {'predecessor':previous,
                'reason':reason, 'people':[previous], 'mechanism':'No living adult resident could take the office.'}, phase=phase)
        return
    heirs = set(int(p) for p in adults if previous is not None and
                previous in (sim.pop.mother[p], sim.pop.father[p]))
    candidates = sorted(map(int, adults), key=lambda p:(p not in heirs, -int(sim.pop.age[p]), p))[:3]
    votes = dict.fromkeys(candidates, 0)
    personal_ballots = []
    affiliations = ((sim.community or {}).get('economy') or {}).get('memberships') if getattr(sim, 'community', None) else None
    for person in adults:
        def preference(candidate):
            kin = candidate in (sim.pop.mother[person], sim.pop.father[person]) or int(person) in (sim.pop.mother[candidate], sim.pop.father[candidate])
            same = (affiliations is not None and len(affiliations) > max(int(person), candidate)
                    and affiliations[person] >= 0 and affiliations[person] == affiliations[candidate])
            return (2. * kin + .6 * same + roll(sim, 'ballot', sid, int(person), candidate), -candidate)
        if sim.cfg.life.relationships_enabled:
            from .relationships import ballot
            choice = ballot(sim,int(person),{candidate:preference(candidate)[0] for candidate in candidates})
            votes[choice['chosen']] += 1
            personal_ballots.append(choice)
        else:
            votes[max(candidates, key=preference)] += 1
    order = sorted(candidates, key=lambda p:(-votes[p], -int(sim.pop.age[p]), p))
    winner = order[0]
    claims = [{'person':p, 'basis':'child of the previous leader' if p in heirs else 'adult resident',
               'support':int(votes[p]), 'eligible':int(adults.size)} for p in order]
    row.update(leader=winner, since=int(sim.year), claims=claims)
    detail = {'person':winner, 'predecessor':previous, 'reason':reason, 'claims':deepcopy(claims),
        'eligible':int(adults.size), 'people':order, 'obligations':_obligations(sim, sid),
        'mechanism':'Living adult residents cast one recorded ballot each; existing obligations remain with the community.'}
    if sim.cfg.life.relationships_enabled:
        ordinary_votes=dict.fromkeys(candidates,0)
        for choice in personal_ballots:ordinary_votes[choice['ordinary']]+=1
        ordinary_winner=min(candidates,key=lambda p:(-ordinary_votes[p],-int(sim.pop.age[p]),p))
        changed=[choice for choice in personal_ballots if choice['ordinary']!=choice['chosen']]
        keys=sorted({option['source_key'] for choice in changed for option in choice['options'] if option['source_key']})
        detail.update(relationship_ballots=personal_ballots, ordinary_winner=ordinary_winner,
            relationship_ballots_changed=len(changed), relationship_changed_result=ordinary_winner!=winner,
            links=[{'source_key':key,'relationship':'contributed_to',
                    'mechanism':'A recorded personal tie changed an individual ballot; the separate winner comparison records whether the officeholder changed.'} for key in keys])
        if sim.cfg.life.knowledge_enabled:
            without=dict.fromkeys(candidates,0)
            for choice in personal_ballots:without[choice['knowledge']['ordinary']]+=1
            without_winner=min(candidates,key=lambda p:(-without[p],-int(sim.pop.age[p]),p))
            influenced=[c for c in personal_ballots if c['knowledge']['changed']]
            evidence=sorted({s['source_key'] for c in influenced for s in c['knowledge']['sources']})
            detail.update(knowledge_ordinary_winner=without_winner,knowledge_changed_result=without_winner!=winner,
                          knowledge_ballots_changed=len(influenced))
            detail['links'].extend({'source_key':key,'relationship':'contributed_to',
                'mechanism':'This personal report changed an actual ballot; the separate comparison removes only belief influence, keeping personal ties and the base draw.'} for key in evidence)
    row['event_key'] = emit(sim, sid, 'leader_chosen' if previous is None else 'leader_succeeded', detail, phase=phase)
    if previous is not None and len(order) > 1 and votes[order[1]] > 0 and votes[winner] - votes[order[1]] <= .2 * adults.size:
        challenger = order[1]
        key = emit(sim, sid, 'succession_disputed', {'person':winner, 'challenger':challenger,
            'predecessor':previous, 'claims':deepcopy(claims), 'people':[winner, challenger],
            'until':int(sim.year+5), 'labor_penalty':.03,
            'links':[{'source_key':row['event_key'], 'relationship':'contributed_to',
                      'mechanism':'The close recorded succession ballot left a rival claim.'}],
            'mechanism':'The rival claim diverts three percent of base production for at most five years.'}, phase=phase)
        row['dispute'] = {'challenger':challenger, 'since':int(sim.year), 'until':int(sim.year+5), 'event_key':key}


def _loyalties(sim, sid, occupation, *, phase='end'):
    adults = _adults(sim, sid)
    eco = sim.ecology.settlements.get(sid, {}) if getattr(sim, 'ecology', None) is not None else {}
    shortfall = 1 - min(1., max(0., float(eco.get('food_support', 1.))))
    resistance = min(.8, .25 + shortfall * .45 + sim.cfg.life.occupation_tribute)
    collaborators, resisters = [], []
    personal_choices=[]
    if sim.cfg.life.relationships_enabled:
        from . import relationships
        ruler=relationships.leader(sim,occupation['occupier'])
        sources=occupation.setdefault('relationship_role_sources',{})
    else:
        ruler=None
        occupation.pop('relationship_choices',None)
        occupation.pop('relationship_role_sources',None)
    for raw in adults:
        person=int(raw); draw=roll(sim, 'loyalty', person, occupation['occupier'])
        if ruler is not None:
            choice=relationships.loyalty_preference(sim,person,ruler,resistance,draw)
            personal_choices.append(choice)
            role=choice['chosen']
            old=sources.get(str(person))
            knowledge_changed='knowledge' in choice and choice['chosen']!=choice['knowledge']['ordinary']
            knowledge_sources=choice.get('knowledge',{}).get('sources',[])
            if ((choice['chosen']!=choice['ordinary'] or knowledge_changed) and (choice['source_key'] or knowledge_sources)
                    and (not old or old['role']!=role or old['ruler']!=ruler)):
                key=emit(sim,sid,'loyalty_choice',{'decision':'occupation','person':person,
                    'relationship_model':'relationships-v1',
                    'other_person':ruler,'agents':[person,ruler],'occupier':occupation['occupier'],
                    'changed':choice['chosen']!=choice['ordinary'],**choice,'links':[
                        {'source_key':occupation['event_key'],'relationship':'contributed_to','mechanism':'The recorded occupation created this choice of allegiance.'},
                        *([{'source_key':choice['source_key'],'relationship':'contributed_to','mechanism':'A personal tie changed this resident’s response using the same base draw.'}] if choice['source_key'] else []),
                        *[{'source_key':source['source_key'],'relationship':'contributed_to',
                           'mechanism':'This resident’s belief changed the occupation response; the claim is not proof of the subject’s action.'}
                          for source in knowledge_sources if knowledge_changed]],
                    'mechanism':'The recorded personal tie changed this resident’s resistance or collaboration threshold; the base loyalty draw is unchanged.'},other=occupation['occupier'],phase=phase)
                sources[str(person)]={'role':role,'ruler':ruler,'event_key':key,'year':int(sim.year)}
            if role=='resist':resisters.append(person)
            elif role=='collaborate':collaborators.append(person)
        elif draw < resistance:
            resisters.append(person)
        elif draw > .8:
            collaborators.append(person)
    occupation.update(collaborators=collaborators, resisters=resisters,
        eligible=int(adults.size), resistance_share=len(resisters)/max(1, int(adults.size)),
        collaboration_share=len(collaborators)/max(1, int(adults.size)))
    if sim.cfg.life.relationships_enabled:
        occupation['relationship_choices']=personal_choices
        occupation['relationship_role_sources']={key:value for key,value in sources.items() if int(key) in set(map(int,adults))}


def _sync(sim, *, phase):
    value = _state(sim)
    if value is None:
        return
    value['year'] = int(sim.year)
    for sid in range(sim.st.n):
        row = value['settlements'].setdefault(sid, _new_row())
        if not sim.st.alive[sid]:
            row.update(leader=None, claims=[], eligible=0, dispute=None, occupation=None)
            continue
        if sim.cfg.life.leadership_enabled:
            person=row['leader']
            reason = ('initial observation' if person is None else 'death' if not sim.pop.alive[person]
                      else 'departure' if sim.pop.settlement[person] != sid
                      else 'no longer eligible' if sim.pop.age[person] < sim.cfg.life.adult_age else None)
            if reason is not None:
                _elect(sim, sid, row, reason=reason, phase=phase)
            dispute = row['dispute']
            if dispute and (sim.year >= dispute['until'] or not sim.pop.alive[dispute['challenger']]
                            or sim.pop.settlement[dispute['challenger']] != sid):
                emit(sim, sid, 'succession_settled', {'person':row['leader'], 'challenger':dispute['challenger'],
                    'people':[p for p in (row['leader'], dispute['challenger']) if p is not None],
                    'links':[{'source_key':dispute['event_key'], 'relationship':'recovered_from',
                              'mechanism':'The bounded succession dispute ended or its challenger ceased to be a resident.'}],
                    'mechanism':'The recorded succession dispute no longer diverts production.'}, phase=phase)
                row['dispute']=None
        else:
            row.update(leader=None, claims=[], eligible=0, dispute=None)
        occupier = int(sim.st.conqueror[sid])
        occupied = (sim.cfg.life.occupation_enabled and 0 <= occupier < sim.st.n and occupier != sid
                    and sim.st.alive[occupier] and sim.st.subjugated_until[sid] > sim.year)
        previous = row['occupation']
        if previous and (not occupied or previous['occupier'] != occupier):
            refs = [{'source_key':previous['event_key'], 'relationship':'site_history',
                     'mechanism':'This observation closes the recorded occupation.'}]
            emit(sim, sid, 'occupation_ended', {'occupier':previous['occupier'], 'references':refs,
                'mechanism':'This occupier no longer holds the settlement under the recorded conquest term.'},
                other=previous['occupier'], phase=phase)
            row['occupation']=None
        if not occupied:
            continue
        if row['occupation'] is None:
            conquest = next((e for e in reversed(sim.events.conquests) if e['loser']==sid and e['winner']==occupier), None)
            source = (conquest or {}).get('detail', {}).get('key')
            since = int(sim.year) if conquest else None
            kind = 'occupation_started' if conquest else 'occupation_observed'
            links = [{'source_key':source, 'relationship':'contributed_to',
                      'mechanism':'This conquest established the current occupation.'}] if source else []
            key = emit(sim, sid, kind, {'occupier':occupier, 'since':since, 'observed_year':int(sim.year),
                'links':links, 'mechanism':'Continuing occupation is recorded; an unobserved start date remains unknown.'},
                other=occupier, phase=phase)
            row['occupation'] = {'occupier':occupier, 'since':since, 'observed_year':int(sim.year),
                'event_key':key, 'source_key':source, 'tribute':0., 'tribute_event_key':None,
                'last_resistance_year':None, 'resistance_event_key':None}
        _loyalties(sim, sid, row['occupation'], phase=phase)


def initialize(sim):
    if not sim.cfg.life.enabled or not (sim.cfg.life.leadership_enabled or sim.cfg.life.occupation_enabled):
        return None
    value={'model':MODEL, 'year':int(sim.year), 'settlements':{}}
    sim.life['governance']=value
    _sync(sim, phase='end')
    return value


def reconcile(sim):
    if not (sim.cfg.life.leadership_enabled or sim.cfg.life.occupation_enabled):
        sim.life['governance']=None
    elif _state(sim) is None:
        initialize(sim)
    else:
        _sync(sim, phase='end')


def begin_year(sim):
    _sync(sim, phase='start')


def finish_year(sim):
    _sync(sim, phase='end')


def after_economy(sim):
    value=_state(sim)
    if value is None or not sim.cfg.life.occupation_enabled:
        return
    _sync(sim, phase='end')
    before=sim.st.wealth.copy()
    transfers=[]
    for sid, row in value['settlements'].items():
        occupation=row['occupation']
        if occupation is None or row['last_tribute_year']==sim.year:
            continue
        occupier=occupation['occupier']
        amount=max(0., float(before[sid]))*sim.cfg.life.occupation_tribute
        transfers.append((sid, occupier, amount))
        row['last_tribute_year']=int(sim.year)
        occupation['tribute']=amount
    incoming=np.zeros(sim.st.n); outgoing=np.zeros(sim.st.n)
    for sid, occupier, amount in transfers:
        outgoing[sid]+=amount; incoming[occupier]+=amount
        sim.st.wealth[sid]-=amount; sim.st.wealth[occupier]+=amount
    after=sim.st.wealth.copy()
    for sid, occupier, amount in transfers:
        row=value['settlements'][sid]; occupation=row['occupation']
        if amount:
            occupation['tribute_event_key']=emit(sim, sid, 'tribute_paid', {'occupier':occupier,
                'amount':amount, 'unit':'wealth units', 'source_before':float(before[sid]),
                'source_after':float(after[sid]), 'source_incoming':float(incoming[sid]),
                'source_outgoing':float(outgoing[sid]), 'recipient_before':float(before[occupier]),
                'recipient_after':float(after[occupier]), 'recipient_incoming':float(incoming[occupier]),
                'recipient_outgoing':float(outgoing[occupier]), 'balance_basis':'simultaneous annual tribute batch',
                'people':occupation['collaborators'],
                'links':[{'source_key':occupation['event_key'], 'relationship':'contributed_to',
                          'mechanism':'The recorded occupation imposes this continuing tribute.'}],
                'mechanism':'Tribute transfers existing wealth from the occupied settlement to its occupier.'}, other=occupier)
        share=occupation['resistance_share']
        if (occupation['resisters'] and sim.st.subjugated_until[sid]>sim.year+1
                and roll(sim,'resistance',sid,occupier,sim.year)<sim.cfg.life.resistance_pressure*share):
            old=int(sim.st.subjugated_until[sid]); sim.st.subjugated_until[sid]=old-1
            occupation['last_resistance_year']=int(sim.year)
            occupation['resistance_event_key']=emit(sim, sid, 'occupation_resistance', {
                'occupier':occupier, 'people':occupation['resisters'], 'before':old, 'after':old-1,
                'unit':'year occupation expires',
                'links':[{'source_key':occupation['event_key'], 'relationship':'contributed_to',
                          'mechanism':'Residents resisted the continuing occupation.'}],
                'mechanism':'Organized resistance shortened this occupation term by one year.'}, other=occupier)


def labor_penalty(sim, ids):
    value=_state(sim)
    if value is None:
        return np.zeros(len(ids))
    return np.array([.03 if value['settlements'].get(int(s), {}).get('dispute') else 0. for s in ids])


def contact_multiplier(sim, people):
    result=np.ones(len(people)); value=_state(sim)
    if value is None or not sim.cfg.life.occupation_enabled:
        return result
    for i, raw in enumerate(people):
        person=int(raw); sid=int(sim.pop.settlement[person])
        occupation=value['settlements'].get(sid, {}).get('occupation')
        if occupation:
            if person in occupation['resisters']: result[i]=.5
            elif person in occupation['collaborators']: result[i]=1.3
    return result


def settlement_details(sim, sid):
    value=_state(sim)
    return deepcopy(value['settlements'].get(int(sid))) if value else None


def validate(sim):
    value=_state(sim)
    active=sim.cfg.life.enabled and (sim.cfg.life.leadership_enabled or sim.cfg.life.occupation_enabled)
    if not active:
        if value is not None: raise ValueError('disabled governance has state')
        return
    if not isinstance(value, dict) or value.get('model')!=MODEL or type(value.get('year')) is not int or value.get('year')!=sim.year:
        raise ValueError('invalid governance identity or year')
    if set(value.get('settlements', {})) != set(range(sim.st.n)):
        raise ValueError('governance settlement identities differ')
    def person(p): return type(p) is int and 0<=p<sim.pop.n
    def source(key, sid, kinds, *, optional=True):
        if key is None and optional: return
        parts=key.split(':') if isinstance(key,str) else []
        if (len(parts)!=5 or parts[0]!='life' or not parts[1].isdigit()
                or not 0<=int(parts[1])<=sim.year or parts[2]!=str(sid)
                or parts[3] not in kinds or not parts[4].isdigit()):
            raise ValueError('invalid governance source')
    for sid,row in value['settlements'].items():
        if type(sid) is not int or not isinstance(row,dict):
            raise ValueError('invalid governance settlement')
        if type(row['eligible']) is not int or not 0<=row['eligible']<=sim.pop.n:
            raise ValueError('invalid eligible voters')
        if row['last_tribute_year'] is not None and (type(row['last_tribute_year']) is not int or not 0<=row['last_tribute_year']<=sim.year):
            raise ValueError('invalid tribute date')
        source(row['event_key'],sid,{'leader_chosen','leader_succeeded','leadership_vacant'})
        leader=row['leader']
        if leader is not None and (not person(leader) or not sim.pop.alive[leader] or sim.pop.settlement[leader]!=sid
                                   or sim.pop.age[leader]<sim.cfg.life.adult_age):
            raise ValueError('invalid living leader')
        if row['since'] is not None and (type(row['since']) is not int or not 0<=row['since']<=sim.year):
            raise ValueError('invalid leadership date')
        if row['predecessor'] is not None and not person(row['predecessor']):
            raise ValueError('invalid predecessor')
        claims=row['claims']
        if any(not person(c['person']) or type(c['support']) is not int or c['support']<0
               or c['eligible']!=row['eligible'] for c in claims):
            raise ValueError('invalid succession ballots')
        if not isinstance(claims,list) or len({c['person'] for c in claims})!=len(claims):
            raise ValueError('duplicate succession candidate')
        if leader is not None and (not claims or claims[0]['person']!=leader or row['since'] is None or row['event_key'] is None):
            raise ValueError('leader has no recorded ballot')
        if any(c['basis'] not in {'adult resident','child of the previous leader'} or type(c['eligible']) is not int for c in claims):
            raise ValueError('invalid succession claim')
        if claims and sum(c['support'] for c in claims)!=row['eligible']:
            raise ValueError('succession ballots do not conserve voters')
        dispute=row['dispute']
        if dispute is not None:
            if (not isinstance(dispute,dict) or not person(dispute['challenger'])
                    or not sim.pop.alive[dispute['challenger']] or sim.pop.settlement[dispute['challenger']]!=sid
                    or dispute['challenger']==leader or leader is None
                    or type(dispute['since']) is not int or type(dispute['until']) is not int
                    or not 0<=dispute['since']<=sim.year<dispute['until']<=dispute['since']+5):
                raise ValueError('invalid living succession dispute')
            source(dispute['event_key'],sid,{'succession_disputed'},optional=False)
        if not sim.cfg.life.leadership_enabled and (leader is not None or claims or dispute is not None):
            raise ValueError('disabled leadership has active state')
        occupation=row['occupation']
        controller=int(sim.st.conqueror[sid])
        occupied=(sim.cfg.life.occupation_enabled and sim.st.alive[sid] and 0<=controller<sim.st.n
                  and controller!=sid and sim.st.alive[controller] and sim.st.subjugated_until[sid]>sim.year)
        if occupied != isinstance(occupation,dict) or (isinstance(occupation,dict) and not occupation):
            raise ValueError('recorded occupation missing or differs from actual control')
        if occupation:
            occupier=occupation['occupier']
            if type(occupier) is not int or not 0<=occupier<sim.st.n or occupier==sid or not sim.st.alive[occupier]:
                raise ValueError('invalid occupier')
            if not sim.cfg.life.occupation_enabled or not sim.st.alive[sid] or sim.st.conqueror[sid]!=occupier or sim.st.subjugated_until[sid]<=sim.year:
                raise ValueError('occupation differs from actual control')
            source(occupation['event_key'],sid,{'occupation_started','occupation_observed'},optional=False)
            source(occupation['tribute_event_key'],sid,{'tribute_paid'})
            source(occupation['resistance_event_key'],sid,{'occupation_resistance'})
            if type(occupation['eligible']) is not int or occupation['eligible']!=len(_adults(sim,sid)):
                raise ValueError('occupation voter count differs')
            if type(occupation['tribute']) not in (int,float) or not math.isfinite(occupation['tribute']) or occupation['tribute']<0:
                raise ValueError('invalid occupation tribute')
            members=occupation['collaborators']+occupation['resisters']
            if len(members)!=len(set(members)) or any(not person(p) or not sim.pop.alive[p] or sim.pop.settlement[p]!=sid for p in members):
                raise ValueError('invalid actual occupation affiliations')
            for date in ('since','observed_year','last_resistance_year'):
                if occupation[date] is not None and (type(occupation[date]) is not int or not 0<=occupation[date]<=sim.year):
                    raise ValueError('invalid occupation chronology')

            for field, members in (('resistance_share',occupation['resisters']),('collaboration_share',occupation['collaborators'])):
                if (type(occupation[field]) not in (int,float) or not math.isfinite(occupation[field])
                        or not math.isclose(occupation[field],len(members)/max(1,occupation['eligible']))):
                    raise ValueError('occupation share differs from actual people')
            if occupation['observed_year'] is None or (occupation['since'] is not None and occupation['since']>occupation['observed_year']):
                raise ValueError('invalid occupation observation date')
            if occupation['source_key'] is not None and occupation['source_key']!=f"conquest:{occupation['since']}:{occupier}:{sid}":
                raise ValueError('occupation source differs from conquest identity')
