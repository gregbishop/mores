"""Local world settings, geography previews and durable headless simulation jobs.

The workshop does not mutate the live websocket runner. Its saved TOML and
checkpoints also work with the ordinary CLI. Simulation jobs use files; the
optional Keep action records a verified database history without a model.
"""
from __future__ import annotations

import argparse
import contextlib
from dataclasses import asdict, replace
from datetime import datetime, timezone
import fcntl
import gzip
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlencode, urlsplit
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
import numpy as np
from starlette.concurrency import run_in_threadpool

from . import checkpoint, community, config, ecology, life, place_names, state, terrain, weather, worldgen
from .engine import Simulation
from .narrative import NarrativeTracker

MAX_REQUEST = 32_768
MAX_WEATHER_SIDE = 128
INLINE_MAP_SIDE = 128
MAX_WORLDS = 100
ID_PATTERN = re.compile(r"[a-z0-9][a-z0-9-]{0,100}\Z")
ACTIVE = {"queued", "running", "stopping"}
TRUSTED_HOSTS = {"localhost", "127.0.0.1", "::1", "studio", "studio.local", "testserver"}


def _field(key, label, kind, group, lo=None, hi=None, step=None, help=""):
    return dict(key=key, label=label, type=kind, group=group,
                min=lo, max=hi, step=step, help=help)


FIELDS = [
    _field("run.seed", "Simulation seed", "integer", "World", 0, 2**32 - 1, 1,
           "Keeps the saved terrain; changes the founding people and the history."),
    _field("run.years", "Years to simulate", "integer", "World", 1, 100000, 1,
           "The background run stops here and saves its history and checkpoint."),
    _field("world.width", "World width", "number", "World", 8, 10000, 1,
           "Simulation distance units; stretches the saved terrain across this extent."),
    _field("world.height", "World height", "number", "World", 8, 10000, 1),
    _field("population.initial_settlements", "Founding settlements", "integer", "People", 1, 100, 1),
    _field("population.initial_agents_per_settlement", "People per settlement", "integer", "People", 2, 500, 1),
    _field("settlements.carrying_capacity", "Base food capacity", "integer", "People", 10, 2000, 10,
           "People supported per settlement before local climate and culture effects."),
    _field("culture.mutation_rate", "New customs", "number", "People", 0, .1, .0001),
    _field("culture.homophily", "Preference for similar customs", "number", "People", .1, 10, .1),
    _field("war.rate", "Conflict rate", "number", "People", 0, .5, .001),
    _field("migration.rate", "Migration rate", "number", "People", 0, .5, .001),
    _field("trade.enabled", "Terrain-aware trade", "boolean", "People"),
    _field("disease.enabled", "Disease", "boolean", "People"),
    _field("ecology.enabled", "Living landscape", "boolean", "Living landscape",
           help="Simulate vegetation, wildlife, crops, pasture, livestock and stored food in this new world."),
    _field("ecology.crop_area_per_person", "Cropland per person", "number", "Living landscape", 0, .2, .001,
           "Desired cultivated area in world square units; fields compete with wild habitat."),
    _field("ecology.storage_years", "Food storage capacity", "number", "Living landscape", 0, 10, .1,
           "Years of food reserves settlements can store, with annual spoilage."),
    _field("ecology.livestock_per_person", "Livestock per person", "number", "Living landscape", 0, 2, .01,
           "Starting and target herd biomass per person; grazing limits what survives."),
    _field("ecology.harvest_pressure", "Foraging and hunting pressure", "number", "Living landscape", 0, 4, .05),
    _field("ecology.woodcutting_pressure", "Woodcutting pressure", "number", "Living landscape", 0, 1, .005),
    _field("ecology.food_dependence", "Food effect on population", "number", "Living landscape", 0, 1, .05,
           "How strongly available food changes local population capacity."),
    _field("ecology.society_enabled", "Settlement responses", "boolean", "Living landscape",
           help="Food trade, irrigation, rationing, crop choices, habitat protection and food-driven conflict."),
    _field("ecology.food_trade_capacity", "Food transport capacity", "number", "Living landscape", 0, 1, .01,
           "Annual route shipment capacity relative to the smaller settlement. Terrain-aware trade must be enabled."),
    _field("ecology.food_trade_price", "Food trade price", "number", "Living landscape", 0, 2, .01,
           "Wealth per person-year of food, before route costs. Buyers must be able to pay."),
    _field("ecology.irrigation_cost", "Irrigation maintenance cost", "number", "Living landscape", 0, 1, .01),
    _field("ecology.food_conflict_pressure", "Conflict from food shortages", "number", "Living landscape", 0, 1, .01,
           "Additional war pressure from unmet food needs and reachable rival stores; risk and alliances still matter."),
    _field("ecology.biodiversity_enabled", "Regional species and crop threats", "boolean", "Living landscape"),
    _field("ecology.pest_pressure", "Crop pest pressure", "number", "Living landscape", 0, 1, .01),
    _field("ecology.crop_disease_pressure", "Crop disease pressure", "number", "Living landscape", 0, 1, .01),
    _field("community.enabled", "Community life", "boolean", "Community & traditions",
           help="Competing memories, civic factions, resource-funded rituals, inherited varieties and returns to old sites."),
    _field("community.memories_enabled", "Competing memories", "boolean", "Community & traditions"),
    _field("community.factions_enabled", "Civic factions", "boolean", "Community & traditions"),
    _field("community.rituals_enabled", "Festivals and rituals", "boolean", "Community & traditions"),
    _field("community.breeding_enabled", "Crop and herd selection", "boolean", "Community & traditions",
           help="Requires the living landscape; inherited stress tolerance trades against peak output."),
    _field("community.resettlement_enabled", "Returns to abandoned sites", "boolean", "Community & traditions"),
    _field("community.memory_war_pressure", "Conflict from remembered grievances", "number", "Community & traditions", 0, .2, .001),
    _field("community.memory_half_life", "Memory half-life (years)", "number", "Community & traditions", 1, 1000, 1),
    _field("community.festival_interval", "Observance interval (years)", "integer", "Community & traditions", 1, 100, 1),
    _field("community.breeding_rate", "Selection response", "number", "Community & traditions", 0, .1, .001),
    _field("community.return_distance", "Return travel range", "number", "Community & traditions", .1, 1000, .1),
    _field("community.return_min_years", "Minimum years abandoned", "integer", "Community & traditions", 0, 1000, 1),
    _field("life.enabled", "People and obligations", "boolean", "People & obligations",
           help="Household hunger and homecomings, grain aid and debt, succession, shared construction and occupation in this new world."),
    _field("life.households_enabled", "Households and homecomings", "boolean", "People & obligations"),
    _field("life.homecoming_enabled", "Persistent homecoming goals", "boolean", "People & obligations",
           help="Displaced households keep trying to get home, wait through obstacles, or settle in a safe host after prolonged exile."),
    _field("life.homecoming_wait_years", "Recovery years before pursuing home", "integer", "People & obligations", 1, 100, 1),
    _field("life.homecoming_patience", "Years before considering settling elsewhere", "integer", "People & obligations", 1, 500, 1),
    _field("life.competing_goals_enabled", "Weigh home, food and connections", "boolean", "People & obligations",
           help="Displaced households compare a return with remaining, and record the tradeoffs. Requires households and persistent homecoming goals."),
    _field("life.goal_home_weight", "Priority of returning home", "number", "People & obligations", 0, 5, .05),
    _field("life.goal_food_weight", "Priority of adequate food", "number", "People & obligations", 0, 5, .05),
    _field("life.goal_connection_weight", "Priority of nearby connections", "number", "People & obligations", 0, 5, .05),
    _field("life.obligations_enabled", "Grain aid and debt", "boolean", "People & obligations"),
    _field("life.leadership_enabled", "Leadership and succession", "boolean", "People & obligations"),
    _field("life.construction_enabled", "Shared construction", "boolean", "People & obligations"),
    _field("life.occupation_enabled", "Occupation and loyalties", "boolean", "People & obligations"),
    _field("life.knowledge_enabled", "Personal knowledge & rumors", "boolean", "Knowledge",
           help="Private actions are initially known only to participants. Reports travel through co-residents and can name the wrong person."),
    _field("life.knowledge_capacity", "Reports retained per person", "integer", "Knowledge", 1, 32, 1),
    _field("life.knowledge_memory_years", "Report retention (years)", "integer", "Knowledge", 1, 500, 1),
    _field("life.knowledge_sharing", "Annual chance of sharing a report", "number", "Knowledge", 0, 1, .01),
    _field("life.knowledge_distortion", "Chance a report misidentifies someone", "number", "Knowledge", 0, 1, .01),
    _field("life.knowledge_influence", "Report influence on votes & loyalties", "number", "Knowledge", 0, 1, .01,
           help="Uses personal reports in leadership ballots and occupation loyalties when personal relationships are enabled."),
    _field("life.relationships_enabled", "Personal relationships", "boolean", "Relationships",
           help="Named friendships, rivalries, partnerships and memories that affect real decisions. Requires People and obligations."),
    _field("life.romance_enabled", "Adult partnerships", "boolean", "Relationships"),
    _field("life.relationship_capacity", "Active ties per person", "integer", "Relationships", 2, 32, 1),
    _field("life.relationship_memory_years", "Personal memory retention (years)", "integer", "Relationships", 1, 500, 1,
           help="Up to six recent memories per tie. The complete recorded event history is retained."),
    _field("life.relationship_formation", "Annual chance of meeting someone", "number", "Relationships", 0, 1, .01),
    _field("life.relationship_decay", "Annual fading of feelings", "number", "Relationships", 0, 1, .005),
    _field("life.relationship_influence", "Influence on personal decisions", "number", "Relationships", 0, 1, .01,
           help="Affects ration sharing, refuge, voting, homecoming permissions, occupation loyalties and parent choice. Zero retains ordinary decisions."),
    _field("life.relationship_romance_rate", "Annual partnership chance when eligible", "number", "Relationships", 0, 1, .01),
    _field("life.refuge_threshold", "Nutrition threshold for seeking refuge", "number", "People & obligations", 0, 1, .01),
    _field("life.refuge_distance", "Refuge travel range", "number", "People & obligations", .1, 1000, .1),
    _field("life.return_years", "Minimum years before homecoming", "integer", "People & obligations", 1, 100, 1),
    _field("life.aid_capacity", "Grain aid capacity", "number", "People & obligations", 0, 1, .01),
    _field("life.loan_term", "Loan term (years)", "integer", "People & obligations", 1, 100, 1),
    _field("life.project_years", "Funded construction stages", "integer", "People & obligations", 2, 100, 1),
    _field("life.construction_labor", "Construction labor share", "number", "People & obligations", 0, .5, .01),
    _field("life.maintenance", "Structure maintenance cost", "number", "People & obligations", 0, 1, .001),
    _field("life.occupation_tribute", "Occupation tribute share", "number", "People & obligations", 0, .5, .01),
    _field("life.resistance_pressure", "Resistance pressure", "number", "People & obligations", 0, .5, .01),
    _field("weather.enabled", "Weather effects", "boolean", "Weather"),
    _field("weather.regional", "Regional seasons", "boolean", "Weather",
           help="Local climate, four seasons, snowmelt, drought and river floods."),
    _field("weather.amplitude", "Weather strength", "number", "Weather", 0, .95, .01),
    _field("weather.period_years", "Climate cycle (years)", "integer", "Weather", 2, 500, 1),
    _field("weather.regional_variability", "Local variation", "number", "Weather", 0, 1, .01),
    _field("weather.seasonal_amplitude", "Seasonal variation", "number", "Weather", 0, 1, .01),
    _field("weather.spatial_scale", "Weather pattern size", "number", "Weather", .01, 1, .01,
           "Fraction of the world's longest side covered by a weather pattern."),
    _field("weather.drought_threshold", "Drought threshold", "number", "Weather", -.99, -.01, .01),
    _field("weather.flood_threshold", "Flood threshold", "number", "Weather", .01, .99, .01),
    _field("weather.flood_losses", "Flood population losses", "number", "Weather", 0, .5, .01),
]
FIELD_MAP = {field["key"]: field for field in FIELDS}


def _now():
    return datetime.now(timezone.utc).isoformat()


def _unique(label):
    slug = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")[:40] or "world"
    return slug + "-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8]


def _inside(base, path):
    base, path = Path(base).resolve(), Path(path).resolve()
    if not path.is_relative_to(base):
        raise HTTPException(404, "No such workshop artifact")
    return path


def _directory(root, relative):
    target = _inside(root, root / relative)
    target.mkdir(parents=True, exist_ok=True)
    return target


def _artifact(root, relative, ident, suffix=""):
    if not ID_PATTERN.fullmatch(ident):
        raise HTTPException(404, "No such workshop artifact")
    base = _inside(root, root / relative)
    path = _inside(base, base / (ident + suffix))
    if not path.exists():
        raise HTTPException(404, "No such workshop artifact")
    return path


def _write_json(path, body):
    data = json.dumps(body, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n"
    descriptor, temporary = tempfile.mkstemp(prefix=".progress-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _read_json(path):
    with path.open() as stream:
        return json.load(stream)


def _json_default(value):
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, set):
        return sorted(value)
    raise TypeError(f"Unsupported history value: {type(value).__name__}")


def _pid_alive(pid):
    if type(pid) is not int or pid < 1:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


@contextlib.contextmanager
def _lock(path, *, blocking=False):
    with path.open("a") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:
            raise HTTPException(409, "A workshop operation is already running") from None
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


def _toml_key(value):
    return value if re.fullmatch(r"[A-Za-z0-9_-]+", value) else json.dumps(value, ensure_ascii=False)


def _toml_value(value):
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if type(value) is bool:
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    if isinstance(value, dict):
        return "{ " + ", ".join(_toml_key(key) + " = " + _toml_value(item)
                                 for key, item in value.items() if item is not None) + " }"
    if type(value) in (int, float) and math.isfinite(value):
        return str(value)
    raise ValueError("Unsupported TOML value")


def _config_text(cfg):
    """Fallback serializer for inline configurations; file templates retain comments."""
    raw = {}
    for key, value in cfg.describe().items():
        if key in {"source", "trait_fingerprint"}:
            continue
        if "." in key:
            section, name = key.split(".", 1)
            raw.setdefault(section, {})[name] = value
        else:
            raw[key] = value
    # Config.describe uses a list; the TOML parser expects numeric override tables.
    overrides = raw.get("disposition", {}).get("overrides", [])
    raw["disposition"]["overrides"] = {
        str(item["settlement"]): {k: v for k, v in item.items() if k != "settlement" and v is not None}
        for item in overrides
    }
    # The public schema puts effects beside value names; TOML attaches each
    # effect to its value entry. Preserve that distinction when serializing.
    for dimension in raw.get("traits", {}).get("dimensions", []):
        effects = dimension.pop("effects", {})
        dimension["values"] = [{"name": value, "effects": effects[value]} if value in effects else value
                               for value in dimension["values"]]
    lines = ["# Saved world settings. Editable with the ordinary Mores CLI."]

    def table(values, path=(), array=False):
        if path:
            lines.append("\n" + ("[[" if array else "[") + ".".join(map(_toml_key, path)) + ("]]" if array else "]"))
        for key, value in values.items():
            if value is None or isinstance(value, dict) or (isinstance(value, (list, tuple)) and value and all(isinstance(item, dict) for item in value)):
                continue
            lines.append(f"{_toml_key(key)} = {_toml_value(value)}")
        for key, value in values.items():
            if isinstance(value, dict):
                table(value, (*path, key))
            elif isinstance(value, (list, tuple)) and value and all(isinstance(item, dict) for item in value):
                for item in value:
                    table(item, (*path, key), True)

    table(raw)
    return "\n".join(lines) + "\n"


def _patch_toml(body, changes):
    """Change scalar controls while retaining the template's other content."""
    grouped = {}
    for full, value in changes.items():
        section, key = full.split(".", 1)
        grouped.setdefault(section, {})[key] = value
    for section, values in grouped.items():
        pattern = re.compile(r"(?m)^\[" + re.escape(section) + r"\][^\n]*\n")
        match = pattern.search(body)
        if match:
            end_match = re.search(r"(?m)^\[", body[match.end():])
            end = match.end() + end_match.start() if end_match else len(body)
            chunk = body[match.end():end]
        else:
            chunk = ""
        for key, value in values.items():
            line = key + " = " + _toml_value(value)
            existing = re.compile(r"(?m)^" + re.escape(key) + r"\s*=.*$")
            if existing.search(chunk):
                # Scalar fields owned by this editor are never multiline TOML.
                old = existing.search(chunk).group()
                comment = re.search(r"\s+#.*$", old)
                replacement = line + (comment.group() if comment else "")
                chunk = existing.sub(lambda _: replacement, chunk)
            else:
                chunk = chunk.rstrip() + "\n" + line + "\n"
        if match:
            body = body[:match.end()] + chunk.rstrip() + "\n\n" + body[end:]
        else:
            body = body.rstrip() + f"\n\n[{section}]\n" + chunk.lstrip()
    return body


def _effective_template(cfg):
    """Reconcile the source file with all effective overrides, including CLI ones."""
    source = Path(cfg.source)
    if not source.is_file() or source.suffix != ".toml":
        return _config_text(cfg)
    body = source.read_text()
    original = config.load(source).describe()
    changes = {key: value for key, value in cfg.describe().items()
               if key not in {"source", "trait_fingerprint"} and original.get(key) != value}
    try:
        for key, value in changes.items():
            if "." not in key:
                raise ValueError("top-level structured override")
            if isinstance(value, dict) or (isinstance(value, (list, tuple)) and any(isinstance(item, dict) for item in value)):
                raise ValueError("structured table override")
            _toml_value(value)
    except ValueError:
        # Programmatic schema/structure overrides need complete serialization.
        # Retain the source as a commented reference so its notes are not lost.
        reference = "\n".join("# " + line for line in body.splitlines())
        return _config_text(cfg) + "\n# Original template reference (inactive):\n" + reference + "\n"
    return _patch_toml(body, changes)


class Workshop:
    def __init__(self, root, base_config):
        self.root = Path(root).resolve()
        preferred = _inside(self.root, self.root / "config/worldengine.toml")
        explicit = base_config.terrain.generator == "worldengine" and Path(base_config.source).is_file()
        self.cfg = base_config if explicit else config.load(preferred) if preferred.is_file() else base_config
        # This is the fresh Workshop draft. Loading a saved config_id below
        # retains that world's complete recorded settings, including life off.
        self.cfg = replace(self.cfg, life=replace(self.cfg.life, enabled=True, relationships_enabled=True, knowledge_enabled=True, homecoming_enabled=True, competing_goals_enabled=True))
        self.template = _effective_template(self.cfg)
        # Keep one native world in memory. The lock prevents duplicate full-grid
        # builds when several browser requests arrive together. Weather samples
        # and world extents do not change this immutable numerical geography.
        self._cache_lock = threading.RLock()
        self._geography = None
        self._metadata = {}

    @staticmethod
    def _stamp(path):
        info = path.stat()
        return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)

    def _entry(self, path):
        with self._cache_lock:
            stamp = self._stamp(path)
            if self._geography and self._geography["path"] == path and self._geography["stamp"] == stamp:
                return self._geography
            metadata, arrays = worldgen.read_bundle(path)
            self._metadata[path] = (stamp, metadata)
            self._geography = {"path": path, "stamp": stamp, "metadata": metadata, "arrays": arrays}
            return self._geography

    def _native_field(self, cfg, entry):
        if entry["metadata"]["sha256"] != cfg.terrain.world_sha256:
            raise HTTPException(409, "The saved geography changed; reload the world")
        if "field" not in entry:
            # The importer owns adaptation and region identity. Release the
            # catalog's arrays before it loads its own validated copy.
            entry.pop("arrays", None)
            entry["field"] = terrain.build_field(cfg.run.seed, cfg.world, cfg.terrain)
            entry["prepared"] = weather.prepare(entry["field"])
        field = entry["field"]
        if field.world != cfg.world:
            # Only region centroids use simulation units; the cells and climate
            # grids stay native. Rescaling coordinates cannot erase geography.
            regions = [{**region, "detail": {**region["detail"], "centroid": [
                region["detail"]["centroid"][0] * cfg.world.width / field.world.width,
                region["detail"]["centroid"][1] * cfg.world.height / field.world.height,
            ]}} for region in field.regions]
            field = replace(field, world=cfg.world, regions=regions)
        return field, entry["prepared"]

    @staticmethod
    def _display_layers(field, prepared):
        native = field.layers
        depth = np.maximum(native.get("sea_depth", field.sea_level - field.elevation), 0)
        depth = np.where(field.sea, depth, 0)
        depth = depth / max(float(depth.max()), 1e-12)
        flow = np.maximum(native.get("river_map", prepared["riverine"].astype(float)), 0)
        flow = np.where(field.sea, 0, flow)
        flow = flow / max(float(flow.max()), 1e-12)
        river = (native["river_map"] > 0) & ~field.sea if "river_map" in native else prepared["riverine"]
        return {"elevation": field.elevation, "sea": field.sea,
                "biome": native["biome"], "temperature": prepared["temperature"],
                "precipitation": prepared["precipitation"], "moisture": field.moisture,
                "river": river, "region": field.labels, "sea_depth": depth,
                "river_strength": flow}

    def _pack_geography(self, entry, field, prepared):
        if "manifest" in entry:
            return
        descriptors, chunks, offset = {}, [], 0
        types = {"sea": ("uint8", "u1"), "river": ("uint8", "u1"),
                 "biome": ("uint16", "<u2"), "region": ("int32", "<i4")}
        for name, values in self._display_layers(field, prepared).items():
            dtype, numpy_type = types.get(name, ("float32", "<f4"))
            if name == "biome" and values.max() > 65535:
                dtype, numpy_type = "int32", "<i4"
            padding = -offset % 4
            chunks.append(b"\0" * padding)
            offset += padding
            raw = np.asarray(values, dtype=numpy_type).tobytes(order="C")
            descriptors[name] = {"encoding": "binary", "dtype": dtype, "offset": offset,
                                 "length": int(values.size)}
            chunks.append(raw)
            offset += len(raw)
        entry["manifest"] = descriptors
        # Compress once. Browser fetch transparently decodes the HTTP body to
        # its typed ArrayBuffer; the cache holds only the smaller packed copy.
        entry["packed"] = gzip.compress(b"".join(chunks), compresslevel=3, mtime=0)
        entry["byte_length"] = offset

    def _registry(self):
        base = _inside(self.root, self.root / "worlds")
        if not base.is_dir():
            return {}
        # Generation writes one bundle per world directory. Do not recursively
        # traverse arbitrary trees or the workshop's output histories.
        paths = sorted(base.glob("*/world.npz"))[:MAX_WORLDS]
        return {path.relative_to(base).as_posix(): path.resolve()
                for path in paths if path.resolve().is_relative_to(base) and path.is_file()}

    def world(self, ident):
        if not isinstance(ident, str):
            raise HTTPException(422, "Choose a saved world")
        path = self._registry().get(ident)
        if path is None:
            raise HTTPException(404, "No such saved world")
        try:
            entry = self._entry(path)
        except worldgen.WorldError as exc:
            raise HTTPException(422, str(exc)) from None
        return path, entry["metadata"], entry.get("arrays")

    def settings(self, cfg=None):
        record = (cfg or self.cfg).describe()
        return {key: record[key] for key in FIELD_MAP}

    def config_path(self, ident):
        if not isinstance(ident, str) or not ID_PATTERN.fullmatch(ident):
            raise HTTPException(404, "No such saved setup")
        try:
            return _artifact(self.root, "config/worlds", ident, ".toml")
        except HTTPException:
            directory = _artifact(self.root, "worlds/workshop-runs", ident)
            path = _inside(directory, directory / "config.toml")
            if not path.is_file():
                raise HTTPException(404, "No such saved setup") from None
            return path

    def base_config(self, body):
        return config.load(self.config_path(body["config_id"])) if "config_id" in body else self.cfg

    def saved_settings(self, ident):
        path = self.config_path(ident)
        cfg = config.load(path)
        world = next((key for key, value in self._registry().items()
                      if value.resolve() == Path(cfg.terrain.world_file).resolve()), None)
        return {"id": ident, "config_id": ident, "label": cfg.run.label, "name": cfg.run.label,
                "world": world, "settings": self.settings(cfg),
                "created_at": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()}

    def library(self):
        jobs = self.jobs(limit=None)
        directory = _inside(self.root, self.root / "config/worlds")
        ids = {path.stem for path in directory.glob("*.toml") if ID_PATTERN.fullmatch(path.stem)}
        ids.update(job["id"] for job in jobs)
        setups = []
        for ident in ids:
            try:
                setups.append(self.saved_settings(ident))
            except (HTTPException, OSError, config.ConfigError):
                continue
        setups.sort(key=lambda item: item["created_at"], reverse=True)
        return {"configs": setups, "jobs": jobs, "worlds": self.describe()["worlds"]}

    def describe(self):
        from .workshop_generation import Generations
        labels = {job["world"]: job["label"] for job in Generations(self.root).jobs()
                  if job.get("status") == "complete" and job.get("world") and job.get("label")}
        worlds, default = [], None
        for ident, path in self._registry().items():
            try:
                stamp = self._stamp(path)
                cached = self._metadata.get(path)
                if cached and cached[0] == stamp:
                    metadata = cached[1]
                else:
                    metadata, _ = worldgen.read_bundle(path)
                    self._metadata[path] = (stamp, metadata)
            except worldgen.WorldError:
                continue
            worlds.append({"id": ident, "label": labels.get(ident, Path(ident).parent.name.replace("-", " ")),
                           **{key: metadata[key] for key in ("seed", "width", "height", "km_per_cell", "sha256")}})
            if metadata["sha256"] == self.cfg.terrain.world_sha256:
                default = ident
        return {"worlds": worlds, "default_world": default or (worlds[0]["id"] if worlds else None),
                "settings": self.settings(), "fields": FIELDS, "jobs": self.jobs(),
                "capabilities": {"library": True, "generations": True, "history": True, "job_controls": True, "autopilot": True,
                                 "ecology": True, "community": True, "life": True, "explanations": True}}

    def draft(self, body, *, world_required=True):
        if set(body) - {"world", "settings", "year", "name", "geography_sha256", "config_id"}:
            raise HTTPException(422, "Unknown workshop request fields")
        base = self.base_config(body)
        known = body.get("geography_sha256")
        if known is not None and (not isinstance(known, str) or not re.fullmatch(r"[0-9a-f]{64}", known)):
            raise HTTPException(422, "Invalid geography fingerprint")
        changes = body.get("settings", {})
        if not isinstance(changes, dict) or set(changes) - FIELD_MAP.keys():
            raise HTTPException(422, "Settings contain unsupported fields")
        for key, value in changes.items():
            definition = FIELD_MAP[key]
            kind = definition["type"]
            valid = (type(value) is bool if kind == "boolean" else
                     type(value) is int if kind == "integer" else type(value) in (int, float))
            if not valid or (kind != "boolean" and
                             (not definition["min"] <= value <= definition["max"] or not math.isfinite(value))):
                raise HTTPException(422, f"Invalid setting: {key}")
        label = body.get("name", "World study")
        if not isinstance(label, str) or not label.strip() or len(label) > 80 or any(ord(c) < 32 for c in label):
            raise HTTPException(422, "Use a name of 1–80 characters")
        record = base.describe()
        record.update(changes)
        if world_required:
            path, metadata, _ = self.world(body.get("world"))
            record.update({"terrain.generator": "worldengine", "terrain.world_file": str(path),
                           "terrain.world_sha256": metadata["sha256"]})
        record.update({"history.enabled": False, "run.label": label.strip()})
        if record["population.initial_settlements"] * record["population.initial_agents_per_settlement"] > 10000:
            raise HTTPException(422, "Use at most 10,000 founding people")
        try:
            cfg = config.from_record(record)
        except (config.ConfigError, ValueError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from None
        return cfg

    def map(self, body, *, settlements=False):
        with self._cache_lock:
            return self._map(body, settlements=settlements)

    def _map(self, body, *, settlements=False):
        year = body.get("year", 0)
        if type(year) is not int or not 0 <= year <= 100000:
            raise HTTPException(422, "Map year must be a whole number between 0 and 100,000")
        cfg = self.draft(body)
        entry = self._entry(Path(cfg.terrain.world_file))
        field, prepared = self._native_field(cfg, entry)
        native_h, native_w = field.sea.shape
        weather_w, weather_h = min(MAX_WEATHER_SIDE, native_w), min(MAX_WEATHER_SIDE, native_h)
        rows = np.minimum(((np.arange(weather_h) + .5) * native_h / weather_h).astype(int), native_h - 1)
        cols = np.minimum(((np.arange(weather_w) + .5) * native_w / weather_w).astype(int), native_w - 1)
        result = {"width": native_w, "height": native_h,
                  "world_width": cfg.world.width, "world_height": cfg.world.height,
                  "source": field.source, "sea_level": field.sea_level,
                  "geography_sha256": field.source["sha256"],
                  "regions": [{"id": r["id"], "kind": r["kind"],
                               "biomes": r["detail"].get("biomes", [])} for r in field.regions],
                  "weather": {"enabled": cfg.weather.enabled, "regional": cfg.weather.regional,
                              "year": year, "width": weather_w, "height": weather_h,
                              "units": "relative indices", "layers": {}}}
        if body.get("geography_sha256") != field.source["sha256"]:
            if max(native_h, native_w) <= INLINE_MAP_SIDE:
                if "inline" not in entry:
                    entry["inline"] = {name: values.ravel().tolist()
                                       for name, values in self._display_layers(field, prepared).items()}
                result["layers"] = entry["inline"]
            else:
                self._pack_geography(entry, field, prepared)
                result["layers"] = entry["manifest"]
                result["geography_url"] = "/api/workshop/geography?" + urlencode({
                    "world": body["world"], "sha256": field.source["sha256"]})
                result["geography_byte_length"] = entry["byte_length"]
                result["geography_endian"] = "little"
        if cfg.weather.enabled and cfg.weather.regional:
            xs, ys = np.meshgrid((cols + .5) / native_w * cfg.world.width,
                                 (rows + .5) / native_h * cfg.world.height)
            samples = weather.sample(field, prepared, cfg.run.seed, cfg.weather, year, xs.ravel(), ys.ravel())
            names = {"temperature": "temperature_index", "precipitation": "precipitation_index",
                     "moisture": "moisture", "capacity": "capacity_multiplier",
                     "water_balance": "water_balance_index", "flood": "flood_index"}
            result["weather"]["layers"] = {name: [sample[key] for sample in samples] for name, key in names.items()}
        if settlements or cfg.ecology.enabled or cfg.community.enabled or cfg.life.enabled:
            # Weather adjustments cannot move founding people. Cache their
            # initial facts and sample their draft weather from the shared grid.
            initial_key = {key: value for key, value in cfg.describe().items()
                           if (cfg.ecology.enabled or not key.startswith("weather."))
                           and key not in {"run.years", "run.label", "source"}}
            if entry.get("initial_key") != initial_key:
                sim = Simulation(cfg, terrain_field=field)
                entry["initial"] = state.settlements_payload(sim)
                entry["initial_ecology"] = ecology.payload(sim)
                entry["initial_community"] = place_names.for_sim(sim).project(community.payload(sim), 0)
                entry["initial_life"] = place_names.for_sim(sim).project(life.payload(sim), 0)
                ids = np.array([settlement["id"] for settlement in entry["initial"]], dtype=int)
                entry["initial_coordinates"] = (sim.st.x[ids].copy(), sim.st.y[ids].copy())
                entry["initial_key"] = initial_key
            initial = [{key: value for key, value in settlement.items() if key != "weather"}
                       for settlement in entry["initial"]]
            if cfg.weather.enabled and cfg.weather.regional:
                conditions = weather.sample(field, prepared, cfg.run.seed, cfg.weather, 0,
                                            *entry["initial_coordinates"])
                for settlement, conditions in zip(initial, conditions):
                    settlement["weather"] = conditions
            result["settlements"] = initial
            result["settlement_year"] = 0
            if cfg.ecology.enabled:
                result['ecology'] = {**entry['initial_ecology'], 'source': 'starting'}
            if cfg.community.enabled:
                result['community'] = {**entry['initial_community'], 'source': 'starting'}
            if cfg.life.enabled:
                result['life'] = {**entry['initial_life'], 'source': 'starting'}
            if not settlements:
                result.pop('settlements', None)
                result.pop('settlement_year', None)
        return result

    def geography(self, ident, digest, request):
        with self._cache_lock:
            path, metadata, _ = self.world(ident)
            if digest != metadata["sha256"]:
                raise HTTPException(409, "The saved geography changed; reload the world")
            etag = '"' + digest + '-native-v1"'
            headers = {"ETag": etag, "Cache-Control": "private, max-age=31536000, immutable",
                       "Vary": "Accept-Encoding"}
            if request.headers.get("if-none-match") == etag:
                return Response(status_code=304, headers=headers)
            entry = self._entry(path)
            cfg = replace(self.cfg, terrain=replace(self.cfg.terrain, generator="worldengine",
                                                    world_file=str(path), world_sha256=digest))
            field, prepared = self._native_field(cfg, entry)
            self._pack_geography(entry, field, prepared)
            if "gzip" in request.headers.get("accept-encoding", "").lower():
                headers["Content-Encoding"] = "gzip"
                payload = entry["packed"]
            else:
                payload = gzip.decompress(entry["packed"])
            return Response(payload, media_type="application/octet-stream", headers=headers)

    def save(self, body):
        cfg = self.draft(body)
        directory = _directory(self.root, "config/worlds")
        ident = _unique(cfg.run.label)
        target = directory / (ident + ".toml")
        record = cfg.describe()
        changes = {key: record[key] for key in FIELD_MAP}
        changes.update({"terrain.generator": "worldengine", "terrain.world_file": os.path.relpath(cfg.terrain.world_file, directory),
                        "terrain.world_sha256": cfg.terrain.world_sha256, "history.enabled": False,
                        "run.label": cfg.run.label})
        text = _patch_toml(_effective_template(self.base_config(body)) if "config_id" in body else self.template, changes)
        with target.open("x") as stream:
            stream.write(text)
        try:
            saved = config.load(target)
            if replace(saved, source=cfg.source) != cfg:
                raise ValueError("Saved configuration did not preserve the full world settings")
        except Exception:
            target.unlink()
            raise
        return {"id": ident, "label": cfg.run.label, "download_url": f"/api/workshop/configs/{ident}"}

    def job(self, ident):
        directory = _artifact(self.root, "worlds/workshop-runs", ident)
        try:
            value = _read_json(directory / "status.json")
        except (OSError, ValueError):
            raise HTTPException(404, "No such workshop job") from None
        if value.get("status") in ACTIVE and not _pid_alive(value.get("pid")):
            value = {**value, "status": "interrupted", "error": "The worker stopped. Its last checkpoint is retained."}
        if value.get("status") in ACTIVE and (directory / "stop.request").exists():
            value["status"] = "stopping"
        for artifact, filename in (("snapshot", "snapshot.json"), ("checkpoint", "checkpoint.mores"),
                                   ("narrative", "narrative.jsonl"), ("events", "events.jsonl")):
            if (directory / filename).is_file():
                value[artifact + "_url"] = f"/api/workshop/jobs/{ident}/{artifact}"
        value["config_url"] = f"/api/workshop/jobs/{ident}/config"
        value["config_id"] = ident
        value["capabilities"] = {
            "stop": value.get("status") in {"queued", "running"} and value.get("control_version") == 1,
            "resume": value.get("status") in {"paused", "interrupted", "failed"} and (directory / "config.toml").is_file(),
            "continue": value.get("status") == "complete" and value.get("year", 100000) < 100000 and (directory / "checkpoint.mores").is_file(),
            "keep": value.get("status") == "complete" and (directory / "checkpoint.mores").is_file(),
        }
        if value.get("autopilot_id"):
            from .workshop_autopilot import controls_owned
            if controls_owned(self.root, value["autopilot_id"]):
                value["capabilities"] = {key: False for key in value["capabilities"]}
        return {key: item for key, item in value.items() if key != "pid"}

    def jobs(self, *, limit=30):
        directory = _inside(self.root, self.root / "worlds/workshop-runs")
        if not directory.is_dir():
            return []
        result = []
        for path in sorted(directory.iterdir(), reverse=True):
            if not path.is_dir() or not ID_PATTERN.fullmatch(path.name):
                continue
            try:
                result.append(self.job(path.name))
            except HTTPException:
                continue
        result.sort(key=lambda job: job.get("created_at", ""), reverse=True)
        return result[:limit] if limit else result

    def start(self, body):
        # Validate before making a job directory or launching any process.
        self.draft(body)
        directory = _directory(self.root, "worlds/workshop-runs")
        with _lock(directory / ".launch.lock"):
            self._available(directory)
            saved = self.save(body)
            ident = saved["id"]
            jobdir = directory / ident
            jobdir.mkdir()
            source = self.root / "config/worlds" / (ident + ".toml")
            cfg = config.load(source)
            # The worker config remains movable within its own output directory.
            worker_text = _patch_toml(source.read_text(), {
                "terrain.world_file": os.path.relpath(cfg.terrain.world_file, jobdir)})
            (jobdir / "config.toml").write_text(worker_text)
            status = {"id": ident, "label": cfg.run.label, "status": "queued", "year": 0,
                      "target_year": cfg.run.years, "created_at": _now(), "updated_at": _now(),
                      "world": body["world"], "pid": os.getpid(), "control_version": 1,
                      "settings": {key: cfg.describe()[key] for key in FIELD_MAP}}
            return self._launch(jobdir, status)

    def _available(self, directory):
        from .workshop_autopilot import active_pipeline
        if active_pipeline(self.root):
            raise HTTPException(409, "Autopilot is running; use its Pause control before starting another simulation")
        if any(job["status"] in ACTIVE for job in self.jobs(limit=None)):
            raise HTTPException(409, "A workshop simulation is already running")
        with _lock(directory / ".worker.lock"):
            pass

    def _launch(self, jobdir, status):
        ident = jobdir.name
        status = {**status, "status": "queued", "pid": os.getpid(), "control_version": 1, "updated_at": _now()}
        status.pop("error", None)
        _write_json(jobdir / "status.json", status)
        command = [sys.executable, "-m", "mores.worldui", "--run-job", ident, "--root", str(self.root)]
        if sys.platform == "darwin" and shutil.which("caffeinate"):
            command = [shutil.which("caffeinate"), "-i", *command]
        environment = os.environ.copy()
        environment["PYTHONPATH"] = str(Path(__file__).resolve().parent.parent)
        try:
            with (jobdir / "worker.log").open("a") as log:
                process = subprocess.Popen(command, cwd=self.root, env=environment,
                                           stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                           start_new_session=True, close_fds=True)
            _write_json(jobdir / "status.json", {**status, "pid": process.pid})
        except OSError:
            _write_json(jobdir / "status.json", {**status, "status": "failed", "error": "Could not start the simulation worker"})
            raise HTTPException(500, "Could not start the simulation worker") from None
        return self.job(ident)

    def stop(self, ident, body):
        if body:
            raise HTTPException(422, "Stop does not accept settings")
        jobdir = _artifact(self.root, "worlds/workshop-runs", ident)
        with _lock(jobdir.parent / ".launch.lock"):
            job = self.job(ident)
            if job["status"] == "stopping":
                return job
            if not job["capabilities"]["stop"]:
                raise HTTPException(409, "This run cannot be stopped here")
            _write_json(jobdir / "stop.request", {"requested_at": _now()})
            return self.job(ident)

    def resume(self, ident, body):
        if body:
            raise HTTPException(422, "Resume retains the saved conditions")
        jobdir = _artifact(self.root, "worlds/workshop-runs", ident)
        with _lock(jobdir.parent / ".launch.lock"):
            if not self.job(ident)["capabilities"]["resume"]:
                raise HTTPException(409, "This run is not available to resume")
            self._available(jobdir.parent)
            (jobdir / "stop.request").unlink(missing_ok=True)
            return self._launch(jobdir, _read_json(jobdir / "status.json"))

    def continue_job(self, ident, body):
        years, label = body.get("years"), body.get("name", "The next age")
        if set(body) - {"years", "name"} or type(years) is not int or not 1 <= years <= 5000:
            raise HTTPException(422, "Continue for 1–5,000 additional years")
        if not isinstance(label, str) or not label.strip() or len(label) > 80 or any(ord(c) < 32 for c in label):
            raise HTTPException(422, "Use a name of 1–80 characters")
        parent = _artifact(self.root, "worlds/workshop-runs", ident)
        with _lock(parent.parent / ".launch.lock"):
            previous = self.job(ident)
            if not previous["capabilities"]["continue"]:
                raise HTTPException(409, "Finish this run before continuing its history")
            self._available(parent.parent)
            sim, _, _ = checkpoint.load(parent / "checkpoint.mores")
            if sim.year != previous["target_year"] or sim.year + years > 100000:
                raise HTTPException(409, "The saved endpoint cannot be continued to that year")
            child = _unique(label.strip())
            jobdir = parent.parent / child
            jobdir.mkdir()
            cfg = replace(sim.cfg, run=replace(sim.cfg.run, years=sim.year + years, label=label.strip()))
            # Geography is embedded in the origin, so continuation survives a
            # moved source bundle. The parent's conditions and RNG are retained.
            text = _patch_toml(_effective_template(sim.cfg), {
                "run.years": cfg.run.years, "run.label": cfg.run.label,
                "terrain.world_file": cfg.terrain.world_file})
            (jobdir / "config.toml").write_text(text)
            if replace(config.load(jobdir / "config.toml"), source=cfg.source) != cfg:
                raise ValueError("Continuation settings did not preserve the parent's conditions")
            shutil.copyfile(parent / "checkpoint.mores", jobdir / "origin.mores")
            status = {"id": child, "label": label.strip(), "year": sim.year, "start_year": sim.year,
                      "target_year": cfg.run.years, "parent_job_id": ident,
                      "parent_checkpoint_sha256": hashlib.sha256((jobdir / "origin.mores").read_bytes()).hexdigest(),
                      "world": previous.get("world"), "created_at": _now(), "settings": self.settings(cfg)}
            return self._launch(jobdir, status)


def _configured_origin():
    value = os.environ.get('MORES_WORKSHOP_ORIGIN', '')
    if not value:
        return None
    parsed = urlsplit(value)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password
            or parsed.path not in ('', '/') or parsed.query or parsed.fragment):
        raise HTTPException(503, 'The configured Workshop origin is invalid')
    return parsed


def _trusted_host(request: Request):
    configured = _configured_origin()
    if request.url.hostname not in TRUSTED_HOSTS and not (configured and request.url.netloc == configured.netloc):
        raise HTTPException(403, "Open the workshop using its configured address")


def _trusted_origin(request):
    origin = request.headers.get("origin")
    own = urlsplit(str(request.base_url))
    # A browser's WebSocket Origin retains the page's HTTP scheme.
    if own.scheme in ('ws', 'wss'):
        own = own._replace(scheme={'ws': 'http', 'wss': 'https'}[own.scheme])
    configured = _configured_origin()
    if configured and own.netloc == configured.netloc:
        own = configured
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "Open the workshop directly to change settings")
    if origin:
        parsed = urlsplit(origin)
        if (parsed.scheme, parsed.netloc) != (own.scheme, own.netloc):
            raise HTTPException(403, "Workshop changes must come from this site")


async def _body(request):
    _trusted_origin(request)
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > MAX_REQUEST:
            raise HTTPException(413, "Workshop request is too large")
    try:
        result = json.loads(data)
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(422, "Send a JSON workshop request") from None
    if not isinstance(result, dict):
        raise HTTPException(422, "Workshop request must be an object")
    return result


def create_router(root: Path, base_config: config.Config):
    workshop = Workshop(root, base_config)
    router = APIRouter(prefix="/api/workshop", dependencies=[Depends(_trusted_host)])

    @router.get("")
    def describe():
        return workshop.describe()

    @router.get("/map")
    def map_world(world: str, year: int = 0):
        return workshop.map({"world": world, "year": year})

    @router.get("/geography")
    def geography(request: Request, world: str, sha256: str):
        return workshop.geography(world, sha256, request)

    @router.post("/preview")
    async def preview(request: Request):
        return await run_in_threadpool(workshop.map, await _body(request), settlements=True)

    @router.post("/save")
    async def save(request: Request):
        return await run_in_threadpool(workshop.save, await _body(request))

    @router.get("/configs/{ident}")
    def download(ident: str):
        path = workshop.config_path(ident)
        return FileResponse(path, media_type="application/toml", filename=path.name)

    @router.get("/configs/{ident}/settings")
    def settings(ident: str):
        return workshop.saved_settings(ident)

    @router.get("/library")
    def library():
        return workshop.library()

    @router.post("/run")
    async def start(request: Request):
        return await run_in_threadpool(workshop.start, await _body(request))

    @router.get("/jobs/{ident}")
    def job(ident: str):
        return workshop.job(ident)

    @router.post("/jobs/{ident}/stop")
    async def stop(ident: str, request: Request):
        return await run_in_threadpool(workshop.stop, ident, await _body(request))

    @router.post("/jobs/{ident}/resume")
    async def resume(ident: str, request: Request):
        return await run_in_threadpool(workshop.resume, ident, await _body(request))

    @router.post("/jobs/{ident}/continue")
    async def continue_job(ident: str, request: Request):
        return await run_in_threadpool(workshop.continue_job, ident, await _body(request))

    from . import workshop_autopilot, workshop_community, workshop_ecology, workshop_generation, workshop_history, workshop_life
    workshop_generation.install_routes(router, workshop)
    workshop_history.install_routes(router, workshop)
    workshop_autopilot.install_routes(router, workshop)
    workshop_ecology.install_routes(router, workshop)
    workshop_community.install_routes(router, workshop)
    workshop_life.install_routes(router, workshop)

    @router.get("/jobs/{ident}/{artifact}")
    def output(ident: str, artifact: str):
        names = {"snapshot": ("snapshot.json", "application/json"),
                 "checkpoint": ("checkpoint.mores", "application/octet-stream"),
                 "config": ("config.toml", "application/toml"),
                 "narrative": ("narrative.jsonl", "application/x-ndjson"),
                 "events": ("events.jsonl", "application/x-ndjson")}
        if artifact not in names:
            raise HTTPException(404, "No such workshop output")
        directory = _artifact(workshop.root, "worlds/workshop-runs", ident)
        filename, kind = names[artifact]
        path = _inside(directory, directory / filename)
        if not path.is_file():
            raise HTTPException(404, "This output is not ready")
        if artifact == 'snapshot':
            value = _read_json(path)
            names = place_names.for_job(workshop, ident)
            value = names.project(value, value['year'])
            value['names'] = names.index(value['year'])
            return JSONResponse(value, headers={'Content-Disposition': f'attachment; filename="{ident}-snapshot.json"'})
        return FileResponse(path, media_type=kind, filename=ident + "-" + filename)

    return router


def _trim_journal(path, through_year):
    if not path.exists():
        return
    descriptor, temporary = tempfile.mkstemp(prefix=".journal-", dir=path.parent)
    try:
        with path.open() as source, os.fdopen(descriptor, "w") as target:
            for line in source:
                try:
                    event = json.loads(line)
                except ValueError:
                    if not line.endswith("\n"):
                        break  # An interrupted final write was never committed.
                    raise ValueError("Invalid completed history record") from None
                if event.get("recorded_year", event["year"]) <= through_year:
                    target.write(line)
            target.flush()
            os.fsync(target.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def run_job(root, ident, *, guard=None, on_progress=None):
    """Run or resume one durable job. Replaying a completed command is harmless."""
    root = Path(root).resolve()
    directory = _artifact(root, "worlds/workshop-runs", ident)
    status_path = directory / "status.json"
    progress = _read_json(status_path)
    started = time.monotonic()
    try:
        with _lock(directory.parent / ".worker.lock"):
            with _lock(directory.parent / ".launch.lock", blocking=True):
                progress = _read_json(status_path)
                if progress["status"] == "complete":
                    return 0
                progress.update(status="running", pid=os.getpid(), updated_at=_now())
                _write_json(status_path, progress)
            saved = directory / "checkpoint.mores"
            if saved.exists():
                sim, tracker, _ = checkpoint.load(saved)
            elif progress.get("parent_job_id"):
                origin = directory / "origin.mores"
                if not origin.is_file() or hashlib.sha256(origin.read_bytes()).hexdigest() != progress.get("parent_checkpoint_sha256"):
                    raise ValueError("Continuation origin is missing or differs from its pinned parent")
                sim, tracker, _ = checkpoint.load(origin)
                cfg = config.load(directory / "config.toml")
                from .workshop_history import _semantic_config
                if sim.year != progress["start_year"] or _semantic_config(sim.cfg) != _semantic_config(cfg):
                    raise ValueError("Continuation origin conditions differ from the saved setup")
                sim.cfg = cfg
                tracker.cfg = cfg
            else:
                cfg = config.load(directory / "config.toml")
                sim, tracker = Simulation(cfg), NarrativeTracker(cfg)
            # Resume only through the last complete checkpoint. Events written
            # after it before an interruption are replayed deterministically.
            for filename in ("events.jsonl", "narrative.jsonl"):
                _trim_journal(directory / filename, sim.year if saved.exists() or progress.get("parent_job_id") else -1)
            with (directory / "events.jsonl").open("a") as events_out, (directory / "narrative.jsonl").open("a") as narrative_out:
                def narrate(values):
                    for value in values:
                        narrative_out.write(json.dumps({**asdict(value), "recorded_year": sim.year},
                                                       ensure_ascii=False, allow_nan=False) + "\n")

                if not saved.exists():
                    if sim.year == 0:
                        narrate(tracker.initial(sim))
                    narrative_out.flush()
                    os.fsync(narrative_out.fileno())
                    checkpoint.save(sim, saved, narrator=tracker)
                while sim.year < progress["target_year"]:
                    if (directory / "stop.request").exists() or (guard and not guard()):
                        break
                    events = sim.step()
                    events_out.write(json.dumps(asdict(events), default=_json_default,
                                                ensure_ascii=False, allow_nan=False) + "\n")
                    narrate(tracker.observe(sim, events))
                    if sim.year % 10 == 0 or sim.year == progress["target_year"]:
                        events_out.flush()
                        narrative_out.flush()
                        os.fsync(events_out.fileno())
                        os.fsync(narrative_out.fileno())
                        checkpoint.save(sim, saved, narrator=tracker)
                        progress.update(year=sim.year, population=int(sim.pop.living().size),
                                        settlements=int(sim.st.living().size), updated_at=_now(),
                                        elapsed_seconds=round(time.monotonic() - started, 2))
                        _write_json(status_path, progress)
                        if on_progress:
                            on_progress(dict(progress))
                # A cooperative stop commits the current year, including journals,
                # before reporting paused. Resume never rerolls people or weather.
                events_out.flush()
                narrative_out.flush()
                os.fsync(events_out.fileno())
                os.fsync(narrative_out.fileno())
                checkpoint.save(sim, saved, narrator=tracker)
            _write_json(directory / "snapshot.json", state.snapshot(sim))
            progress.update(status="complete" if sim.year == progress["target_year"] else "paused",
                            year=sim.year, population=int(sim.pop.living().size),
                            settlements=int(sim.st.living().size), updated_at=_now(),
                            elapsed_seconds=round(time.monotonic() - started, 2))
            _write_json(status_path, progress)
            if on_progress:
                on_progress(dict(progress))
        return 0
    except HTTPException:
        # A duplicate invocation cannot acquire ownership and must leave the
        # active worker's status untouched.
        raise
    except Exception as exc:
        progress.update(status="failed", updated_at=_now(), error=f"Simulation worker failed ({type(exc).__name__}); saved progress is retained.")
        _write_json(status_path, progress)
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-job", required=True)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    args = parser.parse_args()
    raise SystemExit(run_job(args.root, args.run_job))
