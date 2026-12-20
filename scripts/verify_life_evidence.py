"""Read-only, budgeted verification of saved lives and their annual resource evidence."""
from __future__ import annotations

import argparse
from collections import defaultdict
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
import time

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from mores import checkpoint, community, db, ecology, life, place_names, state, workshop_history
from mores.autopilot_stories import build_report
from mores.engine import Simulation
from mores.narrative import NarrativeTracker
from mores.workshop_ecology import EVENT_COLUMNS, EVENT_SELECT
from scripts.verify_community_evidence import event_evidence as community_events
from scripts.verify_societies_evidence import equal, require


def nonnegative(value, label):
    require(type(value) in (int,float) and np.isfinite(value) and value>=0, f'Invalid {label}')


def annual_ledger(previous,current):
    """Aid losses are already in gross food_sent; never charge that loss twice."""
    before={row['id']:row for row in previous['settlements']}
    rows=current['settlements']
    require(len({row['id'] for row in rows})==len(rows),'Duplicate ecological settlement')
    for row in rows:
        entering=before.get(row['id'],{}).get('food_reserves',0.)
        for key in ('food_produced','food_reserves','food_consumed','food_spoiled','food_sent','food_received'):
            nonnegative(row[key],key)
        available=entering+row['food_produced']+row.get('food_imports',0.)+row['food_received']
        accounted=sum(row[key] for key in ('food_reserves','food_consumed','food_spoiled','food_sent'))
        accounted+=row.get('food_exports',0.)+row.get('festival_food_spent',0.)
        equal(available,accounted,f"Unbalanced food at year {current['year']}, place {row['id']}")
        if 'storage_capacity' in row:
            require(row['food_reserves']<=row['storage_capacity']+1e-8,'Reserves exceed finite storage')
        for field in ('aid_exports','aid_imports','aid_transport_loss'):
            nonnegative(row.get(field,0.),field)
        require(row.get('aid_exports',0.)<=row['food_sent']+1e-8,'Aid is absent from outgoing food ledger')
        require(row.get('aid_imports',0.)<=row['food_received']+1e-8,'Aid is absent from incoming food ledger')
    total=lambda key:sum(row.get(key,0.) for row in rows)
    equal(total('food_exports'),total('food_imports')+total('transport_loss'),'Food commerce does not conserve food')
    equal(total('aid_exports'),total('aid_imports')+total('aid_transport_loss'),'Grain aid does not conserve food')
    equal(total('food_sent'),total('food_received')+total('aid_transport_loss'),'Shared food transfers do not conserve food')
    equal(total('trade_spent'),total('trade_earned'),'Food purchases do not conserve wealth')


def construction_ledger(previous,current):
    if current is None:return
    before=(previous or {}).get('settlements',{})
    for sid,row in current['settlements'].items():
        for key in ('materials','materials_received','materials_purchased','materials_spent','wealth_spent','labor_penalty'):
            nonnegative(row[key],key)
        require(row['labor_penalty']<=1.,'Construction labor exceeds available production')
        equal(before.get(sid,{}).get('materials',0.)+row['materials_received']+row['materials_purchased'],
              row['materials']+row['materials_spent'],f'Construction material stock appeared or disappeared at place {sid}')


def validate_lives(sim):
    life.validate(sim)
    counts=sim.settlement_counts()
    details=life.payload(sim)
    require(details is not None,'This world has no personal-life model')
    require(sum(row['population'] for row in details['settlements'])==len(sim.pop.living()),'Life census omits actual people')
    require(all(row['population']==counts[row['id']] and row['alive']==bool(sim.st.alive[row['id']])
                for row in details['settlements']),'Life census differs from actual occupancy')
    obligations=sim.life['obligations']
    for debt in (obligations or {}).get('debts',[]):
        equal(debt['principal'],debt['paid']+debt['forgiven']+debt['balance'],'Grain principal does not equal paid, forgiven and remaining grain')
    construction=sim.life['construction']
    for sid,row in (construction or {}).get('settlements',{}).items():
        for building in row['structures'].values():
            nonnegative(building['capacity'],'building capacity')
            require(0<=building['condition']<=1.,'Unbounded public-work condition')
            require(building['completed'] is not None or building['capacity']==0.,'Unfinished work provides service capacity')
        project=row['project']
        if project:
            require(project['wealth_spent']>0 and project['materials_spent']>0,'Funded construction has no resource cost')
    return details


def event_evidence(events,run_id):
    require(all(event['run_id']==run_id for event in events),'Event evidence crosses run boundaries')
    keys=[event['detail']['key'] for event in events if event.get('detail',{}).get('key')]
    require(len(set(keys))==len(keys),'Duplicate canonical source key')
    proof=community_events(events)
    tribute=defaultdict(list)
    grain=0.; paid_work=0
    for event in events:
        detail=event['detail'];kind=event['type']
        if kind=='personal_aid':
            require(detail['person']!=detail['other_person'],'Personal aid has identical parties')
            require(detail.get('unit')=='person-years' and 0<detail['amount']<=.1,'Invalid personal ration transfer')
            equal(detail['source_before']-detail['source_after'],detail['amount'],'Personal helper did not pay')
            equal(detail['recipient_after']-detail['recipient_before'],detail['amount'],'Personal recipient did not receive food')
            require(0<=detail['draw']<detail['probability']<=1,'Personal ration choice disagrees with recorded draw')
        if kind=='loyalty_choice':
            require(detail.get('relationship_model')=='relationships-v1','Personal decision lacks its evidence model')
            if detail['decision']=='homecoming':
                equal(detail['threshold'],detail['public_duty']+.15*detail['draw'],'Homecoming comparison changed its base draw')
                require((detail['personal_score']>detail['threshold'])==(detail['chosen']=='release')==detail['changed'],'Homecoming result differs from recorded preference')
            elif detail['decision']=='refuge':
                choices=detail['options']
                require(choices[0]['settlement']==detail['ordinary_destination'],'Refuge lost its ordinary feasible ranking')
                for choice in choices:equal(choice['total'],choice['base']+choice['personal'],'Refuge preference does not add up')
                require(max(choices,key=lambda row:row['total'])['settlement']==detail['destination'],'Refuge choice differs from feasible recorded preferences')
            elif detail['decision']=='occupation':
                role=lambda resistance,collaboration:'resist' if detail['draw']<resistance else 'collaborate' if detail['draw']>collaboration else 'neutral'
                require(role(detail['ordinary_resistance'],.8)==detail['ordinary'],'Ordinary occupation choice changed its base draw')
                require(role(detail['resistance'],detail['collaboration_threshold'])==detail['chosen'],'Actual occupation choice differs from recorded thresholds')
        for ballot in detail.get('relationship_ballots',[]):
            for choice in ballot['options']:equal(choice['total'],choice['base']+choice['personal']+choice.get('knowledge_adjustment',0.),'Personal ballot preference does not add up')
            for field,measure in [('ordinary','base'),('chosen','total')]:
                require(max(ballot['options'],key=lambda row:(row[measure],-row['person']))['person']==ballot[field],'Personal ballot differs from recorded preference')
        if kind in {'grain_gift','grain_loan','grain_repaid'}:
            for field in ('sent','received','loss'):nonnegative(detail[field],field)
            require(detail['source']==event['other'] and detail['target']==event['settlement']
                    and detail['source']!=detail['target'],'Grain transfer has wrong parties')
            equal(detail['sent'],detail['received']+detail['loss'],'Grain transfer creates food')
            grain+=detail['received']
        if kind in {'project_progressed','project_completed'}:
            for field in ('wealth_spent','materials_spent','labor_people_years','labor_fraction'):nonnegative(detail[field],field)
            require(detail['wealth_spent']>0 and detail['materials_spent']>0 and detail['labor_fraction']<=1.,'Public work lacks paid bounded resources')
            paid_work+=1
        if kind=='tribute_paid':tribute[event['year']].append(event)
        if 'defense' in detail:
            defense=detail['defense']
            require(1<defense['multiplier']<=1.2,'Unbounded defense effect')
            equal(defense['strength_after'],defense['strength_before']*defense['multiplier'],'Defense multiplier differs from actual combat strength')
            require(0<=defense['outcome_draw']<1 and 0<=defense['first_side_win_probability']<=1,'Invalid defense outcome draw')
            winner=defense['first_side'] if defense['outcome_draw']<defense['first_side_win_probability'] else next(
                side for side in (event['settlement'],event['other']) if side!=defense['first_side'])
            require(winner==event['other'],'Recorded defense odds disagree with actual battle outcome')
    total_tribute=0.
    for rows in tribute.values():
        incoming,outgoing=defaultdict(float),defaultdict(float)
        for event in rows:
            amount=event['detail']['amount'];nonnegative(amount,'tribute')
            require(event['other']!=event['settlement'],'Self tribute is invalid')
            outgoing[event['settlement']]+=amount;incoming[event['other']]+=amount;total_tribute+=amount
        for event in rows:
            detail=event['detail']
            require(detail.get('balance_basis')=='simultaneous annual tribute batch','Tribute snapshot basis is not explicit')
            for role,sid in (('source',event['settlement']),('recipient',event['other'])):
                for suffix in ('before','after','incoming','outgoing'):nonnegative(detail[role+'_'+suffix],'tribute '+suffix)
                equal(detail[role+'_incoming'],incoming[sid],'Tribute incoming total differs from actual transfers')
                equal(detail[role+'_outgoing'],outgoing[sid],'Tribute outgoing total differs from actual transfers')
                equal(detail[role+'_before']+incoming[sid]-outgoing[sid],detail[role+'_after'],'Tribute snapshot omits incoming or outgoing wealth')
    return {**proof,'grain_delivered':grain,'funded_project_stages':paid_work,'tribute_paid':total_tribute,
            'tribute_basis':'simultaneous annual batches; not final year wealth after later conquests'}


def verify_story(report,events,names,run_id):
    originals={event['event_id']:event for event in events}
    for candidate in report['candidates']:
        require(not place_names.PLACE.search(candidate['title']) and not place_names.PERSON.search(candidate['title']),'Story title has unnamed identity placeholders')
        for event in candidate['events']:
            original=originals.get(event['event_id'])
            require(original is not None and event['citation']=={'run_id':run_id,'event_id':event['event_id']},'Story citation is outside this history')
            require(all(event[key]==original[key] for key in ('year','type','settlement','other')),'Story changed a factual event identity')
            require(event['detail']==names.project(original['detail'],original['year']),'Story altered recorded event details')
            require(not place_names.PLACE.search(event['text']) and not place_names.PERSON.search(event['text']),'Story event has unnamed identity placeholders')


def _digest(path):
    with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


def census_years(final_year,interval):
    """Even an extinct world retains its scheduled nonhuman/life observations."""
    return {0,final_year}|(set(range(interval,final_year+1,interval)) if interval else set())


def canonical_narrative(event):
    """Compare the declared PostgreSQL real precision, retaining exact JSON facts."""
    record={key:(event[key] if isinstance(event,dict) else getattr(event,key))
            for key in EVENT_COLUMNS if key!='event_id'}
    record['participants']=list(record['participants'])
    if record['magnitude'] is not None:
        require(np.isfinite(record['magnitude']),'Non-finite narrative magnitude')
        record['magnitude']=float(np.float32(record['magnitude']))
        require(np.isfinite(record['magnitude']),'Narrative magnitude exceeds real precision')
    return json.dumps(record,sort_keys=True,allow_nan=False,default=str)


def replay(expected,narrator,censuses,landscapes,communities,events,*,guard,initial=None):
    require(set(censuses)==census_years(expected.year,expected.cfg.history.census_every),'Annual proof requires every scheduled life census')
    sim=(checkpoint.load(initial)[0] if initial is not None else
         Simulation(expected.cfg,terrain_field=expected.field if expected.cfg.terrain.generator=='worldengine' else None))
    require(sim.year==0 and workshop_history._semantic_config(sim.cfg)==workshop_history._semantic_config(expected.cfg),'Replay origin has different conditions or year')
    tracker=NarrativeTracker(expected.cfg) if narrator else None
    observed=[]
    if tracker:observed.extend(tracker.initial(sim))
    require(validate_lives(sim)==censuses[0],'Initial life census differs from replay')
    previous=ecology.payload(sim)
    if 0 in landscapes:require(previous==landscapes[0],'Initial landscape differs from replay')
    if 0 in communities:require(community.payload(sim)==communities[0],'Initial community differs from replay')
    while sim.year<expected.year:
        guard()
        materials=deepcopy(sim.life['construction'])
        annual=sim.step()
        if tracker:observed.extend(tracker.observe(sim,annual))
        current=ecology.payload(sim)
        if current and current.get('enabled'):annual_ledger(previous,current)
        construction_ledger(materials,sim.life['construction'])
        actual=validate_lives(sim)
        if sim.year in censuses:require(actual==censuses[sim.year],'Life census differs from annual replay')
        if sim.year in landscapes:require(current==landscapes[sim.year],'Landscape census differs from annual replay')
        if sim.year in communities:require(community.payload(sim)==communities[sim.year],'Community census differs from annual replay')
        previous=current
        if sim.year%25==0:print(f'Verified annual food, people, obligations and construction through year {sim.year}.',flush=True)
    workshop_history.assert_equivalent(sim,tracker,expected,narrator)
    if narrator:
        actual=sorted(canonical_narrative(event) for event in observed)
        saved=sorted(canonical_narrative(event) for event in events)
        require(actual==saved,'Recorded narrative differs from annual replay')
    return sim.year


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('job');parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--replay-annual',action='store_true')
    parser.add_argument('--initial-checkpoint',type=Path)
    parser.add_argument('--max-seconds',type=float,default=600.)
    args=parser.parse_args();started=time.monotonic()
    require(np.isfinite(args.max_seconds) and args.max_seconds>0,'Time budget must be positive')
    def guard():require(time.monotonic()-started<args.max_seconds,'Verification exceeded its declared time budget')
    root=Path(__file__).resolve().parents[1]
    directory,status=workshop_history._job(root,args.job)
    require(status['status']=='complete','World is unfinished')
    protected={path:_digest(path) for name in ('checkpoint.mores','snapshot.json','status.json','config.json','config.toml','events.jsonl','narrative.jsonl')
               if (path:=directory/name).is_file()}
    implementation={root/name:_digest(root/name) for name in (
        'mores/life.py','mores/households.py','mores/obligations.py','mores/construction.py','mores/governance.py',
        'mores/relationships.py', 'mores/knowledge.py',
        'mores/engine.py','mores/ecology.py','mores/subsistence.py','mores/community.py','mores/community_economy.py',
        'mores/biota.py','mores/checkpoint.py','mores/narrative.py','mores/history.py',
        'scripts/verify_life_evidence.py','scripts/verify_community_evidence.py','scripts/verify_societies_evidence.py')}
    require(not args.out.resolve().is_relative_to(directory.resolve())
            and args.out.resolve() not in implementation,'Evidence output cannot overwrite a source artifact')
    require(args.initial_checkpoint is None or args.replay_annual,'An initial checkpoint requires annual replay')
    origin_hash=_digest(args.initial_checkpoint) if args.initial_checkpoint else None
    expected,narrator,_=checkpoint.load(directory/'checkpoint.mores');validate_lives(expected)
    require(expected.cfg.life.enabled,'This verifier requires a life-enabled world')
    saved=json.loads((directory/'snapshot.json').read_text())
    require(saved==state.snapshot(expected),'Final saved snapshot differs from its checkpoint')
    guard()
    with db.connect(db.resolve_dsn()) as conn:
        conn.execute('set transaction isolation level repeatable read, read only')
        conn.execute("set local statement_timeout='10s'")
        record=conn.execute("select id,start_year,last_year from run where workshop_job_id=%s and workshop_status='verified' and keep",(args.job,)).fetchone()
        require(record is not None and record[1]==0 and record[2]==expected.year,'No matching verified new kept world')
        run_id=record[0];names=place_names.from_database(conn,run_id)
        censuses=dict(conn.execute('select year,detail from life_snapshot where run_id=%s order by year',(run_id,)))
        landscapes=dict(conn.execute('select year,detail from ecology_snapshot where run_id=%s order by year',(run_id,)))
        communities=dict(conn.execute('select year,detail from community_snapshot where run_id=%s order by year',(run_id,)))
        years={row[0] for row in conn.execute('select distinct year from culture_snapshot where run_id=%s',(run_id,))}
        events=[dict(zip(EVENT_COLUMNS,row),run_id=run_id) for row in conn.execute(f'select {EVENT_SELECT} from narrative_event where run_id=%s order by year,id',(run_id,))]
    schedule=census_years(expected.year,expected.cfg.history.census_every)
    require(set(censuses)==schedule and years<=schedule,'Life censuses do not cover the exact declared census schedule')
    require(censuses[expected.year]==life.payload(expected),'Final database life differs from checkpoint')
    if expected.ecology is not None:require(set(landscapes)==schedule and landscapes[expected.year]==ecology.payload(expected),'Final landscape or census coverage differs')
    if expected.community is not None:require(set(communities)==schedule and communities[expected.year]==community.payload(expected),'Final community or census coverage differs')
    proof=event_evidence(events,run_id);guard()
    replayed=replay(expected,narrator,censuses,landscapes,communities,events,guard=guard,initial=args.initial_checkpoint) if args.replay_annual else 0
    guard();stories=build_report(args.job);verify_story(stories,events,names,run_id);guard()
    require(all(_digest(path)==digest for path,digest in protected.items()),'Verification source changed while being checked')
    require(all(_digest(path)==digest for path,digest in implementation.items()),'Simulation or verification source changed while being checked')
    require(args.initial_checkpoint is None or _digest(args.initial_checkpoint)==origin_hash,'Controlled replay origin changed during verification')
    result={'job_id':args.job,'run_id':run_id,'year':expected.year,'mode':'annual replay' if args.replay_annual else 'recorded censuses only',
        'source_sha256':protected[directory/'checkpoint.mores'],'snapshot_sha256':protected[directory/'snapshot.json'],
        'protected_files':{path.name:digest for path,digest in protected.items()},
        'initial_checkpoint_sha256':origin_hash,
        'implementation_sha256':{str(path.relative_to(root)):digest for path,digest in implementation.items()},
        'annual_proof_complete':bool(args.replay_annual and replayed==expected.year),
        'annual_years_verified':replayed,'life_censuses':sorted(censuses),'story_candidates':len(stories['candidates']),
        'population':len(expected.pop.living()),'living_settlements':len(expected.st.living()),
        'max_seconds':args.max_seconds,'elapsed_seconds':time.monotonic()-started,**proof}
    args.out.parent.mkdir(parents=True,exist_ok=True)
    args.out.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    print(json.dumps(result,allow_nan=False))


if __name__=='__main__':main()
