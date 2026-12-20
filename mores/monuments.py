"""monuments and ruins: what the chronicle leaves standing (phase 8).

a pure derivation over recorded narrative events — no database, no model, no
new table. a won war raises a victory stone, heavy losses dig a mass grave, a
founding gets its shrine, a flood leaves its high-water mark, a secession its
parting stone; an extinct settlement leaves a ruin at its coordinates that
its neighbours can still see. the renderer surfaces all of it, and the myth
layer can read the same derivation when its prompts learn to mention stones.
"""

from __future__ import annotations

import math

from .config import MonumentsCfg


def derive(events: list[dict], cfg: MonumentsCfg) -> dict[int, list[dict]]:
    """per-settlement monuments from the chronicle, oldest first.

    each event is {"year", "type", "settlement", "other", "detail"} — the
    narrative row's shape. unknown types are ignored, so the derivation is
    safe to run over the whole chronicle.
    """
    out: dict[int, list[dict]] = {}

    def raise_monument(where: int | None, kind: str, year: int, **detail) -> None:
        if where is None:
            return
        out.setdefault(where, []).append({"kind": kind, "year": year, **detail})

    for event in events:
        kind = event["type"]
        year = event["year"]
        detail = event.get("detail") or {}
        settlement = event.get("settlement")
        other = event.get("other")
        if kind == "settlement_founded":
            raise_monument(
                settlement,
                "founding_shrine",
                year,
                world_start=bool(detail.get("world_start")),
                parent=other,
            )
        elif kind == "settlement_conquered":
            killed = int(detail.get("killed") or 0)
            raise_monument(other, "victory_stone", year, over=settlement, killed=killed)
            if killed >= cfg.mass_grave_killed:
                raise_monument(settlement, "mass_grave", year, killed=killed, victor=other)
        elif kind == "flood":
            raise_monument(
                settlement, "high_water_mark", year, killed=int(detail.get("killed") or 0)
            )
        elif kind in ("settlement_seceded", "civil_war"):
            # the origin keeps the parting stone; the walkers-out raise their
            # own shrine where they first camped
            raise_monument(
                other,
                "parting_stone",
                year,
                seceded=settlement,
                civil_war=kind == "civil_war",
                killed=int(detail.get("killed") or 0),
            )
            raise_monument(settlement, "founding_shrine", year, parent=other, seceded=True)

    for monuments in out.values():
        monuments.sort(key=lambda m: (m["year"], m["kind"]))
    return out


def summarize(monuments: list[dict], cap: int) -> tuple[list[dict], int]:
    """the display set: victory stones collapse into one entry once they
    crowd, then the most recent `cap` entries stand and the rest are counted.

    returns (entries, elided) where a grouped entry has kind
    "victory_stones" with count/first/latest.
    """
    stones = [m for m in monuments if m["kind"] == "victory_stone"]
    rest = [m for m in monuments if m["kind"] != "victory_stone"]
    entries: list[dict] = list(rest)
    if len(stones) > 3:
        entries.append(
            {
                "kind": "victory_stones",
                "year": stones[-1]["year"],
                "count": len(stones),
                "first": stones[0],
                "latest": stones[-1],
            }
        )
    else:
        entries.extend(stones)
    entries.sort(key=lambda m: (m["year"], m["kind"]))
    if len(entries) <= cap:
        return entries, 0
    return entries[-cap:], len(entries) - cap


def ruins_near(
    settlements: dict[int, dict], radius: float
) -> dict[int, list[dict]]:
    """for each living settlement, the extinct ones within sight.

    settlements is {id: {"x", "y", "extinct"}} — extinct None means alive.
    """
    dead = [
        (sid, s) for sid, s in settlements.items() if s.get("extinct") is not None
    ]
    out: dict[int, list[dict]] = {}
    for sid, s in settlements.items():
        if s.get("extinct") is not None:
            continue
        seen = []
        for rid, r in dead:
            distance = math.hypot(s["x"] - r["x"], s["y"] - r["y"])
            if distance <= radius:
                seen.append(
                    {
                        "settlement": rid,
                        "extinct": r["extinct"],
                        "distance": round(distance, 1),
                    }
                )
        if seen:
            seen.sort(key=lambda entry: (entry["distance"], entry["settlement"]))
            out[sid] = seen
    return out
