"""Run a bounded world, verify regional save/resume, and save inspectable evidence."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mores import checkpoint, config, state
from mores.engine import Simulation
from mores.narrative import NarrativeTracker, narrate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True)
    parser.add_argument('--years', type=int, default=200)
    parser.add_argument('--split-at', type=int, default=100)
    parser.add_argument('--out', required=True)
    args = parser.parse_args()
    cfg = config.load(args.config)
    if not cfg.weather.enabled or not cfg.weather.regional:
        raise SystemExit('configuration must enable regional weather')
    if not 0 < args.split_at < args.years:
        raise SystemExit('split-at must be between zero and the final year')
    out = Path(args.out)
    if out.exists():
        raise SystemExit('verification destination already exists; choose a new directory')
    out.mkdir(parents=True)
    sim = Simulation(cfg)
    tracker = NarrativeTracker(cfg)
    tracker.initial(sim)
    records, sentences = [], []
    resumed = resumed_tracker = None
    for _ in range(args.years):
        events = sim.step()
        narratives = tracker.observe(sim, events)
        records.extend(events.weather)
        sentences.extend(narrate(e) for e in narratives if e.trigger == 'weather')
        if resumed is not None:
            replay = resumed.step()
            replay_narrative = resumed_tracker.observe(resumed, replay)
            if checkpoint.encode(events) != checkpoint.encode(replay):
                raise SystemExit(f'resumed events differ in year {sim.year}')
            if checkpoint.encode(narratives) != checkpoint.encode(replay_narrative):
                raise SystemExit(f'resumed narrative differs in year {sim.year}')
        if sim.year == args.split_at:
            split = out / f'year-{sim.year}.mores'
            checkpoint.save(sim, split, narrator=tracker)
            resumed, resumed_tracker, _ = checkpoint.load(split)
        if sim.year % 50 == 0:
            print(f'Year {sim.year}: {sim.pop.living().size} people; {len(records)} weather events', flush=True)
    if checkpoint.dumps(sim, narrator=tracker) != checkpoint.dumps(resumed, narrator=resumed_tracker):
        raise SystemExit('resumed final state differs from uninterrupted execution')
    snapshot = state.snapshot(resumed)
    conditions = [s['weather'] for s in snapshot['settlements']]
    if len(conditions) < 2 or len({w['water_balance_index'] for w in conditions}) < 2:
        raise SystemExit('this run did not retain multiple settlements with distinct local weather')
    if not records:
        raise SystemExit('this run produced no weather events; inspect its settings')
    for s in resumed.st.living():
        if resumed.field.sea[resumed.field.cell_of(resumed.st.x[s], resumed.st.y[s])]:
            raise SystemExit('a settlement was placed in open water')
    checkpoint.save(resumed, out / f'year-{resumed.year}.mores', narrator=resumed_tracker)
    report = {
        'model': 'regional-v1', 'year': resumed.year, 'split_at': args.split_at,
        'world_sha256': getattr(resumed.field, 'source', {}).get('sha256'),
        'population': int(resumed.pop.living().size), 'settlements': len(conditions),
        'weather_events': dict(Counter(e['type'] for e in records)),
        'affected_settlements': len({e['settlement'] for e in records}),
        'capacity_multiplier_range': [min(w['capacity_multiplier'] for w in conditions),
                                      max(w['capacity_multiplier'] for w in conditions)],
        'uninterrupted_match': True, 'all_settlements_on_land': True,
        'seasonal_samples': 4, 'units': 'relative climate indices; not physical measurements',
    }
    for name, value in [('verification.json', report), ('weather-events.json', records),
                        (f'year-{resumed.year}.json', snapshot)]:
        with (out / name).open('x') as stream:
            stream.write(json.dumps(value, indent=2, allow_nan=False) + '\n')
    summary = [f'# Regional weather — year {resumed.year}', '',
               f"{report['population']} people in {report['settlements']} settlements.",
               'Save/resume matched uninterrupted population, events, narrative and weather state.', '',
               '## Weather recorded', '']
    summary.extend(f'- {kind.replace("_", " ")}: {count}' for kind, count in report['weather_events'].items())
    summary.extend(['', '## Examples from the history', ''])
    summary.extend(f'- {sentence}' for sentence in sentences[:12])
    summary.extend(['', 'Four seasonal samples per year use relative climate indices.',
                    'Snowmelt is local; this does not model routed catchment flow or calibrated forecasts.', ''])
    (out / 'weather-summary.md').write_text('\n'.join(summary))
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
