"""does this world ever lose anything?

extinctions stop after ~year 277 in the baseline run. real cultural evolution
keeps losing things, so either the world gets too big to lose a value, or
mutation is introducing novelty faster than drift can clear it.

the decisive comparison is mutation off. under pure axelrod plus drift, values
can only be lost — nothing creates them. if diversity still holds flat with
mutation off, the world is simply too large to lose anything and mutation is
not the culprit. if it falls, mutation is the thing holding diversity up.

reports, per mutation rate:
  values      distinct values still present, summed over dimensions
  local       mean distinct values held INSIDE one settlement
  arrivals    values that came back after being absent world-wide
  losses      values that went absent world-wide

usage:  uv run python scripts/trait-diversity.py [years]
"""

from __future__ import annotations

import sys
from dataclasses import replace

import numpy as np

from mores import config as config_mod
from mores.engine import Simulation

YEARS = int(sys.argv[1]) if len(sys.argv) > 1 else 1200
EVERY = 50
BASE = config_mod.load("config/mores.toml")


def histogram(sim) -> np.ndarray:
    """counts[dimension, value] over every living agent."""
    living = sim.pop.living()
    dims = sim.schema.n
    max_q = int(sim.value_counts.max())
    counts = np.zeros((dims, max_q), dtype=np.int64)
    if living.size == 0:
        return counts
    traits = sim.pop.traits[living]
    for d in range(dims):
        counts[d] = np.bincount(traits[:, d], minlength=max_q)
    return counts


def local_diversity(sim) -> float:
    """mean number of distinct values held within a single settlement."""
    living = sim.pop.living()
    if living.size == 0:
        return 0.0
    homes = sim.pop.settlement[living]
    traits = sim.pop.traits[living]
    totals = []
    for s in sim.st.living().tolist():
        members = traits[homes == s]
        if members.size == 0:
            continue
        totals.append(np.mean([np.unique(members[:, d]).size for d in range(members.shape[1])]))
    return float(np.mean(totals)) if totals else 0.0


def trace(mutation_rate: float, seed: int, inheritance_drift: float | None = None):
    """NOTE: there are TWO novelty sources, not one.

    `culture.mutation_rate` is horizontal (per agent, per dimension, per year).
    `culture.inheritance_drift` is vertical (per dimension, per birth). at the
    default tuning they are comparable in size — ~10 flips a year each — so
    setting mutation_rate to zero does NOT give a novelty-free world, and a
    "mutation off" run that leaves drift on is not the controlled experiment it
    looks like.
    """
    culture = replace(BASE.culture, mutation_rate=mutation_rate)
    if inheritance_drift is not None:
        culture = replace(culture, inheritance_drift=inheritance_drift)
    cfg = replace(
        BASE,
        culture=culture,
        run=replace(BASE.run, seed=seed),
        history=replace(BASE.history, enabled=False),
    )
    sim = Simulation(cfg)
    valid = np.zeros((cfg.traits.n, int(cfg.traits.value_counts().max())), dtype=bool)
    for d, dim in enumerate(cfg.traits.dimensions):
        valid[d, : len(dim.values)] = True
    total_values = int(valid.sum())

    present = histogram(sim) > 0
    losses = arrivals = 0
    series = []
    for year in range(1, YEARS + 1):
        sim.step()
        now = (histogram(sim) > 0) & valid
        losses += int((present & ~now).sum())
        arrivals += int((~present & now).sum())
        present = now
        if year % EVERY == 0:
            series.append(
                (year, int(now.sum()), total_values, local_diversity(sim), losses, arrivals,
                 int(sim.pop.living().size))
            )
    return series


def main() -> None:
    print(f"mores — is diversity only ever climbing?  ({YEARS} years, seed {BASE.run.seed})\n")
    default = BASE.culture.mutation_rate
    drift = BASE.culture.inheritance_drift
    conditions = [
        (0.0, 0.0, "BOTH novelty sources off — the true drift-only baseline"),
        (0.0, None, f"mutation off, inheritance_drift still {drift}"),
        (default, None, f"mutation {default} (default)"),
        (default * 5, None, f"mutation {default * 5}"),
    ]
    for rate, inherit, label in conditions:
        series = trace(rate, BASE.run.seed, inherit)
        print(f"--- {label} ---")
        print(f"{'year':>6} {'values':>8} {'of':>4} {'local':>7} {'lost':>6} {'regained':>9} {'people':>8}")
        for year, values, total, local, losses, arrivals, people in series:
            if year % 200 == 0 or year == EVERY:
                print(
                    f"{year:>6} {values:>8} {total:>4} {local:>7.2f} {losses:>6} "
                    f"{arrivals:>9} {people:>8,}"
                )
        first, last = series[0], series[-1]
        direction = "CLIMBING" if last[1] > first[1] else ("FLAT" if last[1] == first[1] else "FALLING")
        print(
            f"  {first[1]} -> {last[1]} of {last[2]} values  [{direction}]   "
            f"local {first[3]:.2f} -> {last[3]:.2f}   "
            f"{last[4]} losses / {last[5]} regains\n"
        )


if __name__ == "__main__":
    main()
