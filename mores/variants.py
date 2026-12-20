"""open-ended trait values.

a dimension no longer has a fixed set of values. the ones declared in config
are SEEDS; a mutation mints a new variant with a pointer to the variant it
descended from, so trait space grows over a run, loss is irreversible (an id is
never reissued), and customs acquire a phylogeny.

the two novelty sources are deliberately different, because they mean different
things:

    culture.mutation_rate      INVENTION — mints a new variant
    culture.inheritance_drift  IMITATION ERROR — re-rolls onto a variant that
                               already exists somewhere in the world

making both mint would double the minting rate for no conceptual gain and
fragment the space faster than it can consolidate. a child mishearing a parent
lands on a practice that exists; it does not invent one.

variants carry opaque labels for now. naming them is the flavour pass's job.
"""

from __future__ import annotations

import numpy as np


class VariantRegistry:
    """every trait value that has ever existed in this run, and its ancestry."""

    def __init__(self, schema) -> None:
        self.dims = schema.n
        self.names = list(schema.names)
        self._label: list[list[str]] = [list(d.values) for d in schema.dimensions]
        self._parent: list[list[int]] = [[-1] * len(d.values) for d in schema.dimensions]
        self._born_year: list[list[int]] = [[0] * len(d.values) for d in schema.dimensions]
        self._born_where: list[list[int]] = [[-1] * len(d.values) for d in schema.dimensions]
        # the high-water mark of how many people ever held it at once. this is
        # what separates a practice that established from a one-person
        # curiosity, and it is the only thing that makes an extinction worth
        # reporting in an open-ended world where most variants die unnoticed.
        self._peak: list[list[int]] = [[0] * len(d.values) for d in schema.dimensions]
        # PHASE 9: behavioural effects per variant as (agg, open, ind, wander)
        # tuples, None for the neutral majority. minted variants inherit their
        # parent's — a practice descended from a warlike one stays warlike
        # until the day effects can drift (an open question, deliberately).
        self._effects: list[list[tuple | None]] = [
            [e.as_tuple() if e is not None else None for e in d.effects]
            for d in schema.dimensions
        ]
        # PHASE 10: knowledge tiers on craft dimensions. seeds start at tier
        # 0; a minted variant inherits its parent's tier unless the mint was
        # a breakthrough. None on non-craft dimensions — customs have no up.
        self._craft: list[bool] = [getattr(d, "craft", False) for d in schema.dimensions]
        self._tier: list[list[int | None]] = [
            [0 if craft else None] * len(d.values)
            for craft, d in zip(self._craft, schema.dimensions)
        ]
        self.seed_counts = np.array([len(d.values) for d in schema.dimensions], dtype=np.int64)
        self._minted = 0

    # -- shape ---------------------------------------------------------

    def count(self, dimension: int) -> int:
        return len(self._label[dimension])

    def counts(self) -> np.ndarray:
        """per-dimension number of variants ever minted, seeds included."""
        return np.array([len(labels) for labels in self._label], dtype=np.int64)

    @property
    def minted(self) -> int:
        return self._minted

    # -- minting -------------------------------------------------------

    def mint(
        self,
        dimension: int,
        parents: np.ndarray,
        year: int,
        settlements: np.ndarray,
        advance: np.ndarray | None = None,
    ) -> np.ndarray:
        """create one new variant per parent. never reuses an id.

        `advance` (craft dimensions only) marks which mints are breakthroughs:
        those land one tier above their parent instead of beside it.
        """
        count = int(parents.size)
        if count == 0:
            return np.empty(0, dtype=np.int64)
        start = len(self._label[dimension])
        ids = np.arange(start, start + count, dtype=np.int64)
        name = self.names[dimension]
        self._label[dimension].extend(f"{name}#{i}" for i in ids.tolist())
        self._parent[dimension].extend(int(p) for p in parents.tolist())
        self._born_year[dimension].extend([year] * count)
        self._born_where[dimension].extend(int(s) for s in settlements.tolist())
        self._peak[dimension].extend([0] * count)
        effects = self._effects[dimension]
        effects.extend(effects[int(p)] for p in parents.tolist())
        tiers = self._tier[dimension]
        if self._craft[dimension]:
            bumps = (
                advance.tolist() if advance is not None else [False] * count
            )
            tiers.extend(
                tiers[int(p)] + int(up) for p, up in zip(parents.tolist(), bumps)
            )
        else:
            tiers.extend([None] * count)
        self._minted += count
        return ids

    # -- lookups -------------------------------------------------------

    def label(self, dimension: int, variant: int) -> str:
        return self._label[dimension][variant]

    def parent(self, dimension: int, variant: int) -> int:
        return self._parent[dimension][variant]

    def born_year(self, dimension: int, variant: int) -> int:
        return self._born_year[dimension][variant]

    def born_where(self, dimension: int, variant: int) -> int:
        return self._born_where[dimension][variant]

    def peak(self, dimension: int, variant: int) -> int:
        return self._peak[dimension][variant]

    def is_seed(self, dimension: int, variant: int) -> bool:
        return variant < int(self.seed_counts[dimension])

    def effects(self, dimension: int, variant: int) -> tuple | None:
        """(aggression, openness, industriousness, wanderlust), or None."""
        return self._effects[dimension][variant]

    def tier(self, dimension: int, variant: int) -> int | None:
        """knowledge tier on a craft dimension, None elsewhere."""
        return self._tier[dimension][variant]

    def tiers(self, dimension: int) -> list[int | None]:
        """the whole tier column for one dimension — the ratchet in the
        interaction hot loop reads it in bulk rather than per variant."""
        return self._tier[dimension]

    def is_craft(self, dimension: int) -> bool:
        return self._craft[dimension]

    def ancestry(self, dimension: int, variant: int) -> list[int]:
        """the chain back to a seed variant, closest first."""
        chain = [variant]
        guard = 0
        cursor = self._parent[dimension][variant]
        while cursor >= 0 and guard < 4096:
            chain.append(cursor)
            cursor = self._parent[dimension][cursor]
            guard += 1
        return chain

    def depth(self, dimension: int, variant: int) -> int:
        return len(self.ancestry(dimension, variant)) - 1

    # -- bookkeeping ---------------------------------------------------

    def observe_peak(self, dimension: int, ids: np.ndarray, holders: np.ndarray) -> None:
        """update high-water marks from this year's holder counts.

        `ids` and `holders` are parallel: holder counts arrive indexed by
        position in the compacted living-variant list, not by variant id, and
        conflating the two records every peak against the wrong variant.
        """
        peak = self._peak[dimension]
        for variant, count in zip(ids.tolist(), holders.tolist()):
            if count > peak[variant]:
                peak[variant] = count

    def payload(self, dimension: int, variant: int) -> dict:
        out = {
            "dimension": self.names[dimension],
            "id": int(variant),
            "label": self.label(dimension, variant),
            "parent": int(self.parent(dimension, variant)),
            "born": int(self.born_year(dimension, variant)),
            "born_in": int(self.born_where(dimension, variant)),
        }
        tier = self.tier(dimension, variant)
        if tier is not None:
            out["tier"] = tier
        return out

    def since(self, marks: list[int]) -> tuple[list[dict], list[int]]:
        """variant definitions minted since the given per-dimension marks.

        clients need these to render a variant they have never seen — notably
        to derive its colour from its parent's.
        """
        out: list[dict] = []
        fresh = []
        for d in range(self.dims):
            mark = marks[d] if d < len(marks) else 0
            total = len(self._label[d])
            for variant in range(mark, total):
                out.append(self.payload(d, variant))
            fresh.append(total)
        return out, fresh
