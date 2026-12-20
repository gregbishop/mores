"""every tuning knob lives in the config file, and nowhere else.

phase 4's actual deliverable is not "there is a config file" — there already
was one — it is that a knob CANNOT hide in code. these are drift tests: they
read the config dataclasses as the source of truth and fail when the shipped
config/mores.toml falls behind, so adding a knob without exposing it breaks the
build rather than quietly becoming a magic number.
"""

from __future__ import annotations

import dataclasses
import tomllib
from pathlib import Path

import pytest

from mores import config as config_mod

SHIPPED = Path("config/mores.toml")
# sections whose fields are deployment details rather than model tuning
NOT_TUNING = {"run", "stream", "history"}


def sections():
    cfg = config_mod.load(SHIPPED)
    for field in dataclasses.fields(cfg):
        if field.name in {"traits", "source", "structures"}:
            continue
        yield field.name, getattr(cfg, field.name)


def test_every_knob_appears_in_the_shipped_config():
    raw = tomllib.loads(SHIPPED.read_text())
    missing = []
    for name, section in sections():
        present = raw.get(name, {})
        for knob in dataclasses.fields(section):
            if knob.name not in present:
                missing.append(f"[{name}].{knob.name}")
    assert not missing, (
        "these knobs exist in code but not in config/mores.toml, so they are "
        f"magic numbers: {sorted(missing)}"
    )


def test_the_shipped_config_sets_no_knob_that_does_not_exist():
    """the other direction: a stale entry that quietly does nothing."""
    raw = tomllib.loads(SHIPPED.read_text())
    known = {name: {k.name for k in dataclasses.fields(s)} for name, s in sections()}
    stale = []
    for name, present in raw.items():
        if name in {"traits", "structures"}:
            continue
        for key in present:
            if key not in known.get(name, set()):
                stale.append(f"[{name}].{key}")
    assert not stale, f"config sets knobs that no longer exist: {sorted(stale)}"


def test_the_named_user_controls_are_all_present():
    cfg = config_mod.load(SHIPPED)
    assert cfg.culture.mutation_rate is not None
    assert cfg.culture.homophily is not None      # the one that was missing
    assert cfg.culture.prestige_weight is not None
    assert cfg.migration.rate is not None
    assert cfg.war.rate is not None


def test_the_knobs_that_change_the_model_are_explained():
    """a knob whose effect you cannot guess from its name needs a comment.

    deliberately NOT every knob — demanding one on `width` or `port` would only
    add noise to the file. this is the set where a wrong value quietly produces
    a different model rather than an obvious error.
    """
    text = SHIPPED.read_text()
    needs_explaining = [
        "homophily", "mutation_rate", "inheritance_drift", "prestige_weight",
        "foreign_contact_rate", "subjugation_bias", "subjugation_pull",
        "crowding_exponent", "founding_threshold", "open_novelty",
        "interaction_radius", "region_similarity", "majority_threshold",
        "divergence_threshold", "extinction_min_establishment",
    ]
    bare = []
    for knob in needs_explaining:
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith(f"{knob} ") or stripped.startswith(f"{knob}="):
                if "#" not in stripped:
                    bare.append(knob)
                break
        else:
            bare.append(f"{knob} (missing entirely)")
    assert not bare, f"knobs that change the model with no explanation: {bare}"


@pytest.mark.parametrize(
    "section,knob",
    [(name, knob.name) for name, section in sections() for knob in dataclasses.fields(section)],
)
def test_each_knob_round_trips_through_the_run_record(section, knob):
    """a knob that is not stored on the run makes old runs uninterpretable."""
    cfg = config_mod.load(SHIPPED)
    record = cfg.describe()
    assert f"{section}.{knob}" in record


def test_homophily_is_actually_consulted():
    """the knob has to reach the interaction rule, not just exist.

    tested at the MECHANISM, not through emergent statistics: measured over a
    600-year run, homophily barely moves between-settlement overlap below about
    2.0 (0.357 / 0.347 / 0.375 / 0.364 / 0.275 at 0.3 / 0.6 / 1.0 / 2.0 / 4.0),
    because foreign contact is already rare enough that bending its probability
    curve changes little. an emergent test at modest settings would be measuring
    noise. the effect is real and large where it bites, and the copy rate at a
    known overlap shows it directly.
    """
    from dataclasses import replace

    import numpy as np

    from mores.engine import Simulation

    from .conftest import tiny_config

    def copies_at(homophily: float) -> int:
        cfg = tiny_config(8, 8, 8, 8)
        cfg = replace(
            cfg,
            culture=replace(
                cfg.culture,
                homophily=homophily,
                mutation_rate=0.0,
                inheritance_drift=0.0,
                prestige_weight=0.0,
                interactions_per_agent=1.0,
            ),
        )
        sim = Simulation(cfg)
        living = sim.pop.living()
        # everyone shares exactly half their customs with everyone else
        half = np.array([0, 0, 1, 1], dtype=np.int32)
        other = np.array([0, 0, 2, 2], dtype=np.int32)
        sim.pop.traits[living[0::2]] = half
        sim.pop.traits[living[1::2]] = other
        total = 0
        for _ in range(40):
            sim.events = type(sim.events)()
            sim._alive_variants = sim.alive_variants()
            sim._interact()
            total += sim.events.copies
            # reset so every round starts from the same 0.5 overlap
            sim.pop.traits[living[0::2]] = half
            sim.pop.traits[living[1::2]] = other
        return total

    tolerant = copies_at(0.5)
    neutral = copies_at(1.0)
    fussy = copies_at(4.0)
    # at overlap 0.5 the probabilities are 0.71 / 0.50 / 0.06
    assert tolerant > neutral > fussy, (
        f"homophily did not bend the copy rate: {tolerant} / {neutral} / {fussy}"
    )
    assert fussy < tolerant / 4, "the effect is far weaker than the exponent implies"
