"""Find an explicitly controlled, config-replayable personal-life scenario.

No database, injected events, or mid-run interventions. Immutable saved generations
make interrupted attempts resumable. --detach survives the calling terminal.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager
from copy import copy
from dataclasses import asdict,replace
from datetime import datetime,timezone
import fcntl
import hashlib
import json
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time
import tomllib
from uuid import uuid4

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from mores import checkpoint,community,config,ecology,life,state
from mores.engine import Simulation
from mores.narrative import NarrativeTracker
from mores.terrain import build_field
from mores.workshop_history import _semantic_config
from mores.worldui import _config_text,_json_default,_write_json
from scripts.create_community_scenario import apply_profile

ROOT=Path(__file__).resolve().parents[1]
CRITERIA=('household_returned','household_return_blocked','debt_defaulted','access_restricted')
LABEL='Controlled stress scenario — personal lives'
BATCH_YEARS=5


def _implementation():
    files=('engine','config','life','households','governance','obligations','construction','ecology',
           'subsistence','biota','community','community_economy','terrain','weather','trade','checkpoint','narrative',
           'ruins','disease','traits','variants','life_narrative','state','stats','place_names','worldui','workshop_history')
    paths=[*(f'mores/{name}.py' for name in files),'scripts/create_life_scenario.py',
           'scripts/create_community_scenario.py','config/scenarios/controlled-personal-lives.toml','pyproject.toml','uv.lock']
    return {name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in paths}


class BudgetPause(Exception):
    """A bounded batch ended before its next durable generation."""


@contextmanager
def _alarm(seconds):
    def expired(signum,frame):raise BudgetPause('The bounded search time was reached')
    old=signal.signal(signal.SIGALRM,expired)
    signal.setitimer(signal.ITIMER_REAL,seconds)
    try:yield
    finally:
        signal.setitimer(signal.ITIMER_REAL,0)
        signal.signal(signal.SIGALRM,old)


def _narrated(events,year):
    return [{**asdict(event),'recorded_year':year} for event in events]


def _journal(path,rows):
    with path.open('w') as stream:
        for row in rows:stream.write(json.dumps(row,default=_json_default,ensure_ascii=False,allow_nan=False)+'\n')


def _read_journal(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def _proof(journal,narrative):
    counts=Counter();facts={}
    sources={}
    for index,row in enumerate(narrative):
        key=row.get('detail',{}).get('key')
        if key:sources.setdefault(key,[]).append((index,row))
    for annual in journal:
        counts.update(event['type'] for event in annual.get('life',[]))
        for event in annual.get('life',[]):
            if event['type'] not in CRITERIA or event['type'] in facts:continue
            detail=event['detail'];matches=sources.get(detail['key'],[])
            if len(matches)!=1:raise ValueError('Scenario fact has no unique recorded narrative source')
            links=detail.get('links',[])
            for link in links:
                origin=sources.get(link['source_key'],[])
                if len(origin)!=1 or origin[0][1]['year']>event['year'] or origin[0][0]>=matches[0][0]:
                    raise ValueError('Scenario source is missing, ambiguous or later than its event')
            facts[event['type']]={'year':event['year'],'settlement':event['settlement'],
                'other':event.get('other'),'key':detail['key'],'source_keys':[link['source_key'] for link in links]}
    missing=[kind for kind in CRITERIA if kind not in facts]
    return {'controlled':True,'qualified':not missing,'missing_criteria':missing,'facts':facts,
        'event_counts':dict(counts),'score':100*len(facts)+min(20,sum(counts.values())),
        'interpretation':'Deliberately stressed input settings. Every fact is an ordinary simulation event; unmet criteria remain unobserved.'}


def _persist(directory,sim,tracker,journal,narrative):
    generation=directory/f'year-{sim.year:03d}-{uuid4().hex[:8]}'
    generation.mkdir(parents=True,exist_ok=False)
    checkpoint.save(sim,generation/'checkpoint.mores',narrator=tracker)
    _journal(generation/'events.jsonl',journal);_journal(generation/'narrative.jsonl',narrative)
    proof=_proof(journal,narrative)
    _write_json(generation/'evidence.json',proof)
    _write_json(directory/'current.json',{'generation':generation.name,'year':sim.year})
    return proof


def _restore(directory):
    pointer=json.loads((directory/'current.json').read_text())
    name=pointer['generation']
    if Path(name).name!=name:raise ValueError('Invalid scenario generation reference')
    generation=directory/name
    sim,tracker,_=checkpoint.load(generation/'checkpoint.mores')
    if sim.year!=pointer['year'] or tracker is None:raise ValueError('Incomplete scenario generation')
    journal=_read_journal(generation/'events.jsonl');narrative=_read_journal(generation/'narrative.jsonl')
    if [row['year'] for row in journal]!=list(range(1,sim.year+1)):
        raise ValueError('Scenario journal does not cover every completed year')
    if any(row['recorded_year']>sim.year for row in narrative):raise ValueError('Scenario narrative extends beyond its checkpoint')
    return sim,tracker,journal,narrative


def save_candidate(root,sim,tracker,journal,narrative,proof):
    world=Path(sim.cfg.terrain.world_file).resolve().relative_to(Path(root).resolve()/'worlds').as_posix()
    stamp=datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')
    ident=f'controlled-people-{stamp}-{uuid4().hex[:8]}'
    directory=Path(root)/'worlds/workshop-runs'/ident;directory.mkdir(parents=True,exist_ok=False)
    saved=copy(sim);saved.cfg=replace(sim.cfg,run=replace(sim.cfg.run,label=LABEL,years=sim.year))
    narrator=copy(tracker);narrator.cfg=saved.cfg
    (directory/'config.toml').write_text(_config_text(saved.cfg))
    _journal(directory/'events.jsonl',journal);_journal(directory/'narrative.jsonl',narrative)
    checkpoint.save(saved,directory/'checkpoint.mores',narrator=narrator)
    _write_json(directory/'snapshot.json',state.snapshot(saved))
    _write_json(directory/'scenario-evidence.json',proof)
    _write_json(directory/'status.json',{'id':ident,'label':LABEL,'world':world,'status':'complete',
        'year':sim.year,'target_year':sim.year,'start_year':0,'population':len(sim.pop.living()),
        'settlements':len(sim.st.living()),'created_at':datetime.now(timezone.utc).isoformat(),
        'controlled_scenario':True,'qualified_scenario':proof['qualified'],
        'scenario_note':proof['interpretation'],'missing_criteria':proof['missing_criteria']})
    return ident


def search(root,cfg,out_dir,*,max_seeds=8,years=100,seconds=300,start_seed=1,resume=False):
    if not (type(max_seeds) is int and 1<=max_seeds<=8 and type(years) is int and 1<=years<=100
            and isinstance(seconds,(int,float)) and 0<seconds<=300 and type(start_seed) is int and start_seed>=0):
        raise ValueError('Scenario search is bounded to 8 seeds, 100 years, and 300 active seconds')
    if cfg.terrain.generator!='worldengine' or not cfg.life.enabled or cfg.history.enabled:
        raise ValueError('Use an imported world, enabled personal lives, and disabled database writing')
    out_dir=Path(out_dir);out_dir.mkdir(parents=True,exist_ok=resume)
    with (out_dir/'search.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as error:raise ValueError('This scenario search is already running') from error
        limits={'max_seeds':max_seeds,'years':years,'seconds':seconds,'start_seed':start_seed}
        conditions=json.loads(json.dumps(cfg.describe(),default=str))
        implementation=_implementation()
        if resume:
            if json.loads((out_dir/'conditions.json').read_text())!=conditions:raise ValueError('Resume conditions differ from the saved profile')
            result=json.loads((out_dir/'attempts.json').read_text())
            if result['limits']!=limits:raise ValueError('Resume cannot reset or expand the search budget')
            if result['implementation_sha256']!=implementation:raise ValueError('Simulation source changed since this search began')
            if result.get('complete') and result.get('best_job_id'):return result
        else:
            _write_json(out_dir/'conditions.json',conditions)
            result={'controlled':True,'qualified':False,'complete':False,'best_job_id':None,'best_score':-1,
                'missing_criteria':list(CRITERIA),'attempts':[],'limits':limits,'elapsed_seconds':0.,'reserved_seconds':0.,
                'implementation_sha256':implementation}
        # An ungraceful kill may lose a batch's finish time. Charge its reserved
        # maximum on resume; stopped time is excluded and budget cannot grow.
        spent=result['elapsed_seconds']+result.get('reserved_seconds',0.)
        started=time.monotonic();elapsed=lambda:spent+time.monotonic()-started
        def record():
            result['elapsed_seconds']=elapsed();_write_json(out_dir/'attempts.json',result)
        def consider(sim,tracker,journal,narrative,proof):
            if proof['score']>result['best_score']:
                if _implementation()!=implementation:raise ValueError('Simulation source changed while searching')
                result.update(best_job_id=save_candidate(root,sim,tracker,journal,narrative,
                    {**proof,'implementation_sha256':implementation,'search_limits':limits}),
                    best_score=proof['score'],qualified=proof['qualified'],missing_criteria=proof['missing_criteria'])
        result['reserved_seconds']=0.;record()
        field=None
        try:
            for seed in range(start_seed,start_seed+max_seeds):
                if elapsed()>=seconds:break
                attempt=next((item for item in result['attempts'] if item['seed']==seed),None)
                if attempt and attempt.get('complete'):continue
                if attempt is None:
                    attempt={'seed':seed,'year':0,'complete':False};result['attempts'].append(attempt);record()
                directory=out_dir/f'seed-{seed}';directory.mkdir(exist_ok=True)
                settings=replace(cfg,run=replace(cfg.run,seed=seed,years=years))
                if (directory/'current.json').exists():
                    sim,tracker,journal,narrative=_restore(directory)
                    if _semantic_config(sim.cfg)!=_semantic_config(settings):raise ValueError('Saved attempt conditions or seed differ')
                else:
                    reservation=min(30.,seconds-elapsed());result['reserved_seconds']=reservation;record()
                    try:
                        with _alarm(reservation):
                            if field is None:field=build_field(cfg.run.seed,cfg.world,cfg.terrain)
                            sim=Simulation(settings,terrain_field=field);tracker=NarrativeTracker(settings)
                            journal=[];narrative=_narrated(tracker.initial(sim),0)
                    except BudgetPause:
                        attempt['stopped_reason']='Initialization exceeded the bounded work interval.';attempt['complete']=True
                        continue
                    finally:result['reserved_seconds']=0.;record()
                    _persist(directory,sim,tracker,journal,narrative)
                proof=_proof(journal,narrative)
                while sim.year<years and not proof['qualified'] and len(sim.pop.living()) and len(sim.pop.living())<=2000 and elapsed()<seconds:
                    reservation=min(30.,seconds-elapsed());result['reserved_seconds']=reservation;record()
                    try:
                        with _alarm(reservation):
                            through=min(years,sim.year+BATCH_YEARS)
                            while sim.year<through:
                                annual=sim.step();narrative.extend(_narrated(tracker.observe(sim,annual),sim.year))
                                journal.append(asdict(annual));life.validate(sim);ecology.validate_state(sim)
                                if sim.community is not None:community.validate(sim)
                                proof=_proof(journal,narrative)
                                if proof['qualified'] or not len(sim.pop.living()) or len(sim.pop.living())>2000:break
                    except BudgetPause:
                        sim,tracker,journal,narrative=_restore(directory)
                        proof=_proof(journal,narrative)
                        attempt['stopped_reason']='Time limit reached; the last complete saved generation was retained.'
                        break
                    finally:result['reserved_seconds']=0.;record()
                    proof=_persist(directory,sim,tracker,journal,narrative)
                    attempt.update(year=sim.year,event_counts=proof['event_counts'],missing_criteria=proof['missing_criteria']);record()
                attempt.update(year=sim.year,complete=True,population=len(sim.pop.living()),
                    settlements=len(sim.st.living()),event_counts=proof['event_counts'],missing_criteria=proof['missing_criteria'])
                consider(sim,tracker,journal,narrative,proof)
                record()
                print(json.dumps({'seed':seed,'year':sim.year,'qualified':proof['qualified'],
                    'observed':list(proof['facts']),'missing':proof['missing_criteria'],'best_job_id':result['best_job_id']}),flush=True)
                if proof['qualified']:break
            # Publishing already durable evidence consumes no simulation years.
            # A killed final reservation must not hide its saved fallback just
            # because the conservative resume budget leaves no time for steps.
            if elapsed()>=seconds or result['best_job_id'] is None:
                for attempt in result['attempts']:
                    directory=out_dir/f"seed-{attempt['seed']}"
                    if not (directory/'current.json').exists():continue
                    sim,tracker,journal,narrative=_restore(directory)
                    settings=replace(cfg,run=replace(cfg.run,seed=attempt['seed'],years=years))
                    if _semantic_config(sim.cfg)!=_semantic_config(settings):raise ValueError('Saved fallback conditions or seed differ')
                    proof=_proof(journal,narrative)
                    consider(sim,tracker,journal,narrative,proof)
                    if not attempt.get('complete'):
                        attempt.update(year=sim.year,complete=True,population=len(sim.pop.living()),
                            settlements=len(sim.st.living()),event_counts=proof['event_counts'],
                            missing_criteria=proof['missing_criteria'],
                            stopped_reason='Budget exhausted; durable evidence was published without further simulation.')
                record()
            result['complete']=True
        finally:
            result['reserved_seconds']=0.;record()
        return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=ROOT)
    parser.add_argument('--base',type=Path,default=ROOT/'config/worldengine.toml')
    parser.add_argument('--profile',type=Path,default=ROOT/'config/scenarios/controlled-personal-lives.toml')
    parser.add_argument('--out-dir',type=Path,required=True)
    parser.add_argument('--max-seeds',type=int,default=8);parser.add_argument('--years',type=int,default=100)
    parser.add_argument('--seconds',type=float,default=300.);parser.add_argument('--start-seed',type=int,default=1)
    parser.add_argument('--resume',action='store_true');parser.add_argument('--detach',action='store_true')
    args=parser.parse_args()
    if args.detach:
        args.out_dir.parent.mkdir(parents=True,exist_ok=True)
        command=[sys.executable,str(Path(__file__).resolve()),*[arg for arg in sys.argv[1:] if arg!='--detach']]
        if sys.platform=='darwin' and shutil.which('caffeinate'):command=['caffeinate','-dimsu',*command]
        log=args.out_dir.with_suffix('.log')
        with log.open('a') as stream:
            process=subprocess.Popen(command,cwd=args.root,stdin=subprocess.DEVNULL,stdout=stream,stderr=subprocess.STDOUT,start_new_session=True)
        print(json.dumps({'pid':process.pid,'log':str(log),'attempts':str(args.out_dir/'attempts.json')}));return 0
    cfg=apply_profile(config.load(args.base),tomllib.loads(args.profile.read_text()))
    result=search(args.root,cfg,args.out_dir,max_seeds=args.max_seeds,years=args.years,seconds=args.seconds,start_seed=args.start_seed,resume=args.resume)
    print(json.dumps(result,ensure_ascii=False,allow_nan=False),flush=True)
    return 0 if result['qualified'] else 2


if __name__=='__main__':raise SystemExit(main())
