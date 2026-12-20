from dataclasses import replace

import pytest

from mores import config
from .conftest import tiny_config


def test_missing_community_records_remain_disabled_and_settings_round_trip():
    old = tiny_config(3).describe()
    old = {key: value for key, value in old.items() if not key.startswith('community.')}
    assert not config.from_record(old).community.enabled
    cfg = tiny_config(3)
    cfg = replace(cfg, community=replace(cfg.community, enabled=True,
                  festival_interval=7, memory_war_pressure=.013))
    assert config.from_record(cfg.describe()).community == cfg.community


@pytest.mark.parametrize('key,value', [
    ('enabled', 1), ('memories_enabled', 'yes'), ('factions_enabled', 0),
    ('rituals_enabled', None), ('breeding_enabled', 1), ('resettlement_enabled', 'no'),
    ('adult_age', True), ('festival_interval', 0), ('return_min_years', -1),
    ('memory_half_life', float('nan')), ('memory_war_pressure', .5),
    ('festival_food_per_person', -1), ('festival_wealth_per_person', float('inf')),
    ('breeding_rate', -1), ('breeding_cost', True), ('faction_inheritance', 1.1),
    ('return_distance', 0),
])
def test_invalid_community_settings_are_rejected_at_record_boundary(key, value):
    record = tiny_config(3).describe()
    record['community.' + key] = value
    with pytest.raises(config.ConfigError):
        config.from_record(record)
