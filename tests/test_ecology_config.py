from dataclasses import replace

import pytest

from mores.config import ConfigError, EcologyCfg, from_record, load
from .conftest import tiny_config


def test_ecology_settings_roundtrip_and_old_records_default_disabled():
    cfg = replace(tiny_config(3), ecology=EcologyCfg(enabled=True, grid_side=16))
    assert from_record(cfg.describe()).ecology == cfg.ecology
    old = {k: v for k, v in cfg.describe().items() if not k.startswith('ecology.')}
    assert not from_record(old).ecology.enabled


@pytest.mark.parametrize('name,value', [('enabled', 1), ('grid_side', 7), ('grid_side', 65),
    ('grid_side', 8.5), ('plant_regrowth', float('nan')), ('wildlife_recovery', -1),
    ('food_dependence', 1.1), ('harvest_pressure', 5), ('woodcutting_pressure', -1),
    ('storage_years', float('inf')), ('crop_area_per_person', .3), ('livestock_per_person', 3)])
def test_ecology_rejects_invalid_settings(name, value):
    cfg = replace(tiny_config(3), ecology=replace(EcologyCfg(), **{name: value}))
    with pytest.raises(ConfigError, match='ecology'):
        cfg.validate()


def test_only_new_run_templates_opt_into_ecology():
    for path in ('config/mores.toml', 'config/worldengine.toml', 'config/worldengine-detailed.toml'):
        assert load(path).ecology.enabled
