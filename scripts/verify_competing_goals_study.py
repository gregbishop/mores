"""Bounded paired simulation study; native Python simulation, no model calls.

Each seed's homecoming-only and competing-goal runs are saved separately. Resume only an
identical study. Outcomes arise from Simulation.step; no events are injected.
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
import tomllib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mores import checkpoint, config, ecology, life
from mores.autopilot_stories import _select
from mores.causality import public_event
from mores.competing_goals import preference_effects
from mores.engine import Simulation
from mores.narrative import NarrativeTracker
from mores.place_names import PlaceNames
from mores.worldui import _config_text, _json_default
from scripts.create_community_scenario import apply_profile
from scripts.verify_life_evidence import annual_ledger, construction_ledger


def write(path, value):
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, indent=2, default=_json_default, allow_nan=False) + '\n')
    temporary.replace(path)


def evidence(events):
    keys = {e['detail']['key']: (i, e) for i,e in enumerate(events) if e.get('detail', {}).get('key')}
    assert len(keys) == sum(bool(e.get('detail', {}).get('key')) for e in events)
    for i, event in enumerate(events):
        if event.get('detail', {}).get('homecoming_model') != 'homecoming-v1':
            continue
        for link in event['detail']['links']:
            assert link['source_key'] in keys, 'Missing homecoming source'
            j, source = keys[link['source_key']]
            assert j < i and source['year'] <= event['year'], 'Homecoming source is not earlier'
    choices = [e for e in events if e['type'] == 'homecoming_decision']
    ends = [e for e in events if e['type'] == 'homecoming_ended']
    comparisons = []
    for event in choices:
        detail = event['detail']
        effects = preference_effects(detail.get('tradeoff', {}), party_size=len(detail.get('agents', [])))
        if effects is not None:
            comparisons.append({'event_key': detail['key'], 'year': event['year'], **effects})
    return {'choices': dict(Counter(e['detail']['choice'] for e in choices)),
        'changed_choices': sum(e['detail']['changed'] for e in choices),
        'priority_changed_choices': sum(e['detail'].get('tradeoff', {}).get('changed', False) for e in choices),
        'priority_effects': {'eligible_comparisons': len(comparisons),
            'food_changed': sum(row['food_changed'] for row in comparisons),
            'children_changed': sum(row['children_changed'] is True for row in comparisons),
            'comparisons': comparisons},
        'reasons': dict(Counter(e['detail']['reason'] for e in choices)),
        'hunger_episodes': sum(e['type'] == 'household_hunger' for e in events),
        'starvation_deaths': sum(len(e['detail'].get('agents', [])) for e in events if e['type'] == 'starvation_deaths'),
        'outcomes': dict(Counter(e['detail']['status'] for e in ends)),
        'returns': sum(len(e['detail'].get('agents', [])) for e in events if e['type'] == 'household_returned'),
        'goals_started': sum(e['type'] == 'homecoming_started' for e in events),
        'source_links_verified': True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', type=Path, default=Path('config/worldengine.toml'))
    parser.add_argument('--profile', type=Path, default=Path('config/scenarios/competing-goals.toml'))
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--seeds', default='7,8,9')
    parser.add_argument('--years', type=int, default=100)
    parser.add_argument('--max-seconds', type=int, default=180)
    parser.add_argument('--resume', action='store_true')
    args = parser.parse_args()
    seeds = list(dict.fromkeys(map(int, args.seeds.split(','))))
    if not 1 <= len(seeds) <= 8 or not 1 <= args.years <= 200 or not 1 <= args.max_seconds <= 600:
        raise SystemExit('Use 1–8 seeds, 1–200 years and a 1–600 second budget')
    args.out.mkdir(parents=True, exist_ok=True)
    root = Path(__file__).resolve().parents[1]
    source = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((root/'mores').glob('*.py'))}
    contract = {'seeds': seeds, 'years': args.years, 'base_sha256': hashlib.sha256(args.base.read_bytes()).hexdigest(),
                'profile_sha256': hashlib.sha256(args.profile.read_bytes()).hexdigest(), 'implementation': source}
    contract_path = args.out/'contract.json'
    if contract_path.exists():
        if not args.resume or json.loads(contract_path.read_text()) != contract:
            raise SystemExit('Existing study: resume only the identical inputs and implementation')
    else:
        write(contract_path, contract)
        (args.out/'profile.toml').write_bytes(args.profile.read_bytes())
    base = apply_profile(config.load(args.base), tomllib.loads(args.profile.read_text()))
    started = time.monotonic()
    results = []
    for seed in seeds:
        for enabled in (False, True):
            label = f'seed-{seed}-' + ('competing' if enabled else 'homecoming')
            directory = args.out/label; directory.mkdir(exist_ok=True)
            cfg = replace(base, run=replace(base.run, seed=seed, years=args.years, label=label),
                life=replace(base.life, homecoming_enabled=True, competing_goals_enabled=enabled))
            saved, journal = directory/'checkpoint.mores', directory/'narrative.json'
            if (directory/'state.json').exists():
                bundle = json.loads((directory/'state.json').read_text())
                sim, tracker, _ = checkpoint.loads(bytes.fromhex(bundle['checkpoint']))
                events = bundle['events']
            else:
                sim, tracker = Simulation(cfg), NarrativeTracker(cfg)
                events = [asdict(e) for e in tracker.initial(sim)]
                (directory/'config.toml').write_text(_config_text(cfg))
            def save():
                # One checkpoint bundle avoids a partially replaced checkpoint/journal pair.
                write(directory/'state.json', {'checkpoint': checkpoint.dumps(sim, narrator=tracker).hex(), 'events': events})
                checkpoint.save(sim, saved, narrator=tracker)
                write(journal, events)
                write(args.out/'progress.json', {'case': label, 'year': sim.year, 'target': args.years,
                    'elapsed_seconds': round(time.monotonic()-started, 2)})
            for _ in range(sim.year, args.years):
                if time.monotonic()-started >= args.max_seconds:
                    save(); raise SystemExit('Study paused at its time budget; resume the saved cases')
                before = ecology.payload(sim)
                works = deepcopy(sim.life['construction'])
                events.extend(asdict(e) for e in tracker.observe(sim, sim.step()))
                life.validate(sim)
                annual_ledger(before, ecology.payload(sim))
                construction_ledger(works, sim.life['construction'])
                if sim.year % 10 == 0:
                    save()
            save()
            proof = evidence(events)
            proof.update(seed=seed, competing_enabled=enabled, year=sim.year,
                         population=int(sim.pop.living().size), annual_balances_verified=True)
            restored, narrator, _ = checkpoint.load(saved)
            assert checkpoint.encode(sim.step()) == checkpoint.encode(restored.step()), 'Resume changed next year'
            proof['resume_verified'] = True
            write(directory/'proof.json', proof); results.append(proof)
            print(json.dumps({'case':label, **proof}), flush=True)
            public = [{**e, 'run_id':0, 'event_id':i+1, 'principals':[], 'causes':{}} for i,e in enumerate(events)]
            selected, _, _ = _select(0, public, 5, 100, None)
            names = PlaceNames(seed)
            lines = ['# Competing household goals study', '', 'Controlled simulation conditions. These are local study events; publication requires the normal Keep verification.', '']
            for story in selected:
                if 'homecoming' not in story: continue
                lines += [f"## Goal: {story['homecoming']['status']}", '']
                lines += ['- '+names.project(public_event(event), event['year'])['text'] for event in story['events']]
                lines += ['']
            (directory/'stories.md').write_text('\n'.join(lines)+'\n')
    write(args.out/'proof.json', {'controlled': True, 'paired_runs': results,
        'elapsed_seconds': time.monotonic()-started,
        'interpretation': 'Paired seeds compare complete histories. Priority-changed choices compare the homecoming timer before any funded-work release check in the same observed conditions; later histories may diverge. Food estimates are not forecasts.'})


if __name__ == '__main__':
    main()
