"""Personal lives are explicitly enabled, bounded and saved with each world."""
from dataclasses import replace
import pytest

from mores.config import ConfigError, from_record, load
from .conftest import tiny_config


def test_life_is_opt_in_for_historical_records():
    cfg = tiny_config(3)
    assert not cfg.life.enabled
    old = {key: value for key, value in cfg.describe().items() if not key.startswith('life.')}
    assert not from_record(old).life.enabled


def test_life_configuration_roundtrips_with_independent_features(tmp_path):
    cfg = tiny_config(3)
    cfg = replace(cfg, life=replace(cfg.life, enabled=True, households_enabled=False,
        obligations_enabled=False, occupation_enabled=False, project_years=4))
    cfg.validate()
    assert from_record(cfg.describe()).life == cfg.life
    from mores.worldui import _config_text
    path = tmp_path / 'lives.toml'; path.write_text(_config_text(cfg))
    assert load(path).life == cfg.life


@pytest.mark.parametrize('field,value', [('enabled', 1), ('households_enabled', 'yes'),
    ('loan_term', 0), ('project_years', True), ('nutrition_decline', float('nan')),
    ('nutrition_recovery', float('inf')), ('aid_capacity', -1), ('occupation_tribute', 2),
    ('refuge_distance', 0), ('starvation_threshold', 1.1)])
def test_invalid_life_settings_are_rejected(field, value):
    cfg = tiny_config(3)
    with pytest.raises(ConfigError, match=r'\[life\]'):
        replace(cfg, life=replace(cfg.life, **{field:value})).validate()
