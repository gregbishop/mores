from dataclasses import replace

import pytest

from mores import config
from .conftest import tiny_config


def test_old_records_default_new_mechanisms_off_and_new_settings_round_trip():
    cfg = tiny_config(3)
    assert not cfg.ecology.society_enabled and not cfg.ecology.biodiversity_enabled
    updated = replace(cfg, ecology=replace(cfg.ecology, enabled=True, society_enabled=True,
                      biodiversity_enabled=True, food_conflict_pressure=.08, food_trade_capacity=.3))
    assert config.from_record(updated.describe()).ecology == updated.ecology


@pytest.mark.parametrize('key,value', [('food_conflict_pressure', -1), ('pest_pressure', 1.1),
    ('food_trade_capacity', float('nan')), ('food_trade_price', -1), ('irrigation_cost', 2),
    ('species_turnover', True), ('society_enabled', 1), ('biodiversity_enabled', 'yes')])
def test_new_mechanism_settings_validate_strict_types_and_bounds(key, value):
    cfg = tiny_config(3)
    record = cfg.describe()
    record['ecology.' + key] = value
    with pytest.raises((config.ConfigError, ValueError)):
        config.from_record(record)
