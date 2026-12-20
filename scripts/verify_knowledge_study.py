"""Run and verify an offline knowledge study without database or model calls.

Artifacts are an explicit unpublished study. Resume its saved checkpoint with
--resume after interruption; canonical events beyond that checkpoint are discarded.
"""
import argparse
from collections import Counter
from copy import deepcopy
from dataclasses import asdict, replace
import hashlib
import json
from pathlib import Path
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from mores import checkpoint, config, ecology, life
from mores.engine import Simulation
from mores.narrative import NarrativeTracker
from mores.place_names import PlaceNames
from mores.workshop_life import project_life
from mores.worldui import _json_default
from scripts.verify_life_evidence import annual_ledger, construction_ledger, validate_lives, event_evidence


def write(path,value):
    temporary=path.with_suffix(path.suffix+'.tmp')
    temporary.write_text(json.dumps(value,indent=2,default=_json_default,allow_nan=False)+'\n')
    temporary.replace(path)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',type=Path,required=True)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--years',type=int,default=200)
    parser.add_argument('--resume',action='store_true')
    args=parser.parse_args();args.out.mkdir(parents=True,exist_ok=True)
    if args.years<1:raise SystemExit('Years must be positive')
    saved=args.out/'checkpoint.mores';journal=args.out/'narrative.jsonl'
    if saved.exists() and not args.resume:raise SystemExit('Existing study: use --resume or a fresh output directory')
    started=time.monotonic()
    if args.resume:
        sim,tracker,_=checkpoint.loads(saved.read_bytes())
        events=[json.loads(line) for line in journal.read_text().splitlines() if line]
        events=[e for e in events if e['recorded_year']<=sim.year]
    else:
        cfg=config.load(args.config);cfg=replace(cfg,life=replace(cfg.life,knowledge_enabled=True))
        cfg.validate();sim=Simulation(cfg);tracker=NarrativeTracker(cfg)
        events=[{**asdict(e),'recorded_year':0} for e in tracker.initial(sim)]
    def save():
        temporary=saved.with_suffix('.tmp');temporary.write_bytes(checkpoint.dumps(sim,narrator=tracker));temporary.replace(saved)
        journal.write_text(''.join(json.dumps(e,default=_json_default)+'\n' for e in events))
        write(args.out/'progress.json',{'year':sim.year,'target':args.years,'events':len(events),'published':False})
        write(args.out/f'census-{sim.year}.json',life.payload(sim))
    save()
    for _ in range(sim.year,args.years):
        before=ecology.payload(sim);work=deepcopy(sim.life['construction'])
        events.extend({**asdict(e),'recorded_year':sim.year} for e in tracker.observe(sim,sim.step()))
        validate_lives(sim);annual_ledger(before,ecology.payload(sim));construction_ledger(work,sim.life['construction'])
        if sim.year%25==0:
            save();print(json.dumps({'year':sim.year,'events':len(events),'elapsed_seconds':round(time.monotonic()-started,2)}),flush=True)
    save()
    public=[{**event,'run_id':0,'event_id':i+1} for i,event in enumerate(events)]
    evidence=event_evidence(public,0)
    from scripts.verify_knowledge_evidence import verify
    knowledge_proof=verify(public)
    keys={e['detail']['key']:e for e in public if e.get('detail',{}).get('key')}
    knowledge_events=[e for e in public if e.get('detail',{}).get('knowledge_model')=='knowledge-v1']
    for e in knowledge_events:
        for link in e['detail'].get('links',[]):
            source=keys[link['source_key']]
            assert source['event_id']<e['event_id'] and source['year']<=e['year']
        if e['type']!='private_knowledge':
            source=keys[e['detail']['links'][0]['source_key']]
            assert source['year']<e['year'],'Report crossed two people in one year'
    named=PlaceNames(sim.cfg.run.seed)
    # run_id=0 is explicitly an offline study identity, not a database citation.
    reader=project_life(life.payload(sim),public,named,0,sim.year)
    write(args.out/'reader.json',reader)
    lines=['# Unpublished knowledge study','','These events are local simulation evidence, not a kept database world.','']
    from mores.causality import public_event
    interesting=[e for e in knowledge_events if e['type']=='knowledge_revealed' and e['detail']['changed']]
    for e in interesting[:12]:lines.append('- '+named.project(public_event(e),e['year'])['text'])
    (args.out/'examples.md').write_text('\n'.join(lines)+'\n')
    result={'published':False,'year':sim.year,'population':int(sim.pop.living().size),
        'event_counts':dict(Counter(e['type'] for e in public)),
        'wrong_accusations':sum(e['type']=='personal_accusation' and e['detail']['misidentified'] for e in knowledge_events),
        'corrected_identities':len(interesting),
        'elections_changed_by_information':sum(e['detail'].get('knowledge_changed_result',False) for e in public),
        'ballots_changed_by_information':sum(e['detail'].get('knowledge_ballots_changed',0) for e in public),
        'occupation_choices_changed_by_information':sum(e['type']=='loyalty_choice' and e['detail'].get('decision')=='occupation'
            and 'knowledge' in e['detail'] and e['detail']['knowledge']['ordinary']!=e['detail']['chosen'] for e in public),
        'checkpoint_sha256':hashlib.sha256(saved.read_bytes()).hexdigest(),'event_evidence':evidence,'knowledge_evidence':knowledge_proof,
        'elapsed_seconds':time.monotonic()-started}
    write(args.out/'proof.json',result);print(json.dumps(result,default=_json_default),flush=True)


if __name__=='__main__':main()
