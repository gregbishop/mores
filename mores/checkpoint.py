"""Versioned compressed JSON checkpoints. No pickle, imports or executable payloads."""
from __future__ import annotations

import base64
import dataclasses
import gzip
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile

import numpy as np

from . import config, ecology, engine, narrative, terrain
from .variants import VariantRegistry

VERSION = 1
MAX_BYTES = 1024 * 1024 * 1024


class CheckpointError(ValueError):
    pass


_CLASSES = {
    cls.__name__: cls
    for module in (config, ecology, engine, narrative, terrain)
    for cls in vars(module).values()
    if isinstance(cls, type) and dataclasses.is_dataclass(cls) and cls.__module__ == module.__name__
}
_CLASSES["VariantRegistry"] = VariantRegistry


def encode(value):
    if isinstance(value, np.ndarray):
        if value.dtype.kind not in "biuf":
            raise CheckpointError("unsupported array dtype")
        return {"type": "array", "dtype": value.dtype.str, "shape": list(value.shape),
                "data": base64.b64encode(value.tobytes()).decode("ascii")}
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, np.random.Generator):
        if type(value.bit_generator) is not np.random.PCG64:
            raise CheckpointError("only the declared PCG64 random stream is supported")
        return {"type": "rng", "state": encode(value.bit_generator.state)}
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, dict):
        return {"type": "dict", "items": [[encode(k), encode(v)] for k, v in value.items()]}
    if isinstance(value, (list, tuple, set)):
        items = sorted(value, key=repr) if isinstance(value, set) else value
        return {"type": type(value).__name__, "items": [encode(v) for v in items]}
    if type(value) in _CLASSES.values():
        return {"type": "object", "class": type(value).__name__, "values": encode(vars(value))}
    raise CheckpointError(f"unsupported checkpoint value: {type(value).__name__}")


def decode(value):
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if not isinstance(value, dict):
        raise CheckpointError("invalid checkpoint value")
    kind = value.get("type")
    if kind == "array":
        dtype = np.dtype(value["dtype"])
        shape = value["shape"]
        if dtype.kind not in "biuf" or not isinstance(shape, list) or len(shape) > 4:
            raise CheckpointError("invalid array dtype or shape")
        if any(type(n) is not int or n < 0 for n in shape) or math.prod(shape) * dtype.itemsize > MAX_BYTES:
            raise CheckpointError("checkpoint array is too large")
        data = base64.b64decode(value["data"], validate=True)
        if len(data) != math.prod(shape) * dtype.itemsize:
            raise CheckpointError("array byte count does not match shape")
        return np.frombuffer(data, dtype=dtype).reshape(shape).copy()
    if kind == "dict":
        return {decode(k): decode(v) for k, v in value["items"]}
    if kind in {"list", "tuple", "set"}:
        return {"list": list, "tuple": tuple, "set": set}[kind](decode(v) for v in value["items"])
    if kind == "rng":
        rng = np.random.default_rng()
        rng.bit_generator.state = decode(value["state"])
        return rng
    if kind == "object" and value.get("class") in _CLASSES:
        attributes = decode(value["values"])
        if not isinstance(attributes, dict) or any(not isinstance(k, str) or k.startswith("__") for k in attributes):
            raise CheckpointError("invalid object fields")
        obj = object.__new__(_CLASSES[value["class"]])
        for name, item in attributes.items():
            object.__setattr__(obj, name, item)
        if type(obj) is engine.YearEvents:
            for name in ("routes", "disease", "ecology", "subsistence", "biota", "community", "life"):
                if not hasattr(obj, name):
                    object.__setattr__(obj, name, [])
        if type(obj) is ecology.EcologyState:
            for name in ('society', 'biodiversity'):
                if name not in attributes:
                    object.__setattr__(obj, name, None)
        return obj
    raise CheckpointError("unknown checkpoint type")


def dumps(sim, *, narrator=None, run_id=None) -> bytes:
    state = {key: value for key, value in vars(sim).items() if key not in {"cfg", "schema", "_trade_cache"}}
    tracker = None if narrator is None else {key: value for key, value in vars(narrator).items() if key not in {"cfg", "n"}}
    body = json.dumps({"version": VERSION, "config": sim.cfg.describe(), "run_id": run_id,
                       "state": encode(state), "narrator": encode(tracker)},
                      allow_nan=False, separators=(",", ":")).encode()
    envelope = {"sha256": hashlib.sha256(body).hexdigest(), "body": body.decode()}
    raw = json.dumps(envelope, separators=(",", ":")).encode()
    if len(raw) > MAX_BYTES:
        raise CheckpointError("checkpoint exceeds the size limit; existing checkpoint preserved")
    packed = gzip.compress(raw, mtime=0)
    if len(packed) > MAX_BYTES:
        raise CheckpointError("checkpoint exceeds the size limit; existing checkpoint preserved")
    return packed


def loads(data: bytes, *, config_override=None):
    import io

    try:
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
            raw = stream.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise CheckpointError("checkpoint exceeds the size limit")
        envelope = json.loads(raw)
        body = envelope["body"].encode()
        if hashlib.sha256(body).hexdigest() != envelope["sha256"]:
            raise CheckpointError("checkpoint checksum mismatch")
        payload = json.loads(body)
        if payload["version"] != VERSION:
            raise CheckpointError("unsupported checkpoint version")
        original = config.from_record(payload["config"])
        cfg = config_override or original
        cfg.validate()
        if config_override and (cfg.traits != original.traits or cfg.terrain != original.terrain
                                or cfg.world != original.world or cfg.run.seed != original.run.seed):
            raise CheckpointError("continuation cannot change world identity: seed, terrain, world or trait schema")
        state = decode(payload["state"])
        if not isinstance(state, dict) or any(k.startswith("__") or k in {"cfg", "schema"} or callable(getattr(engine.Simulation, k, None)) for k in state):
            raise CheckpointError("invalid simulation fields")
        # Version 1 always records these stores and the human random stream.
        # Constructing a fresh simulation must not silently replace their loss.
        required = {"year", "rng", "pop", "st", "variants", "events"}
        # Use the recorded feature modes even when this branch disables them.
        # Disabled legacy saves may omit stores they never used.
        if original.disease.enabled:
            required.update({"_disease_rng", "_infections", "_immunity",
                             "_outbreaks", "_disease_seeded"})
        if original.weather.enabled:
            if original.weather.regional:
                required.update({"_regional_drought", "_regional_flooding"})
            else:
                required.update({"_drought", "_flooding", "_drought_since"})
        missing = required - state.keys()
        if missing:
            raise CheckpointError(f"checkpoint is missing recorded state: {', '.join(sorted(missing))}")
        if original.ecology.enabled and state.get("ecology") is None:
            raise CheckpointError("enabled checkpoint is missing its ecology state")
        if (original.ecology.enabled and cfg.ecology.enabled
                and original.ecology.grid_side != cfg.ecology.grid_side):
            raise CheckpointError("continuation cannot resize the ecology grid")
        # Absent fields are legacy-disabled state, never a request to generate
        # replacement living stocks for an already enabled recorded world.
        state.setdefault("ecology", None)
        if original.community.enabled and state.get("community") is None:
            raise CheckpointError("enabled checkpoint is missing its community state")
        state.setdefault("community", None)
        if original.life.enabled and state.get('life') is None:
            raise CheckpointError('enabled checkpoint is missing its life state')
        state.setdefault('life', None)
        embedded = state.get("field") if cfg.terrain.generator == "worldengine" else None
        if cfg.terrain.generator == "worldengine" and embedded is None:
            raise CheckpointError("imported world checkpoint is missing its terrain")
        sim = engine.Simulation(cfg, terrain_field=embedded)
        if set(state) - (set(vars(sim)) | {"_trade_pairs", "_contact_costs", "_climate_phases", "_drought", "_flooding", "_drought_since", "_habitat_n", "_moisture", "_riverine"}):
            raise CheckpointError("unknown simulation state fields")
        sim.__dict__.update(state)
        sim.cfg, sim.schema = original, original.traits
        _validate(sim)
        if (original.weather.enabled and not original.weather.regional
                and not {"_habitat_n", "_moisture", "_riverine"} <= state.keys()):
            # Habitat is derived geometry. Rebuild from the validated saved
            # settlements, whose positions/count can differ from the seed.
            sim._habitat_n = -1
            sim._refresh_habitat()
        sim.cfg, sim.schema = cfg, cfg.traits
        if config_override:
            sim.open_novelty = cfg.culture.open_novelty
            sim._trait_effects = cfg.culture.trait_effects
            sim._disp_active = cfg.disposition.active() or sim._trait_effects
            sim._advancement = cfg.advancement.enabled
            sim.weather_on = cfg.weather.enabled
            if cfg.weather != original.weather:
                # A declared condition change starts fresh weather episodes.
                # Exact resumes retain their saved drought/flood crossings.
                sim._regional_weather = {}
                sim._regional_drought = {}
                sim._regional_flooding = set()
                sim._regional_climate = None
                sim._capacity_mult = None
                sim._drought = sim._flooding = False
                sim._drought_since = sim.year
                sim._habitat_n = 0
            if not cfg.weather.enabled:
                sim._capacity_mult = None
            if (cfg.weather.enabled or cfg.trade.enabled) and sim.field is None:
                sim.field = terrain.build_field(cfg.run.seed, cfg.world, cfg.terrain)
            if cfg.weather.enabled and cfg.weather.regional and sim._regional_climate is None:
                from .weather import prepare
                sim._regional_climate = prepare(sim.field)
            sim._geometry_dirty = True
            sim._effective_dispositions()
            if cfg.ecology.enabled and not original.ecology.enabled:
                sim.ecology = ecology.initialize(sim)
            elif not cfg.ecology.enabled:
                sim.ecology = None
            elif original.ecology.enabled:
                for attribute, flag, module_name in (
                    ('society', 'society_enabled', 'subsistence'),
                    ('biodiversity', 'biodiversity_enabled', 'biota'),
                ):
                    enabled = getattr(cfg.ecology, flag, False)
                    previous = getattr(original.ecology, flag, False)
                    if enabled and not previous:
                        if module_name == 'subsistence':
                            from . import subsistence as extension
                        else:
                            from . import biota as extension
                        setattr(sim.ecology, attribute, extension.initialize(sim, sim.ecology))
                    elif not enabled:
                        if previous and module_name == 'subsistence':
                            from . import subsistence
                            subsistence.disable(sim.ecology)
                        elif previous and module_name == 'biota':
                            from . import biota
                            biota.disable(sim.ecology)
                        else:
                            setattr(sim.ecology, attribute, None)
            ecology.validate_state(sim)
            if cfg.community.enabled or original.community.enabled:
                from . import community
                community.reconcile(sim)
                community.validate(sim)
            if cfg.life.enabled or original.life.enabled:
                from . import life
                life.reconcile(sim)
                life.validate(sim)
        tracker = decode(payload["narrator"])
        restored_narrator = None
        if tracker is not None:
            restored_narrator = narrative.NarrativeTracker(cfg)
            if not isinstance(tracker, dict) or set(tracker) - (set(vars(restored_narrator)) | {"_year"}):
                raise CheckpointError("invalid narrative tracker fields")
            restored_narrator.__dict__.update(tracker)
        return sim, restored_narrator, {"run_id": payload["run_id"], "version": VERSION}
    except CheckpointError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, OSError, EOFError, OverflowError) as exc:
        raise CheckpointError(f"invalid checkpoint: {type(exc).__name__}") from None


def _validate(sim):
    if type(sim.pop) is not engine.Population or type(sim.st) is not engine.Settlements or type(sim.variants) is not VariantRegistry:
        raise CheckpointError("invalid world stores")
    if type(sim.year) is not int or sim.year < 0 or not 0 <= sim.pop.n <= sim.pop.capacity or not 0 <= sim.st.n <= sim.st.capacity:
        raise CheckpointError("invalid world counts")
    if sim.pop.traits.shape != (sim.pop.capacity, sim.schema.n) or sim.pop.acquired.shape != sim.pop.traits.shape:
        raise CheckpointError("invalid population trait shape")
    if not isinstance(sim.rng, np.random.Generator) or not isinstance(sim._disease_rng, np.random.Generator):
        raise CheckpointError("invalid random stream")
    for name in ("traits", "acquired", "age", "settlement", "mother", "father", "born", "died"):
        value = getattr(sim.pop, name)
        if not isinstance(value, np.ndarray) or value.dtype.kind not in "iu":
            raise CheckpointError(f"invalid population array type: {name}")
    if sim.pop.alive.dtype.kind != "b" or sim.st.alive.dtype.kind != "b":
        raise CheckpointError("invalid alive array type")
    for store, capacity in ((sim.pop, sim.pop.capacity), (sim.st, sim.st.capacity)):
        for name, value in vars(store).items():
            if isinstance(value, np.ndarray) and (value.ndim < 1 or value.shape[0] != capacity):
                raise CheckpointError(f"invalid {type(store).__name__} array shape: {name}")
    for name in ("x", "y", "wealth", "aggression", "openness", "industriousness", "wanderlust"):
        value = getattr(sim.st, name)
        if not isinstance(value, np.ndarray) or value.dtype.kind != "f" or value.shape != (sim.st.capacity,):
            raise CheckpointError(f"invalid settlement float array: {name}")
        # Unused capacity is not recorded settlement state. Travel caches may
        # legitimately contain infinity for unreachable routes, so check only
        # these active store values rather than every floating checkpoint array.
        if not np.isfinite(value[:sim.st.n]).all():
            raise CheckpointError(f"nonfinite settlement state: {name}")
    for state in (sim._infections, sim._immunity):
        if not isinstance(state, dict) or any(type(i) is not int or type(year) is not int or not 0 <= i < sim.pop.n or year < 0 for i, year in state.items()):
            raise CheckpointError("invalid disease state")
    living = sim.pop.living()
    homes = sim.pop.settlement[living]
    if np.any(homes < 0) or np.any(homes >= sim.st.n):
        raise CheckpointError("invalid living settlement reference")
    if np.any(sim.pop.traits[living] < 0) or np.any(sim.pop.traits[living] >= sim.variants.counts()):
        raise CheckpointError("invalid living variant reference")
    if sim.variants.names != list(sim.schema.names):
        raise CheckpointError("checkpoint registry does not match its schema")
    ecology.validate_state(sim)
    if sim.cfg.community.enabled or getattr(sim, "community", None) is not None:
        from . import community
        community.validate(sim)
    if sim.cfg.life.enabled or getattr(sim, 'life', None) is not None:
        from . import life
        life.validate(sim)


def save(sim, path, *, narrator=None, run_id=None):
    path = Path(path)
    if path.is_symlink():
        raise CheckpointError("checkpoint target must not be a symlink")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".checkpoint-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(dumps(sim, narrator=narrator, run_id=run_id))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def load(path, *, config_override=None):
    path = Path(path)
    if path.stat().st_size > MAX_BYTES:
        raise CheckpointError("checkpoint exceeds the size limit")
    return loads(path.read_bytes(), config_override=config_override)
