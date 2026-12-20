"""A checkpoint must continue the same world, including its random stream."""
import json
from dataclasses import replace

import numpy as np
import pytest

from mores import checkpoint, config
from mores.engine import Simulation
from mores.narrative import NarrativeTracker
from .conftest import tiny_config
from .test_ecology_checkpoint import rewrite_checkpoint


def test_resolved_config_round_trips_the_shipped_world():
    original = config.load("config/mores.toml")
    restored = config.from_record(json.loads(json.dumps(original.describe())))
    assert restored.describe() == original.describe()


def test_legacy_records_keep_the_pre_regression_ratchet():
    from .test_advancement import crafted_sim
    record = crafted_sim().cfg.describe()
    record.pop("advancement.occupation_regression", None)
    assert config.from_record(record).advancement.occupation_regression is False


def test_oversized_state_cannot_replace_a_readable_checkpoint(tmp_path, monkeypatch):
    sim = Simulation(tiny_config(3, 3))
    target = tmp_path / 'world.mores'
    checkpoint.save(sim, target)
    original = target.read_bytes()
    monkeypatch.setattr(checkpoint, 'MAX_BYTES', 100)
    with pytest.raises(checkpoint.CheckpointError, match='size limit'):
        checkpoint.save(sim, target)
    assert target.read_bytes() == original


def test_checkpoint_continuation_matches_uninterrupted_agents_events_and_rng(tmp_path):
    original = Simulation(tiny_config(4, 4, 4))
    narrator = NarrativeTracker(original.cfg)
    narrator.initial(original)
    for _ in range(35):
        narrator.observe(original, original.step())
    path = tmp_path / "world.mores"
    checkpoint.save(original, path, narrator=narrator, run_id=12)
    resumed, restored_narrator, metadata = checkpoint.load(path)
    assert metadata["run_id"] == 12
    for _ in range(40):
        a, b = original.step(), resumed.step()
        assert checkpoint.encode(a) == checkpoint.encode(b)
        assert checkpoint.encode(narrator.observe(original, a)) == checkpoint.encode(restored_narrator.observe(resumed, b))
    assert checkpoint.encode(original.pop) == checkpoint.encode(resumed.pop)
    assert checkpoint.encode(original.st) == checkpoint.encode(resumed.st)
    assert original.rng.bit_generator.state == resumed.rng.bit_generator.state


def test_a_checkpoint_preserves_craft_variants_and_weather(tmp_path):
    cfg = config.load("config/mores.toml")
    cfg = replace(cfg, population=replace(cfg.population, initial_settlements=3, initial_agents_per_settlement=12))
    sim = Simulation(cfg)
    sim.run(12)
    checkpoint.save(sim, tmp_path / "world.mores")
    restored, _, _ = checkpoint.load(tmp_path / "world.mores")
    for _ in range(15):
        assert checkpoint.encode(sim.step()) == checkpoint.encode(restored.step())
    assert checkpoint.encode(sim.variants) == checkpoint.encode(restored.variants)


def test_corrupt_and_executable_checkpoint_values_are_rejected(tmp_path):
    path = tmp_path / "bad.mores"
    path.write_bytes(b"not a checkpoint")
    with pytest.raises(checkpoint.CheckpointError):
        checkpoint.load(path)
    with pytest.raises(checkpoint.CheckpointError):
        checkpoint.decode({"type": "object", "class": "os.system", "values": {}})
    with pytest.raises(checkpoint.CheckpointError):
        checkpoint.decode({"type": "array", "dtype": "O", "shape": [1], "data": "AAAA"})


def test_branch_conditions_can_change_without_changing_world_identity(tmp_path):
    sim = Simulation(tiny_config(4, 4, 4))
    sim.run(10)
    path = tmp_path / "world.mores"
    checkpoint.save(sim, path)
    changed = replace(sim.cfg, war=replace(sim.cfg.war, rate=sim.cfg.war.rate / 2))
    branched, _, _ = checkpoint.load(path, config_override=changed)
    assert branched.cfg.war == changed.war
    assert np.array_equal(branched.pop.traits, sim.pop.traits)
    with pytest.raises(checkpoint.CheckpointError, match="world identity"):
        checkpoint.load(path, config_override=replace(changed, run=replace(changed.run, seed=999)))


def test_wrong_population_array_types_are_rejected_before_resuming():
    sim=Simulation(tiny_config(3,3))
    sim.pop.settlement=sim.pop.settlement.astype(float)
    with pytest.raises(checkpoint.CheckpointError,match='array type'):
        checkpoint.loads(checkpoint.dumps(sim))


def test_turning_off_weather_removes_its_capacity_modifier():
    from mores.config import WeatherCfg
    cfg=tiny_config(3,3)
    cfg=replace(cfg,weather=WeatherCfg(enabled=True),terrain=replace(cfg.terrain,generator="elevation"))
    cfg.validate()
    sim=Simulation(cfg);sim.run(10)
    changed=replace(cfg,weather=replace(cfg.weather,enabled=False))
    resumed,_,_=checkpoint.loads(checkpoint.dumps(sim),config_override=changed)
    assert resumed._capacity_mult is None
    assert resumed._capacity(resumed.st.living())==changed.settlements.carrying_capacity


@pytest.mark.parametrize('name', ['year', 'rng', 'pop', 'st', 'variants', 'events'])
def test_missing_recorded_core_state_cannot_be_recreated_from_the_seed(name):
    sim = Simulation(tiny_config(3, 3))
    sim.run(5)

    def remove(body):
        body['state']['items'] = [pair for pair in body['state']['items'] if pair[0] != name]

    with pytest.raises(checkpoint.CheckpointError, match=name):
        checkpoint.loads(rewrite_checkpoint(sim, remove))


@pytest.mark.parametrize('name', ['x', 'y', 'wealth', 'aggression', 'openness',
                                  'industriousness', 'wanderlust'])
@pytest.mark.parametrize('invalid', [np.nan, np.inf, -np.inf])
def test_nonfinite_recorded_settlement_values_are_rejected(name, invalid):
    sim = Simulation(tiny_config(3, 3))
    getattr(sim.st, name)[0] = invalid
    with pytest.raises(checkpoint.CheckpointError, match=name):
        checkpoint.loads(checkpoint.dumps(sim))


@pytest.mark.parametrize('damage', ['integer', 'two_dimensions'])
def test_malformed_settlement_float_arrays_are_rejected(damage):
    sim = Simulation(tiny_config(3, 3))
    if damage == 'integer':
        sim.st.wealth = sim.st.wealth.astype(int)
    else:
        sim.st.wealth = sim.st.wealth[:, None]
    with pytest.raises(checkpoint.CheckpointError, match='wealth'):
        checkpoint.loads(checkpoint.dumps(sim))


def test_infinite_unreachable_travel_costs_survive_exact_continuation():
    cfg = tiny_config(3, 3)
    cfg = replace(cfg, trade=config.TradeCfg(enabled=True, range=1.0),
                  terrain=replace(cfg.terrain, generator='elevation'))
    sim = Simulation(cfg)
    sim.run(3)
    assert np.isinf(sim._contact_costs).any()
    resumed, _, _ = checkpoint.loads(checkpoint.dumps(sim))
    assert checkpoint.encode(resumed._contact_costs) == checkpoint.encode(sim._contact_costs)
    for _ in range(5):
        assert checkpoint.encode(sim.step()) == checkpoint.encode(resumed.step())
    assert sim.rng.bit_generator.state == resumed.rng.bit_generator.state


@pytest.mark.parametrize('trade,sampling', [('legacy', 'legacy'), ('per_pair_v1', 'independent_v1')])
def test_behavior_versions_resume_exactly_with_sampled_observations(trade, sampling):
    cfg = tiny_config(3, 3, 3, interactions_per_agent=2.5)
    cfg = replace(cfg, settlements=replace(cfg.settlements, trade_accounting=trade),
                  history=replace(cfg.history, copy_sampling=sampling, agent_trait_sample=.5))
    sim = Simulation(cfg)
    sim.run(5)
    resumed, _, _ = checkpoint.loads(checkpoint.dumps(sim))
    assert resumed.cfg.describe() == cfg.describe()
    copied = 0
    for _ in range(8):
        left, right = sim.step(), resumed.step()
        copied += sum(len(batch.agents) for batch in left.copied)
        assert checkpoint.encode(left) == checkpoint.encode(right)
    assert copied > 0
    assert checkpoint.encode(sim.pop) == checkpoint.encode(resumed.pop)
    assert checkpoint.encode(sim.st) == checkpoint.encode(resumed.st)
    assert sim.rng.bit_generator.state == resumed.rng.bit_generator.state
    changed = replace(cfg, war=replace(cfg.war, rate=cfg.war.rate / 2))
    branch, _, _ = checkpoint.loads(checkpoint.dumps(sim), config_override=changed)
    assert branch.cfg.settlements.trade_accounting == trade
    assert branch.cfg.history.copy_sampling == sampling


def test_missing_behavior_fields_keep_legacy_checkpoint_continuation():
    cfg = tiny_config(3, 3, 3)
    cfg = replace(cfg, history=replace(cfg.history, agent_trait_sample=.5))
    sim = Simulation(cfg)
    sim.run(5)
    def old_record(body):
        body['config'].pop('settlements.trade_accounting', None)
        body['config'].pop('history.copy_sampling', None)
    resumed, _, _ = checkpoint.loads(rewrite_checkpoint(sim, old_record))
    assert resumed.cfg.settlements.trade_accounting == 'legacy'
    assert resumed.cfg.history.copy_sampling == 'legacy'
    for _ in range(8):
        assert checkpoint.encode(sim.step()) == checkpoint.encode(resumed.step())
    assert checkpoint.encode(sim.pop) == checkpoint.encode(resumed.pop)
    assert checkpoint.encode(sim.st) == checkpoint.encode(resumed.st)
    assert sim.rng.bit_generator.state == resumed.rng.bit_generator.state


@pytest.mark.parametrize('feature,regional,name', [
    *[('disease', False, name) for name in (
        '_disease_rng', '_infections', '_immunity', '_outbreaks', '_disease_seeded')],
    *[('weather', False, name) for name in (
        '_drought', '_flooding', '_drought_since')],
    *[('weather', True, name) for name in ('_regional_drought', '_regional_flooding')],
])
@pytest.mark.parametrize('disable_on_branch', [False, True])
def test_enabled_feature_cannot_reconstruct_missing_recorded_state(
    feature, regional, name, disable_on_branch,
):
    cfg = tiny_config(3, 3)
    settings = {'enabled': True}
    if feature == 'weather':
        settings['regional'] = regional
    cfg = replace(cfg, **{feature: replace(getattr(cfg, feature), **settings)},
                  terrain=replace(cfg.terrain, generator='elevation'))
    sim = Simulation(cfg)
    sim.run(4)
    def remove(body):
        body['state']['items'] = [pair for pair in body['state']['items'] if pair[0] != name]
    override = None
    if disable_on_branch:
        disabled = {'enabled': False}
        if feature == 'weather':
            disabled['regional'] = False
        override = replace(cfg, **{feature: replace(getattr(cfg, feature), **disabled)})
    with pytest.raises(checkpoint.CheckpointError, match=name):
        checkpoint.loads(rewrite_checkpoint(sim, remove), config_override=override)


def test_old_disabled_disease_and_weather_omissions_preserve_exact_continuation():
    sim = Simulation(tiny_config(3, 3))
    sim.run(4)
    def old_record(body):
        body['config'] = {key: value for key, value in body['config'].items()
                          if not key.startswith(('weather.', 'disease.'))}
        omitted = {'weather_on', '_capacity_mult', '_regional_climate', '_regional_weather',
                   '_regional_drought', '_regional_flooding', '_disease_rng', '_infections',
                   '_immunity', '_outbreaks', '_disease_seeded'}
        body['state']['items'] = [pair for pair in body['state']['items'] if pair[0] not in omitted]
    resumed, _, _ = checkpoint.loads(rewrite_checkpoint(sim, old_record))
    assert not resumed.cfg.weather.enabled and not resumed.cfg.disease.enabled
    for _ in range(5):
        assert checkpoint.encode(sim.step()) == checkpoint.encode(resumed.step())
    assert checkpoint.encode(sim.pop) == checkpoint.encode(resumed.pop)
    assert checkpoint.encode(sim.rng) == checkpoint.encode(resumed.rng)


@pytest.mark.parametrize('regional', [False, True])
def test_complete_enabled_weather_and_disease_resume_exactly_and_can_be_disabled(regional):
    cfg = tiny_config(3, 3)
    cfg = replace(cfg, disease=replace(cfg.disease, enabled=True, spillover_rate=1),
                  weather=replace(cfg.weather, enabled=True, regional=regional),
                  terrain=replace(cfg.terrain, generator='elevation'))
    sim = Simulation(cfg)
    sim.run(4)
    saved = checkpoint.dumps(sim)
    resumed, _, _ = checkpoint.loads(saved)
    for _ in range(5):
        assert checkpoint.encode(sim.step()) == checkpoint.encode(resumed.step())
        assert checkpoint.encode(sim._disease_rng) == checkpoint.encode(resumed._disease_rng)
    disabled = replace(cfg, disease=replace(cfg.disease, enabled=False),
                       weather=replace(cfg.weather, enabled=False, regional=False))
    branch, _, _ = checkpoint.loads(saved, config_override=disabled)
    assert branch.year == 4 and branch._capacity_mult is None
    branch.step()


def _evolved_checkpoint_world(tmp_path, *, weather):
    from .test_worldengine import imported_cfg
    cfg, _, _ = imported_cfg(tmp_path)
    cfg = replace(cfg, weather=replace(cfg.weather, enabled=weather))
    sim = Simulation(cfg)
    sim.run(4)
    people = sim.pop.living()
    parent = int(sim.pop.settlement[people[0]])
    child = sim.st.add(float(sim.st.x[parent]), float(sim.st.y[parent]), parent=parent, year=sim.year)
    sim.pop.settlement[people[sim.pop.settlement[people] == parent][:2]] = child
    sim._geometry_dirty = True
    if weather:
        sim._refresh_habitat()
    assert sim.st.n > cfg.population.initial_settlements
    return sim


@pytest.mark.parametrize('name', ['_habitat_n', '_moisture', '_riverine'])
@pytest.mark.parametrize('disable_on_branch', [False, True])
def test_missing_habitat_cache_rebuilds_from_the_evolved_saved_settlements(
    tmp_path, name, disable_on_branch,
):
    sim = _evolved_checkpoint_world(tmp_path, weather=True)
    def remove(body):
        body['state']['items'] = [pair for pair in body['state']['items'] if pair[0] != name]
    override = replace(sim.cfg, weather=replace(sim.cfg.weather, enabled=False)) if disable_on_branch else None
    intact, _, _ = checkpoint.loads(checkpoint.dumps(sim), config_override=override)
    restored, _, _ = checkpoint.loads(rewrite_checkpoint(sim, remove), config_override=override)
    if not disable_on_branch:
        assert restored._habitat_n == sim.st.n
        np.testing.assert_array_equal(restored._moisture, sim._moisture)
        np.testing.assert_array_equal(restored._riverine, sim._riverine)
    for _ in range(5):
        assert checkpoint.encode(intact.step()) == checkpoint.encode(restored.step())
    assert checkpoint.encode(intact.pop) == checkpoint.encode(restored.pop)
    assert checkpoint.encode(intact.rng) == checkpoint.encode(restored.rng)


@pytest.mark.parametrize('disease,weather,regional', [
    (True, False, False), (False, True, False), (False, True, True),
    (True, True, False), (True, True, True),
])
def test_disabled_legacy_omissions_can_enable_features_on_evolved_worlds(
    tmp_path, disease, weather, regional,
):
    sim = _evolved_checkpoint_world(tmp_path, weather=False)
    def old_record(body):
        body['config'] = {key: value for key, value in body['config'].items()
                          if not key.startswith(('weather.', 'disease.'))}
        omitted = {'weather_on', '_capacity_mult', '_infections', '_immunity', '_outbreaks'}
        body['state']['items'] = [pair for pair in body['state']['items']
                                 if pair[0] not in omitted and not pair[0].startswith(('_regional_', '_disease_'))]
    enabled = replace(sim.cfg, disease=replace(sim.cfg.disease, enabled=disease),
                      weather=replace(sim.cfg.weather, enabled=weather, regional=regional))
    intact, _, _ = checkpoint.loads(checkpoint.dumps(sim), config_override=enabled)
    restored, _, _ = checkpoint.loads(rewrite_checkpoint(sim, old_record), config_override=enabled)
    assert restored.year == sim.year and restored.st.n == sim.st.n
    assert not restored._infections and not restored._disease_seeded
    if weather:
        for current in (intact, restored):
            current._weather()
        assert restored._capacity_mult.shape == (sim.st.n,)
        if not regional:
            assert restored._habitat_n == sim.st.n
            assert restored._riverine.shape == restored._moisture.shape == (sim.st.n,)
    for _ in range(5):
        assert checkpoint.encode(intact.step()) == checkpoint.encode(restored.step())
    assert checkpoint.encode(intact.pop) == checkpoint.encode(restored.pop)
    assert checkpoint.encode(intact.rng) == checkpoint.encode(restored.rng)
    assert checkpoint.encode(intact._disease_rng) == checkpoint.encode(restored._disease_rng)
