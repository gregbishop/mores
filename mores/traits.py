"""generic operations on trait vectors.

everything here is defined over an (n, f) int8 matrix and a length-f vector of
value counts. nothing knows what a dimension *means*, so the trait set can grow,
shrink, or be replaced wholesale without touching this file.
"""

from __future__ import annotations

import numpy as np


def random_vectors(rng: np.random.Generator, n: int, value_counts: np.ndarray) -> np.ndarray:
    """n uniformly random culture vectors."""
    f = value_counts.size
    return (rng.random((n, f)) * value_counts).astype(np.int8)


def overlap(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """axelrod cultural overlap: fraction of dimensions on which two rows agree.

    this is the interaction probability in the base model. an overlap of zero
    means the pair can never interact — that absorbing condition is the whole
    reason cultural boundaries freeze instead of dissolving.
    """
    return (a == b).mean(axis=1)


def resample_differing(
    rng: np.random.Generator, current: np.ndarray, dim_index: np.ndarray, value_counts: np.ndarray
) -> np.ndarray:
    """pick a new value for each entry that is guaranteed to differ from the current one."""
    counts = value_counts[dim_index]
    step = rng.integers(1, counts)
    return ((current.astype(np.int64) + step) % counts).astype(np.int8)


EMPTY = np.empty(0, dtype=np.int64)


def mutate(
    rng: np.random.Generator,
    traits: np.ndarray,
    rows: np.ndarray,
    rate: float,
    value_counts: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """per-agent per-dimension drift, applied in place.

    returns (agents, dimensions, old values, new values). the caller gets the
    detail for free — the arrays already exist here — and a mutation that
    survives is one of the few things in the model with a clean, single cause,
    so it is worth being able to point at.
    """
    if rate <= 0.0 or rows.size == 0:
        return EMPTY, EMPTY, EMPTY, EMPTY
    mask = rng.random((rows.size, value_counts.size)) < rate
    hit_row, hit_col = np.nonzero(mask)
    if hit_row.size == 0:
        return EMPTY, EMPTY, EMPTY, EMPTY
    targets = rows[hit_row]
    old = traits[targets, hit_col].copy()
    new = resample_differing(rng, old, hit_col, value_counts)
    traits[targets, hit_col] = new
    return targets, hit_col, old, new


def inherit(
    rng: np.random.Generator,
    left: np.ndarray,
    right: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """children take each dimension from one parent or the other.

    returns (child values, which parent each came from). the parent mask is
    what carries PROVENANCE down the generations: a value a child inherits was
    brought into the settlement by whatever channel brought it to that parent,
    and attributing it only to the last hop loses migration's influence after a
    single generation.

    drift is applied by the caller, because what a drifted value BECOMES is a
    novelty policy (mint a new variant, or re-roll onto an existing one) and
    that decision does not belong in the trait mechanics.
    """
    take_left = rng.random(left.shape) < 0.5
    child = np.where(take_left, left, right).astype(left.dtype)
    return child, take_left


def choose(rng: np.random.Generator, shape: tuple[int, ...], rate: float):
    """positions that fire at `rate`, as (row, column) index arrays."""
    if rate <= 0.0 or shape[0] == 0:
        return EMPTY, EMPTY
    return np.nonzero(rng.random(shape) < rate)


def reroll_existing(
    rng: np.random.Generator,
    current: np.ndarray,
    dim_index: np.ndarray,
    alive: list[np.ndarray],
) -> np.ndarray:
    """pick a DIFFERENT variant that already exists somewhere in the world.

    imitation error: the child lands on a practice that exists, rather than
    inventing one. where a dimension has only one living variant there is
    nothing to land on, so the value is left alone.
    """
    out = current.copy()
    for d in np.unique(dim_index):
        pool = alive[int(d)]          # sorted, and every current value is in it
        if pool.size < 2:
            continue
        where = np.flatnonzero(dim_index == d)
        position = np.searchsorted(pool, current[where])
        # rotate by a non-zero offset: always lands on a different live variant
        offset = rng.integers(1, pool.size, size=where.size)
        out[where] = pool[(position + offset) % pool.size]
    return out


def dominant(traits: np.ndarray, value_counts: np.ndarray) -> np.ndarray:
    """modal value per dimension over a set of agents."""
    f = value_counts.size
    out = np.zeros(f, dtype=traits.dtype)
    if traits.shape[0] == 0:
        return out
    for d in range(f):
        out[d] = np.bincount(traits[:, d], minlength=int(value_counts[d])).argmax()
    return out
