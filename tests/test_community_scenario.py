"""The controlled stress scenario remains an ordinary exactly replayable world."""
from dataclasses import replace
import json
from pathlib import Path
import tomllib

import pytest

from mores import checkpoint
from mores.engine import Simulation
from mores.narrative import NarrativeTracker
from mores.workshop_history import assert_equivalent, source_chain
from scripts.create_community_scenario import apply_profile, save_candidate, search
from .test_worldengine import imported_cfg


def test_saved_candidate_replays_from_config_without_forced_events(tmp_path):
    source = tmp_path / 'worlds/source'; source.mkdir(parents=True)
    cfg, _, _ = imported_cfg(source)
    cfg = apply_profile(cfg, {'community': {'enabled': True}, 'run': {'years': 3}})
    sim, tracker = Simulation(cfg), NarrativeTracker(cfg)
    records = list(tracker.initial(sim)); events = []
    for _ in range(3):
        value = sim.step(); events.append(value); records.extend(tracker.observe(sim, value))
    ident = save_candidate(tmp_path, sim, tracker, events, records, {'controlled': True})
    directory = tmp_path / 'worlds/workshop-runs' / ident
    loaded, narrator, _ = checkpoint.load(directory / 'checkpoint.mores')
    replay, expected = Simulation(cfg), NarrativeTracker(cfg)
    expected.initial(replay)
    for _ in range(3): expected.observe(replay, replay.step())
    assert_equivalent(loaded, narrator, replay, expected)
    assert source_chain(tmp_path, ident)[0]['year'] == 3
    status = json.loads((directory / 'status.json').read_text())
    assert status['label'].startswith('Controlled stress scenario')
    assert status['world'] == 'source/world.npz'
    assert len((directory / 'events.jsonl').read_text().splitlines()) == 3


def test_search_records_bounded_unsuccessful_attempts_and_rejects_unknown_knobs(tmp_path):
    source = tmp_path / 'worlds/source'; source.mkdir(parents=True)
    cfg, _, _ = imported_cfg(source)
    cfg = apply_profile(cfg, {'community': {'enabled': True}, 'war': {'rate': 0.}})
    result = search(tmp_path, cfg, tmp_path / 'attempts', max_seeds=2, years=2, seconds=30)
    assert result['qualified'] is False and result['job_id'] is None
    assert [attempt['year'] for attempt in result['attempts']] == [2, 2]
    assert (tmp_path / 'attempts/attempts.json').is_file()
    resumed = search(tmp_path, cfg, tmp_path / 'attempts', max_seeds=3, years=2, seconds=30, resume=True)
    assert [attempt['seed'] for attempt in resumed['attempts']] == [1, 2, 3]
    assert resumed['elapsed_seconds'] >= result['elapsed_seconds']
    with pytest.raises((TypeError, ValueError)):
        apply_profile(cfg, {'war': {'imaginary_rule': 1}})


def test_checked_in_stress_profile_uses_real_declared_fields(tmp_path):
    cfg, _, _ = imported_cfg(tmp_path)
    cfg = replace(cfg, weather=replace(cfg.weather, enabled=True, regional=True))
    profile = tomllib.loads((Path(__file__).parents[1] / 'config/scenarios/controlled-living-cultures.toml').read_text())
    result = apply_profile(cfg, profile)
    assert result.population.initial_settlements * result.population.initial_agents_per_settlement == 160
    assert result.community.resettlement_enabled and result.community.breeding_enabled
    assert result.history.enabled is False
