"""can a newly minted variant actually establish, or does it die a curiosity?

open-ended novelty puts every invention into the world held by exactly ONE
person. whether such a variant can grow from there decides whether
`mutation_rate` is a meaningful knob or just a source of noise that never
reaches the culture — which is the difference between "invention matters" and
"invention is a rounding error", and it has to be answered before tuning.

this is the infinite-alleles question: with a fixed value set, novelty lands on
a practice that already has practitioners; with an open set it does not.

reports, for each mutation rate:
  minted        variants created
  reached N     how many ever had N simultaneous practitioners
  majority      how many ever became a settlement's dominant custom
  survivors     how many are still held at the end
  age           how long survivors have been around

usage:  uv run python scripts/variant-fate.py [years] [seeds]
"""

from __future__ import annotations

import sys
from dataclasses import replace

import numpy as np

from mores import config as config_mod
from mores.engine import Simulation
from mores.traits import dominant

YEARS = int(sys.argv[1]) if len(sys.argv) > 1 else 800
SEEDS = int(sys.argv[2]) if len(sys.argv) > 2 else 3
BASE = config_mod.load("config/mores.toml")


def trial(mutation_rate: float, seed: int) -> dict:
    cfg = replace(
        BASE,
        culture=replace(BASE.culture, mutation_rate=mutation_rate, open_novelty=True),
        run=replace(BASE.run, seed=seed),
        history=replace(BASE.history, enabled=False),
    )
    sim = Simulation(cfg)
    dims = cfg.traits.n
    # a variant that was ever the dominant custom of some settlement
    ever_dominant = [set() for _ in range(dims)]

    for _ in range(YEARS):
        sim.step()
        living = sim.pop.living()
        if living.size == 0:
            continue
        homes = sim.pop.settlement[living]
        for s in sim.st.living().tolist():
            members = living[homes == s]
            if members.size == 0:
                continue
            dom = dominant(sim.pop.traits[members], sim.value_counts)
            for d in range(dims):
                ever_dominant[d].add(int(dom[d]))

    registry = sim.variants
    seeds = registry.seed_counts
    alive = sim.alive_variants()
    living_ids = [set(a.tolist()) for a in alive]

    minted = 0
    peaks: list[int] = []
    dominant_count = 0
    survivor_ages: list[int] = []
    survivors = 0
    for d in range(dims):
        for v in range(int(seeds[d]), registry.count(d)):
            minted += 1
            peaks.append(registry.peak(d, v))
            if v in ever_dominant[d]:
                dominant_count += 1
            if v in living_ids[d]:
                survivors += 1
                survivor_ages.append(sim.year - registry.born_year(d, v))

    peaks_arr = np.array(peaks) if peaks else np.zeros(1)
    return {
        "minted": minted,
        "peak_1": int((peaks_arr <= 1).sum()),
        "peak_5": int((peaks_arr >= 5).sum()),
        "peak_25": int((peaks_arr >= 25).sum()),
        "peak_max": int(peaks_arr.max()),
        "dominant": dominant_count,
        "survivors": survivors,
        "median_age": int(np.median(survivor_ages)) if survivor_ages else 0,
    }


def main() -> None:
    print(f"mores — do minted variants establish?  ({YEARS} years, {SEEDS} seeds)\n")
    default = BASE.culture.mutation_rate
    rates = [default / 5, default, default * 5, default * 25]
    print(
        f"{'rate':>9} {'minted':>8} {'died at 1':>10} {'reached 5':>10} {'reached 25':>11} "
        f"{'ever dominant':>14} {'alive at end':>13} {'peak max':>9}"
    )
    for rate in rates:
        runs = [trial(rate, BASE.run.seed + s) for s in range(SEEDS)]
        avg = lambda k: np.mean([r[k] for r in runs])
        minted = avg("minted")
        pct = lambda k: f"{avg(k):.0f} ({100 * avg(k) / max(minted, 1):.1f}%)"
        print(
            f"{rate:>9.5f} {minted:>8.0f} {pct('peak_1'):>10} {pct('peak_5'):>10} "
            f"{pct('peak_25'):>11} {pct('dominant'):>14} {pct('survivors'):>13} "
            f"{avg('peak_max'):>9.0f}"
        )

    print(
        "\n  'died at 1' never had a second practitioner — invention that nobody copied.\n"
        "  'ever dominant' became some settlement's leading custom at least once:\n"
        "  that is the bar for invention actually mattering."
    )


if __name__ == "__main__":
    main()
