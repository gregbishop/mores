"""Compare a real imported-world checkpoint with uninterrupted simulation."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mores import checkpoint, state
from mores.engine import Simulation


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--checkpoint', required=True)
    parser.add_argument('--out', required=True)
    args = parser.parse_args()
    restored, _, _ = checkpoint.load(args.checkpoint)
    if restored.cfg.terrain.generator != 'worldengine':
        raise SystemExit('verification requires a WorldEngine checkpoint')
    original = Simulation(restored.cfg)
    original.run(restored.year)
    for component in ('pop', 'st', 'variants', 'field'):
        if checkpoint.encode(getattr(original, component)) != checkpoint.encode(getattr(restored, component)):
            raise SystemExit(f'continuation differs from uninterrupted execution: {component}')
    if original.rng.bit_generator.state != restored.rng.bit_generator.state:
        raise SystemExit('continuation has a different random stream')
    if state.snapshot(original) != state.snapshot(restored):
        raise SystemExit('continuation has a different world snapshot')
    for sid in restored.st.living():
        if restored.field.sea[restored.field.cell_of(restored.st.x[sid], restored.st.y[sid])]:
            raise SystemExit('a settlement was placed in open water')
    report = dict(
        world_sha256=restored.field.source['sha256'], year=restored.year,
        population=int(restored.pop.living().size), settlements=int(restored.st.living().size),
        grid=list(restored.field.sea.shape), layers=len(restored.field.layers),
        regions=len(restored.field.regions),
        uninterrupted_match=True, all_settlements_on_land=True,
    )
    target = Path(args.out)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open('x') as stream:
        stream.write(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
