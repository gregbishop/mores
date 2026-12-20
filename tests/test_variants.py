"""open-ended trait novelty.

mutation MINTS a new variant with a parent pointer; inheritance drift re-rolls
onto a variant that already exists. loss is permanent because an id is never
reissued.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from mores.engine import Simulation
from mores.variants import VariantRegistry

from .conftest import tiny_config


def opened(*sizes, **culture):
    cfg = tiny_config(*sizes)
    return replace(cfg, culture=replace(cfg.culture, open_novelty=True, **culture))


def closed(*sizes, **culture):
    cfg = tiny_config(*sizes)
    return replace(cfg, culture=replace(cfg.culture, open_novelty=False, **culture))


# ------------------------------------------------------------- registry


def test_the_registry_starts_with_the_configured_seeds():
    cfg = opened(5, 6, 7)
    registry = VariantRegistry(cfg.traits)
    assert list(registry.counts()) == [5, 6, 7]
    assert registry.minted == 0
    for d in range(3):
        for v in range(registry.count(d)):
            assert registry.is_seed(d, v)
            assert registry.parent(d, v) == -1
            assert registry.label(d, v) == cfg.traits.dimensions[d].values[v]


def test_minting_never_reuses_an_id_so_loss_is_permanent():
    cfg = opened(4, 4)
    registry = VariantRegistry(cfg.traits)
    first = registry.mint(0, np.array([0, 1]), 10, np.array([3, 3]))
    second = registry.mint(0, np.array([0]), 20, np.array([1]))
    assert list(first) == [4, 5]
    assert list(second) == [6]
    assert len(set(first.tolist() + second.tolist())) == 3
    assert registry.parent(0, 4) == 0
    assert registry.born_year(0, 6) == 20
    assert registry.born_where(0, 6) == 1
    assert not registry.is_seed(0, 4)


def test_a_variant_can_be_traced_back_to_its_seed():
    cfg = opened(3, 3)
    registry = VariantRegistry(cfg.traits)
    a = int(registry.mint(0, np.array([2]), 5, np.array([0]))[0])
    b = int(registry.mint(0, np.array([a]), 9, np.array([0]))[0])
    c = int(registry.mint(0, np.array([b]), 40, np.array([0]))[0])
    assert registry.ancestry(0, c) == [c, b, a, 2]
    assert registry.depth(0, c) == 3
    assert registry.depth(0, 2) == 0


def test_peaks_are_recorded_against_the_right_variant():
    """regression: holder counts arrive indexed by position in the compacted
    living list, not by variant id, and conflating them records every peak
    against the wrong variant."""
    cfg = opened(3)
    registry = VariantRegistry(cfg.traits)
    registry.mint(0, np.array([0, 0]), 1, np.array([0, 0]))   # ids 3, 4
    registry.observe_peak(0, np.array([0, 4]), np.array([12, 7]))
    assert registry.peak(0, 0) == 12
    assert registry.peak(0, 4) == 7
    assert registry.peak(0, 3) == 0, "a variant nobody held must not inherit a peak"


# ----------------------------------------------------------- the engine


def test_mutation_mints_and_inheritance_drift_does_not():
    sim = Simulation(opened(5, 6, 7, mutation_rate=0.01, inheritance_drift=0.05))
    sim.run(60)
    assert sim.variants.minted > 0, "mutation never minted anything"
    seeds = sim.variants.seed_counts
    for d in range(3):
        for v in range(int(seeds[d]), sim.variants.count(d)):
            # everything past the seeds came from mutation, and knows its parent
            assert sim.variants.parent(d, v) >= 0
            assert not sim.variants.is_seed(d, v)


def test_inheritance_drift_alone_never_grows_the_vocabulary():
    """imitation error lands on a practice that exists; it does not invent."""
    sim = Simulation(opened(5, 6, 7, mutation_rate=0.0, inheritance_drift=0.2))
    before = list(sim.variants.counts())
    sim.run(80)
    assert sim.variants.minted == 0
    assert list(sim.variants.counts()) == before


def test_every_value_in_play_is_a_real_variant():
    sim = Simulation(opened(5, 6, 7, mutation_rate=0.005))
    sim.run(120)
    living = sim.pop.living()
    assert living.size
    traits = sim.pop.traits[living]
    for d in range(3):
        assert traits[:, d].min() >= 0
        assert traits[:, d].max() < sim.variants.count(d)


def test_a_lost_variant_never_returns():
    """the whole point of open novelty: extinction is permanent."""
    sim = Simulation(opened(5, 6, 7, mutation_rate=0.004))
    seen_dead: set[tuple[int, int]] = set()
    alive_before = {d: set(a.tolist()) for d, a in enumerate(sim.alive_variants())}
    for _ in range(200):
        sim.step()
        alive_now = {d: set(a.tolist()) for d, a in enumerate(sim.alive_variants())}
        for d in alive_now:
            returned = alive_now[d] & {v for (dd, v) in seen_dead if dd == d}
            assert not returned, f"variant {returned} came back from the dead"
            for v in alive_before[d] - alive_now[d]:
                seen_dead.add((d, v))
        alive_before = alive_now
    assert seen_dead, "nothing ever died — this test would prove nothing"


def test_closed_novelty_still_works_and_never_grows():
    sim = Simulation(closed(5, 6, 7, mutation_rate=0.01))
    before = list(sim.variants.counts())
    sim.run(80)
    assert sim.variants.minted == 0
    assert list(sim.variants.counts()) == before
    living = sim.pop.living()
    assert (sim.pop.traits[living] < np.array(before)).all()


def test_open_and_closed_are_both_reproducible():
    for factory in (opened, closed):
        a, b = Simulation(factory(5, 5, 5)), Simulation(factory(5, 5, 5))
        a.run(60)
        b.run(60)
        la, lb = a.pop.living(), b.pop.living()
        assert la.size == lb.size
        assert (a.pop.traits[la] == b.pop.traits[lb]).all()
        assert a.variants.minted == b.variants.minted


def test_traits_are_wide_enough_for_a_growing_vocabulary():
    """int8 would wrap silently once a dimension passes 127 variants."""
    sim = Simulation(opened(5, 5, 5))
    assert sim.pop.traits.dtype == np.int32


def test_new_variants_are_announced_once_each():
    sim = Simulation(opened(5, 6, 7, mutation_rate=0.01))
    marks = [0] * sim.schema.n
    announced: set[tuple[str, int]] = set()
    for _ in range(50):
        sim.step()
        fresh, marks = sim.variants.since(marks)
        for definition in fresh:
            key = (definition["dimension"], definition["id"])
            assert key not in announced, "a variant was announced twice"
            announced.add(key)
    assert announced, "nothing was ever announced"
    total = sum(sim.variants.count(d) for d in range(sim.schema.n))
    assert len(announced) == total, "some variants were never announced"
