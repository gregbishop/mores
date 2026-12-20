from __future__ import annotations

import pytest

from mores.config import (
    Config,
    CultureCfg,
    Dimension,
    PopulationCfg,
    RunCfg,
    SettlementCfg,
    TraitSchema,
    WorldCfg,
)


def schema(*sizes: int) -> TraitSchema:
    """a trait schema of arbitrary shape — the tests never name a real dimension."""
    return TraitSchema(
        dimensions=tuple(
            Dimension(name=f"dim{i}", values=tuple(f"v{i}_{j}" for j in range(n)))
            for i, n in enumerate(sizes)
        )
    )


def tiny_config(*sizes: int, **culture) -> Config:
    cfg = Config(
        traits=schema(*sizes),
        run=RunCfg(seed=7, years=40, report_every=20),
        world=WorldCfg(width=32.0, height=32.0, interaction_radius=10.0),
        population=PopulationCfg(initial_settlements=4, initial_agents_per_settlement=25),
        culture=CultureCfg(**culture),
        settlements=SettlementCfg(carrying_capacity=80, max_settlements=20, founding_party=8),
    )
    cfg.validate()
    return cfg


@pytest.fixture
def config_path(tmp_path):
    def _write(body: str):
        p = tmp_path / "mores.toml"
        p.write_text(body)
        return p

    return _write


def assert_legacy_facts(actual, expected):
    """Compare original legacy state across NumPy platform implementations.

    The saved full record must reproduce its pre-existing SHA-256, so supplying
    a portable reference cannot silently replace the original baseline. Linux
    ARM and macOS ARM differed by at most 1.78e-14 in the legacy scenarios;
    1e-13 absolute/relative allows roundoff while retaining discrete state exactly.
    """
    import hashlib
    import json

    raw = json.dumps(expected['record'], sort_keys=True, separators=(',', ':'), allow_nan=False)
    assert hashlib.sha256(raw.encode()).hexdigest() == expected['sha256'], 'legacy reference hash changed'
    assert actual.keys() == expected.keys()
    assert {k: v for k, v in actual.items() if k not in {'record', 'sha256'}} == {
        k: v for k, v in expected.items() if k not in {'record', 'sha256'}}
    _assert_legacy_value(actual['record'], expected['record'], 'record')


def _assert_legacy_value(actual, expected, path):
    import base64
    import math
    import numpy as np

    assert type(actual) is type(expected), f'{path}: value type changed'
    if isinstance(expected, dict):
        assert actual.keys() == expected.keys(), f'{path}: fields changed'
        if expected.get('type') == 'array':
            assert {k: v for k, v in actual.items() if k != 'data'} == {
                k: v for k, v in expected.items() if k != 'data'}, f'{path}: array schema changed'
            dtype = np.dtype(expected['dtype'])
            if dtype.kind == 'f':
                left = np.frombuffer(base64.b64decode(actual['data']), dtype=dtype)
                right = np.frombuffer(base64.b64decode(expected['data']), dtype=dtype)
                np.testing.assert_allclose(left, right, rtol=1e-13, atol=1e-13, equal_nan=True,
                                           err_msg=f'{path}: floating array changed')
            else:
                assert actual['data'] == expected['data'], f'{path}: discrete array changed'
        else:
            for key in expected:
                _assert_legacy_value(actual[key], expected[key], f'{path}.{key}')
    elif isinstance(expected, list):
        assert len(actual) == len(expected), f'{path}: length changed'
        for index, (left, right) in enumerate(zip(actual, expected)):
            _assert_legacy_value(left, right, f'{path}[{index}]')
    elif isinstance(expected, float):
        assert math.isclose(actual, expected, rel_tol=1e-13, abs_tol=1e-13), f'{path}: {actual} != {expected}'
    else:
        assert actual == expected, f'{path}: {actual!r} != {expected!r}'
