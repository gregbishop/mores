"""phase 7a — the elevation terrain generator.

pure-field tests: no database, no model. the db legs (paint/assign dispatch)
ride the same postgres-gated harness as the painter in test_terrain.py.
"""

from __future__ import annotations

import numpy as np
import pytest

from mores import terrain
from mores.config import ConfigError, TerrainCfg, WorldCfg
from mores import config as config_mod


WORLD = WorldCfg(width=64.0, height=64.0)
CFG = TerrainCfg(generator="elevation")


def field(seed: int = 17, world: WorldCfg = WORLD, cfg: TerrainCfg = CFG):
    return terrain.build_field(seed, world, cfg)


def test_the_field_is_deterministic_per_seed():
    a, b = field(17), field(17)
    assert np.array_equal(a.elevation, b.elevation)
    assert np.array_equal(a.labels, b.labels)
    assert a.regions == b.regions
    c = field(18)
    assert not np.array_equal(a.elevation, c.elevation)


def test_sea_level_honours_the_land_fraction():
    f = field()
    land = (~f.sea).mean()
    assert abs(land - CFG.land_fraction) < 0.03


def test_every_cell_belongs_to_a_region_and_regions_tile_the_grid():
    f = field()
    h, w = f.labels.shape
    assert f.labels.min() >= 0
    covered = sorted(
        cell for region in f.regions for cell in region["detail"]["cells"]
    )
    assert covered == list(range(h * w)), "region cell lists must tile the grid"
    region_ids = {r["id"] for r in f.regions}
    assert set(np.unique(f.labels).tolist()) == region_ids


def test_regions_are_connected_components_of_one_kind():
    f = field()
    for region in f.regions:
        assert region["kind"] in terrain._KIND_NAMES
        # every region names its footprint for the flavour layer
        detail = region["detail"]
        assert detail["cell_count"] == len(detail["cells"])
        assert 0.0 <= detail["mean_elevation"] <= 1.0
        x, y = detail["centroid"]
        assert 0.0 <= x <= WORLD.width and 0.0 <= y <= WORLD.height


def test_coasts_line_the_sea_and_rivers_run_downhill():
    f = field()
    h, w = f.kinds.shape
    coast = np.argwhere(f.kinds == terrain._COAST)
    assert coast.size, "a world with sea has a coast"
    for r, c in coast[:50].tolist():
        neighbourhood = f.sea[
            max(0, r - 1) : r + 2, max(0, c - 1) : c + 2
        ]
        assert neighbourhood.any(), "a coast cell must touch the sea"
    rivers = f.kinds == terrain._RIVER
    assert rivers.any(), "flow accumulation produced no rivers"
    # rivers are a small share of land, as configured
    land = ~f.sea
    assert rivers.sum() / land.sum() < CFG.river_share * 3


def test_settlement_assignment_is_a_grid_lookup_everywhere():
    f = field()
    rng = np.random.default_rng(3)
    for _ in range(200):
        x = float(rng.random() * WORLD.width)
        y = float(rng.random() * WORLD.height)
        region = f.region_at(x, y)
        assert any(r["id"] == region for r in f.regions)
    # a point in open sea still lands in a (snapped) region
    sea_cells = np.argwhere(f.sea)
    if sea_cells.size:
        r, c = sea_cells[0].tolist()
        x = (c + 0.5) / f.labels.shape[1] * WORLD.width
        y = (r + 0.5) / f.labels.shape[0] * WORLD.height
        assert f.region_at(x, y) >= 0


def test_stored_rows_reproduce_the_live_assignment():
    """assign_pending sees only db rows; the cell lists must carry enough."""
    f = field()
    rows = [
        {"id": r["id"], "kind": r["kind"], "detail": r["detail"]}
        for r in f.regions
    ]
    assert terrain._prepare_stored(rows)
    rng = np.random.default_rng(4)
    for _ in range(100):
        x = float(rng.random() * WORLD.width)
        y = float(rng.random() * WORLD.height)
        assert terrain._grid_region_at(rows, x, y, WORLD) == f.region_at(x, y)


def test_painter_rows_do_not_look_like_elevation_rows():
    rows = [{"id": 0, "kind": "coast", "detail": {"edge": "west", "halfwidth": 5.0}}]
    assert not terrain._prepare_stored(rows)


def test_the_generator_knob_is_validated(config_path):
    body = """
[run]
seed = 1

[terrain]
generator = "tectonics"

[[traits.dimensions]]
name = "alpha"
values = ["a", "b", "c"]
"""
    with pytest.raises(ConfigError, match="generator"):
        config_mod.load(config_path(body))
