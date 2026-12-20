"""Personal access to recorded facts. Hearsay is never canonical truth.

One encounter can carry one report per year; only original witnesses can supply
corrective testimony. Movers carry their own beliefs, not a settlement-wide feed.
No simulation RNG draws, invented crimes, or resource changes occur here.
"""
from copy import deepcopy
import math

from .life import emit, roll

MODEL = 'knowledge-v1'
KINDS = {'personal_aid', 'household_return_blocked'}
BASES = {'witness', 'hearsay', 'testimony'}


def enabled(sim):
    return sim.cfg.life.enabled and sim.cfg.life.knowledge_enabled


def _state(sim):
    return (getattr(sim, 'life', None) or {}).get('knowledge') if enabled(sim) else None


def initialize(sim):
    return {'model':MODEL, 'year':int(sim.year), 'activated_at':int(sim.year),
            'last_advanced':int(sim.year)-1, 'incidents':{}, 'beliefs':{}}


def _person(sim, person):
    return type(person) is int and 0 <= person < sim.pop.n


def belief(sim, person, source):
    state=_state(sim)
    return state['beliefs'].get(person, {}).get(source) if state else None


def _link(key, mechanism, relationship='contributed_to'):
    return {'source_key':key, 'relationship':relationship, 'mechanism':mechanism}


def _store(sim, person, source, row):
    rows=_state(sim)['beliefs'].setdefault(person,{})
    if source not in rows and len(rows)>=sim.cfg.life.knowledge_capacity:
        oldest=min(rows,key=lambda key:(rows[key]['year'], key))
        del rows[oldest]
    rows[source]=row


def _event(sim, kind, observer, subject, detail):
    return emit(sim,int(sim.pop.settlement[observer]),kind,
        {'person':observer,'other_person':subject,'agents':sorted(set([observer,subject])),
         'knowledge_model':MODEL,**detail})


def observe(sim):
    """Only the action's identified participants witness a private encounter."""
    state=_state(sim)
    if state is None:return
    for event in list(getattr(sim.events,'life',[])):
        d=event['detail'];key=d.get('key');kind=event['type']
        if kind not in KINDS or key in state['incidents'] or event['year']!=sim.year:continue
        subject=d.get('person') if kind=='personal_aid' else d.get('decision_maker')
        if not _person(sim,subject):continue
        affected=[d.get('other_person')] if kind=='personal_aid' else d.get('agents',[])
        witnesses=sorted({p for p in [subject,*affected] if _person(sim,p)})
        if not witnesses or (kind=='personal_aid' and len(witnesses)!=2):continue
        fact={'source_key':key,'year':int(sim.year),'settlement':int(event['settlement']),
              'kind':kind,'subject':subject,'witnesses':witnesses,
              'valence':1 if kind=='personal_aid' else -1,
              'expires':int(sim.year+sim.cfg.life.knowledge_memory_years)}
        state['incidents'][key]=fact
        for observer in witnesses:
            if not sim.pop.alive[observer]:continue
            row={'source_key':key,'subject':subject,'year':int(sim.year),'hops':0,
                 'basis':'witness','confidence':1.,'sender':None,'expires':fact['expires']}
            row['event_key']=_event(sim,'private_knowledge',observer,subject,{
                **row,'kind':kind,'epistemic_status':'direct participant knowledge',
                'links':[_link(key,'This person participated in this exact recorded action.')],
                'mechanism':'Only identified participants initially know this private encounter; secrecy does not establish a dishonest motive.'})
            _store(sim,observer,key,row)


def begin_year(sim):
    state=_state(sim)
    if state is None:return
    state['year']=int(sim.year)
    for person,rows in list(state['beliefs'].items()):
        if not sim.pop.alive[person]:
            del state['beliefs'][person];continue
        for key,row in list(rows.items()):
            if row['expires']<sim.year:del rows[key]
        if not rows:del state['beliefs'][person]
    used={key for rows in state['beliefs'].values() for key in rows}
    state['incidents']={key:fact for key,fact in state['incidents'].items()
                        if key in used and fact['expires']>=sim.year}


def transmit(sim, sender, receiver, source):
    state=_state(sim)
    if state is None or not all(_person(sim,p) and sim.pop.alive[p] for p in (sender,receiver)):return False
    if any(sim.pop.age[p]<sim.cfg.life.adult_age for p in (sender,receiver)):return False
    if sender==receiver or sim.pop.settlement[sender]!=sim.pop.settlement[receiver]:return False
    known=belief(sim,sender,source)
    if known is None or known['year']>=sim.year or known['expires']<sim.year:return False
    prior=belief(sim,receiver,source);fact=state['incidents'][source]
    witness=sender in fact['witnesses'] and known['basis']=='witness'
    if prior and (prior['basis'] in {'witness','testimony'} or not witness):return False
    # First-hand testimony corrects an already circulating story. A first telling
    # can be misheard; hearing the same witness again allows verification.
    correction=prior is not None and witness
    subject=known['subject'];distorted=False
    if not correction and roll(sim,MODEL,'distort',sender,receiver,source,sim.year)<sim.cfg.life.knowledge_distortion:
        alternatives=[int(p) for p in sim.pop.living() if p not in {subject,receiver,sender}
                      and sim.pop.settlement[p]==sim.pop.settlement[receiver]
                      and sim.pop.age[p]>=sim.cfg.life.adult_age]
        if alternatives:
            index=min(len(alternatives)-1,int(roll(sim,MODEL,'misidentify',sender,receiver,source,sim.year)*len(alternatives)))
            subject=alternatives[index];distorted=True
    if correction:subject=fact['subject']
    basis='testimony' if correction else 'hearsay'
    hops=1 if correction else known['hops']+1
    confidence=1. if correction else known['confidence']*.75
    if confidence<.1:return False
    row={'source_key':source,'subject':subject,'year':int(sim.year),'hops':hops,
         'basis':basis,'confidence':confidence,'sender':sender,'expires':fact['expires']}
    changed=bool(prior and prior['subject']!=subject)
    links=[_link(known['event_key'],'An actual co-resident carried this report in a later year.')]
    if prior:links.append(_link(prior['event_key'],'This testimony was compared with the recipient’s earlier belief.'))
    detail={**row,'kind':fact['kind'],'sender':sender,'agents':sorted({sender,receiver,subject}),
            'recorded_subject':fact['subject'],'previous_subject':prior['subject'] if prior else None,
            'misidentified':subject!=fact['subject'],'distorted_here':distorted,'changed':changed,
            'epistemic_status':'verified participant testimony' if correction else 'unverified personal report',
            'links':links,'references':[_link(source,'The canonical action is separate from the claimed identity.','site_history')],
            'mechanism':'A named co-resident passed on a report. Only original participant testimony can correct an existing hearsay identity; beliefs are not proof of the alleged person’s actions.'}
    kind='knowledge_revealed' if correction else 'personal_accusation' if fact['valence']<0 else 'rumor_heard'
    row['event_key']=_event(sim,kind,receiver,subject,detail)
    _store(sim,receiver,source,row)
    return True


def advance(sim):
    state=_state(sim)
    if state is None or state['last_advanced']==sim.year:return
    begin_year(sim)
    # Snapshot pre-existing holders: neither ordering nor a fast route permits
    # a second transmission hop during the same simulated year.
    residents={}
    for raw in sim.pop.living():
        p=int(raw)
        if sim.pop.age[p]>=sim.cfg.life.adult_age:residents.setdefault(int(sim.pop.settlement[p]),[]).append(p)
    for sender,rows in sorted(list(state['beliefs'].items())):
        eligible=sorted(key for key,row in rows.items() if row['year']<sim.year)
        if not eligible or sim.pop.age[sender]<sim.cfg.life.adult_age:continue
        if roll(sim,MODEL,'share',sender,sim.year)>=sim.cfg.life.knowledge_sharing:continue
        targets=[p for p in residents.get(int(sim.pop.settlement[sender]),[]) if p!=sender]
        if not targets:continue
        key=eligible[min(len(eligible)-1,int(roll(sim,MODEL,'report',sender,sim.year)*len(eligible)))]
        # Prefer someone who has not heard it, or whom this original witness can correct.
        fact=state['incidents'][key]
        targets=[p for p in targets if belief(sim,p,key) is None or
                 (sender in fact['witnesses'] and rows[key]['basis']=='witness' and belief(sim,p,key)['basis']=='hearsay')]
        if targets:
            receiver=targets[min(len(targets)-1,int(roll(sim,MODEL,'listener',sender,sim.year)*len(targets)))]
            transmit(sim,sender,receiver,key)
    observe(sim)
    state['last_advanced']=int(sim.year)


def preference(sim, observer, subject):
    """A bounded belief adjustment; direct participants already have action memories."""
    state=_state(sim)
    if state is None:return 0.,[]
    sources=[];values=[]
    for key,row in sorted(state['beliefs'].get(observer,{}).items()):
        if row['subject']!=subject or row['basis']=='witness' or row['expires']<sim.year:continue
        value=.5*state['incidents'][key]['valence']*row['confidence']*sim.cfg.life.knowledge_influence
        if value:
            values.append(value);sources.append({'source_key':row['event_key'],'adjustment':value,
                                                'basis':row['basis'],'subject':subject})
    return max(-.75,min(.75,sum(values))),sources


def reconcile(sim):
    if getattr(sim,'life',None) is None:return
    if not enabled(sim):sim.life.pop('knowledge',None);return
    if _state(sim) is None:sim.life['knowledge']=initialize(sim)
    begin_year(sim)
    for rows in _state(sim)['beliefs'].values():
        while len(rows)>sim.cfg.life.knowledge_capacity:
            del rows[min(rows,key=lambda k:(rows[k]['year'],k))]


def settlement_details(sim,sid):
    state=_state(sim)
    if state is None:return None
    return {'model':MODEL,'year':int(sim.year),'activated_at':state['activated_at'],
            'people':[{'person':person,'beliefs':[{**deepcopy(row),
                'incident':deepcopy(state['incidents'][key])} for key,row in sorted(rows.items())]}
                for person,rows in sorted(state['beliefs'].items())
                if sim.pop.alive[person] and sim.pop.settlement[person]==sid]}


def validate(sim):
    state=(getattr(sim,'life',None) or {}).get('knowledge')
    if not enabled(sim):
        if state is not None:raise ValueError('disabled knowledge has state')
        return
    from .relationships import _source_year
    if not isinstance(state,dict) or state.get('model')!=MODEL or type(state.get('year')) is not int or state['year']!=sim.year:
        raise ValueError('invalid knowledge state')
    if any(type(state.get(k)) is not int for k in ('activated_at','last_advanced')) or not 0<=state['activated_at']<=sim.year or not state['activated_at']-1<=state['last_advanced']<=sim.year:
        raise ValueError('invalid knowledge chronology')
    if not isinstance(state.get('incidents'),dict) or not isinstance(state.get('beliefs'),dict):raise ValueError('invalid knowledge stores')
    for key,fact in state['incidents'].items():
        if not isinstance(fact,dict) or fact.get('source_key')!=key or not _source_year(key,sim.year) or fact.get('kind') not in KINDS:
            raise ValueError('invalid knowledge incident')
        if not _person(sim,fact.get('subject')) or not isinstance(fact.get('witnesses'),list) or not fact['witnesses'] or (fact['kind']=='personal_aid' and len(fact['witnesses'])!=2) or len(set(fact['witnesses']))!=len(fact['witnesses']) or any(not _person(sim,p) for p in fact['witnesses']) or fact['subject'] not in fact['witnesses']:
            raise ValueError('invalid knowledge witnesses')
        if any(type(fact.get(k)) is not int for k in ('year','expires','settlement','valence')) or not state['activated_at']<=fact['year']<=sim.year or fact['expires']<sim.year or not 0<=fact['settlement']<sim.st.n or fact['valence']!=(1 if fact['kind']=='personal_aid' else -1):
            raise ValueError('invalid knowledge incident chronology')
    for person,rows in state['beliefs'].items():
        if not _person(sim,person) or not sim.pop.alive[person] or not isinstance(rows,dict) or not 1<=len(rows)<=sim.cfg.life.knowledge_capacity:raise ValueError('invalid knowledge holder')
        for key,row in rows.items():
            fact=state['incidents'].get(key)
            if not fact or not isinstance(row,dict) or row.get('source_key')!=key or not _person(sim,row.get('subject')) or row.get('basis') not in BASES or not _source_year(row.get('event_key'),sim.year):raise ValueError('invalid personal belief')
            if any(type(row.get(k)) is not int for k in ('year','expires','hops')) or not fact['year']<=row['year']<=sim.year or row['expires']!=fact['expires'] or not 0<=row['hops']<=20:raise ValueError('invalid belief chronology')
            if type(row.get('confidence')) not in (int,float) or not math.isfinite(row['confidence']) or not .1<=row['confidence']<=1:raise ValueError('invalid belief confidence')
            if row['basis']=='witness':
                if person not in fact['witnesses'] or row['subject']!=fact['subject'] or row['sender'] is not None or row['hops']!=0 or row['confidence']!=1.:raise ValueError('fabricated witness belief')
            elif not _person(sim,row.get('sender')) or row['sender']==person or row['hops']<1:raise ValueError('invalid report sender')
            if row['basis']=='testimony' and (row['sender'] not in fact['witnesses'] or row['subject']!=fact['subject'] or row['confidence']!=1. or row['hops']!=1):raise ValueError('invalid corrective testimony')
