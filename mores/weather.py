"""Deterministic regional weather in stylized, unitless climate indices.

WorldEngine provides the long-term climate. Smooth seeded weather varies around
that local baseline, with four seasonal samples, coastal moderation and snowmelt.
These are simulation rules, not Celsius, rainfall measurements or a forecast.
Sampling depends on location and year, never settlement order or the engine RNG.
"""

from __future__ import annotations

import numpy as np

from .terrain import _RIVER


MODEL = "regional-v1"
SEASONS = ("spring", "summer", "autumn", "winter")


def _coastal_influence(sea):
    """Box-average open water once, without wrapping opposite map boundaries."""
    h, w = sea.shape
    radius = max(1, int(round(max(h, w) * .08)))
    integral = np.pad(sea.astype(float), ((1, 0), (1, 0))).cumsum(0).cumsum(1)
    top, bottom = np.maximum(np.arange(h) - radius, 0), np.minimum(np.arange(h) + radius + 1, h)
    left, right = np.maximum(np.arange(w) - radius, 0), np.minimum(np.arange(w) + radius + 1, w)
    total = (integral[bottom[:, None], right] - integral[top[:, None], right]
             - integral[bottom[:, None], left] + integral[top[:, None], left])
    area = (bottom - top)[:, None] * (right - left)
    return np.clip(total / area * 4, 0, 1)


def prepare(field):
    """Cache terrain-only grids; the returned arrays can be checkpointed."""
    h, w = field.elevation.shape
    latitude = np.broadcast_to(1 - 2 * (np.arange(h)[:, None] + .5) / h, (h, w)).copy()
    layers = getattr(field, "layers", {})
    # Native WorldEngine precipitation spans [-1, 1]. Keep temperature on its
    # supplied index: rescaling each world's extrema would erase uniform climate
    # changes, and WorldEngine has already applied its elevation cooling.
    if "temperature" in layers:
        temperature = np.clip(layers["temperature"], 0, 1)
    else:
        temperature = np.clip(.85 - .7 * np.abs(latitude)
                              - .35 * np.maximum(field.elevation - field.sea_level, 0), 0, 1)
    precipitation = (np.clip((layers["precipitation"] + 1) / 2, 0, 1)
                     if "precipitation" in layers else field.moisture.copy())
    river = field.kinds == _RIVER  # Imported river layers preserve thin channels.
    if "river_map" in layers:
        river = river | (layers["river_map"] > 0)
    permeability = (np.clip((layers["permeability"] + 1) / 2, 0, 1)
                    if "permeability" in layers else np.full((h, w), .5))
    return {
        "temperature": temperature,
        "precipitation": precipitation,
        "humidity": np.clip(field.moisture, 0, 1),
        "latitude": latitude,
        "coastal": _coastal_influence(field.sea),
        "riverine": river & ~field.sea,
        "permeability": permeability,
    }


def _anomaly(seed, cfg, year, x, y, extent):
    """A few moving waves produce spatially coherent wet and dry years."""
    rng = np.random.default_rng(int(seed) ^ 0x524547494F4E414C)
    phases = rng.uniform(0, 2 * np.pi, 6)
    angles = rng.uniform(0, 2 * np.pi, 3)
    periods = np.array([1., .43, 1.73]) * cfg.period_years
    weights = np.array([.55, .3, .15])
    wavelength = extent * cfg.spatial_scale
    position = (x[:, None] * np.cos(angles) + y[:, None] * np.sin(angles)) / wavelength
    time = year / periods
    local = np.sum(np.sin(2 * np.pi * (time + position) + phases[:3]) * weights, axis=1)
    common = float(np.sum(np.sin(2 * np.pi * time + phases[3:]) * weights))
    wet = (1 - cfg.regional_variability) * common + cfg.regional_variability * local
    heat = np.sum(np.cos(2 * np.pi * (time * .83 + position) + phases[:3]) * weights, axis=1)
    return wet, heat


def _snowmelt(temperature, rain):
    snow = rain * np.clip((.32 - temperature) / .16, 0, 1)
    melt = np.zeros_like(snow)
    snowpack = np.zeros(len(temperature))
    for _ in range(2):
        for season in range(4):
            snowpack = np.minimum(1, snowpack + snow[:, season])
            thaw = snowpack * np.clip((temperature[:, season] - .24) * 5, 0, 1)
            snowpack -= thaw
            melt[:, season] = thaw
    return snow, melt


def sample(field, prepared, seed, cfg, year, x, y):
    """Return JSON-ready annual and seasonal weather records for selected points.

    Seasons follow the northern calendar; southern thermal forcing is reversed.
    Snow is a bounded repeating seasonal reservoir, initialized by one spin-up
    year at this year's climate. It is not a persistent glacier or routed river
    model. A sample therefore remains reproducible without mutable weather state.
    """
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    if x.ndim != 1 or y.ndim != 1 or x.shape != y.shape:
        raise ValueError("weather coordinates must be matching one-dimensional arrays")
    if not np.isfinite(x).all() or not np.isfinite(y).all():
        raise ValueError("weather coordinates must be finite")
    if not len(x):
        return []
    h, w = field.labels.shape
    x = np.clip(x, 0, field.world.width)
    y = np.clip(y, 0, field.world.height)
    cols = np.minimum((x / field.world.width * w).astype(int), w - 1)
    rows = np.minimum((y / field.world.height * h).astype(int), h - 1)
    local = {name: values[rows, cols] for name, values in prepared.items()}
    wet, heat = _anomaly(seed, cfg, year, x, y, max(field.world.width, field.world.height))
    base_temp, base_rain = local["temperature"], local["precipitation"]
    humidity, river = local["humidity"], local["riverine"]
    temp_shift = cfg.amplitude * .25 * heat * (1 - .5 * local["coastal"])
    rain_shift = cfg.amplitude * .7 * wet
    seasonal_range = (cfg.seasonal_amplitude * (.2 + .8 * np.abs(local["latitude"]))
                      * (1 - .6 * local["coastal"])
                      * (1 + .2 * np.maximum(field.elevation[rows, cols] - field.sea_level, 0)))
    thermal_phase = np.array([0., 1., 0., -1.])[None, :] * np.where(local["latitude"][:, None] >= 0, 1, -1)
    temperature = np.clip(base_temp[:, None] + temp_shift[:, None]
                          + seasonal_range[:, None] * thermal_phase, 0, 1)
    # Tropical rain seasons are stronger; cooler temperate seasons retain more
    # water. Their timing follows the hemisphere along with thermal forcing.
    rain_season = cfg.seasonal_amplitude * (.3 + .4 * (1 - np.abs(local["latitude"])))
    rain = np.clip(base_rain[:, None] + rain_shift[:, None]
                   - rain_season[:, None] * thermal_phase, 0, 1)
    snow, melt = _snowmelt(temperature, rain)
    expected_temperature = np.clip(base_temp[:, None] + seasonal_range[:, None] * thermal_phase, 0, 1)
    expected_rain = np.clip(base_rain[:, None] - rain_season[:, None] * thermal_phase, 0, 1)
    expected_snow, expected_melt = _snowmelt(expected_temperature, expected_rain)
    liquid = np.clip(rain - snow + melt, 0, 1)
    moisture = np.clip(.5 * humidity[:, None] + .5 * liquid
                       - .2 * np.maximum(temperature - .55, 0)
                       + .08 * river[:, None], 0, 1)
    # Anomaly is relative to local expected climate. A naturally dry biome has
    # lower productivity, but does not trigger a drought simply for being dry.
    balance = np.clip(wet - .35 * temp_shift, -1, 1)
    # Rivers accommodate their usual seasonal runoff. Only excess rain or thaw
    # above that local seasonal expectation raises the flood score.
    runoff_excess = np.maximum(rain - snow + melt
                               - (expected_rain - expected_snow + expected_melt), 0)
    flood = np.clip(.65 * wet + 1.5 * runoff_excess.max(axis=1)
                   - .1 * local["permeability"], -1, 1)
    annual_temp = temperature.mean(axis=1)
    baseline_water = .55 * humidity + .45 * base_rain + .08 * river
    dry_stress = .35 * np.clip((.3 - baseline_water) / .3, 0, 1)
    cold_stress = .4 * np.clip((.35 - annual_temp) / .35, 0, 1)
    heat_stress = .3 * np.clip((annual_temp - .8) / .2, 0, 1)
    seasonal_stress = .1 * np.mean(np.clip((.25 - temperature) / .25, 0, 1)
                                  + np.clip((temperature - .85) / .15, 0, 1), axis=1)
    capacity = np.clip(1 - dry_stress - cold_stress - heat_stress - seasonal_stress
                       + cfg.amplitude * balance * (1.25 - humidity) * (1 - .15 * river), .4, 1.6)
    result = []
    for i in range(len(x)):
        result.append({
            "model": MODEL, "year": int(year), "region_id": int(field.labels[rows[i], cols[i]]),
            "temperature_index": float(annual_temp[i]),
            "precipitation_index": float(rain[i].mean()),
            "moisture": float(moisture[i].mean()),
            "water_balance_index": float(balance[i]),
            "flood_index": float(flood[i]),
            "capacity_multiplier": float(capacity[i]),
            "riverine": bool(river[i]),
            "seasons": [{
                "name": name,
                "temperature_index": float(temperature[i, s]),
                "precipitation_index": float(rain[i, s]),
                "snow_index": float(snow[i, s]), "melt_index": float(melt[i, s]),
                "moisture": float(moisture[i, s]),
            } for s, name in enumerate(SEASONS)],
        })
    return result
