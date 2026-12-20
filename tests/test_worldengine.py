"""Imported geography is world identity, including when its source is offline."""
import hashlib
import json
from dataclasses import replace

import numpy as np
import pytest

from mores import checkpoint, config, state, terrain
from mores.engine import Simulation
from .conftest import tiny_config


def bundle(tmp_path, **overrides):
    shape = (8, 8)
    elevation = np.arange(64, dtype=float).reshape(shape) / 10 + 1
    ocean = np.zeros(shape, dtype=bool)
    ocean[:, :2] = True
    ocean[:, -1] = True
    lakes = np.zeros(shape)
    lakes[4, 4] = 1
    rivers = np.zeros(shape)
    rivers[2:6, 3] = 2
    layers = dict(elevation=elevation, ocean=ocean, lake_map=lakes,
                  river_map=rivers, biome=np.ones(shape, dtype=np.uint16),
                  temperature=np.full(shape, .6),
                  precipitation=np.linspace(-1, 1, 64).reshape(shape),
                  humidity=np.linspace(0, 2, 64).reshape(shape))
    metadata = dict(format='mores-world', version=1, generator='worldengine',
                    revision='b' * 40, seed=17, width=8, height=8,
                    km_per_cell=10.0, sea_level=1.0, mountain_level=5.0,
                    biome_names=['ocean', 'cool temperate moist forest'],
                    units={'elevation': 'worldengine relative height',
                           'temperature': 'worldengine relative index',
                           'precipitation': 'worldengine relative index'})
    layers.update(overrides)
    path = tmp_path / 'world.npz'
    np.savez_compressed(path, metadata=np.array(json.dumps(metadata)), **layers)
    return path, hashlib.sha256(path.read_bytes()).hexdigest(), layers


def imported_cfg(tmp_path, **overrides):
    path, digest, layers = bundle(tmp_path, **overrides)
    cfg = tiny_config(3, 3)
    cfg = replace(cfg, terrain=replace(cfg.terrain, generator='worldengine',
                  world_file=str(path), world_sha256=digest))
    return cfg, path, layers


def test_import_preserves_native_layers_and_water_bodies(tmp_path):
    cfg, _, layers = imported_cfg(tmp_path)
    cfg.validate()
    field = terrain.build_field(cfg.run.seed, cfg.world, cfg.terrain)
    np.testing.assert_array_equal(field.layers['elevation'], layers['elevation'])
    assert field.sea[4, 4], 'lake cells cannot host settlements'
    assert field.kinds[2, 3] == terrain._RIVER
    assert field.source['sha256'] == cfg.terrain.world_sha256
    assert field.source['km_per_cell'] == 10
    assert any('cool temperate moist forest' in r['detail']['biomes'] for r in field.regions)
    assert sorted(c for r in field.regions for c in r['detail']['cells']) == list(range(64))


def test_signed_native_river_indices_survive_import_with_positive_only_rivers(tmp_path):
    from mores import weather

    # WorldEngine erosion accumulates signed precipitation; its renderer treats
    # only positive river_map values as rivers. Negative flow is valid raw data.
    rivers = np.zeros((8, 8))
    rivers[3, 3] = -10.050879851981728
    rivers[5, 3] = 2
    cfg, path, _ = imported_cfg(tmp_path, river_map=rivers)
    original = path.read_bytes()

    field = terrain.build_field(cfg.run.seed, cfg.world, cfg.terrain)

    np.testing.assert_array_equal(field.layers['river_map'], rivers)
    assert path.read_bytes() == original
    assert field.kinds[3, 3] != terrain._RIVER
    assert field.kinds[5, 3] == terrain._RIVER
    prepared = weather.prepare(field)
    assert not prepared['riverine'][3, 3]
    assert prepared['riverine'][5, 3]


def test_negative_lake_values_remain_invalid(tmp_path):
    lakes = np.zeros((8, 8))
    lakes[3, 3] = -0.1
    cfg, _, _ = imported_cfg(tmp_path, lake_map=lakes)
    with pytest.raises(ValueError, match='negative water values in lake_map'):
        Simulation(cfg)


def test_imported_world_is_used_even_when_weather_and_trade_are_off(tmp_path):
    cfg, _, _ = imported_cfg(tmp_path)
    sim = Simulation(cfg)
    assert sim.field is not None
    assert all(not sim.field.sea[sim.field.cell_of(sim.st.x[s], sim.st.y[s])]
               for s in sim.st.living())
    payload = state.snapshot(sim)
    assert payload['world']['terrain']['sha256'] == cfg.terrain.world_sha256
    assert all(s['geography']['biome'] == 'cool temperate moist forest'
               for s in payload['settlements'])


def test_weather_and_config_roundtrip_accept_imported_world(tmp_path):
    cfg, _, _ = imported_cfg(tmp_path)
    cfg = replace(cfg, weather=replace(cfg.weather, enabled=True))
    cfg.validate()
    assert config.from_record(cfg.describe()).describe() == cfg.describe()
    sim = Simulation(cfg)
    sim.run(3)
    assert np.isfinite(sim._capacity_mult).all()


def test_changed_bundle_is_rejected_before_starting(tmp_path):
    cfg, path, _ = imported_cfg(tmp_path)
    path.write_bytes(path.read_bytes() + b'changed')
    with pytest.raises(ValueError, match='checksum'):
        Simulation(cfg)


@pytest.mark.parametrize('bad', [np.full((8, 8), np.nan), np.zeros((3, 3)),
                                np.full((8, 8), 'bad', dtype=object)])
def test_invalid_native_layers_are_rejected(tmp_path, bad):
    cfg, _, _ = imported_cfg(tmp_path, temperature=bad)
    with pytest.raises(ValueError):
        Simulation(cfg)


def test_import_requires_pinned_bundle_identity(tmp_path):
    cfg, _, _ = imported_cfg(tmp_path)
    with pytest.raises(config.ConfigError, match='sha256'):
        replace(cfg, terrain=replace(cfg.terrain, world_sha256='')).validate()


def test_checkpoint_resumes_without_source_and_matches_uninterrupted_run(tmp_path):
    cfg, source, _ = imported_cfg(tmp_path)
    cfg = replace(cfg, weather=replace(cfg.weather, enabled=True))
    sim = Simulation(cfg)
    sim.run(7)
    saved = checkpoint.dumps(sim)
    source.unlink()
    restored, _, _ = checkpoint.loads(saved)
    for _ in range(12):
        assert checkpoint.encode(sim.step()) == checkpoint.encode(restored.step())
    assert checkpoint.encode(sim.pop) == checkpoint.encode(restored.pop)
    assert state.snapshot(sim) == state.snapshot(restored)
    changed = replace(cfg, terrain=replace(cfg.terrain, world_sha256='a' * 64))
    with pytest.raises(checkpoint.CheckpointError, match='world identity'):
        checkpoint.loads(saved, config_override=changed)


def test_bundle_paths_are_resolved_from_configuration_file(tmp_path):
    path, digest, _ = bundle(tmp_path)
    toml = tmp_path / 'run.toml'
    toml.write_text(f'''[terrain]\ngenerator = "worldengine"\nworld_file = "{path.name}"\nworld_sha256 = "{digest}"\n\n[[traits.dimensions]]\nname = "custom"\nvalues = ["a", "b"]\n''')
    cfg = config.load(toml)
    assert cfg.terrain.world_file == str(path)


def test_old_elevation_checkpoints_keep_loading_without_import_metadata():
    cfg = tiny_config(3, 3)
    cfg = replace(cfg, terrain=replace(cfg.terrain, generator='elevation'),
                  weather=replace(cfg.weather, enabled=True))
    sim = Simulation(cfg)
    del sim.field.source
    del sim.field.layers
    restored, _, _ = checkpoint.loads(checkpoint.dumps(sim))
    assert state.snapshot(restored) == state.snapshot(sim)
    assert checkpoint.encode(restored.step()) == checkpoint.encode(sim.step())


def test_configure_preserves_the_run_and_refuses_to_replace_existing_files(tmp_path):
    from mores.cli import main
    path, digest, _ = bundle(tmp_path)
    target = tmp_path / 'world-run.toml'
    argv = ['world', 'configure', '--world', str(path), '--config', 'config/mores.toml', '--out', str(target)]
    assert main(argv) == 0
    before = target.read_bytes()
    original = config.load('config/mores.toml')
    actual = config.load(target)
    assert actual.terrain.world_sha256 == digest
    assert replace(actual, terrain=original.terrain, source=original.source) == original
    assert main(argv) == 2
    assert target.read_bytes() == before


def test_generation_uses_installed_image_without_network_or_rebuild(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from mores import worldgen
    from mores.cli import main
    target = tmp_path / 'generated'
    calls = []
    def docker(argv, **kwargs):
        calls.append(argv)
        if argv[1] == 'run':
            bundle(target)
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(worldgen.subprocess, 'run', docker)
    assert main(['world', 'generate', '--out', str(target), '--seed', '17']) == 0
    assert [call[1] for call in calls] == ['image', 'run']
    assert '--network=none' in calls[-1]
    assert '--read-only' in calls[-1]


def test_worldengine_compiler_install_uses_a_signed_fixed_snapshot(tmp_path):
    """Exercise the Docker RUN shell, with apt transport replaced by a recorder."""
    from pathlib import Path
    import re
    import subprocess

    source = Path('tools/worldengine/Dockerfile').read_text()
    command = re.search(r'(?ms)^RUN (.*?)(?=^\S|\Z)', source).group(1)
    sources = tmp_path / 'debian.sources'
    sources.write_text('Types: deb\nURIs: http://deb.debian.org/debian\nSuites: bookworm\n')
    lists = tmp_path / 'lists'
    lists.mkdir()
    (lists / 'cached-index').write_text('synthetic')
    command = command.replace('/etc/apt/sources.list.d/debian.sources', str(sources))
    command = command.replace('/var/lib/apt/lists', str(lists))
    bins = tmp_path / 'bin'
    bins.mkdir()
    apt = bins / 'apt-get'
    apt.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$APT_CALLS"\n')
    apt.chmod(0o700)
    calls = tmp_path / 'apt-calls'
    result = subprocess.run(['/bin/sh', '-eu', '-c', command], text=True, capture_output=True,
                            timeout=5, env={'PATH': f'{bins}:/usr/bin:/bin', 'APT_CALLS': str(calls)})
    assert result.returncode == 0, result.stderr
    entries = [dict(line.split(': ', 1) for line in block.splitlines() if line)
               for block in sources.read_text().strip().split('\n\n')]
    assert [entry['URIs'] for entry in entries] == [
        'https://snapshot.debian.org/archive/debian/20260907T000000Z/',
        'https://snapshot.debian.org/archive/debian-security/20260907T000000Z/',
    ]
    assert [entry['Suites'] for entry in entries] == ['bookworm bookworm-updates', 'bookworm-security']
    assert all(entry['Signed-By'] == '/usr/share/keyrings/debian-archive-keyring.gpg' for entry in entries)
    assert all(entry.get('Trusted', 'no') == 'no' and entry['Check-Valid-Until'] == 'no' for entry in entries)
    assert calls.read_text().splitlines() == ['update', 'install -y --no-install-recommends g++=4:12.2.0-3']
    assert not list(lists.iterdir())
