"""Reconstruct saved year-zero worlds and compare all checkpoint state."""
import argparse
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mores import checkpoint, workshop_history
from mores.engine import Simulation
from mores.narrative import NarrativeTracker


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('jobs', nargs='+')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    result = []
    for job in args.jobs:
        started = time.monotonic()
        directory, status = workshop_history._job(root, job)
        assert status.get('start_year', 0) == 0
        expected, narrator, _ = checkpoint.load(directory / 'checkpoint.mores')
        sim = Simulation(expected.cfg, terrain_field=expected.field if expected.cfg.terrain.generator == 'worldengine' else None)
        tracker = NarrativeTracker(expected.cfg) if narrator else None
        if tracker: tracker.initial(sim)
        while sim.year < expected.year:
            events = sim.step()
            if tracker: tracker.observe(sim, events)
            if sim.year % 100 == 0: print(f'{job}: reconstructed year {sim.year}', flush=True)
        row = {'job': job, 'year': sim.year, 'elapsed_seconds': time.monotonic() - started}
        try:
            workshop_history.assert_equivalent(sim, tracker, expected, narrator)
            row['equivalent'] = True
        except ValueError as exc:
            row.update(equivalent=False, error=str(exc))
        result.append(row)
        args.out.write_text(json.dumps(result, indent=2) + '\n')
        print(json.dumps(row), flush=True)
    return 0 if all(row['equivalent'] for row in result) else 1


if __name__ == '__main__': raise SystemExit(main())
