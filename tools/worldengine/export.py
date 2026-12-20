"""Runs only inside the pinned generator image; output is portable numeric data."""
import argparse
import hashlib
import json
from pathlib import Path
import random
import time

import numpy as np
from worldengine.plates import world_gen
from worldengine.version import __version__

REVISION = 'b2adbb674afb381232097f126e548a8c133e4633'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--seed', type=int, required=True)
    parser.add_argument('--width', type=int, required=True)
    parser.add_argument('--height', type=int, required=True)
    parser.add_argument('--plates', type=int, required=True)
    parser.add_argument('--km-per-cell', type=float, required=True)
    args = parser.parse_args()
    np.random.seed(args.seed)
    random.seed(args.seed)
    started = time.monotonic()
    print(f'Generating {args.width}x{args.height} terrain from seed {args.seed}', flush=True)
    world = world_gen('world', args.width, args.height, args.seed,
                      num_plates=args.plates, verbose=True)
    native = world.protobuf_serialize()
    with Path('world.world').open('xb') as stream:
        stream.write(native)
    arrays = {}
    layer_metadata = {}
    for name, layer in world.layers.items():
        if name != 'biome':
            arrays[name] = np.asarray(layer.data)
        layer_metadata[name] = {
            key: getattr(layer, key) for key in ('thresholds', 'quantiles') if hasattr(layer, key)
        }
    names = sorted(str(n) for n in np.unique(world.layers['biome'].data))
    lookup = {name: i for i, name in enumerate(names)}
    arrays['biome'] = np.vectorize(lambda n: lookup[str(n)], otypes=[np.uint16])(world.layers['biome'].data)
    metadata = dict(
        format='mores-world', version=1, generator='worldengine',
        generator_version=__version__, revision=REVISION, seed=args.seed,
        width=args.width, height=args.height, plates=args.plates,
        km_per_cell=args.km_per_cell, biome_names=names,
        sea_level=world.sea_level(), mountain_level=world.start_mountain_th(),
        source_world_sha256=hashlib.sha256(native).hexdigest(),
        water_thresholds=world.layers['watermap'].thresholds if 'watermap' in world.layers else {},
        layer_metadata=layer_metadata,
        units=dict(elevation='worldengine relative height', temperature='worldengine relative index',
                   precipitation='worldengine relative index', humidity='worldengine relative index',
                   km_per_cell='user-defined cartesian map scale; not a geodetic projection'),
    )
    encode = lambda value: value.item() if isinstance(value, np.generic) else value
    serialized = json.dumps(metadata, sort_keys=True, allow_nan=False, default=encode)
    with Path('world.npz').open('xb') as stream:
        np.savez_compressed(stream, metadata=np.array(serialized), **arrays)
    digest = hashlib.sha256(Path('world.npz').read_bytes()).hexdigest()
    with Path('manifest.json').open('x') as stream:
        stream.write(json.dumps({**json.loads(serialized), 'sha256': digest}, indent=2) + '\n')
    print(f'Saved native world and {len(arrays)} numeric layers in {time.monotonic()-started:.1f}s; sha256 {digest}')


if __name__ == '__main__':
    main()
