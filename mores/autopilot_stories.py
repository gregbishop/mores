"""Deterministic story candidates from verified, kept history. No model calls.

Connections are recorded co-participation, not claims of causation. All source
reads share a bounded, read-only snapshot; the coordinator owns report files.
"""
from __future__ import annotations

from collections import Counter
import hashlib

import psycopg

from . import db
from .story_selection import (_saga_event_weight, select_story_events, life_turning,
                              ROUTINE_LIFE_TYPES, LIFE_PRESSURE_TYPES)
from .life_narrative import LIFE_TYPES, RELATIONSHIP_TYPES, KNOWLEDGE_TYPES, HOMECOMING_TYPES, participants as life_participants
from .narrative import narrate
from .causality import REFERENCE_RELATIONSHIPS


EVENT_SCAN_CAP = 20_000
PRINCIPAL_SCAN_CAP = 120_000
CAUSE_SCAN_CAP = 160_000
REFERENCE_SCAN_CAP = 20_000
READ_BATCH = 500
ANCHOR_CAP = 128
ARC_EVENT_CAP = 12
COMMUNITY_WEIGHTS = {
    'settlement_resettled': 110., 'memory_formed': 35., 'memory_retold': 25.,
    'memory_carried': 30., 'ritual_held': 25., 'faction_decision': 35., 'breeding_selected': 45.,
}
ROUTINE_COMMUNITY_TYPES = frozenset({'breeding_selected', 'ritual_held', 'faction_decision'})
TURNING_TYPES = frozenset({
    'settlement_conquered', 'settlement_freed', 'alliance_broken',
    'marriage_alliance', 'civil_war', 'settlement_seceded',
    'settlement_founded', 'settlement_abandoned', 'flood', 'outbreak',
    'disease_deaths', 'epidemic_ended', 'drought', 'drought_broke',
    'harvest_failure', 'harvest_recovered', 'food_shortage', 'food_recovered',
    'livestock_loss', 'livestock_recovered', 'woodland_depletion', 'woodland_recovered',
    'wildlife_depletion', 'wildlife_recovered',
    'pest_outbreak', 'pests_receded', 'crop_disease_outbreak', 'crop_disease_receded',
    'food_trade', 'irrigation_started', 'irrigation_ended', 'rationing_started',
    'rationing_ended', 'crops_adapted', 'habitat_protected', 'protection_ended',
}) | frozenset(COMMUNITY_WEIGHTS) | (LIFE_TYPES - (RELATIONSHIP_TYPES - {'loyalty_choice','partnership_ended'}) - (KNOWLEDGE_TYPES - {'knowledge_revealed'}))
EVENT_COLUMNS = ('event_id', 'year', 'type', 'settlement', 'other',
                 'dimension', 'from_value', 'to_value', 'trigger',
                 'participants', 'magnitude', 'detail')


class ReportError(ValueError):
    """The requested verified history cannot supply a report."""


class ReportPaused(RuntimeError):
    """The owner or coordinator stopped report work at a durable boundary."""


def _check(guard):
    if guard is not None and not guard():
        raise ReportPaused('Story selection paused; the kept history is preserved')


def _rows(conn, name, sql, params, guard):
    """Server-side batches keep reads and pause checks bounded."""
    _check(guard)
    with conn.cursor(name=name) as cursor:
        cursor.execute(sql, params)
        while True:
            _check(guard)
            rows = cursor.fetchmany(READ_BATCH)
            if not rows:
                break
            yield from rows
    _check(guard)


def _read_evidence(workshop_job_id, *, dsn=None, guard=None):
    try:
        with db.connect(db.resolve_dsn(dsn)) as conn:
            conn.execute('set transaction isolation level repeatable read, read only')
            conn.execute("set local statement_timeout = '5s'")
            _check(guard)
            run = conn.execute('''select id,label,start_year,last_year from run
                where workshop_job_id=%s and workshop_status='verified' and keep''',
                (workshop_job_id,)).fetchone()
            if run is None:
                raise ReportError('This world has no verified, kept history for story selection')
            run_id, label, initial_year, final_year = run
            ends = []
            for year in (initial_year, final_year):
                _check(guard)
                population, settlements, cohesion = conn.execute('''
                    select coalesce(sum(population),0), count(*),
                           sum(cohesion::double precision*population)/nullif(sum(population),0)
                    from culture_snapshot where run_id=%s and year=%s''',
                    (run_id, year)).fetchone()
                ends.append({'year': year, 'population': int(population),
                             'settlements': settlements, 'weighted_cohesion': cohesion})
            _check(guard)
            founded, abandoned = conn.execute('''select
                count(*) filter (where founded>%s and founded<=%s),
                count(*) filter (where extinct>%s and extinct<=%s)
                from settlement where run_id=%s''',
                (initial_year, final_year, initial_year, final_year, run_id)).fetchone()
            _check(guard)
            counts = dict(conn.execute('''select type,count(*) from narrative_event
                where run_id=%s group by type order by type''', (run_id,)).fetchall())
            _check(guard)
            total_principals = conn.execute('''select count(*) from narrative_principal
                where run_id=%s''', (run_id,)).fetchone()[0]
            # Priority only decides what survives the scan cap. Actual ranking
            # uses the shared saga weight below, never an independent SQL score.
            events = [dict(zip(EVENT_COLUMNS, row)) for row in _rows(conn, 'autopilot_events', '''
                select id,year,type,settlement_id,other_id,dimension,from_value,
                       to_value,trigger,participants,magnitude,detail
                from narrative_event where run_id=%s
                order by case when type=any(%s) and trigger<>'world_start' then 0 else 1 end,
                         year,id limit %s''',
                (run_id, sorted(TURNING_TYPES), EVENT_SCAN_CAP), guard)]
            by_id = {event['event_id']: event for event in events}
            for event in events:
                event.update(run_id=run_id, principals=[], causes={})
            ids = list(by_id)
            scanned_principals = 0
            principal_limit_reached = False
            if ids:
                for index, row in enumerate(_rows(conn, 'autopilot_principals', '''
                    select event_id,settlement_id,agent_id,rank,standing,age
                    from narrative_principal where run_id=%s and event_id=any(%s)
                    order by event_id,settlement_id,rank limit %s''',
                    (run_id, ids, PRINCIPAL_SCAN_CAP + 1), guard)):
                    if index == PRINCIPAL_SCAN_CAP:
                        principal_limit_reached = True
                        break
                    event_id, settlement, agent, rank, standing, age = row
                    by_id[event_id]['principals'].append({
                        'settlement': settlement, 'agent': agent, 'rank': rank,
                        'standing': standing, 'age': age,
                    })
                    scanned_principals += 1
            cause_limit_reached = False
            incomplete_causes_from = None
            if ids:
                for index, row in enumerate(_rows(conn, 'autopilot_causes', '''
                    select event_id,cause,weight from narrative_cause
                    where run_id=%s and event_id=any(%s)
                    order by event_id,cause limit %s''',
                    (run_id, ids, CAUSE_SCAN_CAP + 1), guard)):
                    if index == CAUSE_SCAN_CAP:
                        cause_limit_reached = True
                        incomplete_causes_from = row[0]
                        break
                    event_id, cause, weight = row
                    by_id[event_id]['causes'][cause] = weight
            for event in events:
                event['causes_complete'] = incomplete_causes_from is None or event['event_id'] < incomplete_causes_from
                if not event['causes_complete']:
                    # An incomplete distribution must not manufacture a
                    # dominant attribution in canonical narration.
                    event['causes'] = {}
            # Fetch exact cited sources separately from the candidate scan.
            # SQL counts key matches across the entire owning run before the
            # read cap, so a duplicate outside the scan never looks unique.
            keys = sorted({link['source_key'] for event in events for field in ('links', 'references')
                           for link in (event.get('detail') or {}).get(field, [])
                           if isinstance(link.get('source_key'), str) and link['source_key']})
            reference_events, reference_limit_reached = [], False
            if keys:
                for index, row in enumerate(_rows(conn, 'autopilot_references', '''
                    select id,year,type,settlement_id,other_id,dimension,from_value,
                           to_value,trigger,participants,magnitude,detail,
                           count(*) over (partition by detail->>'key')
                    from narrative_event where run_id=%s and detail->>'key'=any(%s)
                    order by year,id limit %s''',
                    (run_id, keys, REFERENCE_SCAN_CAP + 1), guard)):
                    if index == REFERENCE_SCAN_CAP:
                        reference_limit_reached = True
                        break
                    if row[-1] == 1:
                        reference_events.append({**dict(zip(EVENT_COLUMNS, row[:-1])), 'run_id': run_id})
            from .place_names import from_database
            names = from_database(conn, run_id)
            _check(guard)
            return {'run_id': run_id, 'workshop_job_id': workshop_job_id, 'label': label,
                    'names': names, 'reference_events': reference_events,
                    'reference_limit_reached': reference_limit_reached,

                    'year': final_year, 'initial': ends[0], 'final': ends[1],
                    'founded': founded, 'abandoned': abandoned, 'event_counts': counts,
                    'events': events, 'total_events': sum(counts.values()),
                    'total_principals': total_principals, 'scanned_principals': scanned_principals,
                    'principal_limit_reached': principal_limit_reached,
                    'cause_limit_reached': cause_limit_reached}
    except (psycopg.Error, db.DatabaseError):
        raise ReportError('Could not read verified history within the database read limit; retry the report') from None


def _places(event):
    return {value for value in [event.get('settlement'), event.get('other'),
                               *(event.get('participants') or [])] if value is not None}


def _people(event):
    if event['type'] in LIFE_TYPES:
        return life_participants(event.get('detail') or {})
    return {person['agent'] for person in event.get('principals', [])}


def _entities(event):
    return {('place', value) for value in _places(event)} | {('person', value) for value in _people(event)}


def _turning(event):
    if event['type'] not in TURNING_TYPES or event.get('trigger') == 'world_start':
        return False
    detail = event.get('detail') or {}
    kind = event['type']
    if kind in LIFE_TYPES:
        return life_turning(event)
    if kind.startswith('memory_'):
        return (isinstance(detail.get('claim'), dict)
                and detail['claim'].get('epistemic_status') == 'belief'
                and bool(detail.get('references'))
                and (kind != 'memory_carried' or bool(detail.get('carriers'))))
    if kind == 'settlement_resettled':
        return (detail.get('party') or 0) > 0
    if kind == 'breeding_selected':
        return bool(detail.get('changes'))
    if kind == 'faction_decision':
        return (detail.get('cost') or 0) > 0 or (detail.get('labor') or 0) > 0
    if kind == 'ritual_held':
        return any((detail.get(key) or 0) > 0 for key in ('food_spent', 'wealth_spent', 'labor_penalty'))
    if event['type'] in ('flood', 'disease_deaths', 'epidemic_ended'):
        detail = event.get('detail') or {}
        return (detail.get('killed') or detail.get('deaths') or 0) > 0
    return True


def _weight(event):
    if event['type'] in COMMUNITY_WEIGHTS:
        # Claimed losses in an account never become scored historical deaths.
        return COMMUNITY_WEIGHTS[event['type']] if _turning(event) else 0.
    # The shared selector counts bodies under "killed". Disease records its
    # bodies as "deaths"; adapt the scoring input without changing the source.
    if event['type'] in ('disease_deaths', 'epidemic_ended'):
        detail = event.get('detail') or {}
        event = {**event, 'detail': {**detail, 'killed': detail.get('deaths', 0)}}
    return float(_saga_event_weight(event))


def _order(event):
    return (-_weight(event), event['year'], event['event_id'])


def _story_consequence(event):
    # Paid improvements and observances can enrich an arc, but repeated costs
    # alone do not establish drama. Keep their weights for contextual selection.
    return event['type'] not in (ROUTINE_COMMUNITY_TYPES | ROUTINE_LIFE_TYPES) and _weight(event) > 0


def _has_story_consequence(events):
    if events and all(event['type'] in LIFE_TYPES for event in events):
        return (len({event['type'] for event in events}) >= 2
                and any(event['type'] in LIFE_PRESSURE_TYPES and _weight(event) > 0 for event in events))
    return any(_story_consequence(event) for event in events)


def _grow(seed, pool):
    """A connected subset retains low-weight bridges when capped."""
    chosen = [seed]
    identifiers = {seed['event_id']}
    entities = _entities(seed)
    while len(chosen) < ARC_EVENT_CAP - 2:
        frontier = [event for event in pool if event['event_id'] not in identifiers
                    and _entities(event) & entities]
        if not frontier:
            break
        event = min(frontier, key=_order)
        chosen.append(event)
        identifiers.add(event['event_id'])
        entities.update(_entities(event))
    return sorted(chosen, key=lambda event: (event['year'], event['event_id']))


def _links(events):
    """A spanning tree makes the evidence for connection directly inspectable."""
    if not events:
        return []
    remaining = list(events[1:])
    connected = [events[0]]
    links = []
    while remaining:
        found = False
        for event in remaining:
            for prior in connected:
                people = sorted(_people(event) & _people(prior))
                places = sorted(_places(event) & _places(prior))
                if people or places:
                    links.append({'event_ids': [prior['event_id'], event['event_id']],
                                  'people': people, 'settlements': places})
                    connected.append(event)
                    remaining.remove(event)
                    found = True
                    break
            if found:
                break
        if not found:
            break
    return links


def _candidate(run_id, core, all_events, reference_events=None):
    year_from, year_to = core[0]['year'], core[-1]['year']
    core_ids = {event['event_id'] for event in core}
    entities = set().union(*(_entities(event) for event in core))
    context = [event for event in all_events
               if event['event_id'] not in core_ids and not _turning(event)
               and event.get('trigger') != 'world_start'
               and year_from <= event['year'] <= year_to and _entities(event) & entities]
    context = select_story_events(context, cap=2, weight=_saga_event_weight)
    goal_ids = {event.get('detail', {}).get('goal_id') for event in core
                if event['type'] in HOMECOMING_TYPES}
    homecoming = None
    if len(goal_ids) == 1:
        goal_id = next(iter(goal_ids))
        own = [event for event in core if event.get('detail', {}).get('goal_id') == goal_id]
        ended = [event for event in own if event['type'] == 'homecoming_ended']
        homecoming = {'id': goal_id, 'status': ended[-1]['detail']['status'] if ended else 'active',
                      'home': own[0]['detail']['home'],
                      'choice_event_ids': [event['event_id'] for event in own if event['type'] == 'homecoming_decision']}
        context = []
    source = sorted([*core, *context], key=lambda event: (event['year'], event['event_id']))
    events = [{**event, 'text': narrate(event),
               'evidence_kind': 'attributed_account' if (event.get('detail') or {}).get('claim', {}).get('epistemic_status') == 'belief' else 'recorded_fact',
               'role': 'decision' if homecoming and event['type'] == 'homecoming_decision' else 'turning_point' if event['event_id'] in core_ids else 'context',
               'citation': {'run_id': run_id, 'event_id': event['event_id']}} for event in source]
    links = _links(core)
    # A source must be unique in the scanned history, earlier, and present in
    # this candidate. Shared people/places remain a separate kind of connection.
    by_key = {}
    for event in all_events if reference_events is None else reference_events:
        if event.get('run_id', run_id) != run_id:
            continue
        key = (event.get('detail') or {}).get('key')
        if key:
            by_key.setdefault(key, []).append(event)
    source_ids = {event['event_id'] for event in source}
    causal_links, causal_sources = [], []
    for event in source:
        for link in (event.get('detail') or {}).get('links', []):
            matches = by_key.get(link.get('source_key'), [])
            if (len(matches) == 1 and matches[0]['event_id'] in source_ids
                    and (matches[0]['year'], matches[0]['event_id']) < (event['year'], event['event_id'])
                    and link.get('relationship') in {'contributed_to', 'recovered_from'}):
                causal_links.append({'source_event_id': matches[0]['event_id'], 'event_id': event['event_id'],
                                     'relationship': link['relationship'], 'mechanism': link.get('mechanism', '')})
            elif (event['type'] in LIFE_TYPES and len(matches) == 1
                  and (matches[0]['year'], matches[0]['event_id']) < (event['year'], event['event_id'])
                  and link.get('relationship') in {'contributed_to', 'recovered_from'}):
                earlier = matches[0]
                causal_sources.append({'source_event_id': earlier['event_id'], 'event_id': event['event_id'],
                    'relationship': link['relationship'], 'mechanism': link.get('mechanism', ''),
                    'source_outside_window': not year_from <= earlier['year'] <= year_to,
                    'event': {'event_id': earlier['event_id'], 'year': earlier['year'], 'type': earlier['type'],
                        'settlement': earlier.get('settlement'), 'other': earlier.get('other'),
                        'text': narrate(earlier), 'citation': {'run_id': run_id, 'event_id': earlier['event_id']}}})
    references, evidence_notes = [], []
    for event in source:
        for reference in (event.get('detail') or {}).get('references', []):
            matches = by_key.get(reference.get('source_key'), [])
            if (len(matches) != 1 or reference.get('relationship') not in REFERENCE_RELATIONSHIPS
                    or (matches[0]['year'], matches[0]['event_id']) >= (event['year'], event['event_id'])):
                evidence_notes.append(f"Event {event['event_id']} has an unresolved account or historical source reference.")
                continue
            earlier = matches[0]
            references.append({'source_event_id': earlier['event_id'], 'event_id': event['event_id'],
                'relationship': reference['relationship'], 'mechanism': reference.get('mechanism', ''),
                'source_outside_window': not year_from <= earlier['year'] <= year_to,
                'event': {'event_id': earlier['event_id'], 'year': earlier['year'], 'type': earlier['type'],
                          'settlement': earlier.get('settlement'), 'other': earlier.get('other'),
                          'text': narrate(earlier), 'citation': {'run_id': run_id, 'event_id': earlier['event_id']}}})
    if references:
        evidence_notes.append('Historical references identify what was remembered, transmitted or commemorated; they do not establish causation. Older sources are background outside the main story span.')
    if any(event['evidence_kind'] == 'attributed_account' for event in events):
        evidence_notes.append('Attributed accounts preserve what communities believed. Claimed losses are not substituted for the deaths in their factual sources.')
    if causal_sources:
        evidence_notes.append('Earlier causal sources are recorded background. Their dates do not establish uninterrupted hardship between the source and the main story.')
    if any(event['type'] in LIFE_TYPES for event in events):
        evidence_notes.append('Personal connections use the people explicitly identified in these life events. Household membership alone does not establish biological kinship, marriage or motive.')
        if any((event.get('detail') or {}).get('knowledge_model') == 'knowledge-v1' or 'knowledge' in (event.get('detail') or {}) or 'knowledge_ballots_changed' in (event.get('detail') or {}) for event in events):
            evidence_notes.append('Personal reports describe what a named person believed. Accusations and misidentifications are not canonical actions. Only recorded participant testimony establishes a correction; information counterfactuals retain personal ties and the same base draw.')
        if any((event.get('detail') or {}).get('relationship_model') == 'relationships-v1' for event in events):
            evidence_notes.append('Personal feelings are directed model states. Only explicit partnership events establish reciprocal partnerships; attributed blame does not prove command responsibility. Recorded choice comparisons keep the same base draw.')
    score = round(sum(_weight(event) for event in core), 3)
    consequence = _has_story_consequence(core)
    if homecoming is not None:
        consequence = any(event['type'] == 'homecoming_ended'
            and (event['detail'].get('returned') or event['detail'].get('settled')) for event in core)
    ready = len(core) >= 2 and len(links) == len(core) - 1 and consequence
    readiness = 'ready_for_preparation' if ready else 'insufficient_evidence'
    places = sorted(set().union(*(_places(event) for event in source)))
    people = sorted(set().union(*(_people(event) for event in source)))
    frequency = Counter(place for event in core for place in _places(event))
    focus = min(frequency, key=lambda place: (-frequency[place], place)) if frequency else None
    prominent = [event for event in core if _story_consequence(event)] if ready else core
    first = prominent[0]['type'].replace('_', ' ').capitalize()
    last = prominent[-1]['type'].replace('_', ' ')
    title = (f'{first} → {last}' if len(prominent) > 1 else first) if ready else f'Recorded incident: {first.lower()}' if len(core) == 1 else f'Recorded events: {first.lower()} → {last}'
    place_label = f'Settlement {focus}' if focus is not None else 'The world'
    title_year = min((event['year'] for event in source if focus in _places(event)), default=year_from)
    title = f'{place_label}: {title} (years {year_from}–{year_to})'
    reasons = [f'{len(core)} recorded {"steps" if homecoming else "turning points"} within {year_to - year_from} years.']
    shared_people = sorted({person for link in links for person in link['people']})
    shared_places = sorted({place for link in links for place in link['settlements']})
    if shared_people:
        reasons.append('Recorded people connect the events: ' + ', '.join(f'Person {person}' for person in shared_people) + '.')
    if shared_places:
        reasons.append('Recorded places connect the events: ' + ', '.join(map(str, shared_places)) + '.')
    if not ready:
        reasons.append('No second connected turning point in this bounded window; insufficient evidence for a story arc.'
                       if len(core) < 2 else
                       'Routine personal administration, investment or repeated incidents alone do not establish an arc of pressure and change; insufficient evidence for film preparation.'
                       if all(event['type'] in LIFE_TYPES for event in core) and not consequence else
                       'Routine community investment and observance alone do not establish drama; insufficient evidence for film preparation.'
                       if score > 0 and not consequence else
                       'Connected events have no recorded high-weight consequence; insufficient evidence for film preparation.')
    identity = f'{run_id}:' + ','.join(str(event['event_id']) for event in source)
    return {'id': 'arc-' + hashlib.sha256(identity.encode()).hexdigest()[:16],
            'title': title, 'title_year': title_year, 'summary': ' '.join(narrate(event) for event in
                                               ([prominent[0]] if len(prominent) == 1 else [prominent[0], prominent[-1]])),
            'year_from': year_from, 'year_to': year_to, 'settlements': places,
            'settlement_name_years': {str(sid): min(event['year'] for event in source if sid in _places(event)) for sid in places},
            'people': people, 'score': score,
            'reasons': reasons, 'readiness': readiness, 'events': events, 'connections': links,
            'causal_links': causal_links, 'causal_sources': causal_sources,
            'references': references, 'evidence_notes': evidence_notes,
            **({'homecoming': homecoming} if homecoming is not None else {}),
            'film_handoff': {'run_id': run_id, 'settlement': focus,
                             'from_year': year_from, 'to_year': year_to,
                             'settlements': places, 'people': people,
                             'event_ids': [event['event_id'] for event in events],
                             'selection': 'explicit_event_ids',
                             'single_settlement_covers_arc': focus is not None and all(focus in _places(event) for event in core),
                             'status': readiness,
                             'requires': ['names_and_character_preparation', 'script_and_storyboard']}}


def _select(run_id, events, max_candidates, window_years, guard, reference_events=None):
    _check(guard)
    events = sorted(events, key=lambda event: (event['year'], event['event_id']))
    turning = [event for event in events if _turning(event)]
    anchors = select_story_events(turning, cap=ANCHOR_CAP, weight=_weight)
    proposals = {}
    for seed in anchors:
        _check(guard)
        for start in (seed['year'] - window_years, seed['year']):
            pool = [event for event in turning if start <= event['year'] <= start + window_years]
            core = _grow(seed, pool)
            key = tuple(event['event_id'] for event in core)
            proposals[key] = core
    ordered = sorted(proposals.values(), key=lambda core: (
        -int(len(core) >= 2 and _has_story_consequence(core)), -sum(_weight(event) for event in core),
        -len(core), core[0]['year'], tuple(event['event_id'] for event in core)))
    selected, used = [], set()
    # Follow exact intentions and their sources before broad place-based clusters.
    # Waiting belongs to this thread even when its event weight is zero.
    goals = {}
    for event in events:
        ident = event.get('detail', {}).get('goal_id')
        if ident and event['type'] in HOMECOMING_TYPES:
            goals.setdefault(ident, []).append(event)
    threads = []
    for ident, own in goals.items():
        keys = {event['detail']['key'] for event in own}
        sources = [event for event in events if event.get('detail', {}).get('key') == ident
                   or event['type'] == 'household_returned' and any(
                       link.get('source_key') in keys for link in event.get('detail', {}).get('links', []))]
        core = sorted([*own, *sources], key=lambda event: (event['year'], event['event_id']))
        if core[-1]['year'] - core[0]['year'] > window_years:
            core = [event for event in core if event['year'] >= core[-1]['year'] - window_years]
        # Retain the first wait for each actual host/reason. Changing membership
        # can record the same decision every year; it must not bury the intention.
        waits, compact = set(), []
        for event in core:
            detail = event.get('detail', {})
            if event['type'] == 'homecoming_decision' and detail.get('choice') == 'wait':
                signature = (detail.get('host'), detail.get('reason'))
                if signature in waits:
                    continue
                waits.add(signature)
            compact.append(event)
        core = compact
        if len(core) > ARC_EVENT_CAP:
            origins = [event for event in core if event['type'] in {'household_fled', 'homecoming_started'}][:2]
            core = origins + [event for event in core if event not in origins][-(ARC_EVENT_CAP-len(origins)):]
            core.sort(key=lambda event: (event['year'], event['event_id']))
        candidate = _candidate(run_id, core, events, reference_events)
        if candidate['readiness'] == 'ready_for_preparation':
            threads.append(candidate)
    for candidate in sorted(threads, key=lambda item: (-item['score'], item['year_from'], item['id']))[:max_candidates]:
        selected.append(candidate)
        used.update(event['event_id'] for event in candidate['events'])
    if len(selected) >= max_candidates:
        return selected, len(turning), len(anchors)
    for core in ordered:
        _check(guard)
        identifiers = {event['event_id'] for event in core}
        if identifiers & used:
            continue
        selected.append(_candidate(run_id, core, events, reference_events))
        used.update(identifiers)
        if len(selected) >= max_candidates:
            break
    return selected, len(turning), len(anchors)


def build_report(workshop_job_id: str, *, dsn=None, max_candidates=5, window_years=50, guard=None):
    """Read one verified kept world and return factual, JSON-safe report data."""
    if not isinstance(workshop_job_id, str) or not workshop_job_id.strip() or len(workshop_job_id) > 200:
        raise ReportError('A saved workshop history ID is required')
    if type(max_candidates) is not int or not 1 <= max_candidates <= 20:
        raise ReportError('Choose between 1 and 20 story candidates')
    if type(window_years) is not int or not 1 <= window_years <= 200:
        raise ReportError('Choose a story window between 1 and 200 years')
    _check(guard)
    data = _read_evidence(workshop_job_id, dsn=dsn, guard=guard)
    _check(guard)
    candidates, turning, anchors = _select(data['run_id'], data['events'], max_candidates, window_years, guard, data.get('reference_events'))
    ready = sum(candidate['readiness'] == 'ready_for_preparation' for candidate in candidates)
    changes = {key: data[key] for key in ('initial', 'final', 'founded', 'abandoned', 'event_counts')}
    changes.update(population_delta=data['final']['population'] - data['initial']['population'],
                   settlements_delta=data['final']['settlements'] - data['initial']['settlements'])
    summary = (f"From year {data['initial']['year']} to {data['year']}, population changed from "
               f"{data['initial']['population']:,} to {data['final']['population']:,}, and occupied "
               f"settlements from {data['initial']['settlements']:,} to {data['final']['settlements']:,}. ")
    summary += (f'{ready} connected story candidate' + ('s' if ready != 1 else '') + ' ready for preparation.'
                if ready else 'No connected story arcs met the evidence requirement in the scanned history.')
    clipped = len(data['events']) < data['total_events']
    limitations = [
        'Connections mean recorded people or places are shared; they do not prove one event caused another.',
        'Selection is deterministic from recorded facts. Names, scripts, character references and movies still require preparation.',
    ]
    if clipped:
        limitations.append('The event scan was capped; later or lower-priority events may contain stronger unexamined stories.')
    if data['principal_limit_reached']:
        limitations.append('The principal scan was capped; some recorded people connections may be absent.')
    if data.get('reference_limit_reached'):
        limitations.append('The source-reference scan was capped; some historical sources could not be resolved and are marked unavailable.')
    if any(event['type'] in COMMUNITY_WEIGHTS for event in data['events']):
        limitations.append('Community accounts are attributed beliefs; historical references and actual causal links are distinct. Claimed losses never replace recorded deaths.')
    if data.get('cause_limit_reached'):
        limitations.append('The cause scan was capped; some weighted cause details may be absent.')
    if turning > anchors:
        limitations.append(f'Only the {anchors} strongest scanned turning points were explored as story anchors.')
    if not ready:
        limitations.append('The scanned history has insufficient connected drama; isolated incidents are not presented as a saga.')
    _check(guard)
    report = {'schema_version': 1, 'run_id': data['run_id'], 'workshop_job_id': workshop_job_id,
            'label': data['label'], 'year': data['year'], 'summary': summary,
            'changes': changes, 'candidates': candidates,
            'evidence_scope': {'total_events': data['total_events'], 'scanned_events': len(data['events']),
                               'total_principals': data['total_principals'],
                               'scanned_principals': data['scanned_principals'],
                               'event_scan_cap': EVENT_SCAN_CAP, 'principal_scan_cap': PRINCIPAL_SCAN_CAP,
                               'cause_scan_cap': CAUSE_SCAN_CAP, 'reference_scan_cap': REFERENCE_SCAN_CAP,
                               'resolved_source_events': len(data.get('reference_events', [])),
                               'turning_points': turning, 'anchors_explored': anchors,
                               'max_candidates': max_candidates, 'window_years': window_years,
                               'events_per_candidate_cap': ARC_EVENT_CAP,
                               'truncated': clipped or data['principal_limit_reached'] or data.get('cause_limit_reached', False) or data.get('reference_limit_reached', False),
                               'scan_strategy': 'Recorded turning-point types first, then other events; chronology within each group. Full-run counts and endpoint censuses are exact.'},
            'limitations': limitations}
    if data.get('names') is not None:
        from .place_names import project_report
        return project_report(report, data['names'])
    return report


def _plain(text):
    return str(text).replace('\r', ' ').replace('\n', ' ').replace('<', '&lt;').replace('>', '&gt;')


def markdown(report):
    """A saved reading surface with every included source citation visible."""
    changes, scope = report['changes'], report['evidence_scope']
    lines = [f"# {_plain(report['label'])} — Autopilot report", '', _plain(report['summary']), '',
             f"Verified kept history: run {report['run_id']}; workshop {report['workshop_job_id']}.", '',
             '## World changes', '',
             f"- Population: {changes['initial']['population']:,} → {changes['final']['population']:,}.",
             f"- Occupied settlements: {changes['initial']['settlements']:,} → {changes['final']['settlements']:,}.",
             f"- New settlements: {changes['founded']:,}; abandoned settlements: {changes['abandoned']:,}.", '',
             '## Story candidates', '']
    if not report['candidates']:
        lines.extend(['No connected drama met the evidence requirement.', ''])
    for candidate in report['candidates']:
        lines.extend([f"### {_plain(candidate['title'])}", '',
                      'Ready for film preparation.' if candidate['readiness'] == 'ready_for_preparation'
                      else 'Insufficient evidence for film preparation.', '',
                      _plain(candidate['summary']), ''])
        lines.extend(f'- {_plain(reason)}' for reason in candidate['reasons'])
        lines.append('')
        for event in candidate['events']:
            evidence = '; attributed account' if event.get('evidence_kind') == 'attributed_account' else ''
            lines.append(f"- {_plain(event['text'])} [run {report['run_id']}, event {event['event_id']}; {event['role'].replace('_', ' ')}{evidence}]")
        for link in candidate.get('causal_links', []):
            lines.append(f"- Recorded link: event {link['source_event_id']} → {link['event_id']} "
                         f"({_plain(link['relationship'].replace('_', ' '))}): {_plain(link['mechanism'])}")
        for background in candidate.get('causal_sources', []):
            lines.append(f"- Recorded causal source for event {background['event_id']}: "
                         f"{_plain(background['event']['text'])} "
                         f"[run {report['run_id']}, event {background['source_event_id']}]. "
                         f"{_plain(background['mechanism'])}" +
                         (' Background outside this story span.' if background['source_outside_window'] else ''))
        for reference in candidate.get('references', []):
            background = ' Background outside this story span.' if reference['source_outside_window'] else ''
            lines.append(f"- Historical reference ({_plain(reference['relationship'])}): event {reference['event_id']} refers to "
                         f"[run {report['run_id']}, event {reference['source_event_id']}]. "
                         f"{_plain(reference['event']['text'])}{background}")
        lines.extend(f"- {_plain(note)}" for note in candidate.get('evidence_notes', []))
        lines.extend(['', f"Candidate ID: {candidate['id']}.", ''])
    lines.extend(['## Evidence and limits', '',
                  f"Scanned {scope['scanned_events']:,} of {scope['total_events']:,} recorded events and "
                  f"{scope['scanned_principals']:,} of {scope['total_principals']:,} recorded principal appearances.", '',
                  _plain(scope['scan_strategy']), ''])
    lines.extend(f'- {_plain(value)}' for value in report['limitations'])
    return '\n'.join(lines) + '\n'
