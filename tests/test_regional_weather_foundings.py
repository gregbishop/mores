"""Regional growing conditions influence where people settle and migrate."""

from dataclasses import replace

import numpy as np

from mores.engine import Simulation, YearEvents

from .test_regional_weather import regional_config


def test_founders_prefer_current_growing_conditions_and_reject_open_water(tmp_path, monkeypatch):
    cfg, _ = regional_config(tmp_path)
    cfg = replace(
        cfg,
        population=replace(cfg.population, initial_settlements=1),
        settlements=replace(cfg.settlements, founding_rate=1, founding_threshold=0.1),
    )
    cfg.validate()
    sim = Simulation(cfg)
    sim.st.x[0], sim.st.y[0] = 20.0, 10.0
    sim.rng = np.random.default_rng(14)
    sim.year = 10
    sim.events = YearEvents(year=10)
    candidates = []
    far_enough = sim._far_enough

    def record_candidate(x, y):
        eligible = far_enough(x, y)
        if eligible:
            candidates.append((x, y))
        return eligible

    def capacity(x, y):
        # The usually drier northern ground has this year's good harvest.
        # Water is deliberately assigned an even higher score: land safety
        # must survive a tempting weather score.
        if sim.field.sea[sim.field.cell_of(x, y)]:
            return 1.6
        return 1.5 - y / 64

    def local_weather(xs, ys):
        return [{"capacity_multiplier": capacity(x, y)} for x, y in zip(xs, ys)]

    monkeypatch.setattr(sim, "_far_enough", record_candidate)
    monkeypatch.setattr(sim, "weather_at", local_weather)

    sim._found()

    assert len(sim.events.foundings) == 1
    assert any(sim.field.sea[sim.field.cell_of(x, y)] for x, y in candidates)
    land = [(x, y) for x, y in candidates if not sim.field.sea[sim.field.cell_of(x, y)]]
    assert len(land) > 1
    child = sim.events.foundings[0]["settlement"]
    chosen = (sim.st.x[child], sim.st.y[child])
    assert not sim.field.sea[sim.field.cell_of(*chosen)]
    assert capacity(*chosen) == max(capacity(x, y) for x, y in land)
    chosen_moisture = sim.field.moisture[sim.field.cell_of(*chosen)]
    assert chosen_moisture < max(sim.field.moisture[sim.field.cell_of(x, y)] for x, y in land), (
        "the sample must distinguish this year's harvest from static moisture"
    )


def test_regional_conditions_draw_migrants_toward_the_better_harvest(tmp_path, monkeypatch):
    cfg, _ = regional_config(tmp_path)
    cfg = replace(
        cfg,
        world=replace(cfg.world, interaction_radius=64),
        migration=replace(cfg.migration, rate=0.5, range=64),
    )
    cfg.validate()
    sim = Simulation(cfg)
    sim._refresh_geometry()
    favoured = 2
    conditions = sim.weather_at(sim.st.x[:sim.st.n], sim.st.y[:sim.st.n])
    for settlement, record in enumerate(conditions):
        record.update(
            capacity_multiplier=1.6 if settlement == favoured else 0.4,
            water_balance_index=0,
            flood_index=0,
            riverine=False,
        )
    monkeypatch.setattr(sim, "weather_at", lambda xs, ys: conditions)

    # Exercise the weather-to-movement boundary: do not inject the capacity
    # array that migration reads directly.
    sim._weather()
    arrivals = np.zeros(sim.st.n, dtype=int)
    for _ in range(20):
        sim.events = YearEvents(year=sim.year)
        sim._migrate()
        for batch in sim.events.moved:
            np.add.at(arrivals, batch.destination, 1)

    others = np.delete(arrivals, favoured)
    assert arrivals[favoured] > others.max() * 1.5, (
        f"better harvest drew {arrivals[favoured]} migrants; other arrivals were {others.tolist()}"
    )
