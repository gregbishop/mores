"""Read-only ecological censuses and exact recorded event explanations."""
from __future__ import annotations

import gzip
from fastapi import HTTPException, Query, Request
from fastapi.responses import Response

from . import causality, db, place_names
from .workshop_history import _job

EVENT_COLUMNS = ('event_id', 'year', 'type', 'settlement', 'other', 'dimension',
                 'from_value', 'to_value', 'trigger', 'participants', 'magnitude', 'detail')
EVENT_SELECT = 'id,year,type,settlement_id,other_id,dimension,from_value,to_value,trigger,participants,magnitude,detail'


def _verified(conn, ident):
    row = conn.execute("select id,last_year from run where workshop_job_id=%s and workshop_status='verified' and keep", (ident,)).fetchone()
    if row is None:
        raise HTTPException(409, 'This world has no verified story history yet')
    return row


def _read_only(conn):
    conn.execute('set transaction isolation level repeatable read, read only')
    conn.execute("set local statement_timeout = '5s'")


def _places(conn, run_id, year, ids=None):
    rows = conn.execute('''select s.id,s.x,s.y,
        case when s.extinct<=%s then 0 else c.population end,c.year from settlement s
        left join lateral (select population,year from culture_snapshot
            where run_id=s.run_id and settlement_id=s.id and year<=%s
            order by year desc limit 1) c on true
        where s.run_id=%s and s.founded<=%s and (%s::integer[] is null or s.id=any(%s))
        order by s.id''', (year, year, run_id, year, ids, ids)).fetchall()
    names = place_names.from_database(conn, run_id)
    return [dict(id=sid, label=names.name(sid, year), name=names.name(sid, year),
                 x=x, y=y, population=population, year=census_year, name_year=year)
            for sid, x, y, population, census_year in rows]


def _map(workshop, ident, job, year, ecology, places):
    try:
        result = workshop.map({'world': job['world'], 'config_id': ident, 'year': year})
    except HTTPException as exc:
        if exc.status_code not in (404, 409, 422):
            raise
        # Geography is embedded in every workshop checkpoint. A missing source
        # bundle must not turn a kept world's recorded history into a dead end.
        with workshop._cache_lock:
            entry = _checkpoint_geography(workshop, ident)
            result = {**entry['map'], 'weather': {'enabled': False, 'regional': False,
                      'year': year, 'layers': {}}}
    result.pop('ecology', None)
    result.pop('community', None)
    result.pop('life', None)
    if ecology:
        result['ecology'] = {**ecology, 'source': 'recorded'}
        current = {row['id']: row for row in ecology.get('settlements', [])}
        places = [{**place, 'population': current.get(place['id'], {}).get('population', 0),
                   'year': year, 'ecology': current.get(place['id'])} for place in places]
    result.update(settlements=places, settlement_year=year)
    return result


def _checkpoint_geography(workshop, ident):
    from . import checkpoint, weather
    from .worldui import _inside
    directory, _ = _job(workshop.root, ident)
    path = _inside(directory, directory / 'checkpoint.mores')
    if not path.is_file():
        raise HTTPException(404, 'No saved terrain is available for this world')
    stamp = (ident, path.stat().st_mtime_ns, path.stat().st_size)
    cached = getattr(workshop, '_recorded_geography', None)
    if cached and cached['stamp'] == stamp:
        return cached
    sim, _, _ = checkpoint.load(path)
    field = sim.field
    if field is None:
        raise HTTPException(404, 'This checkpoint has no saved terrain')
    entry = {'stamp': stamp}
    workshop._pack_geography(entry, field, weather.prepare(field))
    digest = field.source['sha256']
    entry['map'] = {'width': field.sea.shape[1], 'height': field.sea.shape[0],
                    'world_width': sim.cfg.world.width, 'world_height': sim.cfg.world.height,
                    'source': field.source, 'sea_level': field.sea_level,
                    'geography_sha256': digest, 'layers': entry['manifest'],
                    'geography_url': f'/api/workshop/jobs/{ident}/geography?sha256={digest}',
                    'geography_byte_length': entry['byte_length'], 'geography_endian': 'little',
                    'regions': [{'id': r['id'], 'kind': r['kind'], 'biomes': r['detail'].get('biomes', [])}
                                for r in field.regions]}
    workshop._recorded_geography = entry
    return entry


def saved_ecology(workshop, ident, *, year=None, dsn=None):
    from .worldui import _inside, _read_json
    directory, job = _job(workshop.root, ident)
    latest = int(job.get('year', 0))
    requested = latest if year is None else year
    result = dict(available=False, requested_year=requested, recorded_year=None,
                  years=[], latest_year=latest,
                  message='No living landscape was recorded for this year. Older worlds retain their original simulation.')
    history = directory / 'history-status.json'
    if history.is_file() and _read_json(_inside(directory, history)).get('status') == 'verified':
        with db.connect(db.resolve_dsn(dsn)) as conn:
            _read_only(conn)
            run_id, latest = _verified(conn, ident)
            years = [row[0] for row in conn.execute('select year from ecology_snapshot where run_id=%s and year<=%s order by year', (run_id, latest))]
            result.update(years=years, latest_year=latest)
            row = conn.execute('select year,detail from ecology_snapshot where run_id=%s and year<=%s order by year desc limit 1', (run_id, min(requested, latest))).fetchone()
            if row is None:
                return result
            recorded_year, payload = row
            places = _places(conn, run_id, recorded_year)
    else:
        path = directory / 'snapshot.json'
        if not path.is_file():
            return result
        snapshot = _read_json(_inside(directory, path))
        payload = snapshot.get('ecology') or {}
        recorded_year = snapshot.get('year')
        if not payload.get('enabled') or payload.get('year') != recorded_year:
            return result
        result['years'] = [recorded_year]
        if year is not None and requested != recorded_year:
            result['message'] = 'Only the saved final landscape is available. Keep this world for stories to browse its recorded years.'
            return result
        names = place_names.for_job(workshop, ident, dsn=dsn)
        places = names.project(snapshot.get('settlements', []), recorded_year, context='settlements')
    result.update(available=True, recorded_year=recorded_year,
                  map=_map(workshop, ident, job, recorded_year, payload, places))
    result.pop('message', None)
    return result


def principal_people(event, rows, names):
    actual = event.get('trigger') == 'life' or event.get('detail', {}).get('model') == 'life-v1'
    return [dict(id=agent, label=names.person(agent, event['year']), settlement=sid, age=age,
                 role='Recorded participant' if actual else f'Recorded standing rank {rank}', standing=standing)
            for sid, agent, rank, age, standing in rows]


def event_why(workshop, ident, event_id, *, dsn=None):
    _, job = _job(workshop.root, ident)
    with db.connect(db.resolve_dsn(dsn)) as conn:
        _read_only(conn)
        run_id, _ = _verified(conn, ident)
        row = conn.execute(f'select {EVENT_SELECT} from narrative_event where run_id=%s and id=%s', (run_id, event_id)).fetchone()
        if row is None:
            raise HTTPException(404, 'No such event in this world')
        event = dict(zip(EVENT_COLUMNS, row), run_id=run_id)
        causes = [dict(cause=cause, weight=weight) for cause, weight in conn.execute('select cause,weight from narrative_cause where run_id=%s and event_id=%s order by weight desc,cause', (run_id, event_id))]
        keys = sorted({link['source_key'] for link in [*(event['detail'].get('links') or []), *(event['detail'].get('references') or [])]
                       if isinstance(link.get('source_key'), str)})[:32]
        linked = []
        if keys:
            rows = conn.execute(f"""select {EVENT_SELECT} from (
                select *, count(*) over (partition by detail->>'key') as source_matches
                from narrative_event where run_id=%s and detail->>'key'=any(%s)
                and (year,id)<(%s,%s)
                ) sources where source_matches=1 order by year,id limit 32""",
                (run_id, keys, event['year'], event_id)).fetchall()
            linked = [dict(zip(EVENT_COLUMNS, row), run_id=run_id) for row in rows]
        names = place_names.from_database(conn, run_id)
        people = principal_people(event, conn.execute('select settlement_id,agent_id,rank,age,standing from narrative_principal where run_id=%s and event_id=%s order by settlement_id,rank', (run_id, event_id)), names)
        ids = sorted({sid for sid in [event['settlement'], event['other'], *event['participants']]
                      if sid is not None})
        places = _places(conn, run_id, event['year'], ids)
    result = causality.explain(event, causes=causes, linked_events=linked, people=people, places=places)
    if places:
        result['map'] = _map(workshop, ident, job, event['year'], None, places)
        result['evidence_notes'].append('Place populations come from the most recent recorded census at or before the event. Weather on this map is a deterministic climate sample, not proof of an event cause.')
    return names.project(result, event['year'])


def install_routes(router, workshop):
    from .worldui import _trusted_host

    @router.get('/jobs/{ident}/geography')
    def saved_geography(ident: str, request: Request, sha256: str):
        _trusted_host(request)
        with workshop._cache_lock:
            entry = _checkpoint_geography(workshop, ident)
            if sha256 != entry['map']['geography_sha256']:
                raise HTTPException(409, 'Saved terrain fingerprint does not match')
            headers = {'Cache-Control': 'private, max-age=31536000, immutable',
                       'Vary': 'Accept-Encoding'}
            if 'gzip' in request.headers.get('accept-encoding', '').lower():
                headers['Content-Encoding'] = 'gzip'
                payload = entry['packed']
            else:
                payload = gzip.decompress(entry['packed'])
            return Response(payload, media_type='application/octet-stream', headers=headers)

    @router.get('/jobs/{ident}/ecology')
    def ecology_view(ident: str, request: Request, year: int | None = Query(None, ge=0, le=100000)):
        _trusted_host(request)
        try:
            return saved_ecology(workshop, ident, year=year)
        except db.DatabaseError:
            raise HTTPException(503, 'The history database is unavailable') from None

    @router.get('/jobs/{ident}/events/{event_id}/why')
    def why_view(ident: str, event_id: int, request: Request):
        _trusted_host(request)
        if event_id < 1:
            raise HTTPException(404, 'No such event in this world')
        try:
            return event_why(workshop, ident, event_id)
        except db.DatabaseError:
            raise HTTPException(503, 'The history database is unavailable') from None
