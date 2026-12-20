"""Read-only community censuses with uniquely scoped recorded event references."""
from __future__ import annotations

from copy import deepcopy
from fastapi import HTTPException, Query, Request

from . import causality, db, place_names
from .workshop_ecology import EVENT_COLUMNS, EVENT_SELECT, _job, _map, _places, _read_only, _verified

DECISIONS = ('faction_decision', 'ritual_held', 'ritual_deferred')
SOURCE_FIELDS = frozenset({'source_key', 'event_key', 'abandonment_key', 'last_selection_key'})


def _keys(value):
    if isinstance(value, list):
        return set().union(*(_keys(item) for item in value)) if value else set()
    if not isinstance(value, dict):
        return set()
    found = {item for key, item in value.items() if key in SOURCE_FIELDS and isinstance(item, str)}
    for item in value.values():
        found.update(_keys(item))
    return found


def project_sources(payload, events, names, run_id, year):
    """Resolve identities, never proximity; the caller's census remains untouched."""
    result = deepcopy(payload)
    rows = [e for e in events if e.get('run_id') == run_id and e['year'] <= year]
    by_key = {}
    for event in rows:
        key = (event.get('detail') or {}).get('key')
        if isinstance(key, str):
            by_key.setdefault(key, []).append(event)

    def exact(key, *, kind=None, sid=None):
        found = by_key.get(key, [])
        if len(found) != 1:
            return None
        event = found[0]
        if (kind is not None and event['type'] != kind) or (sid is not None and event['settlement'] != sid):
            return None
        return event

    def public(event):
        return names.project(causality.public_event(event), event['year'])

    for place in result.get('settlements', []):
        sid = place['id']
        for memory in place.get('memories', []):
            memory.pop('source_event', None)
            memory.pop('account_event', None)
            account = exact(memory.get('event_key'), sid=memory.get('holder'))
            if (account is None or account['type'] not in {'memory_formed', 'memory_carried', 'memory_retold'}
                    or account['detail'].get('account_id') != memory.get('id')
                    or not any(ref.get('source_key') == memory.get('source_key')
                               for ref in account['detail'].get('references', []))):
                continue
            memory['account_event'] = public(account)
            source = exact(memory.get('source_key'))
            if source is not None and (source['year'], source['event_id']) < (account['year'], account['event_id']):
                memory['source_event'] = public(source)
        festival = place.get('last_festival')
        if festival:
            festival.pop('event', None)
            event = exact(festival.get('event_key'), kind='ritual_held', sid=sid)
            if event is not None and event['year'] == festival.get('year'):
                festival['event'] = public(event)
        economy = place.get('economy') or {}
        decision = economy.get('faction_decision')
        if decision:
            decision.pop('event', None)
            matches = [e for e in rows if e['settlement'] == sid and e['year'] == decision.get('year')
                       and e['type'] in DECISIONS and e['detail'].get('vote') == decision]
            if len(matches) == 1 and exact(matches[0]['detail'].get('key')) is not None:
                decision['event'] = public(matches[0])
        breeding = economy.get('breeding')
        if breeding:
            breeding.pop('selection_event', None)
            event = exact(breeding.get('last_selection_key'), kind='breeding_selected', sid=sid)
            if event is not None:
                breeding['selection_event'] = public(event)
    for site in result.get('sites', []):
        site.pop('abandonment_event', None)
        site.pop('return_event', None)
        event = exact(site.get('abandonment_key'), kind='settlement_abandoned', sid=site.get('former_settlement'))
        if event is not None:
            site['abandonment_event'] = public(event)
        occupants = site.get('occupants') or []
        if len(occupants) > 1:
            matches = [e for e in rows if e['type'] == 'settlement_resettled'
                       and e['settlement'] == occupants[-1] and e['detail'].get('site_id') == site['id']]
            if len(matches) == 1 and exact(matches[0]['detail'].get('key')) is not None:
                site['return_event'] = public(matches[0])
    return names.project(result, year)


def _recorded_sources(conn, run_id, payload, year, names):
    keys = sorted(_keys(payload))
    vote_years = sorted({vote['year'] for row in payload.get('settlements', [])
                        if (vote := (row.get('economy') or {}).get('faction_decision'))
                        and type(vote.get('year')) is int and vote['year'] <= year})
    records = conn.execute(f'''select {EVENT_SELECT} from narrative_event
        where run_id=%s and year<=%s and (detail->>'key'=any(%s)
          or (type=any(%s) and year=any(%s)) or type='settlement_resettled')
        order by year,id''', (run_id, year, keys, list(DECISIONS), vote_years)).fetchall()
    events = [dict(zip(EVENT_COLUMNS, row), run_id=run_id) for row in records]
    return project_sources(payload, events, names, run_id, year)


def saved_community(workshop, ident, *, year=None, dsn=None):
    from .worldui import _inside, _read_json
    directory, job = _job(workshop.root, ident)
    latest = int(job.get('year', 0))
    requested = latest if year is None else year
    result = dict(available=False, requested_year=requested, recorded_year=None,
                  years=[], latest_year=latest,
                  message='No community census was recorded for this year. Older worlds retain their original simulation.')
    history = directory / 'history-status.json'
    if history.is_file() and _read_json(_inside(directory, history)).get('status') == 'verified':
        with db.connect(db.resolve_dsn(dsn)) as conn:
            _read_only(conn)
            run_id, latest = _verified(conn, ident)
            years = [row[0] for row in conn.execute('select year from community_snapshot where run_id=%s and year<=%s order by year', (run_id, latest))]
            result.update(years=years, latest_year=latest)
            row = conn.execute('select year,detail from community_snapshot where run_id=%s and year<=%s order by year desc limit 1',
                               (run_id, min(requested, latest))).fetchone()
            if row is None:
                return result
            recorded_year, payload = row
            if not payload.get('enabled') or payload.get('year') != recorded_year:
                return result
            names = place_names.from_database(conn, run_id)
            payload = _recorded_sources(conn, run_id, payload, recorded_year, names)
            places = _places(conn, run_id, recorded_year)
    else:
        path = directory / 'snapshot.json'
        if not path.is_file():
            return result
        snapshot = _read_json(_inside(directory, path))
        payload = snapshot.get('community') or {}
        recorded_year = snapshot.get('year')
        if not payload.get('enabled') or payload.get('year') != recorded_year:
            return result
        result['years'] = [recorded_year]
        if year is not None and requested != recorded_year:
            result['message'] = 'Only the saved final community census is available. Keep this world for stories to browse its recorded years.'
            return result
        names = place_names.for_job(workshop, ident, dsn=dsn)
        payload = project_sources(payload, [], names, None, recorded_year)
        places = names.project(snapshot.get('settlements', []), recorded_year, context='settlements')
    current = {row['id']: row for row in payload.get('settlements', [])}
    places = [{**place, 'population': current[place['id']]['population'], 'year': recorded_year}
              for place in places if place['id'] in current]
    recorded_map = _map(workshop, ident, job, recorded_year, None, places)
    recorded_map.update(community={**payload, 'source': 'recorded'}, names=names.index(recorded_year))
    result.update(available=True, recorded_year=recorded_year, map=recorded_map)
    result.pop('message', None)
    return result


def install_routes(router, workshop):
    from .worldui import _trusted_host

    @router.get('/jobs/{ident}/community')
    def community_view(ident: str, request: Request, year: int | None = Query(None, ge=0, le=100000)):
        _trusted_host(request)
        try:
            return saved_community(workshop, ident, year=year)
        except db.DatabaseError:
            raise HTTPException(503, 'The history database is unavailable') from None
