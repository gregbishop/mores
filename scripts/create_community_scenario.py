"""Find a labeled, config-replayable cultural stress scenario without a database.

All events come from ordinary Simulation.step calls. The winning job can use the
usual Workshop keep/replay operation; this script never marks history verified.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict, replace
from datetime import datetime, timezone
import json
from pathlib import Path
import time
import tomllib
from uuid import uuid4

from mores import checkpoint, community, config, ecology, state
from mores.engine import Simulation
from mores.narrative import NarrativeTracker
from mores.terrain import build_field
from mores.worldui import _config_text, _json_default, _write_json

ROOT = Path(__file__).resolve().parents[1]


def apply_profile(cfg, profile):
    """Only declared dataclass fields are accepted; ordinary validation still runs."""
    for section, changes in profile.items():
        if not isinstance(changes, dict) or not hasattr(cfg, section):
            raise ValueError(f'Unknown scenario section: {section}')
        cfg = replace(cfg, **{section: replace(getattr(cfg, section), **changes)})
    cfg.validate()
    return cfg


def _observed(values, year):
    return [{**asdict(value), 'recorded_year': year} for value in values]


def save_candidate(root, sim, tracker, events, narrative, evidence):
    root = Path(root).resolve()
    world = Path(sim.cfg.terrain.world_file).resolve().relative_to(root / 'worlds').as_posix()
    stamp = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')
    ident = f'controlled-cultures-{stamp}-{uuid4().hex[:8]}'
    directory = root / 'worlds/workshop-runs' / ident
    directory.mkdir(parents=True, exist_ok=False)
    label = 'Controlled stress scenario — living cultures'
    sim.cfg = replace(sim.cfg, run=replace(sim.cfg.run, years=sim.year, label=label))
    tracker.cfg = sim.cfg
    (directory / 'config.toml').write_text(_config_text(sim.cfg))
    for filename, rows in (('events.jsonl', events), ('narrative.jsonl', narrative)):
        with (directory / filename).open('w') as output:
            for row in rows:
                value = row if isinstance(row, dict) else asdict(row)
                output.write(json.dumps(value, default=_json_default, ensure_ascii=False, allow_nan=False) + '\n')
    checkpoint.save(sim, directory / 'checkpoint.mores', narrator=tracker)
    _write_json(directory / 'snapshot.json', state.snapshot(sim))
    _write_json(directory / 'scenario-evidence.json', evidence)
    _write_json(directory / 'status.json', {'id': ident, 'label': label, 'world': world,
        'status': 'complete', 'year': sim.year, 'target_year': sim.year, 'start_year': 0,
        'population': int(len(sim.pop.living())), 'settlements': int(len(sim.st.living())),
        'created_at': datetime.now(timezone.utc).isoformat(),
        'controlled_scenario': True, 'scenario_note': 'Deliberately stressed input settings; every event is an ordinary simulation result.'})
    return ident


def _evidence(sim, events, proof):
    for event in events.community:
        if event['type'] == 'settlement_resettled':
            proof.setdefault('return', {'year': sim.year, **event['detail']})
            if len(event['detail'].get('claimants', [])) >= 2:
                proof.setdefault('contested_return', {'year': sim.year, **event['detail']})
        if event['type'] == 'breeding_selected':
            for change in event['detail']['changes']:
                field = 'herd_selection' if change['stock'] == 'livestock' else 'crop_selection'
                proof.setdefault(field, {'year': sim.year, 'settlement': event['settlement'],
                                         'key': event['detail']['key'], 'stock': change['stock']})
    sources = {}
    for row in sim.community['settlements'].values():
        for memory in row['memories']:
            sources.setdefault(memory['source_key'], []).append(memory)
    for key, memories in sources.items():
        if {'pride', 'grievance'} <= {memory['valence'] for memory in memories}:
            proof.setdefault('opposed_accounts', {'year': sim.year, 'source_key': key,
                'holders': [m['holder'] for m in memories], 'account_keys': [m['event_key'] for m in memories]})


def search(root, cfg, out_dir, *, max_seeds=16, years=160, seconds=600, start_seed=1, resume=False):
    if not 1 <= max_seeds <= 16 or not 1 <= years <= 160 or not 1 <= seconds <= 600:
        raise ValueError('Scenario search is bounded to 16 seeds, 160 years, and 600 seconds')
    if cfg.terrain.generator != 'worldengine' or not cfg.community.enabled:
        raise ValueError('Use an imported world and enabled community for this Workshop scenario')
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=resume)
    if resume:
        recorded = json.loads((out_dir / 'conditions.json').read_text())
        if recorded != json.loads(json.dumps(cfg.describe())):
            raise ValueError('Resume conditions differ from the saved scenario profile')
        result = json.loads((out_dir / 'attempts.json').read_text())
        if result['qualified']:
            return result
    else:
        _write_json(out_dir / 'conditions.json', cfg.describe())
        result = {'controlled': True, 'qualified': False, 'job_id': None, 'fallback_job_id': None, 'attempts': [],
                  'criterion': 'Opposed pride/grievance accounts and a real return with at least two living founding-lineage claimants.'}
    started = time.monotonic()
    spent = result.get('elapsed_seconds', 0.)
    elapsed = lambda: spent + time.monotonic() - started
    result['limits'] = {'seeds': max_seeds, 'years': years, 'seconds': seconds}
    _write_json(out_dir / 'attempts.json', result)
    field = build_field(cfg.run.seed, cfg.world, cfg.terrain)
    tried = {attempt['seed'] for attempt in result['attempts']}
    for offset in range(max_seeds):
        if start_seed + offset in tried:
            continue
        if elapsed() >= seconds:
            break
        attempt_cfg = replace(cfg, run=replace(cfg.run, seed=start_seed + offset, years=years))
        sim = Simulation(attempt_cfg, terrain_field=field)
        tracker = NarrativeTracker(attempt_cfg)
        narrative = _observed(tracker.initial(sim), sim.year)
        journal, counts, proof = [], Counter(), {}
        attempt = {'seed': attempt_cfg.run.seed, 'year': 0, 'events': {}, 'proof': proof}
        result['attempts'].append(attempt)
        for _ in range(years):
            if elapsed() >= seconds:
                break
            try:
                events = sim.step()
            except Exception as error:
                attempt.update(error=f'{type(error).__name__}: {error}', failure_year=sim.year)
                result['elapsed_seconds'] = round(elapsed(), 3)
                _write_json(out_dir / 'attempts.json', result)
                raise
            journal.append(events)
            narrative.extend(_observed(tracker.observe(sim, events), sim.year))
            community.validate(sim)
            ecology.validate_state(sim)
            counts.update(event['type'] for event in events.community)
            counts['conquests'] += len(events.conquests)
            _evidence(sim, events, proof)
            attempt.update(year=sim.year, population=int(len(sim.pop.living())),
                           settlements=int(len(sim.st.living())), events=dict(counts))
            if sim.year % 10 == 0:
                result['elapsed_seconds'] = round(elapsed(), 3)
                _write_json(out_dir / 'attempts.json', result)
            if 'contested_return' in proof and 'opposed_accounts' in proof:
                result['qualified'] = True
                result['job_id'] = save_candidate(root, sim, tracker, journal, narrative, proof)
                break
            if 'return' in proof and 'opposed_accounts' in proof and not result.get('fallback_job_id'):
                result['fallback_job_id'] = save_candidate(root, sim, tracker, journal, narrative,
                    {**proof, 'qualification': 'Actual opposed accounts and return; no competing living claimants recorded yet.'})
            if not len(sim.pop.living()) or len(sim.pop.living()) > 2000:
                attempt['stopped_reason'] = 'Extinct world or 2,000-person scenario ceiling.'
                break
        result['elapsed_seconds'] = round(elapsed(), 3)
        _write_json(out_dir / 'attempts.json', result)
        print(json.dumps({'seed': attempt['seed'], 'year': attempt['year'], 'proof': sorted(proof),
                          'population': attempt.get('population'), 'qualified': result['qualified']}), flush=True)
        if result['qualified']:
            break
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--base', type=Path, default=ROOT / 'config/worldengine.toml')
    parser.add_argument('--profile', type=Path, default=ROOT / 'config/scenarios/controlled-living-cultures.toml')
    parser.add_argument('--out-dir', type=Path, required=True)
    parser.add_argument('--max-seeds', type=int, default=16)
    parser.add_argument('--years', type=int, default=160)
    parser.add_argument('--seconds', type=int, default=600)
    parser.add_argument('--start-seed', type=int, default=1)
    parser.add_argument('--resume', action='store_true', help='Continue only untried seeds using the same saved conditions and remaining wall time')
    args = parser.parse_args()
    profile = tomllib.loads(args.profile.read_text())
    cfg = apply_profile(config.load(args.base), profile)
    result = search(args.root, cfg, args.out_dir, max_seeds=args.max_seeds, years=args.years,
                    seconds=args.seconds, start_seed=args.start_seed, resume=args.resume)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False), flush=True)
    return 0 if result['qualified'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
