from __future__ import annotations

import numpy as np
import pytest

from mores import traits as T


@pytest.mark.parametrize("sizes", [(2, 2), (5, 6, 7), (3, 4, 5, 6, 7, 8, 9, 10)])
def test_operations_are_generic_over_any_trait_shape(sizes):
    """no code path may care how many dimensions there are, or how wide they are."""
    rng = np.random.default_rng(0)
    counts = np.array(sizes, dtype=np.int64)
    v = T.random_vectors(rng, 500, counts)
    assert v.shape == (500, len(sizes))
    assert (v >= 0).all()
    assert (v < counts).all()


def test_overlap_is_fraction_of_shared_dimensions():
    a = np.array([[0, 1, 2, 3]], dtype=np.int8)
    b = np.array([[0, 1, 9, 9]], dtype=np.int8)
    assert T.overlap(a, b)[0] == pytest.approx(0.5)
    assert T.overlap(a, a)[0] == 1.0


def test_mutation_always_changes_the_value_and_stays_in_range():
    rng = np.random.default_rng(1)
    counts = np.array([3, 4, 5], dtype=np.int64)
    traits = T.random_vectors(rng, 200, counts)
    rows = np.arange(200)
    before = traits.copy()
    agents, dims, old, new = T.mutate(rng, traits, rows, rate=1.0, value_counts=counts)
    assert agents.size == 200 * 3
    assert (traits != before).all()
    assert (traits < counts).all()
    assert (traits >= 0).all()


def test_mutation_reports_what_it_changed():
    """the detail is what makes a surviving mutation attributable later."""
    rng = np.random.default_rng(5)
    counts = np.array([6, 6, 6], dtype=np.int64)
    traits = T.random_vectors(rng, 100, counts)
    before = traits.copy()
    agents, dims, old, new = T.mutate(rng, traits, np.arange(100), 1.0, counts)
    assert agents.size == dims.size == old.size == new.size
    assert agents.size == 100 * 3, "nothing mutated — this test would prove nothing"
    assert (old != new).all()
    for agent, dimension, was, became in zip(agents, dims, old, new):
        assert before[agent, dimension] == was
        assert traits[agent, dimension] == became


def test_mutation_at_zero_rate_is_a_no_op():
    rng = np.random.default_rng(2)
    counts = np.array([4, 4], dtype=np.int64)
    traits = T.random_vectors(rng, 50, counts)
    before = traits.copy()
    agents, _, _, _ = T.mutate(rng, traits, np.arange(50), 0.0, counts)
    assert agents.size == 0
    assert (traits == before).all()


def test_children_take_every_dimension_from_a_parent_when_drift_is_zero():
    rng = np.random.default_rng(3)
    counts = np.array([6, 6, 6, 6], dtype=np.int64)
    mum = T.random_vectors(rng, 300, counts)
    dad = T.random_vectors(rng, 300, counts)
    child, took_left = T.inherit(rng, mum, dad)
    assert ((child == mum) | (child == dad)).all()
    # the parent mask is what carries provenance forward; it must match the values
    assert (child[took_left] == mum[took_left]).all()
    assert (child[~took_left] == dad[~took_left]).all()
    # and both parents actually contribute
    assert (child == mum).mean() < 1.0
    assert (child == dad).mean() < 1.0


def test_imitation_error_lands_on_a_variant_that_already_exists():
    """drift is now the caller's business, and it re-rolls rather than invents."""
    rng = np.random.default_rng(4)
    alive = [np.array([0, 3, 7]), np.array([1, 4]), np.array([2])]
    current = np.array([0, 3, 1, 4, 2, 2], dtype=np.int32)
    dims = np.array([0, 0, 1, 1, 2, 2])
    out = T.reroll_existing(rng, current, dims, alive)
    for value, d, was in zip(out.tolist(), dims.tolist(), current.tolist()):
        assert value in alive[d].tolist(), "invented a variant that does not exist"
        if alive[d].size >= 2:
            assert value != was, "a re-roll must land somewhere else"
        else:
            assert value == was, "nothing to land on, so leave it alone"


def test_dominant_picks_the_modal_value_per_dimension():
    traits = np.array([[1, 0], [1, 2], [1, 2], [3, 2]], dtype=np.int8)
    counts = np.array([4, 3], dtype=np.int64)
    assert list(T.dominant(traits, counts)) == [1, 2]
