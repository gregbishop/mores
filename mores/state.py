"""world state emitted to clients.

ARCHITECTURE RULE — read before adding a field here:

    this payload describes the WORLD, never the DRAWING. no colours, no pixel
    coordinates, no zoom level, no palette, no "radius in px". settlement
    positions are in world units; cultures are trait indices into the schema
    that ships with the snapshot. a canvas client, a godot client and a
    query tool must all be able to consume this without one of them being
    privileged.

trait dimensions are carried as data alongside the values, so a client can
render a trait set it has never seen before.
"""

from __future__ import annotations

import numpy as np

from .traits import dominant
from .disease import health
from . import ecology
from .place_names import for_sim


def schema_payload(sim) -> dict:
    return {
        "fingerprint": sim.schema.fingerprint(),
        "dimensions": sim.schema.payload(),
    }


def world_payload(sim) -> dict:
    result = {"width": sim.cfg.world.width, "height": sim.cfg.world.height}
    source = getattr(sim.field, "source", {})
    if source:
        result["terrain"] = source
    if sim.weather_on and sim.cfg.weather.regional:
        result["weather"] = {"model": "regional-v1", "units": "relative indices",
                             "seasons_per_year": 4}
    return result


def _structure_indices(sim) -> list[tuple]:
    """resolve configured dimension names to indices, once."""
    names = list(sim.schema.names)
    resolved = []
    for rule in sim.cfg.structures:
        resolved.append(
            (
                rule,
                names.index(rule.type_from) if rule.type_from else None,
                names.index(rule.orientation_from) if rule.orientation_from else None,
            )
        )
    return resolved


def _structures(sim, resolved, population: int, dom: np.ndarray) -> list[dict]:
    """what a settlement has built, in world terms.

    the client is told the *trait value* of a structure's type and orientation
    — "turf", "skyward" — not an angle or a texture. deciding what skyward
    looks like is the client's job.
    """
    out = []
    for rule, type_idx, orient_idx in resolved:
        count = population // rule.per_people
        if count <= 0:
            continue
        entry = {"kind": rule.kind, "count": int(count)}
        if type_idx is not None:
            entry["type"] = sim.variants.label(type_idx, int(dom[type_idx]))
        if orient_idx is not None:
            entry["orientation"] = sim.variants.label(orient_idx, int(dom[orient_idx]))
        out.append(entry)
    return out


def _era(sim, dom: np.ndarray) -> dict | None:
    """Describe the dominant crafts without advancing or otherwise changing the sim."""
    if not sim.cfg.advancement.enabled:
        return None
    crafts = [
        {
            "dimension": dimension.name,
            "variant": int(dom[d]),
            "tier": int(sim.variants.tier(d, int(dom[d]))),
        }
        for d, dimension in enumerate(sim.schema.dimensions)
        if dimension.craft
    ]
    if not crafts:
        return None
    tier = min(craft["tier"] for craft in crafts)
    return {"tier": tier, "name": sim.cfg.advancement.era_name(tier), "crafts": crafts}


def settlements_payload(sim, resolved=None) -> list[dict]:
    resolved = _structure_indices(sim) if resolved is None else resolved
    living = sim.pop.living()
    counts = sim.settlement_counts()
    prestige = sim.settlement_prestige()
    homes = sim.pop.settlement[living]

    out = []
    names = for_sim(sim)
    for s in sim.st.living():
        members = living[homes == s]
        if members.size == 0:
            continue
        traits = sim.pop.traits[members]
        dom = dominant(traits, sim.value_counts)
        population = int(counts[s])
        out.append(
            {
                "id": int(s),
                "name": names.name(int(s), sim.year),
                "x": round(float(sim.st.x[s]), 3),
                "y": round(float(sim.st.y[s]), 3),
                "population": population,
                "traits": [int(v) for v in dom],
                "cohesion": round(float((traits == dom).mean()), 4),
                "wealth": round(float(sim.st.wealth[s]), 2),
                "prestige": round(float(prestige[s]), 4),
                "founded": int(sim.st.founded[s]),
                "parent": int(sim.st.parent[s]),
                "conqueror": int(sim.st.conqueror[s]),
                "victories": int(sim.st.victories[s]),
                "structures": _structures(sim, resolved, population, dom),
                "era": _era(sim, dom),
                "trades": int(sim.st.trades[s]),
                "health": health(sim, int(s)),
            }
        )
    if getattr(sim.field, "source", {}):
        from .worldgen import geography
        for settlement in out:
            sid = settlement["id"]
            settlement["geography"] = geography(sim.field, sim.st.x[sid], sim.st.y[sid])
    if sim.weather_on and sim.cfg.weather.regional:
        ids = np.array([settlement['id'] for settlement in out], dtype=int)
        conditions = sim.weather_at(sim.st.x[ids], sim.st.y[ids])
        for settlement, weather in zip(out, conditions):
            settlement['weather'] = weather
    if getattr(sim, "ecology", None) is not None:
        for settlement in out:
            settlement['ecology'] = ecology.settlement_details(sim, settlement['id'])
    if getattr(sim, "community", None) is not None:
        from . import community
        for settlement in out:
            settlement['community'] = community.settlement_details(sim, settlement['id'])
    if getattr(sim, 'life', None) is not None:
        from . import life
        for settlement in out:
            settlement['life'] = life.settlement_details(sim, settlement['id'])
    return out


def frame(sim, events=None, resolved=None, marks=None) -> dict:
    """one year of world state, plus what happened during it.

    with open-ended novelty the trait vocabulary GROWS during a run, so a frame
    carries any variants minted since the client last heard — a client cannot
    render, or colour, a variant it has never been told about. `marks` is the
    caller's per-dimension high-water mark; the new marks come back in the
    payload so the caller can advance it.
    """
    payload = {
        "year": sim.year,
        "names": for_sim(sim).index(sim.year),
        "settlements": settlements_payload(sim, resolved),
    }
    if sim.cfg.trade.enabled:
        payload["routes"] = sim._trade_routes
    if getattr(sim, "ecology", None) is not None:
        payload["ecology"] = ecology.payload(sim)
    if getattr(sim, "community", None) is not None:
        from . import community
        payload["community"] = community.payload(sim)
    if getattr(sim, 'life', None) is not None:
        from . import life
        payload['life'] = life.payload(sim)
    if marks is not None:
        fresh, advanced = sim.variants.since(marks)
        payload["variants"] = fresh
        payload["variant_marks"] = advanced
    if events is not None:
        payload["events"] = {
            "births": events.births,
            "deaths": events.deaths,
            "foundings": events.foundings,
            "conquests": events.conquests,
            "extinctions": events.extinctions,
            "alliances": events.alliances,
            "alliance_ends": events.alliance_ends,
            "secessions": events.secessions,
            "eras": [
                {
                    **event,
                    "from_name": sim.cfg.advancement.era_name(event["from"]),
                    "to_name": sim.cfg.advancement.era_name(event["to"]),
                }
                for event in events.eras
            ],
        }
    if events is not None:
        if getattr(sim, "community", None) is not None:
            payload["events"]["community"] = events.community
        if getattr(sim, 'life', None) is not None:
            payload['events']['life'] = events.life
        if sim.cfg.trade.enabled: payload["events"]["routes"] = events.routes
        if sim.cfg.disease.enabled: payload["events"]["disease"] = events.disease
        if sim.weather_on: payload["events"]["weather"] = events.weather
        if getattr(sim, "ecology", None) is not None:
            payload["events"]["ecology"] = getattr(events, "ecology", [])
            if getattr(sim.cfg.ecology, 'society_enabled', False):
                payload['events']['subsistence'] = getattr(events, 'subsistence', [])
            if getattr(sim.cfg.ecology, 'biodiversity_enabled', False):
                payload['events']['biota'] = getattr(events, 'biota', [])
    return payload


def snapshot(sim) -> dict:
    """a full world state for a single year, standalone."""
    result = {
        "year": sim.year,
        "names": for_sim(sim).index(sim.year),
        "world": world_payload(sim),
        "schema": schema_payload(sim),
        "settlements": settlements_payload(sim),
    }
    if getattr(sim, "ecology", None) is not None:
        result["ecology"] = ecology.payload(sim)
    if getattr(sim, "community", None) is not None:
        from . import community
        result["community"] = community.payload(sim)
    if getattr(sim, 'life', None) is not None:
        from . import life
        result['life'] = life.payload(sim)
    return result
