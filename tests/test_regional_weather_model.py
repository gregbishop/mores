"""Local climate drives deterministic, seasonal weather without a simulation RNG."""

from dataclasses import replace
import json

import numpy as np
import pytest

from mores.config import WeatherCfg, WorldCfg
from mores.terrain import ElevationField
from mores import weather


def climate(*, temperature=.55, rain=.6, moisture=.6, elevation=.4, size=40):
    shape = (size, size)
    values = lambda value: np.full(shape, value, dtype=float)
    return ElevationField(
        world=WorldCfg(width=100, height=100),
        elevation=values(elevation), moisture=values(moisture), sea_level=.2,
        sea=np.zeros(shape, dtype=bool), kinds=np.full(shape, 5, dtype=np.int16),
        labels=np.zeros(shape, dtype=np.int32), regions=[],
        source={"generator": "worldengine"},
        layers={"temperature": values(temperature),
                "precipitation": values(rain * 2 - 1),
                "humidity": values(moisture), "river_map": values(0)},
    )


def settings(**changes):
    return replace(WeatherCfg(), enabled=True, regional=True, **changes)


def at(field, *, cfg=None, seed=17, year=20, x=(50,), y=(25,)):
    return weather.sample(field, weather.prepare(field), seed, cfg or settings(),
                          year, np.array(x), np.array(y))


def test_sampling_is_repeatable_order_independent_and_json_safe():
    field = climate()
    first = at(field, x=(10, 50, 80), y=(20, 35, 75))
    assert first == at(field, x=(10, 50, 80), y=(20, 35, 75))
    assert first[::-1] == at(field, x=(80, 50, 10), y=(75, 35, 20))
    assert first[1:2] == at(field, x=(50,), y=(35,))
    assert first != at(field, seed=18, x=(10, 50, 80), y=(20, 35, 75))
    assert json.loads(json.dumps(first, allow_nan=False)) == first
    assert first[0]["model"] == "regional-v1"
    assert first[0]["year"] == 20
    assert first[0]["region_id"] == 0


def test_nearby_places_share_weather_while_distant_places_diverge():
    field = climate()
    prepared = weather.prepare(field)
    series = np.array([
        [r["water_balance_index"] for r in weather.sample(
            field, prepared, 17, settings(regional_variability=1), year,
            np.array([20., 20.1, 80.]), np.array([25., 25.1, 75.]))]
        for year in range(120)
    ])
    near = np.mean(np.abs(series[:, 0] - series[:, 1]))
    far = np.mean(np.abs(series[:, 0] - series[:, 2]))
    assert near < .03
    assert far > .15
    assert far > near * 5


def test_imported_climate_changes_temperature_rain_and_available_moisture():
    cfg = settings(amplitude=0, seasonal_amplitude=0)
    cool_dry = at(climate(temperature=.3, rain=.1, moisture=.1), cfg=cfg)[0]
    warm_wet = at(climate(temperature=.7, rain=.8, moisture=.8), cfg=cfg)[0]
    assert cool_dry["temperature_index"] < warm_wet["temperature_index"]
    assert cool_dry["precipitation_index"] < warm_wet["precipitation_index"]
    assert cool_dry["moisture"] < warm_wet["moisture"]


def test_imported_temperature_is_not_cooled_a_second_time_by_elevation():
    cfg = settings(amplitude=0, seasonal_amplitude=0)
    low = at(climate(elevation=.3), cfg=cfg)[0]
    high = at(climate(elevation=.95), cfg=cfg)[0]
    assert low["temperature_index"] == high["temperature_index"]


def test_seasons_reverse_across_hemispheres():
    field = climate()
    north, south = at(field, cfg=settings(amplitude=0), x=(50, 50), y=(10, 90))
    assert [s["name"] for s in north["seasons"]] == ["spring", "summer", "autumn", "winter"]
    assert north["seasons"][1]["temperature_index"] > north["seasons"][3]["temperature_index"]
    assert south["seasons"][1]["temperature_index"] < south["seasons"][3]["temperature_index"]


def test_cold_winter_snow_melts_in_the_warmer_season():
    row = at(climate(temperature=.3, rain=.7), cfg=settings(amplitude=0), y=(10,))[0]
    summer, winter = row["seasons"][1], row["seasons"][3]
    assert winter["snow_index"] > summer["snow_index"]
    assert summer["melt_index"] > winter["melt_index"]
    assert summer["melt_index"] > 0


def test_normal_spring_thaw_is_not_a_permanent_flood_disaster():
    field = climate(temperature=.3, rain=.7)
    field.layers["river_map"][:] = 1
    cfg = settings(amplitude=0)
    for year in range(60):
        row = at(field, cfg=cfg, year=year, y=(10,))[0]
        assert row["flood_index"] < cfg.flood_threshold


def test_zero_seasonal_amplitude_removes_thermal_seasons():
    row = at(climate(), cfg=settings(seasonal_amplitude=0))[0]
    assert len({s["temperature_index"] for s in row["seasons"]}) == 1


def test_drought_anomaly_is_relative_to_local_climate():
    cfg = settings(seasonal_amplitude=0)
    dry = at(climate(rain=.1, moisture=.1), cfg=cfg)[0]
    wet = at(climate(rain=.9, moisture=.9), cfg=cfg)[0]
    assert dry["water_balance_index"] == wet["water_balance_index"]
    assert dry["capacity_multiplier"] < wet["capacity_multiplier"]


def test_dry_cold_and_hot_land_support_less_than_mild_land():
    cfg = settings(amplitude=0, seasonal_amplitude=0)
    mild = at(climate(), cfg=cfg)[0]["capacity_multiplier"]
    for field in (climate(rain=.03, moisture=.03), climate(temperature=.05),
                  climate(temperature=.98)):
        assert at(field, cfg=cfg)[0]["capacity_multiplier"] < mild


def test_coast_moderates_thermal_seasons_and_rivers_supply_water():
    inland = climate()
    coast = climate()
    coast.sea[:, :20] = True
    coast.layers["river_map"][:] = 1
    cfg = settings(amplitude=0)
    a = at(inland, cfg=cfg, x=(51,), y=(10,))[0]
    b = at(coast, cfg=cfg, x=(51,), y=(10,))[0]
    spread = lambda r: np.ptp([s["temperature_index"] for s in r["seasons"]])
    assert spread(b) < spread(a)
    assert b["riverine"] is True
    assert b["moisture"] > a["moisture"]


@pytest.mark.parametrize("imported", [False, True])
def test_flat_all_land_fields_stay_finite_and_bounded(imported):
    field = climate(temperature=.1, rain=0, moisture=0, elevation=0)
    if not imported:
        field.source = {}
        field.layers = {}
    prepared = weather.prepare(field)
    assert all(isinstance(value, np.ndarray) for value in prepared.values())
    for year in (0, 1, 10000):
        rows = weather.sample(field, prepared, 5, settings(), year,
                              np.array([-10, 0, 50, 100, 150]),
                              np.array([0, 25, 50, 75, 100]))
        json.dumps(rows, allow_nan=False)
        for row in rows:
            for key in ("temperature_index", "precipitation_index", "moisture"):
                assert 0 <= row[key] <= 1
            for key in ("water_balance_index", "flood_index"):
                assert -1 <= row[key] <= 1
            assert .4 <= row["capacity_multiplier"] <= 1.6
            for season in row["seasons"]:
                assert all(0 <= value <= 1 for key, value in season.items() if key != "name")


def test_sampling_no_points_is_empty():
    assert at(climate(), x=(), y=()) == []


def test_legacy_elevation_fields_without_import_metadata_use_fallback_climate():
    field = climate()
    field.layers = {}
    field.source = {}
    expected = at(field)
    del field.layers
    del field.source
    assert at(field) == expected
