"""measurement. these are the numbers that tell you whether the model is
actually doing culture, or just melting into one blob / static noise.

the two that matter most:

  cultures / largest — the axelrod order parameter. one culture holding ~100%
    of the population is a converged (monocultural) world. thousands of tiny
    cultures is disorder, not culture.
  edge — mean within-settlement overlap minus mean between-settlement overlap.
    this is the cultural boundary. a large, *stable* edge is the thing phase 1
    is trying to demonstrate.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .traits import dominant


@dataclass
class DimensionStat:
    name: str
    dominant_value: str
    dominant_share: float
    values_present: int
    values_possible: int
    entropy: float


@dataclass
class LineStat:
    """one founding line's footprint: its root settlement and everything the
    line's settlements — living or dead — did. this is how a disposition is
    verified: a warlike line must show more wars than its neighbours, in
    numbers, not vibes."""

    line: int
    settlements: int      # living settlements of the line
    people: int
    wars: int             # wars fought, both sides, cumulative over the run
    victories: int
    trades: int
    wealth: float
    aggression: float
    openness: float
    industriousness: float
    wanderlust: float


def line_roots(st) -> np.ndarray:
    """founding-line root per settlement id. a parent always carries a lower id
    than its daughter (slots are appended, never reused), so one forward pass
    resolves every chain."""
    roots = np.arange(st.n)
    for i in range(st.n):
        p = st.parent[i]
        if p >= 0:
            roots[i] = roots[p]
    return roots


def line_activity(sim) -> list[LineStat]:
    if sim.st.n == 0:
        return []
    roots = line_roots(sim.st)
    counts = sim.settlement_counts()
    alive = sim.st.alive[: sim.st.n]
    out = []
    for line in np.unique(roots):
        members = np.flatnonzero(roots == line)
        living = members[alive[members]]
        out.append(
            LineStat(
                line=int(line),
                settlements=int(living.size),
                people=int(counts[members].sum()),
                wars=int(sim.st.wars[members].sum()),
                victories=int(sim.st.victories[members].sum()),
                trades=int(sim.st.trades[members].sum()),
                wealth=float(sim.st.wealth[living].sum()),
                aggression=float(sim.st.aggression[line]),
                openness=float(sim.st.openness[line]),
                industriousness=float(sim.st.industriousness[line]),
                wanderlust=float(sim.st.wanderlust[line]),
            )
        )
    out.sort(key=lambda s: -s.people)
    return out


def format_lines(lines: list[LineStat]) -> str:
    rows = [
        f"{'line':>5} {'setts':>6} {'people':>7} {'wars':>5} {'won':>4} "
        f"{'trades':>7} {'wealth':>8}  {'disposition (agg/open/ind/wander)':<34}"
    ]
    for s in lines:
        disposition = f"{s.aggression:g} / {s.openness:g} / {s.industriousness:g} / {s.wanderlust:g}"
        rows.append(
            f"{s.line:>5} {s.settlements:>6} {s.people:>7} {s.wars:>5} {s.victories:>4} "
            f"{s.trades:>7} {s.wealth:>8.0f}  {disposition:<34}"
        )
    return "\n".join(rows)


@dataclass
class Report:
    year: int
    agents: int
    settlements: int
    cultures: int
    largest_share: float
    within_overlap: float
    between_overlap: float
    edge: float
    regions: int
    subjugated: int
    dimensions: list[DimensionStat] = field(default_factory=list)


def _sampled_overlaps(sim, sample: int, rng: np.random.Generator) -> tuple[float, float]:
    living = sim.pop.living()
    if living.size < 2:
        return 0.0, 0.0
    a = living[rng.integers(0, living.size, size=sample)]
    b = living[rng.integers(0, living.size, size=sample)]
    keep = a != b
    a, b = a[keep], b[keep]
    if a.size == 0:
        return 0.0, 0.0
    ov = (sim.pop.traits[a] == sim.pop.traits[b]).mean(axis=1)
    same = sim.pop.settlement[a] == sim.pop.settlement[b]
    within = float(ov[same].mean()) if same.any() else 0.0
    between = float(ov[~same].mean()) if (~same).any() else 0.0
    return within, between


def _regions(sim, threshold: float | None = None) -> int:
    """settlements linked when they are within contact range *and* culturally alike.

    counts connected components — a proxy for 'how many distinct cultural
    territories are on the map'.
    """
    if threshold is None:
        threshold = sim.cfg.measurement.region_similarity
    live = sim.st.living()
    if live.size == 0:
        return 0
    living = sim.pop.living()
    doms = np.stack(
        [
            dominant(sim.pop.traits[living[sim.pop.settlement[living] == s]], sim.value_counts)
            for s in live
        ]
    )
    parent = list(range(live.size))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    radius = sim.cfg.world.interaction_radius
    for i in range(live.size):
        for j in range(i + 1, live.size):
            d = np.hypot(sim.st.x[live[i]] - sim.st.x[live[j]], sim.st.y[live[i]] - sim.st.y[live[j]])
            if d > radius:
                continue
            if (doms[i] == doms[j]).mean() < threshold:
                continue
            ri, rj = find(i), find(j)
            if ri != rj:
                parent[ri] = rj
    return len({find(i) for i in range(live.size)})


def measure(sim, sample: int | None = None, rng: np.random.Generator | None = None) -> Report:
    rng = rng or np.random.default_rng(0)
    if sample is None:
        sample = sim.cfg.measurement.overlap_sample
    living = sim.pop.living()
    live_st = sim.st.living()
    if living.size == 0:
        return Report(sim.year, 0, 0, 0, 0.0, 0.0, 0.0, 0.0, 0, 0)

    traits = sim.pop.traits[living]
    _, counts = np.unique(traits, axis=0, return_counts=True)
    within, between = _sampled_overlaps(sim, sample, rng)

    dims = []
    for d, dim in enumerate(sim.schema.dimensions):
        minted = int(sim.variants.count(d))
        hist = np.bincount(traits[:, d], minlength=minted).astype(float)
        share = hist / hist.sum()
        nonzero = share[share > 0]
        in_use = int((hist > 0).sum())
        # with open-ended novelty the denominator grows, so entropy is
        # normalised against what is ALIVE rather than against a fixed set —
        # otherwise it falls forever simply because more variants have existed
        entropy = float(-(nonzero * np.log(nonzero)).sum() / np.log(max(in_use, 2)))
        top = int(hist.argmax())
        dims.append(
            DimensionStat(
                name=dim.name,
                dominant_value=sim.variants.label(d, top),
                dominant_share=float(share[top]),
                values_present=in_use,
                values_possible=minted,
                entropy=entropy,
            )
        )

    return Report(
        year=sim.year,
        agents=int(living.size),
        settlements=int(live_st.size),
        cultures=int(counts.size),
        largest_share=float(counts.max() / living.size),
        within_overlap=within,
        between_overlap=between,
        edge=within - between,
        regions=_regions(sim),
        subjugated=int((sim.st.conqueror[: sim.st.n] >= 0).sum()),
        dimensions=dims,
    )


HEADER = (
    f"{'year':>6} {'agents':>7} {'setts':>6} {'cultures':>9} {'largest':>8} "
    f"{'within':>7} {'between':>8} {'edge':>7} {'regions':>8} {'subj':>5}"
)


def format_row(r: Report) -> str:
    return (
        f"{r.year:>6} {r.agents:>7} {r.settlements:>6} {r.cultures:>9} "
        f"{r.largest_share:>8.3f} {r.within_overlap:>7.3f} {r.between_overlap:>8.3f} "
        f"{r.edge:>7.3f} {r.regions:>8} {r.subjugated:>5}"
    )


def format_dimensions(r: Report) -> str:
    width = max((len(d.name) for d in r.dimensions), default=0)
    lines = []
    for d in r.dimensions:
        lines.append(
            f"    {d.name:<{width}}  {d.dominant_value:<18} "
            f"{d.dominant_share:5.2f}  living {d.values_present:>4} of "
            f"{d.values_possible:<5} minted  H={d.entropy:.2f}"
        )
    return "\n".join(lines)
