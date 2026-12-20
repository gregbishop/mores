"""Save the hand-editable homecoming profile as a complete Workshop setup."""
import argparse
from dataclasses import replace
from pathlib import Path
import sys
import tomllib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mores import config
from mores.worldui import _config_text
from scripts.create_community_scenario import apply_profile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seed', type=int, default=8)
    parser.add_argument('--years', type=int, default=100)
    parser.add_argument('--name', default='Trying to get home')
    parser.add_argument('--profile', type=Path, default=Path('config/scenarios/homecoming-goals.toml'))
    parser.add_argument('--out', type=Path, default=Path('config/worlds/homecoming.toml'))
    args = parser.parse_args()
    if not 1 <= args.years <= 200:
        parser.error('Use 1–200 years')
    if args.out.exists():
        parser.error('The setup already exists; edit it or choose a new output path')
    cfg = apply_profile(config.load('config/worldengine.toml'), tomllib.loads(args.profile.read_text()))
    cfg = replace(cfg, run=replace(cfg.run, seed=args.seed, years=args.years, label=args.name))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(_config_text(cfg))
    print('Saved homecoming setup. Use the editable Autopilot specification to run and verify it.')


if __name__ == '__main__':
    main()
