"""Recorded places can receive new occupants without reviving old identities."""
from __future__ import annotations

from copy import deepcopy
import math


def initialize(sim):
    records, mapping = {}, {}
    for sid in range(sim.st.n):
        occupied = bool(sim.st.alive[sid])
        records[sid] = {'id': sid, 'x': float(sim.st.x[sid]), 'y': float(sim.st.y[sid]),
            'occupants': [sid], 'current_settlement': sid if occupied else None,
            'former_settlement': None if occupied else sid, 'abandoned_year': None,
            'observed_abandoned_at': None if occupied else sim.year, 'abandonment_key': None}
        mapping[sid] = sid
    return {'model': 'sites-v1', 'records': records, 'settlement_sites': mapping}


def record_abandonment(sim, sid, event):
    sites = sim.community['sites']
    site = sites['records'][sites['settlement_sites'][sid]]
    site.update(current_settlement=None, former_settlement=sid, abandoned_year=sim.year,
                observed_abandoned_at=sim.year, abandonment_key=event['detail']['key'])


def _lineage(sim, sid):
    result = set()
    while sid >= 0 and sid not in result:
        result.add(sid)
        sid = int(sim.st.parent[sid])
    return result


def candidate(sim, parent):
    if getattr(sim, 'community', None) is None or not sim.cfg.community.resettlement_enabled:
        return None
    choices = []
    lineage = _lineage(sim, parent)
    for site in sim.community['sites']['records'].values():
        since = site['abandoned_year'] if site['abandoned_year'] is not None else site['observed_abandoned_at']
        if site['current_settlement'] is not None or since is None or sim.year - since < sim.cfg.community.return_min_years:
            continue
        distance = math.hypot(site['x'] - sim.st.x[parent], site['y'] - sim.st.y[parent])
        if distance > sim.cfg.community.return_distance or not sim._far_enough(site['x'], site['y']):
            continue
        if sim.field is not None and sim.field.sea[sim.field.cell_of(site['x'], site['y'])]:
            continue
        if sim.ecology is not None:
            from . import ecology
            if ecology.attraction(sim, site['x'], site['y']) <= 0:
                continue
        ancestral = bool(lineage.intersection(site['occupants']))
        choices.append((not ancestral, distance, site['id'], site))
    if not choices:
        return None
    site = deepcopy(min(choices, key=lambda row: row[:3])[3])
    claimants = [int(sid) for sid in sim.st.living()
                 if _lineage(sim, int(sid)).intersection(site['occupants'])]
    site['claimants'] = claimants
    site['claim_basis'] = 'recorded founding lineage' if parent in claimants else 'available suitable site'
    return site


def record_founding(sim, child, parent, agents, *, resettles=None):
    if getattr(sim, 'community', None) is None:
        return
    if resettles is not None:
        record_return(sim, child, parent, resettles, agents)
        return
    sites = sim.community['sites']
    sites['settlement_sites'][child] = child
    sites['records'][child] = {'id': child, 'x': float(sim.st.x[child]), 'y': float(sim.st.y[child]),
        'occupants': [child], 'current_settlement': child, 'former_settlement': None,
        'abandoned_year': None, 'observed_abandoned_at': None, 'abandonment_key': None}


def record_return(sim, child, parent, site, agents):
    sites = sim.community['sites']
    actual = sites['records'][site['id']]
    if actual['current_settlement'] is not None:
        raise ValueError('resettlement site is already occupied')
    count = len(agents)
    remaining = int(sim.settlement_counts()[parent])
    before = float(sim.st.wealth[parent])
    transfer = before * count / max(1, remaining + count)
    sim.st.wealth[parent] -= transfer
    sim.st.wealth[child] += transfer
    former = actual['former_settlement']
    actual['occupants'].append(child)
    actual['current_settlement'] = child
    sites['settlement_sites'][child] = site['id']
    references = []
    if site['abandonment_key']:
        references.append({'source_key': site['abandonment_key'], 'relationship': 'site_history',
                           'mechanism': 'This recorded abandonment ended the previous occupation of the same place.'})
    detail = {'key': f'resettlement:{sim.year}:{child}', 'model': 'community-v1',
        'site_id': site['id'], 'former_settlement': former, 'parent': int(parent), 'party': count,
        'abandoned_year': site['abandoned_year'], 'observed_abandoned_at': site['observed_abandoned_at'],
        'claimants': site.get('claimants', []), 'claim_basis': site.get('claim_basis', 'available suitable site'),
        'ancestry_scope': 'settlement founding lineage; no claim of direct human descent or exclusive right',
        'wealth_transferred': transfer, 'source_wealth_before': before,
        'source_wealth_after': float(sim.st.wealth[parent]),
        'before': 0, 'after': count, 'unit': 'people', 'references': references,
        'drivers': [{'kind': 'settlers', 'label': 'People moving from the sending community', 'value': count, 'unit': 'people'}],
        'links': [{'source_key': f'founding:{sim.year}:{child}', 'relationship': 'contributed_to',
                   'mechanism': 'The recorded founding party established a new community at this abandoned site.'}]}
    if sim.ecology is not None:
        row = sim.ecology.settlements[child]
        detail.update(food_transferred=float(row['food_received']), livestock_transferred=float(row['livestock_received']))
    sim.events.community.append({'year': sim.year, 'type': 'settlement_resettled',
        'settlement': child, 'other': int(parent), 'phase': 'end', 'detail': detail})


def validate(sim):
    sites = sim.community.get('sites')
    if not isinstance(sites, dict) or sites.get('model') != 'sites-v1':
        raise ValueError('invalid community sites')
    records, mapping = sites.get('records'), sites.get('settlement_sites')
    if not isinstance(records, dict) or not isinstance(mapping, dict) or set(mapping) != set(range(sim.st.n)):
        raise ValueError('invalid site settlement coverage')
    seen = set()
    for ident, site in records.items():
        required = {'id', 'x', 'y', 'occupants', 'current_settlement', 'former_settlement',
                    'abandoned_year', 'observed_abandoned_at', 'abandonment_key'}
        if type(ident) is not int or not isinstance(site, dict) or set(site) != required or site.get('id') != ident:
            raise ValueError('invalid site identity')
        for key, limit in (('x', sim.cfg.world.width), ('y', sim.cfg.world.height)):
            value = site.get(key)
            if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= limit:
                raise ValueError('invalid site coordinate')
        occupants = site.get('occupants')
        if not isinstance(occupants, list) or not occupants or len(set(occupants)) != len(occupants):
            raise ValueError('invalid site occupants')
        for sid in occupants:
            if type(sid) is not int or not 0 <= sid < sim.st.n or sid in seen or mapping.get(sid) != ident:
                raise ValueError('invalid site settlement identity')
            if (float(sim.st.x[sid]), float(sim.st.y[sid])) != (site['x'], site['y']):
                raise ValueError('site and settlement coordinates disagree')
            seen.add(sid)
        current = site.get('current_settlement')
        living = [sid for sid in occupants if sim.st.alive[sid]]
        if living != ([] if current is None else [current]) or (current is not None and current != occupants[-1]):
            raise ValueError('invalid site occupancy')
        former = site.get('former_settlement')
        if former is not None and (former not in occupants or sim.st.alive[former]):
            raise ValueError('invalid former occupant')
        for key in ('abandoned_year', 'observed_abandoned_at'):
            value = site.get(key)
            if value is not None and (type(value) is not int or not 0 <= value <= sim.year):
                raise ValueError('invalid site abandonment date')
        year, key = site.get('abandoned_year'), site.get('abandonment_key')
        if year is not None and key != f'abandonment:{year}:{former}':
            raise ValueError('invalid site abandonment source')
        if year is None and key is not None:
            raise ValueError('unknown abandonment has a fabricated source')
    if seen != set(range(sim.st.n)):
        raise ValueError('missing site settlement')
