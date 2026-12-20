"""phase 7b — seeded weather over the elevation terrain.

mechanism tests: the climate index is pure, capacity scales where the code
says it does, migrants lean toward good years, and the crossings emit events.
no database, no model.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from mores import config as config_mod
from mores.config import ConfigError, TerrainCfg, WeatherCfg
from mores.engine import Simulation, YearEvents

from .conftest import tiny_config

BASE = """
[run]
seed = 1

[[traits.dimensions]]
name = "alpha"
values = ["a", "b", "c"]

[[traits.dimensions]]
name = "beta"
values = ["x", "y"]
"""


def weathered(cfg, **weather):
    cfg = replace(
        cfg,
        terrain=replace(cfg.terrain, generator="elevation"),
        weather=WeatherCfg(enabled=True, **weather),
    )
    cfg.validate()
    return cfg


def _fresh_events(sim):
    sim.events = YearEvents(year=sim.year)


# --------------------------------------------------------------------------
# config
# --------------------------------------------------------------------------


def test_weather_requires_the_elevation_generator(config_path):
    with pytest.raises(ConfigError, match="elevation"):
        config_mod.load(config_path(BASE + """
[weather]
enabled = true
"""))


def test_weather_defaults_off_and_ships_on(config_path):
    assert config_mod.load(config_path(BASE)).weather.enabled is False
    shipped = config_mod.load("config/mores.toml")
    assert shipped.weather.enabled is True
    assert shipped.terrain.generator == "elevation"


# --------------------------------------------------------------------------
# the climate cycle
# --------------------------------------------------------------------------


def test_climate_index_is_deterministic_bounded_and_actually_cycles():
    sim = Simulation(weathered(tiny_config(4, 4)))
    twin = Simulation(weathered(tiny_config(4, 4)))
    series = [sim.climate_index(y) for y in range(400)]
    assert series == [twin.climate_index(y) for y in range(400)]
    assert all(-1.0 <= v <= 1.0 for v in series)
    assert min(series) < -0.4 and max(series) > 0.4, "the cycle never swings"


def test_climate_consumes_no_rng_from_the_main_stream():
    sim = Simulation(weathered(tiny_config(4, 4)))
    state = repr(sim.rng.bit_generator.state)
    for y in range(50):
        sim.climate_index(y)
    _fresh_events(sim)
    sim._weather()
    # only a flood year draws from the stream, and this asserts the pure parts
    if not any(e["type"] == "flood" for e in sim.events.weather):
        assert repr(sim.rng.bit_generator.state) == state


# --------------------------------------------------------------------------
# capacity, migration, founding
# --------------------------------------------------------------------------


def test_drought_cuts_dry_settlements_hardest():
    sim = Simulation(weathered(tiny_config(4, 4), amplitude=0.4))
    _fresh_events(sim)
    sim._weather()
    assert sim._capacity_mult is not None
    index = sim.climate_index(sim.year)
    moisture = sim._moisture[: sim.st.n]
    expected = np.clip(1.0 + 0.4 * index * (1.25 - moisture), 0.4, 1.6)
    assert np.allclose(sim._capacity_mult, expected)
    # in a drought year the driest settlement suffers most
    forced = np.clip(1.0 + 0.4 * -1.0 * (1.25 - moisture), 0.4, 1.6)
    assert forced[np.argmin(moisture)] == forced.min()


def test_weather_off_leaves_capacity_scalar_and_stream_untouched():
    sim = Simulation(tiny_config(4, 4))
    state = repr(sim.rng.bit_generator.state)
    _fresh_events(sim)
    sim._weather()
    assert sim._capacity_mult is None
    assert sim._capacity(np.array([0, 1])) == float(
        sim.cfg.settlements.carrying_capacity
    )
    assert repr(sim.rng.bit_generator.state) == state


def test_migrants_prefer_the_settlements_the_year_favours():
    cfg = weathered(tiny_config(4, 4))
    cfg = replace(
        cfg,
        world=replace(cfg.world, interaction_radius=64.0),
        migration=replace(cfg.migration, rate=0.5, range=64.0),
    )
    sim = Simulation(cfg)
    sim._refresh_geometry()
    _fresh_events(sim)
    # rig the year: one settlement is thriving, the rest are parched
    sim._capacity_mult = np.full(sim.st.n, 0.4)
    favoured = 2
    sim._capacity_mult[favoured] = 1.6
    arrivals = np.zeros(sim.st.n)
    for _ in range(20):
        _fresh_events(sim)
        sim._migrate()
        for batch in sim.events.moved:
            for destination in batch.destination.tolist():
                arrivals[destination] += 1
    others = [int(arrivals[s]) for s in range(sim.st.n) if s != favoured]
    # movers OUT of the favoured settlement spread evenly (they cannot pick
    # home), so its share is diluted below the raw 1.6/2.4 weight ratio
    assert arrivals[favoured] > max(others) * 1.5, (
        f"the favoured settlement drew {arrivals[favoured]} of {arrivals.sum()} movers"
    )


def test_no_settlement_starts_or_is_founded_in_open_water():
    sim = Simulation(weathered(tiny_config(4, 4)))
    for s in sim.st.living().tolist():
        assert not sim.field.sea[sim.field.cell_of(sim.st.x[s], sim.st.y[s])]


# --------------------------------------------------------------------------
# events
# --------------------------------------------------------------------------


def test_drought_fires_once_at_the_crossing_and_once_at_the_break():
    sim = Simulation(weathered(tiny_config(4, 4)))
    droughts, breaks = 0, 0
    for _ in range(300):
        events = sim.step()
        for e in events.weather:
            droughts += e["type"] == "drought"
            breaks += e["type"] == "drought_broke"
    assert droughts >= 1, "300 years of climate produced no drought"
    assert abs(droughts - breaks) <= 1, "every drought must eventually break"


def test_a_flood_year_strikes_river_settlements():
    cfg = weathered(tiny_config(4, 4), flood_threshold=0.3, flood_losses=0.1)
    sim = Simulation(cfg)
    # make settlement 0 riverine regardless of where the seed put it
    sim._refresh_habitat()
    sim._riverine[0] = True
    sim.climate_index = lambda year: 1.0  # rig a very wet year
    _fresh_events(sim)
    before = int(sim.settlement_counts()[0])
    sim._weather()
    floods = [e for e in sim.events.weather if e["type"] == "flood"]
    assert any(f["settlement"] == 0 for f in floods)
    struck = next(f for f in floods if f["settlement"] == 0)
    assert struck["killed"] == int(before * 0.1)
    assert sim.events.deaths >= struck["killed"]
    # staying wet is a condition, not a second flood
    _fresh_events(sim)
    sim._weather()
    assert not sim.events.weather


def test_weather_events_reach_the_narrative_layer_as_sentences():
    from mores.narrative import (
        DROUGHT,
        DROUGHT_BROKE,
        FLOOD,
        NarrativeEvent,
        NarrativeTracker,
        narrate,
    )

    cfg = weathered(tiny_config(4, 4))
    sim = Simulation(cfg)
    tracker = NarrativeTracker(cfg)
    tracker.initial(sim)
    _fresh_events(sim)
    sim.year += 1
    sim.events.year = sim.year
    sim.events.weather.extend(
        [
            {"type": "drought", "year": sim.year, "index": -0.7},
            {"type": "drought_broke", "year": sim.year, "index": -0.2, "years": 9},
            {"type": "flood", "year": sim.year, "settlement": 1, "killed": 4, "index": 0.8},
        ]
    )
    events = tracker.observe(sim, sim.events)
    types = [e.type for e in events]
    assert DROUGHT in types and DROUGHT_BROKE in types and FLOOD in types

    assert "rains failed" in narrate(
        NarrativeEvent(year=10, type=DROUGHT, detail={"index": -0.7})
    )
    assert "broke after 9 years" in narrate(
        NarrativeEvent(year=19, type=DROUGHT_BROKE, detail={"years": 9})
    )
    flood = narrate(
        NarrativeEvent(year=30, type=FLOOD, settlement=1, detail={"killed": 4})
    )
    assert "river rose" in flood and "taking 4 people" in flood
