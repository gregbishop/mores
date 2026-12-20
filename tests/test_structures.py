"""structures are declared in config and resolved against the trait schema.

no structure knowledge lives in the engine, and a client is told trait *values*
— never an angle, a texture or a colour.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from mores.config import ConfigError, StructureRule
from mores.engine import Simulation
from mores.state import settlements_payload

from .conftest import tiny_config


def config_with_structures(*rules: StructureRule):
    cfg = tiny_config(5, 6, 7)
    return replace(cfg, structures=rules)


def test_structures_are_emitted_as_trait_values():
    cfg = config_with_structures(
        StructureRule(kind="dwelling", per_people=10, type_from="dim0", orientation_from="dim2")
    )
    sim = Simulation(cfg)
    sim.run(30)
    settlements = settlements_payload(sim)
    assert settlements
    checked = 0
    for s in settlements:
        for structure in s["structures"]:
            checked += 1
            assert structure["kind"] == "dwelling"
            assert structure["count"] == s["population"] // 10
            assert structure["type"] in cfg.traits.dimensions[0].values
            assert structure["orientation"] in cfg.traits.dimensions[2].values
    assert checked, "no settlement built anything — this test would prove nothing"


def test_a_settlement_below_the_threshold_builds_nothing():
    cfg = config_with_structures(StructureRule(kind="palace", per_people=10_000))
    sim = Simulation(cfg)
    sim.run(10)
    payload = settlements_payload(sim)
    assert payload, "no settlements to check"
    assert all(s["structures"] == [] for s in payload)


def test_structures_are_optional():
    sim = Simulation(tiny_config(4, 4, 4))
    sim.run(10)
    payload = settlements_payload(sim)
    assert payload, "no settlements to check"
    assert all(s["structures"] == [] for s in payload)


def test_a_structure_naming_an_unknown_dimension_is_rejected():
    with pytest.raises(ConfigError, match="not a trait dimension"):
        config_with_structures(StructureRule(kind="tomb", type_from="no_such_trait")).validate()


def test_structures_follow_a_changed_trait_set_without_code_changes():
    """rename the dimensions, point the rule at a different one, still works."""
    cfg = tiny_config(3, 3, 3, 3, 3, 3, 3, 3, 3)
    cfg = replace(cfg, structures=(StructureRule(kind="hall", per_people=5, type_from="dim8"),))
    cfg.validate()
    sim = Simulation(cfg)
    sim.run(20)
    payload = settlements_payload(sim)
    assert payload, "no settlements to check"
    checked = 0
    for s in payload:
        for structure in s["structures"]:
            checked += 1
            assert structure["type"] in cfg.traits.dimensions[8].values
            assert "orientation" not in structure
    assert checked, "no settlement built anything — this test would prove nothing"
