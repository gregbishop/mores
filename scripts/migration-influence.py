"""does migration move trait mass, or only fail to make headlines?

narratable wave events are rare at the default tuning. that is a statement
about what is nameable, not about what is influential — a trickle can carry a
lot of culture without ever producing a discrete moment worth a sentence.

two measurements, because either alone is misleading:

  ablation   the same seed run at several migration rates. this is the
             counterfactual: if switching migration off changes nothing, it is
             not a vector, whatever the correlations say.

  partial correlation   within one run, cumulative pairwise migration flow
             against final pairwise cultural similarity, CONTROLLING FOR
             DISTANCE. nearby settlements both migrate to each other more and
             talk to each other more, so the raw correlation is confounded and
             would overstate migration's role badly.

usage:  uv run python scripts/migration-influence.py [years] [seeds]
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


def run_with(rate: float, seed: int, track_flow: bool = False):
    cfg = replace(
        BASE,
        migration=replace(BASE.migration, rate=rate),
        run=replace(BASE.run, seed=seed),
        history=replace(BASE.history, enabled=False),
    )
    sim = Simulation(cfg)
    capacity = cfg.settlements.max_settlements
    flow = np.zeros((capacity, capacity)) if track_flow else None
    for _ in range(YEARS):
        events = sim.step()
        if track_flow:
            for batch in events.moved:
                for origin, destination in zip(
                    batch.origin.tolist(), batch.destination.tolist()
                ):
                    flow[origin, destination] += 1
                    flow[destination, origin] += 1
    return sim, flow


def pairwise(sim):
    """dominant-vector similarity and distance for every live settlement pair."""
    live = sim.st.living()
    living = sim.pop.living()
    homes = sim.pop.settlement[living]
    doms = {}
    for s in live.tolist():
        members = living[homes == s]
        if members.size:
            doms[s] = dominant(sim.pop.traits[members], sim.value_counts)
    ids = sorted(doms)
    rows = []
    for i, a in enumerate(ids):
        for b in ids[i + 1 :]:
            similarity = float((doms[a] == doms[b]).mean())
            distance = float(np.hypot(sim.st.x[a] - sim.st.x[b], sim.st.y[a] - sim.st.y[b]))
            rows.append((a, b, similarity, distance))
    return rows


def between_similarity(sim) -> float:
    rows = pairwise(sim)
    return float(np.mean([r[2] for r in rows])) if rows else 0.0


def partial_correlation(x, y, z):
    """corr(x, y) with the linear effect of z removed from both."""
    x, y, z = np.asarray(x), np.asarray(y), np.asarray(z)
    if x.size < 10:
        return float("nan"), 0

    def residual(v):
        design = np.column_stack([np.ones_like(z), z])
        coefficients, *_ = np.linalg.lstsq(design, v, rcond=None)
        return v - design @ coefficients

    rx, ry = residual(x), residual(y)
    if rx.std() == 0 or ry.std() == 0:
        return float("nan"), x.size
    return float(np.corrcoef(rx, ry)[0, 1]), x.size


def main() -> None:
    print(f"mores — is migration a working transmission vector?  ({YEARS} years)\n")

    print("ABLATION — same seeds, migration rate varied")
    print(f"{'rate':>8} {'×default':>9} | " + " ".join(f"{'seed ' + str(s):>10}" for s in range(SEEDS)) + f" {'mean':>8}")
    default = BASE.migration.rate
    rates = [0.0, default / 4, default, default * 4, default * 16]
    ablation = {}
    for rate in rates:
        values = []
        for seed in range(SEEDS):
            sim, _ = run_with(rate, BASE.run.seed + seed)
            values.append(between_similarity(sim))
        ablation[rate] = values
        multiple = "off" if rate == 0 else f"{rate / default:.2f}×"
        print(
            f"{rate:>8.4f} {multiple:>9} | "
            + " ".join(f"{v:>10.4f}" for v in values)
            + f" {np.mean(values):>8.4f}"
        )

    off = np.mean(ablation[0.0])
    on = np.mean(ablation[default])
    high = np.mean(ablation[default * 16])
    print(
        f"\n  migration off -> default: between-settlement similarity "
        f"{off:.4f} -> {on:.4f}  ({on - off:+.4f})"
    )
    print(f"  default -> 16x:           {on:.4f} -> {high:.4f}  ({high - on:+.4f})")

    print("\n\nPARTIAL CORRELATION — flow vs similarity, controlling for distance")
    print(f"{'seed':>6} {'pairs':>7} {'raw r':>9} {'partial r':>11} {'r(dist,sim)':>13} {'flowing pairs':>14}")
    raw_all, partial_all = [], []
    for seed in range(SEEDS):
        sim, flow = run_with(default, BASE.run.seed + seed, track_flow=True)
        rows = pairwise(sim)
        if not rows:
            continue
        similarity = np.array([r[2] for r in rows])
        distance = np.array([r[3] for r in rows])
        flows = np.array([flow[r[0], r[1]] for r in rows])
        raw = float(np.corrcoef(flows, similarity)[0, 1])
        partial, n = partial_correlation(flows, similarity, distance)
        distance_r = float(np.corrcoef(distance, similarity)[0, 1])
        raw_all.append(raw)
        partial_all.append(partial)
        print(
            f"{BASE.run.seed + seed:>6} {len(rows):>7} {raw:>9.3f} {partial:>11.3f} "
            f"{distance_r:>13.3f} {int((flows > 0).sum()):>14}"
        )
    print(
        f"\n  mean raw r = {np.mean(raw_all):+.3f}   "
        f"mean partial r (distance removed) = {np.mean(partial_all):+.3f}"
    )
    print(
        "\n  raw r counts the confound: near settlements both migrate to each other\n"
        "  and talk to each other. the partial r is migration's own contribution."
    )


if __name__ == "__main__":
    main()
