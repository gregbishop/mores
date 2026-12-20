from __future__ import annotations

import pytest

from mores import config as config_mod
from mores.config import ConfigError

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


def test_loads_trait_schema_as_data(config_path):
    cfg = config_mod.load(config_path(BASE))
    assert cfg.traits.n == 2
    assert cfg.traits.names == ("alpha", "beta")
    assert list(cfg.traits.value_counts()) == [3, 2]


def test_adding_a_dimension_needs_no_code_change(config_path):
    extended = BASE + """
[[traits.dimensions]]
name = "gamma"
values = ["p", "q", "r", "s"]
"""
    cfg = config_mod.load(config_path(extended))
    assert cfg.traits.n == 3
    assert list(cfg.traits.value_counts()) == [3, 2, 4]


def test_fingerprint_distinguishes_trait_sets(config_path):
    a = config_mod.load(config_path(BASE)).traits.fingerprint()
    b = config_mod.load(config_path(BASE)).traits.fingerprint()
    changed = BASE.replace('values = ["x", "y"]', 'values = ["x", "y", "z"]')
    c = config_mod.load(config_path(changed)).traits.fingerprint()
    assert a == b
    assert a != c


def test_run_record_carries_provenance(config_path):
    cfg = config_mod.load(config_path(BASE))
    record = cfg.describe()
    assert record["trait_fingerprint"] == cfg.traits.fingerprint()
    assert record["culture.mutation_rate"] == cfg.culture.mutation_rate
    assert record["traits.dimensions"][0]["name"] == "alpha"


def test_terrain_config_loads_as_a_frozen_tuple_and_reaches_run_provenance(config_path):
    cfg = config_mod.load(config_path(BASE + """
[terrain]
sites = 4
river_halfwidth = 2.5
coast_halfwidth = 6.0
kinds = ["plain", "forest"]
"""))

    assert cfg.terrain.sites == 4
    assert cfg.terrain.river_halfwidth == 2.5
    assert cfg.terrain.coast_halfwidth == 6.0
    assert cfg.terrain.kinds == ("plain", "forest")
    assert cfg.describe()["terrain.kinds"] == ("plain", "forest")


@pytest.mark.parametrize("reserved", ["coast", "river_valley"])
def test_terrain_voronoi_kinds_cannot_shadow_reserved_features(
    config_path, reserved
):
    with pytest.raises(config_mod.ConfigError, match="reserved"):
        config_mod.load(config_path(BASE + f"""
[terrain]
coast_halfwidth = 0
river_halfwidth = 0
kinds = ["{reserved}"]
"""))


def test_terrain_words_are_forbidden_inside_invented_names():
    from mores.flavor import FlavorPass

    cfg = config_mod.load("config/mores.toml")
    pass_ = FlavorPass(cfg, store=None, provider=None)

    assert {
        "river", "valley", "coast", "shore", "upland", "hill", "forest",
        "wood", "marsh", "fen", "plain",
    } <= pass_._forbidden_words()


@pytest.mark.parametrize(
    "body, message",
    [
        (BASE + "\n[culture]\nprestige_weight = 2.0\n", "prestige_weight"),
        (BASE + "\n[culture]\nnot_a_knob = 1\n", "unknown keys"),
        (BASE + "\n[nonsense]\nx = 1\n", "unknown top-level"),
        ('[[traits.dimensions]]\nname = "solo"\nvalues = ["only"]\n', "at least 2"),
        (
            '[[traits.dimensions]]\nname = "a"\nvalues = ["x","y"]\n'
            '[[traits.dimensions]]\nname = "a"\nvalues = ["x","y"]\n',
            "duplicate",
        ),
    ],
)
def test_bad_config_is_rejected_loudly(config_path, body, message):
    with pytest.raises(ConfigError, match=message):
        config_mod.load(config_path(body))


def test_shipped_config_is_valid():
    cfg = config_mod.load("config/mores.toml")
    assert 6 <= cfg.traits.n <= 8
    # these are SEED variants now; open novelty grows the set at runtime
    for dim in cfg.traits.dimensions:
        assert 5 <= len(dim.values) <= 10


@pytest.mark.parametrize('section,setting,value', [
    ('population', 'initial_settlements', '1.5'),
    ('population', 'initial_agents_per_settlement', 'true'),
    ('population', 'fertile_age', '[16.5, 45]'),
    ('run', 'years', '2.5'),
    ('culture', 'interactions_per_agent', 'inf'),
    ('culture', 'homophily', 'nan'),
    ('world', 'width', 'inf'),
    ('terrain', 'river_halfwidth', 'nan'),
    ('settlements', 'wealth_per_capita', 'nan'),
    ('settlements', 'founding_distance', '[4.0, inf]'),
    ('war', 'range', 'inf'),
    ('migration', 'rate', 'nan'),
    ('disposition', 'industriousness', 'inf'),
    ('advancement', 'craft_lead_max', '1.5'),
    ('measurement', 'overlap_sample', '2.5'),
    ('history', 'census_every', '1.5'),
    ('narrative', 'generation_years', '1.5'),
    ('flavor', 'myth_horizon_years', '"invalid"'),
])
def test_invalid_declared_numbers_fail_at_both_config_boundaries(config_path, section, setting, value):
    import tomllib

    body = f'\n[{section}]\n{setting} = {value}\n'
    text = BASE.replace('[run]', f'[run]\n{setting} = {value}') if section == 'run' else BASE + body
    with pytest.raises(ConfigError, match=setting):
        config_mod.load(config_path(text))
    record = config_mod.load(config_path(BASE)).describe()
    record[f'{section}.{setting}'] = tomllib.loads(body)[section][setting]
    with pytest.raises(ConfigError, match=setting):
        config_mod.from_record(record)


def test_nested_numeric_settings_are_validated_without_coercing_their_types(config_path):
    body = BASE + '\n[[structures]]\nkind="house"\nper_people=1.5\n'
    with pytest.raises(ConfigError, match='per_people'):
        config_mod.load(config_path(body))
    record = config_mod.load(config_path(BASE)).describe()
    record['disposition.overrides'] = [{'settlement': 0, 'openness': float('inf')}]
    with pytest.raises(ConfigError, match='openness'):
        config_mod.from_record(record)


def test_finite_integer_and_float_rates_keep_their_recorded_values(config_path):
    cfg = config_mod.load(config_path(BASE + '\n[culture]\ninteractions_per_agent=0\n'
                                      '\n[settlements]\nwealth_per_capita=0.125\n'))
    restored = config_mod.from_record(cfg.describe())
    assert restored.describe() == cfg.describe()
    assert type(restored.culture.interactions_per_agent) is int
    assert restored.settlements.wealth_per_capita == 0.125


@pytest.mark.parametrize('trade,sampling', [('legacy', 'legacy'), ('per_pair_v1', 'independent_v1')])
def test_behavior_versions_round_trip_without_changing_historical_defaults(config_path, trade, sampling):
    text = BASE + f'\n[settlements]\ntrade_accounting="{trade}"\n[history]\ncopy_sampling="{sampling}"\n'
    cfg = config_mod.load(config_path(text))
    assert cfg.settlements.trade_accounting == trade
    assert cfg.history.copy_sampling == sampling
    assert config_mod.from_record(cfg.describe()).describe() == cfg.describe()
    record = cfg.describe()
    record.pop('settlements.trade_accounting')
    record.pop('history.copy_sampling')
    for restored in (config_mod.from_record(record), config_mod.load(config_path(BASE))):
        assert restored.settlements.trade_accounting == 'legacy'
        assert restored.history.copy_sampling == 'legacy'


@pytest.mark.parametrize('field', ['settlements.trade_accounting', 'history.copy_sampling'])
@pytest.mark.parametrize('invalid', ['unknown', True, 1, []])
def test_invalid_behavior_versions_are_rejected(config_path, field, invalid):
    record = config_mod.load(config_path(BASE)).describe()
    record[field] = invalid
    with pytest.raises(ConfigError, match=field.split('.')[1]):
        config_mod.from_record(record)


@pytest.mark.parametrize('name', ['mores', 'cyberpunk', 'worldengine', 'worldengine-detailed'])
def test_shipped_fresh_world_templates_choose_corrected_behaviors(name):
    cfg = config_mod.load(f'config/{name}.toml')
    assert cfg.settlements.trade_accounting == 'per_pair_v1'
    assert cfg.history.copy_sampling == 'independent_v1'


def test_shipped_flavor_defaults_to_the_documented_local_service():
    """a shipped config change back to cloud must break this test."""
    cfg = config_mod.load("config/mores.toml")

    assert cfg.flavor.provider == "local"
    assert cfg.flavor.model == "gemma-3-27b"
    assert cfg.flavor.endpoint == "http://127.0.0.1:1234/v1"
    defaults = config_mod.FlavorCfg()
    assert (defaults.provider, defaults.model, defaults.endpoint) == (
        "local",
        "gemma-3-27b",
        "http://127.0.0.1:1234/v1",
    )


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://192.168.1.50:1234/v1",
        "https://models.example.test/v1",
        "http://127.0.0.1.example.test/v1",
    ],
)
def test_local_flavor_provider_rejects_non_loopback_endpoints(config_path, endpoint):
    body = BASE + f'''\n[flavor]\nprovider = "local"\nendpoint = "{endpoint}"\n'''

    with pytest.raises(ConfigError, match="loopback"):
        config_mod.load(config_path(body))


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://localhost:1234/v1",
        "http://127.0.0.2:1234/v1",
        "http://[::1]:1234/v1",
    ],
)
def test_local_flavor_provider_accepts_only_loopback_hosts(config_path, endpoint):
    body = BASE + f'''\n[flavor]\nprovider = "local"\nendpoint = "{endpoint}"\n'''

    assert config_mod.load(config_path(body)).flavor.endpoint == endpoint
