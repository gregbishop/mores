"""Regional climate reaches people, history boundaries and resumable worlds."""
from dataclasses import replace

import numpy as np
import pytest

from mores import checkpoint, config, state
from mores.engine import Simulation, YearEvents
from .test_worldengine import imported_cfg


def regional_config(tmp_path, **weather):
    cfg, source, _ = imported_cfg(tmp_path)
    cfg = replace(cfg, weather=replace(cfg.weather, enabled=True, regional=True, **weather))
    cfg.validate()
    return cfg, source


def test_regional_mode_is_explicit_and_ready_world_uses_it(tmp_path):
    cfg, _ = regional_config(tmp_path)
    assert config.from_record(cfg.describe()).weather == cfg.weather
    assert config.WeatherCfg().regional is False
    assert config.load('config/worldengine.toml').weather.regional is True


@pytest.mark.parametrize('name,value', [
    ('regional_variability', -0.1), ('regional_variability', float('nan')),
    ('seasonal_amplitude', 1.1), ('spatial_scale', 0),
    ('spatial_scale', float('inf')), ('regional', 'yes'),
])
def test_regional_controls_reject_invalid_values(tmp_path, name, value):
    cfg, _, _ = imported_cfg(tmp_path)
    with pytest.raises(config.ConfigError, match=name):
        replace(cfg, weather=replace(cfg.weather, **{name: value})).validate()


def test_regional_mode_requires_weather_enabled(tmp_path):
    cfg, _, _ = imported_cfg(tmp_path)
    with pytest.raises(config.ConfigError, match='enabled'):
        replace(cfg, weather=replace(cfg.weather, regional=True)).validate()


def test_actual_regional_weather_feeds_capacity_and_snapshots_without_rng_draws(tmp_path):
    cfg, _ = regional_config(tmp_path)
    sim = Simulation(cfg)
    sim.year = 12
    before = checkpoint.encode(sim.rng)
    expected = sim.weather_at(sim.st.x[:sim.st.n], sim.st.y[:sim.st.n])
    sim.events = YearEvents(year=sim.year)
    sim._weather()
    np.testing.assert_allclose(sim._capacity_mult,
                               [entry['capacity_multiplier'] for entry in expected])
    np.testing.assert_allclose(sim._capacity(np.arange(sim.st.n)),
                               cfg.settlements.carrying_capacity * sim._capacity_mult)
    if not any(e['type'] == 'flood' and e['killed'] for e in sim.events.weather):
        assert checkpoint.encode(sim.rng) == before
    saved = checkpoint.dumps(sim)
    snapshot = state.snapshot(sim)
    assert all(len(s['weather']['seasons']) == 4 for s in snapshot['settlements'])
    assert snapshot['world']['weather']['model'] == 'regional-v1'
    assert checkpoint.dumps(sim) == saved, 'reading weather changed the simulation'
    assert len({s['weather']['temperature_index'] for s in snapshot['settlements']}) > 1


def _force_conditions(monkeypatch, sim, conditions):
    records = sim.weather_at(sim.st.x[:sim.st.n], sim.st.y[:sim.st.n])
    for record, (water, flood, river) in zip(records, conditions):
        record.update(water_balance_index=water, flood_index=flood, riverine=river)
    monkeypatch.setattr(sim, 'weather_at', lambda x, y: records)


def test_drought_and_flood_crossings_are_local_and_keep_seasonal_evidence(tmp_path, monkeypatch):
    cfg, _ = regional_config(tmp_path, flood_losses=.1)
    sim = Simulation(cfg)
    _force_conditions(monkeypatch, sim, [(-.9, -.9, False), (.8, .9, True),
                                       (.8, .9, False), (0, 0, False)])
    before = int(sim.settlement_counts()[1])
    sim.year = 1
    sim.events = YearEvents(year=1)
    sim._weather()
    assert [(e['type'], e['settlement']) for e in sim.events.weather] == [('drought', 0), ('flood', 1)]
    flood = sim.events.weather[1]
    assert flood['killed'] == int(before * .1)
    assert int(sim.settlement_counts()[1]) == before - flood['killed']
    assert flood['region_id'] == flood['weather']['region_id']
    assert len(flood['weather']['seasons']) == 4
    assert state.frame(sim, sim.events)['events']['weather'] == sim.events.weather
    sim.year = 2
    sim.events = YearEvents(year=2)
    sim._weather()
    assert sim.events.weather == [], 'continuous weather must not become repeated disasters'
    _force_conditions(monkeypatch, sim, [(0, 0, False)] * 4)
    sim.year = 4
    sim.events = YearEvents(year=4)
    sim._weather()
    assert [(e['type'], e['settlement'], e['years']) for e in sim.events.weather] == [('drought_broke', 0, 3)]


def test_zero_flood_losses_still_records_the_weather(tmp_path, monkeypatch):
    cfg, _ = regional_config(tmp_path, flood_losses=0)
    sim = Simulation(cfg)
    _force_conditions(monkeypatch, sim, [(0, .9, True)] + [(0, 0, False)] * 3)
    before = checkpoint.encode(sim.pop)
    sim._weather()
    assert sim.events.weather[0]['type'] == 'flood'
    assert sim.events.weather[0]['killed'] == 0
    assert checkpoint.encode(sim.pop) == before


def test_new_settlement_has_weather_in_same_year_without_mutating_capacity(tmp_path):
    cfg, _ = regional_config(tmp_path)
    sim = Simulation(cfg)
    sim.step()
    child = sim.st.add(float(sim.st.x[0]), float(sim.st.y[0]), parent=0, year=sim.year)
    people = sim.pop.living()[sim.pop.settlement[sim.pop.living()] == 0][:2]
    sim.pop.settlement[people] = child
    before = checkpoint.dumps(sim)
    result = next(s for s in state.snapshot(sim)['settlements'] if s['id'] == child)
    assert result['weather']['year'] == sim.year
    assert len(result['weather']['seasons']) == 4
    assert checkpoint.dumps(sim) == before


def test_regional_checkpoint_resumes_offline_with_identical_events_and_conditions(tmp_path):
    cfg, source = regional_config(tmp_path, period_years=8, drought_threshold=-.2, flood_threshold=.3)
    sim = Simulation(cfg)
    sim.run(6)
    saved = checkpoint.dumps(sim)
    source.unlink()
    restored, _, _ = checkpoint.loads(saved)
    for _ in range(25):
        assert checkpoint.encode(sim.step()) == checkpoint.encode(restored.step())
        assert state.snapshot(sim) == state.snapshot(restored)
    assert checkpoint.encode(sim.pop) == checkpoint.encode(restored.pop)
    assert checkpoint.encode(sim.rng) == checkpoint.encode(restored.rng)


def test_weather_override_clears_old_local_episodes_and_rebuilds_conditions(tmp_path):
    cfg, _ = regional_config(tmp_path)
    sim = Simulation(cfg)
    sim.step()
    sim._regional_drought = {0: 1}
    sim._regional_flooding = {1}
    saved = checkpoint.dumps(sim)
    off = replace(cfg, weather=replace(cfg.weather, enabled=False, regional=False))
    restored, _, _ = checkpoint.loads(saved, config_override=off)
    assert restored._capacity_mult is None
    assert restored._regional_drought == {} and restored._regional_flooding == set()
    assert all('weather' not in s for s in state.snapshot(restored)['settlements'])
    restored.step()
    resumed, _, _ = checkpoint.loads(checkpoint.dumps(restored), config_override=cfg)
    resumed.step()
    assert np.isfinite(resumed._capacity_mult).all()
    assert all(s['weather']['year'] == resumed.year for s in state.snapshot(resumed)['settlements'])


def test_legacy_checkpoint_without_regional_state_keeps_old_behavior(tmp_path):
    cfg, _, _ = imported_cfg(tmp_path)
    cfg = replace(cfg, weather=replace(cfg.weather, enabled=True))
    sim = Simulation(cfg)
    sim.run(3)
    for key in list(vars(sim)):
        if key.startswith('_regional_'):
            delattr(sim, key)
    restored, _, _ = checkpoint.loads(checkpoint.dumps(sim))
    assert restored.cfg.weather.regional is False
    assert checkpoint.encode(sim.step()) == checkpoint.encode(restored.step())


def test_pre_worldengine_elevation_checkpoint_can_enable_regional_weather():
    from .conftest import tiny_config
    cfg = tiny_config(3, 3)
    cfg = replace(cfg, terrain=replace(cfg.terrain, generator='elevation'),
                  weather=replace(cfg.weather, enabled=True))
    sim = Simulation(cfg)
    sim.run(2)
    del sim.field.layers
    del sim.field.source
    updated = replace(cfg, weather=replace(cfg.weather, regional=True))
    restored, _, _ = checkpoint.loads(checkpoint.dumps(sim), config_override=updated)
    restored.step()
    assert all(s['weather']['model'] == 'regional-v1' for s in state.snapshot(restored)['settlements'])
