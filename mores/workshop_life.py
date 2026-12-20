"""Read-only named life censuses, with exact references to their saved evidence."""
from __future__ import annotations

from copy import deepcopy
import math

from fastapi import HTTPException, Query, Request

from . import causality, db, place_names
from .workshop_ecology import EVENT_COLUMNS, EVENT_SELECT, _job, _map, _places, _read_only, _verified

FEATURES = ('households', 'obligations', 'leadership', 'construction', 'occupation')


def _keys(value):
    if isinstance(value, list):
        return set().union(*(_keys(item) for item in value)) if value else set()
    if not isinstance(value, dict):
        return set()
    result = {item for key, item in value.items() if isinstance(key, str) and key.endswith('_key') and isinstance(item, str)}
    for key, item in value.items():
        if key == 'flight_keys' and isinstance(item, dict):
            result.update(value for value in item.values() if isinstance(value, str))
        result.update(_keys(item))
    return result


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _fact(label, value, unit):
    return [{'label': label, 'value': value, 'unit': unit}] if _finite(value) else []


def _facts(value):
    return [deepcopy(fact) for fact in value or [] if isinstance(fact, dict)
            and isinstance(fact.get('label'), str) and isinstance(fact.get('unit'), str)
            and _finite(fact.get('value'))]


def project_life(payload, events, names, run_id, year):
    """Adapt frozen model details; never infer a source from a nearby event."""
    features = {key: payload.get('enabled') is True and payload.get('features', {}).get(key) is True for key in FEATURES}
    if payload.get('features', {}).get('relationships') is True:
        features['relationships'] = payload.get('enabled') is True
    if payload.get('features', {}).get('knowledge') is True:
        features['knowledge'] = payload.get('enabled') is True
    if payload.get('features', {}).get('homecoming') is True:
        features['homecoming'] = payload.get('enabled') is True
    result = {'enabled': payload.get('enabled') is True, 'model': payload.get('model', 'life-v1'),
              'year': year, 'features': features, 'settlements': []}
    by_key = {}
    if type(run_id) is int:
        for event in events:
            if (event.get('run_id') == run_id and type(event.get('year')) is int and event['year'] <= year
                    and isinstance(key := (event.get('detail') or {}).get('key'), str)):
                by_key.setdefault(key, []).append(event)

    def person(ident, at=year):
        return {'id': ident, 'name': names.person(ident, at)}

    def place(ident, role, at=year):
        return {'id': ident, 'name': names.name(ident, at), 'role': role}

    def record(ident, label, status, raw, *, at=year):
        sources = [matches[0] for key in _keys(raw) if len(matches := by_key.get(key, [])) == 1]
        sources.sort(key=lambda event: (event['year'], event['event_id']), reverse=True)
        sources = [names.project(causality.public_event(event), event['year']) for event in sources]
        return {'id': ident, 'label': names.text(label, at), 'status': status, 'year': at,
                'facts': _facts(raw.get('facts')), 'people': [], 'places': [],
                'event': sources[0] if sources else None, 'related_events': sources[1:], 'notes': []}

    for raw in payload.get('settlements', []):
        if type(raw.get('year')) is int and raw['year'] > year:
            continue
        sid = raw['id']
        row = {'id': sid, 'name': names.name(sid, year), 'year': year,
               'population': raw.get('population'), 'alive': raw.get('alive')}
        result['settlements'].append(row)
        if features.get('homecoming') and isinstance(details := raw.get('homecoming'), dict):
            from .homecoming import REASONS
            row['homecoming'] = []
            for goal in details.get('goals', []):
                if goal['adopted'] > year:
                    continue
                label = f"{names.person(goal['agents'][0], goal['adopted'])}'s household: home to {names.name(goal['home'], goal['adopted'])}"
                status = {'active': 'Still trying to get home', 'returned': 'Members returned home',
                          'settled': 'Settled elsewhere; see each member’s outcome', 'ended': 'Ended without a surviving return'}[goal['status']]
                item = record(goal['id'], label, status, goal, at=goal['updated'])
                item['people'] = [person(pid) for pid in goal['agents']]
                item['places'] = [place(goal['home'], 'Intended home')]
                item['facts'] = (_fact('Goal adopted', goal['adopted'], 'year')
                    + _fact('Returned', len(goal['returned']), 'people')
                    + _fact('Settled elsewhere', len(goal['settled']), 'people')
                    + _fact('Died without resolving the goal', len(goal['lost']), 'people'))
                item['notes'] = ['This is a recorded simulation intention. Only actual movements count as returns.']
                item['connections'] = []
                for step in goal['decisions']:
                    entry = record(step['event_key'], f"Year {step['year']}: {step['choice']}",
                                   REASONS[step['reason']], step, at=step['year'])
                    entry['choice'] = step['choice']
                    entry['people'] = [person(pid, step['year']) for pid in step['agents']]
                    entry['notes'] = [REASONS[step['reason']]]
                    if step.get('tradeoff'):
                        from .competing_goals import describe
                        entry['notes'].extend(describe(step['tradeoff'], party_size=len(step['agents'])))
                    if step['changed']:
                        entry['notes'].append(f"The ordinary household return timer would choose {step['ordinary']} under these same conditions.")
                    item['connections'].append(entry)
                row['homecoming'].append(item)
        if features.get('knowledge') and isinstance(details := raw.get('knowledge'), dict):
            row['knowledge']=[]
            for resident in details.get('people',[]):
                pid=resident['person']
                item=record(f'knowledge:{pid}',names.person(pid,year),'personal knowledge',{})
                item.update(person=pid,connections=[],notes=[
                    'Reports belong to this person’s perspective. Recorded facts below are for you as the reader; characters do not automatically know them.'])
                for belief in resident.get('beliefs',[]):
                    at=belief.get('year');fact=belief.get('incident',{})
                    if type(at) is not int or at>year or type(fact.get('year')) is not int or fact['year']>year:continue
                    subject=names.person(belief['subject'],at)
                    actual=names.person(fact['subject'],fact['year'])
                    action='gave private ration assistance' if fact['kind']=='personal_aid' else 'delayed a household’s homecoming'
                    status={'witness':'Direct participant knowledge','testimony':'Verified witness testimony','hearsay':'Unverified report'}[belief['basis']]
                    entry=record(belief['event_key'],f'{subject}: {action}',status,belief,at=at)
                    entry['notes']=[f'Belief: {subject} {action}.',f'Recorded fact, year {fact["year"]}: {actual} {action}.']
                    if belief['subject']!=fact['subject']:entry['notes'].append('The report names the wrong person. This does not establish that the named person performed the action.')
                    if belief.get('sender') is not None:entry['notes'].append(f'Received from {names.person(belief["sender"],at)}.')
                    entry['facts']=_fact('Personal confidence',belief['confidence'],'model index')+_fact('Transmission hops',belief['hops'],'people')+_fact('Belief retained through',belief['expires'],'year')
                    item['connections'].append(entry)
                if item['connections']:row['knowledge'].append(item)
        if features.get('relationships') and isinstance(details := raw.get('relationships'), dict):
            row['relationships'] = []
            for resident in details.get('people', []):
                pid = resident['person']
                item = record(f'person:{pid}', names.person(pid, year), 'personal ties', {})
                item['facts'] = _fact('Age', resident.get('age'), 'years')
                item['person'] = pid
                item['connections'] = []
                item['notes'] = ['Feelings describe this person’s perspective. Partnerships require mutual affection between eligible adults.']
                for relation in resident.get('ties', []):
                    if type(relation.get('since')) is not int or relation['since'] > year:
                        continue
                    peer = relation['other_person']
                    connection = record(f'tie:{pid}:{peer}', names.person(peer, year), relation['status'],
                                        {k:v for k,v in relation.items() if k != 'memories'})
                    connection['facts'] = sum((_fact(field.capitalize(), relation.get(field), 'model index')
                                               for field in ('trust', 'affection', 'grievance')), [])
                    connection['facts'] += _fact('First recorded contact', relation['since'], 'year')
                    connection['memories'] = []
                    for memory in relation.get('memories', []):
                        at = memory.get('year')
                        if type(at) is not int or at > year:
                            continue
                        remembered = record(memory.get('event_key'), str(memory.get('kind', 'memory')).replace('_', ' ').capitalize(),
                                            'remembered response', memory, at=at)
                        remembered['notes'] = [names.text(memory.get('basis', 'Recorded personal response.'), at)]
                        remembered['facts'] = sum((_fact(field.capitalize() + ' after this event', (memory.get('after') or {}).get(field), 'model index')
                                                   for field in ('trust', 'affection', 'grievance')), [])
                        connection['memories'].append(remembered)
                    item['connections'].append(connection)
                row['relationships'].append(item)
        if features['households'] and isinstance(details := raw.get('households'), dict):
            row['households'] = []
            for group in details.get('groups', []):
                if type(group.get('formed_year')) is not int or group['formed_year'] > year:
                    continue
                members = [pid for pid in group.get('members', []) if type(pid) is int and pid >= 0]
                label = f'{names.person(members[0], year)}’s household' if members else 'Unoccupied household'
                status = 'displaced' if group.get('displaced', 0) > 0 else 'resident'
                item = record(f"household:{group['id']}", label, status, group)
                item['facts'] = (_fact('Resident members', len(members), 'people')
                    + _fact('Nutrition', group.get('nutrition'), 'fraction')
                    + _fact('Consecutive deficit years', group.get('deficit_years'), 'years')
                    + _fact('Displaced members', group.get('displaced'), 'people'))
                item['people'] = [person(pid) for pid in members]
                item['places'] = [place(sid, 'Current residence')]
                if type(group.get('home')) is int:
                    item['places'].append(place(group['home'], 'Household formed at', group['formed_year']))
                origins = sorted({p['origin'] for p in group.get('people', []) if type(p.get('origin')) is int and p['origin'] >= 0})
                item['places'].extend(place(origin, 'Displaced from') for origin in origins)
                if group.get('formation') == 'co_resident':
                    item['notes'].append('Formed as a group of co-residents; this does not establish biological kinship.')
                elif group.get('formation') == 'recorded_kin':
                    item['notes'].append('Formed from recorded co-resident parent–child ties.')
                locations = [location for location in group.get('locations', []) if location != sid]
                if locations:
                    item['notes'].append('Other members live in ' + ', '.join(names.name(location, year) for location in locations) + '.')
                for member in group.get('people', []):
                    if type(member.get('displaced_since')) is int:
                        item['notes'].append(f"{names.person(member['id'], year)} has been displaced since year {member['displaced_since']}.")
                movement = group.get('last_move')
                if movement and type(movement.get('year')) is int and movement['year'] <= year:
                    at = movement['year']
                    item['notes'].append(f"Last recorded move: {names.name(movement['origin'], at)} to {names.name(movement['destination'], at)}, year {at} ({str(movement.get('reason', 'move')).replace('_', ' ')}).")
                for refusal in group.get('blocked_returns', {}).values():
                    if type(refusal.get('since')) is int and refusal['since'] <= year:
                        at = refusal['since']
                        item['notes'].append(f"In year {at}, {names.name(refusal['host'], at)} delayed return to {names.name(refusal['home'], at)} until year {refusal['blocked_until']}.")
                        if refusal.get('reason'):
                            item['notes'].append(names.text(refusal['reason'], at))
                        if refusal.get('consequence'):
                            item['notes'].append(names.text(refusal['consequence'], at))
                row['households'].append(item)
        if features['obligations'] and isinstance(details := raw.get('obligations'), dict):
            summary = record(f'aid:{sid}', details.get('label', 'Aid and grain obligations'), details.get('status'), {key: value for key, value in details.items() if key != 'debts'})
            row['obligations'] = []
            for debt in details.get('debts', []):
                status_year = debt.get('status_year', debt.get('year'))
                if type(status_year) is not int or status_year > year:
                    continue
                partner = debt['creditor'] if sid == debt['debtor'] else debt['debtor']
                label = f"Grain {'owed to' if sid == debt['debtor'] else 'lent to'} {names.name(partner, year)}"
                item = record(f"debt:{debt['id']}", label, debt['status'], debt)
                item['facts'] += (_fact('Issued year', debt.get('issued'), 'year')
                    + _fact('Due year', debt.get('due'), 'year') + _fact('Status since', status_year, 'year'))
                item['places'] = [place(debt['creditor'], 'Creditor'), place(debt['debtor'], 'Debtor')]
                row['obligations'].append(item)
            row['obligations'].append(summary)
        if features['construction'] and isinstance(details := raw.get('construction'), dict):
            summary = record(f'construction:{sid}', details.get('label', 'Shared construction'), details.get('status'), {key: value for key, value in details.items() if key not in {'project', 'structures', 'restrictions'}})
            projects = row['projects'] = []
            project = details.get('project')
            if project and type(project.get('started')) is int and project['started'] <= year:
                item = record(project['id'], project['label'], project['status'], project)
                if _finite(project.get('stages')) and _finite(project.get('total_stages')) and project['total_stages'] > 0:
                    progress = project['stages'] / project['total_stages']
                    if 0 <= progress <= 1:
                        item['progress'] = progress
                for key, label, unit in [('wealth_spent', 'Wealth spent', 'wealth units'), ('materials_spent', 'Materials spent', 'material units'), ('labor_spent', 'Labor spent', 'person-years of labor')]:
                    item['facts'] += _fact(label, project.get(key), unit)
                item['notes'].append('Public service begins after the required funded stages are completed.')
                projects.append(item)
            for structure in details.get('structures', []):
                if type(structure.get('completed')) is int and structure['completed'] <= year:
                    item = record(f"structure:{sid}:{structure['id']}", structure['label'], structure['status'], structure)
                    item['facts'] += _fact('Completed year', structure['completed'], 'year')
                    projects.append(item)
            for restriction in details.get('restrictions', []):
                if type(restriction.get('since')) is int and restriction['since'] <= year:
                    at = restriction['since']
                    item = record(f"access:{restriction['owner']}:{restriction['other']}:{at}", 'Road access restriction', 'restricted', restriction, at=at)
                    item['places'] = [place(restriction['owner'], 'Road owner', at), place(restriction['other'], 'Access restricted for', at)]
                    item['notes'].append('A recorded debt default restricted access to this road.')
                    projects.append(item)
            projects.append(summary)
        governance = raw.get('governance')
        if isinstance(governance, dict):
            if features['leadership']:
                row['leader'] = None
                if (type(governance.get('leader')) is int and type(governance.get('since')) is int
                        and governance['since'] <= year):
                    pid = governance['leader']
                    item = record(f'leadership:{sid}', names.person(pid, year), 'disputed' if governance.get('dispute') else 'serving', {key: value for key, value in governance.items() if key != 'occupation'})
                    item['facts'] = _fact('In office since', governance['since'], 'year')
                    item['people'] = [person(pid)]
                    if type(governance.get('predecessor')) is int:
                        item['notes'].append('Predecessor: ' + names.person(governance['predecessor'], governance['since']) + '.')
                    item['claims'] = [{'person': person(claim['person'], governance['since']), 'basis': claim['basis'], 'support': claim['support'], 'eligible': claim['eligible']}
                                      for claim in governance.get('claims', [])]
                    row['leader'] = item
            if features['occupation']:
                row['occupation'] = None
                occupied = governance.get('occupation')
                if occupied and type(occupied.get('observed_year')) is int and occupied['observed_year'] <= year:
                    occupier = occupied['occupier']
                    item = record(f'occupation:{sid}', names.name(occupier, year), 'occupied', occupied)
                    item['places'] = [place(occupier, 'Occupier'), place(sid, 'Occupied community')]
                    item['facts'] = (_fact('Tribute in latest recorded year', occupied.get('tribute'), 'wealth units')
                        + _fact('Adults recorded', occupied.get('eligible'), 'people')
                        + _fact('Collaborators recorded', len(occupied.get('collaborators', [])), 'people')
                        + _fact('Resisters recorded', len(occupied.get('resisters', [])), 'people'))
                    if occupied.get('since') is None:
                        item['notes'].append(f"Observed in year {occupied['observed_year']}; the occupation start year was not recorded.")
                    else:
                        item['facts'] += _fact('Occupation began', occupied['since'], 'year')
                    for field, label in [('collaborators', 'collaborating'), ('resisters', 'resisting')]:
                        people = occupied.get(field, [])
                        item['people'].extend(person(pid) for pid in people)
                        if people:
                            action = 'collaborating with' if field == 'collaborators' else 'resisting'
                            item['notes'].append(', '.join(names.person(pid, year) for pid in people) + f' recorded as {action} the occupation.')
                    row['occupation'] = item
    return result


def _recorded_sources(conn, run_id, payload, year, names):
    records = conn.execute(f'''select {EVENT_SELECT} from narrative_event
        where run_id=%s and year<=%s and detail->>'key'=any(%s)
        order by year,id''', (run_id, year, sorted(_keys(payload)))).fetchall()
    events = [dict(zip(EVENT_COLUMNS, row), run_id=run_id) for row in records]
    return project_life(payload, events, names, run_id, year)


def saved_life(workshop, ident, *, year=None, dsn=None):
    from .worldui import _inside, _read_json
    directory, job = _job(workshop.root, ident)
    latest = int(job.get('year', 0))
    requested = latest if year is None else year
    result = dict(available=False, requested_year=requested, recorded_year=None, years=[], latest_year=latest,
                  message='No people and obligations were recorded for this year. Older worlds retain their original simulation.')
    history = directory / 'history-status.json'
    if history.is_file() and _read_json(_inside(directory, history)).get('status') == 'verified':
        with db.connect(db.resolve_dsn(dsn)) as conn:
            _read_only(conn)
            run_id, latest = _verified(conn, ident)
            result.update(latest_year=latest, years=[row[0] for row in conn.execute('select year from life_snapshot where run_id=%s and year<=%s order by year', (run_id, latest))])
            if year is None:
                requested = latest; result['requested_year'] = requested
            row = conn.execute('select year,detail from life_snapshot where run_id=%s and year<=%s order by year desc limit 1', (run_id, min(requested, latest))).fetchone()
            if row is None:
                return result
            recorded_year, payload = row
            if payload.get('enabled') is not True or payload.get('year') != recorded_year:
                return result
            names = place_names.from_database(conn, run_id)
            payload = _recorded_sources(conn, run_id, payload, recorded_year, names)
            places = _places(conn, run_id, recorded_year)
    else:
        path = directory / 'snapshot.json'
        if not path.is_file():
            return result
        snapshot = _read_json(_inside(directory, path))
        payload = snapshot.get('life') or {}; recorded_year = snapshot.get('year')
        if payload.get('enabled') is not True or type(recorded_year) is not int or payload.get('year') != recorded_year:
            return result
        result['years'] = [recorded_year]
        if year is not None and requested != recorded_year:
            result['message'] = 'Only the saved final people and obligations census is available. Keep this world for stories to browse its recorded years.'
            return result
        names = place_names.for_job(workshop, ident, dsn=dsn)
        payload = project_life(payload, [], names, None, recorded_year)
        places = names.project(snapshot.get('settlements', []), recorded_year, context='settlements')
    current = {row['id']: row for row in payload['settlements']}
    places = [{**place, 'population': current[place['id']]['population'], 'year': recorded_year}
              for place in places if place['id'] in current]
    recorded_map = _map(workshop, ident, job, recorded_year, None, places)
    for key in ('life', 'ecology', 'community'):
        recorded_map.pop(key, None)
    recorded_map.update(life={**payload, 'source': 'recorded'}, names=names.index(recorded_year))
    result.update(available=True, recorded_year=recorded_year, map=recorded_map)
    result.pop('message', None)
    return result


def install_routes(router, workshop):
    from .worldui import _trusted_host

    @router.get('/jobs/{ident}/life')
    def life_view(ident: str, request: Request, year: int | None = Query(None, ge=0, le=100000)):
        _trusted_host(request)
        try:
            return saved_life(workshop, ident, year=year)
        except db.DatabaseError:
            raise HTTPException(503, 'The history database is unavailable') from None
