"""deterministic, run-scoped terrain with no model or network.

three backends fill the same two tables (`region`, `settlement_region`) and
downstream only ever reads `region.kind` through `regions_for`:

  painter    — the phase-2 layout: a coast band, a river polyline, voronoi
               sites. regions are shapes, assignment is geometry.
  elevation  — the phase-7 generator: seeded fBm elevation and moisture over
               a grid, sea level from a target land fraction, rivers from
               downhill flow accumulation, regions as connected components of
               classified cells. every region row carries its cell list, so
               later settlements are assigned from the stored rows alone —
               no recomputation, no migration.
  worldengine — immutable imported layers, adapted to the same field and
                regions; native geography is retained for downstream consumers.

this module stays engine-importable on purpose: phase 7's weather derives
from the same field, inside the tick, with no database anywhere near it.
"""

from __future__ import annotations

import json
import math
import random
from dataclasses import dataclass, field as data_field

import numpy as np

from .config import TerrainCfg, WorldCfg


_EDGES = ("west", "east", "south", "north")


def _point_on_edge(edge: str, along: float, world: WorldCfg) -> tuple[float, float]:
    if edge == "west":
        return 0.0, along * world.height
    if edge == "east":
        return world.width, along * world.height
    if edge == "south":
        return along * world.width, 0.0
    return along * world.width, world.height


def _opposite(edge: str) -> str:
    return {"west": "east", "east": "west", "south": "north", "north": "south"}[edge]


def _layout(seed: int, world: WorldCfg, terrain: TerrainCfg) -> list[dict]:
    """the painter's persisted region specification, stable across processes."""
    rng = random.Random(seed ^ 0x5445525241494E)
    coast_edge = _EDGES[rng.randrange(len(_EDGES))]
    regions: list[dict] = []
    next_id = 0

    if terrain.coast_halfwidth > 0:
        regions.append({
            "id": next_id,
            "kind": "coast",
            "detail": {"edge": coast_edge, "halfwidth": terrain.coast_halfwidth},
        })
        next_id += 1

    if terrain.river_halfwidth > 0:
        source = rng.random()
        mouth = rng.random()
        points = []
        for index in range(9):
            t = index / 8
            along = source + (mouth - source) * t
            if index not in (0, 8):
                along = min(1.0, max(0.0, along + rng.uniform(-0.09, 0.09)))
            from_x, from_y = _point_on_edge(_opposite(coast_edge), along, world)
            to_x, to_y = _point_on_edge(coast_edge, along, world)
            points.append([
                from_x + (to_x - from_x) * t,
                from_y + (to_y - from_y) * t,
            ])
        regions.append({
            "id": next_id,
            "kind": "river_valley",
            "detail": {"halfwidth": terrain.river_halfwidth, "points": points},
        })
        next_id += 1

    for site in range(terrain.sites):
        regions.append({
            "id": next_id,
            "kind": terrain.kinds[rng.randrange(len(terrain.kinds))],
            "detail": {
                "site": [rng.uniform(0.0, world.width), rng.uniform(0.0, world.height)],
                "site_index": site,
            },
        })
        next_id += 1
    return regions


def _edge_distance(edge: str, x: float, y: float, world: WorldCfg) -> float:
    if edge == "west":
        return x
    if edge == "east":
        return world.width - x
    if edge == "south":
        return y
    return world.height - y


def _segment_distance(
    x: float, y: float, start: list[float], end: list[float]
) -> float:
    dx, dy = end[0] - start[0], end[1] - start[1]
    if dx == 0 and dy == 0:
        return math.hypot(x - start[0], y - start[1])
    t = ((x - start[0]) * dx + (y - start[1]) * dy) / (dx * dx + dy * dy)
    t = min(1.0, max(0.0, t))
    return math.hypot(x - (start[0] + t * dx), y - (start[1] + t * dy))


def _region_at(regions: list[dict], x: float, y: float, world: WorldCfg) -> int:
    coast = next((r for r in regions if r["kind"] == "coast"), None)
    if coast and _edge_distance(coast["detail"]["edge"], x, y, world) <= coast["detail"]["halfwidth"]:
        return coast["id"]

    river = next((r for r in regions if r["kind"] == "river_valley"), None)
    if river:
        points = river["detail"]["points"]
        distance = min(
            _segment_distance(x, y, start, end)
            for start, end in zip(points, points[1:])
        )
        if distance <= river["detail"]["halfwidth"]:
            return river["id"]

    sites = [r for r in regions if "site" in r["detail"]]
    return min(
        sites,
        key=lambda r: (
            (x - r["detail"]["site"][0]) ** 2 + (y - r["detail"]["site"][1]) ** 2,
            r["id"],
        ),
    )["id"]


# --------------------------------------------------------------------------
# the elevation backend (phase 7)
# --------------------------------------------------------------------------

_SEA = 255  # cell code for below-sea-level; never a region kind


def _bilinear(lattice: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    """upsample a coarse lattice to `shape` by bilinear interpolation."""
    h, w = shape
    lh, lw = lattice.shape
    ys = np.linspace(0.0, lh - 1.0, h)
    xs = np.linspace(0.0, lw - 1.0, w)
    y0 = np.floor(ys).astype(np.int64)
    x0 = np.floor(xs).astype(np.int64)
    y1 = np.minimum(y0 + 1, lh - 1)
    x1 = np.minimum(x0 + 1, lw - 1)
    fy = (ys - y0)[:, None]
    fx = (xs - x0)[None, :]
    a = lattice[np.ix_(y0, x0)]
    b = lattice[np.ix_(y0, x1)]
    c = lattice[np.ix_(y1, x0)]
    d = lattice[np.ix_(y1, x1)]
    top = a + (b - a) * fx
    bottom = c + (d - c) * fx
    return top + (bottom - top) * fy


def _fbm(rng: np.random.Generator, shape: tuple[int, int], octaves: int = 5) -> np.ndarray:
    """fractal value noise in [0, 1]: coarse seeded lattices summed at
    halving amplitude. numpy only, no new dependency."""
    out = np.zeros(shape)
    amplitude, total = 1.0, 0.0
    for octave in range(octaves):
        side = 4 * (2 ** octave) + 1
        out += amplitude * _bilinear(rng.random((side, side)), shape)
        total += amplitude
        amplitude *= 0.55
    out -= out.min()
    peak = out.max()
    return out / peak if peak > 0 else out


def _flow_accumulation(elevation: np.ndarray) -> np.ndarray:
    """d8 flow: every cell drains to its lowest strictly-lower neighbour, and
    rain falling everywhere accumulates downhill. rivers are the high-
    accumulation lines this carves."""
    h, w = elevation.shape
    best = np.full((h, w), np.inf)
    target = np.full((h, w), -1, dtype=np.int64)
    index = np.arange(h * w).reshape(h, w)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dy == 0 and dx == 0:
                continue
            ys = slice(max(0, dy), h + min(0, dy))
            xs = slice(max(0, dx), w + min(0, dx))
            nys = slice(max(0, -dy), h + min(0, -dy))
            nxs = slice(max(0, -dx), w + min(0, -dx))
            neighbour = elevation[nys, nxs]
            better = neighbour < best[ys, xs]
            best[ys, xs] = np.where(better, neighbour, best[ys, xs])
            target[ys, xs] = np.where(better, index[nys, nxs], target[ys, xs])
    flat = elevation.ravel()
    sinks = best.ravel() >= flat
    drain = np.where(sinks, -1, target.ravel())
    accumulation = np.ones(h * w)
    for i in np.argsort(-flat, kind="stable"):
        t = drain[i]
        if t >= 0:
            accumulation[t] += accumulation[i]
    return accumulation.reshape(h, w)


def _smooth_kinds(kinds: np.ndarray, protected: np.ndarray) -> np.ndarray:
    """one 3x3 majority pass over the soft kinds, so classification noise
    does not shatter into hundreds of one-cell regions. coast, river and sea
    cells are structural and never rewritten."""
    h, w = kinds.shape
    out = kinds.copy()
    for r in range(h):
        for c in range(w):
            if protected[r, c]:
                continue
            votes: dict[int, int] = {}
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    y, x = r + dy, c + dx
                    if 0 <= y < h and 0 <= x < w and not protected[y, x]:
                        k = int(kinds[y, x])
                        votes[k] = votes.get(k, 0) + 1
            top = max(votes.values())
            winners = [k for k, v in votes.items() if v == top]
            if int(kinds[r, c]) not in winners:
                out[r, c] = winners[0]
    return out


_ORTHOGONAL = ((-1, 0), (1, 0), (0, -1), (0, 1))
_DIAGONAL = _ORTHOGONAL + ((-1, -1), (-1, 1), (1, -1), (1, 1))


def _prune_specks(mask: np.ndarray, min_cells: int) -> np.ndarray:
    """drop 8-connected components of `mask` smaller than min_cells."""
    h, w = mask.shape
    seen = np.zeros_like(mask)
    out = mask.copy()
    for r in range(h):
        for c in range(w):
            if not mask[r, c] or seen[r, c]:
                continue
            stack = [(r, c)]
            seen[r, c] = True
            component = [(r, c)]
            while stack:
                y, x = stack.pop()
                for dy, dx in _DIAGONAL:
                    ny, nx = y + dy, x + dx
                    if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        stack.append((ny, nx))
                        component.append((ny, nx))
            if len(component) < min_cells:
                for y, x in component:
                    out[y, x] = False
    return out


def _components(kinds: np.ndarray) -> np.ndarray:
    """same-kind component labels, row-major and deterministic.

    areas are 4-connected; rivers are LINES that flow accumulation draws
    diagonally as often as not, so they connect through corners too — without
    that, one river shatters into dozens of single-cell regions.
    """
    h, w = kinds.shape
    labels = np.full((h, w), -1, dtype=np.int32)
    next_label = 0
    for r in range(h):
        for c in range(w):
            if labels[r, c] >= 0:
                continue
            kind = kinds[r, c]
            steps = _DIAGONAL if kind == _RIVER else _ORTHOGONAL
            stack = [(r, c)]
            labels[r, c] = next_label
            while stack:
                y, x = stack.pop()
                for dy, dx in steps:
                    ny, nx = y + dy, x + dx
                    if 0 <= ny < h and 0 <= nx < w and labels[ny, nx] < 0 \
                            and kinds[ny, nx] == kind:
                        labels[ny, nx] = next_label
                        stack.append((ny, nx))
            next_label += 1
    return labels


@dataclass
class ElevationField:
    """the generated world: grids plus the persistable region spec.

    `labels` covers EVERY cell — sea cells are snapped to their nearest land
    region — so settlement assignment is a plain grid lookup forever.
    """

    world: WorldCfg
    elevation: np.ndarray   # (h, w) in [0, 1]
    moisture: np.ndarray    # (h, w) in [0, 1]
    sea_level: float
    sea: np.ndarray         # (h, w) bool
    kinds: np.ndarray       # (h, w) uint8 codes into _KIND_NAMES (or _SEA)
    labels: np.ndarray      # (h, w) int32 region id, full cover
    regions: list[dict]     # [{id, kind, detail}] as persisted
    source: dict = data_field(default_factory=dict)
    layers: dict[str, np.ndarray] = data_field(default_factory=dict)

    def cell_of(self, x: float, y: float) -> tuple[int, int]:
        h, w = self.labels.shape
        c = min(w - 1, max(0, int(x / self.world.width * w)))
        r = min(h - 1, max(0, int(y / self.world.height * h)))
        return r, c

    def region_at(self, x: float, y: float) -> int:
        r, c = self.cell_of(x, y)
        return int(self.labels[r, c])


_KIND_NAMES = ("coast", "river_valley", "uplands", "marsh", "forest", "plain")
_COAST, _RIVER, _UPLANDS, _MARSH, _FOREST, _PLAIN = range(6)


def build_field(seed: int, world: WorldCfg, terrain: TerrainCfg) -> ElevationField:
    """the whole generated world from (seed, config) — pure and deterministic."""
    if terrain.generator == "worldengine":
        from .worldgen import load_field
        return load_field(terrain.world_file, terrain.world_sha256, world)
    rng = np.random.default_rng(seed ^ 0x454C455641544E)
    h = max(16, int(round(world.height)))
    w = max(16, int(round(world.width)))
    elevation = _fbm(rng, (h, w))
    moisture = _fbm(rng, (h, w))

    sea_level = float(np.quantile(elevation, 1.0 - terrain.land_fraction))
    sea = elevation <= sea_level
    land = ~sea

    accumulation = _flow_accumulation(elevation)

    kinds = np.full((h, w), _SEA, dtype=np.int16)
    # coast: land touching sea (8-neighbourhood)
    near_sea = np.zeros((h, w), dtype=bool)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dy == 0 and dx == 0:
                continue
            ys = slice(max(0, dy), h + min(0, dy))
            xs = slice(max(0, dx), w + min(0, dx))
            nys = slice(max(0, -dy), h + min(0, -dy))
            nxs = slice(max(0, -dx), w + min(0, -dx))
            near_sea[ys, xs] |= sea[nys, nxs]
    coast = land & near_sea
    kinds[coast] = _COAST

    open_land = land & ~coast
    if open_land.any():
        threshold = float(
            np.quantile(accumulation[open_land], 1.0 - terrain.river_share)
        )
        river = open_land & (accumulation >= threshold)
        # a river is a LINE: an isolated high-accumulation cell is a local
        # drainage quirk, not a waterway worth a region of its own
        river = _prune_specks(river, min_cells=3)
        kinds[river] = _RIVER
        open_land &= ~river

    if open_land.any():
        high = float(np.quantile(elevation[open_land], 1.0 - terrain.upland_share))
        uplands = open_land & (elevation >= high)
        kinds[uplands] = _UPLANDS
        open_land &= ~uplands

    if open_land.any():
        low = elevation < float(np.median(elevation[land]))
        lowland = open_land & low
        if lowland.any():
            wet = float(np.quantile(moisture[lowland], 1.0 - terrain.marsh_share))
            marsh = lowland & (moisture >= wet)
            kinds[marsh] = _MARSH
            open_land &= ~marsh
    if open_land.any():
        wooded = float(np.quantile(moisture[open_land], 1.0 - terrain.forest_share))
        kinds[open_land & (moisture >= wooded)] = _FOREST
        kinds[open_land & (moisture < wooded)] = _PLAIN

    protected = sea | coast | (kinds == _RIVER)
    kinds = _smooth_kinds(kinds, protected)

    return field_from_kinds(world, elevation, moisture, sea_level, sea, kinds)


def field_from_kinds(world, elevation, moisture, sea_level, sea, kinds):
    """Shared region topology for generated and imported numeric terrain."""
    h, w = kinds.shape
    land = ~sea

    labels = _components(np.where(sea, _SEA, kinds))

    # snap every sea cell to its nearest land region (multi-source bfs from
    # land), so the label grid covers the whole world
    if sea.any() and land.any():
        frontier = [tuple(p) for p in np.argwhere(land)]
        snapped = labels.copy()
        seen = land.copy()
        while frontier:
            next_frontier = []
            for r, c in frontier:
                for ny, nx in ((r - 1, c), (r + 1, c), (r, c - 1), (r, c + 1)):
                    if 0 <= ny < h and 0 <= nx < w and not seen[ny, nx]:
                        seen[ny, nx] = True
                        snapped[ny, nx] = snapped[r, c]
                        next_frontier.append((ny, nx))
            frontier = next_frontier
        labels = snapped

    # dense region ids over land components only, in first-appearance order
    order: dict[int, int] = {}
    for label in labels.ravel().tolist():
        if label not in order:
            order[label] = len(order)
    dense = np.vectorize(order.__getitem__, otypes=[np.int32])(labels)

    regions: list[dict] = []
    for raw, region_id in order.items():
        cells = np.flatnonzero(labels.ravel() == raw)
        # a component's cells may include snapped sea cells; its kind comes
        # from a land cell of the component
        member_kinds = kinds.ravel()[cells]
        land_cells = cells[member_kinds != _SEA]
        kind_code = int(kinds.ravel()[land_cells[0]]) if land_cells.size else _PLAIN
        rows = (cells // w + 0.5) / h * world.height
        cols = (cells % w + 0.5) / w * world.width
        regions.append(
            {
                "id": region_id,
                "kind": _KIND_NAMES[kind_code],
                "detail": {
                    "grid": [h, w],
                    "cells": cells.tolist(),
                    "cell_count": int(cells.size),
                    "mean_elevation": round(float(elevation.ravel()[cells].mean()), 4),
                    "mean_moisture": round(float(moisture.ravel()[cells].mean()), 4),
                    "centroid": [round(float(cols.mean()), 2), round(float(rows.mean()), 2)],
                },
            }
        )

    return ElevationField(
        world=world,
        elevation=elevation,
        moisture=moisture,
        sea_level=sea_level,
        sea=sea,
        kinds=kinds,
        labels=dense,
        regions=regions,
    )


def _grid_region_at(regions: list[dict], x: float, y: float, world: WorldCfg) -> int:
    """assignment from STORED elevation rows: a plain cell lookup."""
    h, w = regions[0]["detail"]["grid"]
    c = min(w - 1, max(0, int(x / world.width * w)))
    r = min(h - 1, max(0, int(y / world.height * h)))
    index = r * w + c
    for region in regions:
        if index in region["_cellset"]:
            return region["id"]
    return regions[0]["id"]


def _prepare_stored(regions: list[dict]) -> bool:
    """true when these rows came from the elevation backend; caches cell sets."""
    if not regions or "grid" not in (regions[0].get("detail") or {}):
        return False
    for region in regions:
        if "_cellset" not in region:
            region["_cellset"] = set(region["detail"]["cells"])
    return True


def paint(
    conn, run_id: int, seed: int, world: WorldCfg, terrain: TerrainCfg, *, field=None
) -> dict:
    """paint one run once and assign every settlement currently recorded."""
    with conn.cursor() as cur:
        cur.execute("select count(*) from region where run_id = %s", (run_id,))
        existing = cur.fetchone()[0]
    if existing:
        assign_pending(conn, run_id, world)
        with conn.cursor() as cur:
            cur.execute(
                "select count(*) from settlement_region where run_id = %s", (run_id,)
            )
            assigned = cur.fetchone()[0]
        conn.commit()
        return {
            "regions": existing,
            "settlements": assigned,
            "painted": False,
        }

    if terrain.generator in {"elevation", "worldengine"}:
        if field is None:
            field = build_field(seed, world, terrain)
        elif field.world != world or (terrain.generator == "worldengine" and
                                     getattr(field, "source", {}).get("sha256") != terrain.world_sha256):
            raise ValueError("persisted terrain does not match the run's world identity")
        regions = field.regions
        locate = field.region_at
    else:
        regions = _layout(seed, world, terrain)
        locate = lambda x, y: _region_at(regions, x, y, world)  # noqa: E731

    with conn.cursor() as cur:
        cur.executemany(
            "insert into region (run_id, id, kind, detail) values (%s, %s, %s, %s)",
            [
                (run_id, region["id"], region["kind"], json.dumps(region["detail"]))
                for region in regions
            ],
        )
        cur.execute(
            "select id, x, y from settlement where run_id = %s order by id", (run_id,)
        )
        settlements = cur.fetchall()
        cur.executemany(
            "insert into settlement_region (run_id, settlement_id, region_id) "
            "values (%s, %s, %s)",
            [
                (run_id, settlement_id, locate(x, y))
                for settlement_id, x, y in settlements
            ],
        )
    conn.commit()
    return {"regions": len(regions), "settlements": len(settlements), "painted": True}


def assign_pending(conn, run_id: int, world: WorldCfg) -> int:
    """attach settlements founded after the run's initial terrain paint."""
    with conn.cursor() as cur:
        cur.execute(
            "select id, kind, detail from region where run_id = %s order by id",
            (run_id,),
        )
        regions = [
            {"id": region_id, "kind": kind, "detail": detail}
            for region_id, kind, detail in cur.fetchall()
        ]
        if not regions:
            return 0
        cur.execute(
            "select s.id, s.x, s.y from settlement s "
            "left join settlement_region r "
            "on r.run_id = s.run_id and r.settlement_id = s.id "
            "where s.run_id = %s and r.settlement_id is null order by s.id",
            (run_id,),
        )
        pending = cur.fetchall()
        if _prepare_stored(regions):
            locate = lambda x, y: _grid_region_at(regions, x, y, world)  # noqa: E731
        else:
            locate = lambda x, y: _region_at(regions, x, y, world)  # noqa: E731
        cur.executemany(
            "insert into settlement_region (run_id, settlement_id, region_id) "
            "values (%s, %s, %s)",
            [
                (run_id, settlement_id, locate(x, y))
                for settlement_id, x, y in pending
            ],
        )
    return len(pending)


def regions_for(conn, run_id: int) -> dict[int, dict]:
    """settlement id to its region id and kind: terrain's read interface."""
    with conn.cursor() as cur:
        cur.execute(
            "select s.settlement_id, s.region_id, r.kind "
            "from settlement_region s join region r "
            "on r.run_id = s.run_id and r.id = s.region_id "
            "where s.run_id = %s order by s.settlement_id",
            (run_id,),
        )
        return {
            settlement_id: {"region_id": region_id, "kind": kind}
            for settlement_id, region_id, kind in cur.fetchall()
        }
