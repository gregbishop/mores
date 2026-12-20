"""Saved WorldEngine geography; simulation imports need only NumPy.

WorldEngine and its native plate simulator live in the one-shot container.
Bundles contain numeric arrays and JSON metadata, never Python objects.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import zipfile

import numpy as np

REVISION = "b2adbb674afb381232097f126e548a8c133e4633"
IMAGE = "mores-worldengine:" + REVISION[:12]
ROOT = Path(__file__).resolve().parents[1]
REQUIRED = {"elevation", "ocean", "biome", "temperature", "precipitation", "humidity"}
OPTIONAL = {"plates", "sea_depth", "watermap", "river_map", "lake_map", "permeability", "irrigation", "icecap"}
MAX_BYTES = 256 * 1024 * 1024
MAX_CELLS = 1024 * 1024


class WorldError(ValueError):
    pass


def read_bundle(path, expected_sha256=None):
    path = Path(path)
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise WorldError("world bundle exceeds the size limit")
        digest = hashlib.sha256(data).hexdigest()
        if expected_sha256 is not None and digest != expected_sha256:
            raise WorldError("world bundle checksum differs from the configured world identity")
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(entry.file_size for entry in archive.infolist()) > MAX_BYTES:
                raise WorldError("world bundle exceeds the expanded size limit")
        with np.load(io.BytesIO(data), allow_pickle=False) as archive:
            if not REQUIRED <= set(archive.files) or set(archive.files) - REQUIRED - OPTIONAL - {"metadata"}:
                raise WorldError("world bundle has missing or unknown layers")
            raw_metadata = archive["metadata"]
            if raw_metadata.shape != () or raw_metadata.dtype.kind not in "US" or raw_metadata.nbytes > 1024 * 1024:
                raise WorldError("invalid world metadata")
            metadata = json.loads(str(raw_metadata.item()))
            arrays = {name: archive[name].copy() for name in archive.files if name != "metadata"}
        validate_layers(metadata, arrays)
        return {**metadata, "sha256": digest}, arrays
    except WorldError:
        raise
    except (OSError, ValueError, TypeError, KeyError, zipfile.BadZipFile, EOFError) as exc:
        raise WorldError(f"cannot read world bundle: {exc}") from None


def validate_layers(metadata, arrays):
    if not isinstance(metadata, dict) or metadata.get("format") != "mores-world" or metadata.get("version") != 1:
        raise WorldError("unsupported world bundle format")
    if metadata.get("generator") != "worldengine" or not re.fullmatch(r"[0-9a-f]{40}", str(metadata.get("revision", ""))):
        raise WorldError("world bundle must identify its pinned generator")
    width, height = metadata.get("width"), metadata.get("height")
    if type(width) is not int or type(height) is not int or min(width, height) < 2 or width * height > MAX_CELLS:
        raise WorldError("invalid world dimensions")
    if not REQUIRED <= set(arrays):
        raise WorldError("world bundle is missing required layers")
    for name, values in arrays.items():
        if not isinstance(values, np.ndarray) or values.shape != (height, width) or values.dtype.kind not in "biuf" or not np.isfinite(values).all():
            raise WorldError(f"invalid world layer: {name}")
    if arrays["ocean"].dtype.kind != "b":
        raise WorldError("ocean must be a boolean mask")
    names = metadata.get("biome_names")
    biomes = arrays["biome"]
    if not isinstance(names, list) or not names or not all(isinstance(n, str) and n for n in names):
        raise WorldError("invalid biome names")
    if biomes.dtype.kind not in "iu" or biomes.min() < 0 or biomes.max() >= len(names):
        raise WorldError("invalid biome indices")
    for name in ("km_per_cell", "sea_level", "mountain_level"):
        value = metadata.get(name)
        if type(value) not in (int, float) or not math.isfinite(value):
            raise WorldError(f"invalid world metadata: {name}")
    if metadata["km_per_cell"] <= 0:
        raise WorldError("km_per_cell must be positive")
    # Pinned WorldEngine erosion.py:rivermap_update accumulates precipitation
    # indices in [-1, 1], so river_map can be negative. Preserve its signed raw
    # values; draw.py and our terrain/weather adapters classify rivers with > 0.
    if "lake_map" in arrays and (arrays["lake_map"] < 0).any():
        raise WorldError("negative water values in lake_map")
    if (arrays["ocean"] | (arrays.get("lake_map", 0) > 0)).all():
        raise WorldError("world must contain habitable land")


def _normalized(values, mask=None):
    sample = values if mask is None else values[mask]
    low, high = float(sample.min()), float(sample.max())
    if high == low:
        return np.full(values.shape, .5)
    return np.clip((values - low) / (high - low), 0, 1)


def load_field(path, digest, world):
    from . import terrain

    metadata, arrays = read_bundle(path, digest)
    sea = arrays["ocean"] | (arrays.get("lake_map", 0) > 0)
    land = ~sea
    elevation = _normalized(arrays["elevation"])
    moisture = _normalized(arrays["humidity"], land)
    kinds = np.full(sea.shape, terrain._PLAIN, dtype=np.int16)
    for code, name in enumerate(metadata["biome_names"]):
        if "forest" in name:
            kinds[arrays["biome"] == code] = terrain._FOREST
        elif "wetland" in name or "marsh" in name or "swamp" in name:
            kinds[arrays["biome"] == code] = terrain._MARSH
    kinds[arrays["elevation"] >= metadata["mountain_level"]] = terrain._UPLANDS
    padded = np.pad(sea, 1, constant_values=False)
    h, w = sea.shape
    coast = np.zeros_like(sea)
    for dy in range(3):
        for dx in range(3):
            coast |= padded[dy:dy+h, dx:dx+w]
    kinds[land & coast] = terrain._COAST
    rivers = arrays.get("river_map", np.zeros_like(elevation)) > 0
    if not rivers.any() and "watermap" in arrays:
        threshold = metadata.get("water_thresholds", {}).get("river")
        if threshold is not None:
            rivers = arrays["watermap"] > threshold
    kinds[land & rivers] = terrain._RIVER
    kinds[sea] = terrain._SEA
    raw = arrays["elevation"]
    span = float(raw.max() - raw.min())
    sea_level = (metadata["sea_level"] - float(raw.min())) / span if span else .5
    field = terrain.field_from_kinds(world, elevation, moisture, sea_level, sea, kinds)
    field.source, field.layers = metadata, arrays
    for region in field.regions:
        detail = region["detail"]
        cells = np.array(detail["cells"], dtype=int)
        cells = cells[land.ravel()[cells]]
        detail.update({
            "world_sha256": digest,
            "generator": "worldengine",
            "km_per_cell": metadata["km_per_cell"],
            "biomes": [metadata["biome_names"][int(i)] for i in np.unique(arrays["biome"].ravel()[cells])],
            "mean_temperature_index": float(arrays["temperature"].ravel()[cells].mean()),
            "mean_precipitation_index": float(arrays["precipitation"].ravel()[cells].mean()),
        })
    return field


def validate_embedded(field, cfg):
    from .terrain import ElevationField
    if type(field) is not ElevationField or field.world != cfg.world or getattr(field, "source", {}).get("sha256") != cfg.terrain.world_sha256:
        raise WorldError("checkpoint terrain does not match its world identity")
    validate_layers(field.source, field.layers)
    shape = field.layers["elevation"].shape
    for name in ("elevation", "moisture", "sea", "kinds", "labels"):
        values = getattr(field, name, None)
        if not isinstance(values, np.ndarray) or values.shape != shape or values.dtype.kind not in "biuf" or not np.isfinite(values).all():
            raise WorldError(f"invalid embedded terrain: {name}")
    if field.sea.dtype.kind != "b" or field.labels.dtype.kind not in "iu" or field.kinds.dtype.kind not in "iu":
        raise WorldError("invalid embedded terrain masks")


def geography(field, x, y):
    r, c = field.cell_of(x, y)
    layers = field.layers
    return {
        "world_sha256": field.source["sha256"],
        "region_id": int(field.labels[r, c]),
        "biome": field.source["biome_names"][int(layers["biome"][r, c])],
        "elevation_index": float(layers["elevation"][r, c]),
        "temperature_index": float(layers["temperature"][r, c]),
        "precipitation_index": float(layers["precipitation"][r, c]),
        "moisture": float(field.moisture[r, c]),
    }


def _inspect(args):
    metadata, arrays = read_bundle(args.world)
    result = {**metadata, "land_cells": int((~(arrays["ocean"] | (arrays.get("lake_map", 0) > 0))).sum()),
              "layers": {k: {"shape": list(v.shape), "min": float(v.min()), "max": float(v.max())}
                         for k, v in arrays.items()}}
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0


def _configure(args):
    """Copy an existing hand-editable TOML, changing only its terrain source."""
    from . import config
    metadata, _ = read_bundle(args.world)
    original = config.load(args.config)
    target = Path(args.out).resolve()
    if target.exists():
        raise WorldError("configuration destination already exists")
    target.parent.mkdir(parents=True, exist_ok=True)
    path = Path(args.world).resolve()
    section = ("[terrain]\n"
               'generator = "worldengine"\n'
               f'world_file = {json.dumps(os.path.relpath(path, target.parent))}\n'
               f'world_sha256 = "{metadata["sha256"]}"\n')
    body = Path(args.config).read_text()
    pattern = r"(?ms)^\[terrain\][^\n]*\n.*?(?=^\[|\Z)"
    body = re.sub(pattern, lambda _: section + "\n", body) if re.search(pattern, body) else body + "\n" + section
    # Exact output validated before publication, without rewriting another file.
    with target.open("x") as stream:
        stream.write(body)
    try:
        configured = config.load(target)
        if configured.traits != original.traits:
            raise WorldError("world configuration changed the trait schema")
    except Exception:
        target.unlink()
        raise
    print(f"WorldEngine config saved: {target}")
    return 0


def _generate(args):
    out = Path(args.out).resolve()
    if out.exists() and any(out.iterdir()):
        raise WorldError("generation destination must be new or empty")
    if min(args.width, args.height) < 32 or args.width * args.height > MAX_CELLS:
        raise WorldError("generation dimensions must be at least 32 and at most 1048576 cells")
    if not 1 <= args.plates <= min(args.width * args.height, 100) or not 0 <= args.seed < 2**32:
        raise WorldError("invalid plate count or seed")
    if not math.isfinite(args.km_per_cell) or args.km_per_cell <= 0:
        raise WorldError("km_per_cell must be positive and finite")
    installed = subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, text=True)
    if installed.returncode:
        raise WorldError("generator image unavailable; run 'mores world build' first")
    out.mkdir(parents=True, exist_ok=True)
    subprocess.run([
        "docker", "run", "--rm", "--network=none", "--read-only",
        "--cap-drop=ALL", "--security-opt=no-new-privileges", "--cpus=2", "--memory=2g",
        "--user", f"{os.getuid()}:{os.getgid()}", "--tmpfs", "/tmp:rw,nosuid,nodev,size=64m",
        "--mount", f"type=bind,src={out},dst=/output", IMAGE,
        "--seed", str(args.seed), "--width", str(args.width), "--height", str(args.height),
        "--plates", str(args.plates), "--km-per-cell", str(args.km_per_cell),
    ], check=True)
    metadata, _ = read_bundle(out / "world.npz")
    print(f"Verified world bundle: {out / 'world.npz'} ({metadata['sha256']})")
    return 0


def _build(args):
    subprocess.run(["docker", "build", "--tag", IMAGE, str(ROOT / "tools/worldengine")], check=True)
    return 0


def _command(args):
    try:
        return args.world_action(args)
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        print(f"world error: {exc}", file=sys.stderr)
        return 2


def add_commands(sub):
    world = sub.add_parser("world", help="generate, inspect and configure saved WorldEngine geography")
    commands = world.add_subparsers(dest="world_command", required=True)
    build = commands.add_parser("build", help="build the pinned local generator image (downloads build dependencies)")
    build.set_defaults(func=_command, world_action=_build)
    generate = commands.add_parser("generate", help="generate a world in an isolated local container")
    generate.add_argument("--out", required=True)
    generate.add_argument("--seed", type=int, required=True)
    generate.add_argument("--width", type=int, default=128)
    generate.add_argument("--height", type=int, default=128)
    generate.add_argument("--plates", type=int, default=10)
    generate.add_argument("--km-per-cell", type=float, default=10)
    generate.set_defaults(func=_command, world_action=_generate)
    inspect = commands.add_parser("inspect", help="validate a saved bundle and describe its layers")
    inspect.add_argument("world")
    inspect.set_defaults(func=_command, world_action=_inspect)
    configure = commands.add_parser("configure", help="copy a run configuration with pinned imported terrain")
    configure.add_argument("--world", required=True)
    configure.add_argument("--config", required=True)
    configure.add_argument("--out", required=True)
    configure.set_defaults(func=_command, world_action=_configure)
