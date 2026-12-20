"""Temporal reader names projected over immutable numeric simulation identities."""
from __future__ import annotations

import re

PARTS = ('ba', 'bel', 'cor', 'dar', 'el', 'fen', 'gal', 'hal', 'is', 'jor', 'ka', 'lor',
         'mar', 'nel', 'or', 'pel', 'qua', 'ren', 'sar', 'tor', 'ul', 'val', 'wen', 'xel',
         'yor', 'zan', 'bir', 'dor', 'fal', 'mir', 'nal', 'rin')
PLACE = re.compile(r'\bsettlements?\s+(\d+)\b', re.IGNORECASE)
PERSON = re.compile(r'\bperson\s+(\d+)\b', re.IGNORECASE)
YEAR = re.compile(r'(?=\bYear\s+\d+:)')
FIELDS = ('settlement', 'other', 'holder', 'target', 'parent', 'origin', 'instigator',
          'intended_target', 'winner', 'loser', 'resettles', 'current_settlement', 'former_settlement',
          'destination', 'ordinary_destination', 'creditor', 'debtor', 'occupier', 'home')


def fallback(seed, sid):
    """An injective proper-name series; never a draw from the simulation RNG.

    Legacy browser streams use the same small integer contract and shared fixture.
    Recorded cultural names always take precedence over this initial naming layer.
    """
    if type(sid) is not int or sid < 0:
        return 'Unnamed settlement'
    number = int(seed) % 32768 + sid * 4051
    parts = []
    while number or len(parts) < 3:
        parts.append(PARTS[number % 32])
        number //= 32
    return ''.join(reversed(parts)).capitalize()


class PlaceNames:
    def __init__(self, seed, names=None, founded=None, people=None):
        self.seed = int(seed)
        self.timeline = {int(sid): sorted(entries) for sid, entries in (names or {}).items()}
        self.founded = {int(sid): int(year) for sid, year in (founded or {}).items()}
        self.people = {int(person): str(name) for person, name in (people or {}).items() if name}

    def person(self, person, year):
        if type(person) is not int or person < 0:
            return 'Unnamed person'
        name = self.people.get(person)
        return name if name and not PERSON.fullmatch(name) else fallback(self.seed ^ 0x50455253, person)

    def name(self, sid, year):
        if sid is None or type(sid) is not int or sid < 0:
            return 'Unnamed settlement'
        if self.founded.get(sid, 0) > year:
            return 'Not yet founded'
        entries = [name for at, name in self.timeline.get(sid, []) if at <= year and name and not PLACE.fullmatch(name)]
        return entries[-1] if entries else fallback(self.seed, sid)

    def index(self, year, ids=None):
        selected = set(self.founded) | set(self.timeline) if ids is None else set(ids)
        return {str(sid): self.name(sid, year) for sid in sorted(selected) if self.founded.get(sid, 0) <= year}

    def text(self, text, year):
        def segment(part):
            when = re.match(r'Year\s+(\d+):', part)
            at = int(when[1]) if when else year
            named = PLACE.sub(lambda match: self.name(int(match[1]), at), part)
            return PERSON.sub(lambda match: self.person(int(match[1]), at), named)
        return ''.join(segment(part) for part in YEAR.split(str(text)))

    def project(self, value, year, *, context=None):
        if isinstance(value, str):
            return self.text(value, year)
        if isinstance(value, list):
            return [self.project(item, year, context=context) for item in value]
        if not isinstance(value, dict):
            return value
        at = value.get('year', value.get('recorded_year', value.get('year_from', year)))
        if type(at) is not int:
            at = year
        result = {key: self.project(item, at, context=key) for key, item in value.items()}
        if isinstance(value.get('title'), str) and type(value.get('title_year')) is int:
            result['title'] = self.text(value['title'], value['title_year'])
        for key in FIELDS:
            if type(value.get(key)) is int and value[key] >= 0:
                result[key + '_name'] = self.name(value[key], at)
        for key in ('person', 'agent', 'other_person', 'decision_maker', 'ordinary_winner', 'knowledge_ordinary_winner', 'sender', 'subject', 'recorded_subject', 'previous_subject',
                    'observed_winner_leader', 'predecessor', 'challenger'):
            if type(value.get(key)) is int and value[key] >= 0:
                result[key + '_name'] = self.person(value[key], at)
        if context == 'people' and type(value.get('id')) is int:
            result['name'] = self.person(value['id'], at)
            if 'label' in result:
                result['label'] = result['name']
        if context in {'places', 'settlements'} and type(value.get('id')) is int:
            name_at = value.get('name_year', at)
            result['name'] = self.name(value['id'], name_at if type(name_at) is int else at)
            if context == 'places' or 'label' in result:
                result['label'] = result['name']
        if isinstance(value.get('settlements'), list) and all(type(sid) is int for sid in value['settlements']):
            dates = value.get('settlement_name_years') or {}
            result['settlement_names'] = [self.name(sid, dates[str(sid)] if isinstance(dates, dict) and type(dates.get(str(sid))) is int else at) for sid in value['settlements']]
        if 'reasons' in value and isinstance(result['reasons'], list):
            prefix = 'Recorded places connect the events: '
            for i, reason in enumerate(result['reasons']):
                if (isinstance(reason, str) and reason.startswith(prefix)
                        and re.fullmatch(r'\d+(?:, \d+)*\.', reason[len(prefix):])):
                    places = re.findall(r'\d+', reason[len(prefix):])
                    result['reasons'][i] = prefix + ', '.join(self.name(int(sid), at) for sid in places) + '.'
        return result


def for_sim(sim):
    return PlaceNames(sim.cfg.run.seed, getattr(sim, '_place_name_timeline', None),
                      {sid: int(sim.st.founded[sid]) for sid in range(sim.st.n)})


def from_database(conn, run_id):
    record = conn.execute('select seed from run where id=%s', (run_id,)).fetchone()
    if record is None:
        raise ValueError('No recorded world for settlement names')
    seed = record[0]
    founded = dict(conn.execute('select id,founded from settlement where run_id=%s order by id', (run_id,)).fetchall())
    timeline, people = {}, {}
    rows = conn.execute("select subject,text from flavor_text where run_id=%s and kind in ('settlement_name','figure_name') order by subject", (run_id,)).fetchall()
    for subject, text in rows:
        figure = re.fullmatch(r'figure:(\d+)', subject)
        if figure:
            people[int(figure[1])] = text
            continue
        match = re.fullmatch(r'settlement:(\d+)(?:@(\d+))?', subject)
        if match:
            sid = int(match[1]); year = int(match[2]) if match[2] else founded.get(sid, 0)
            timeline.setdefault(sid, []).append((year, text))
    return PlaceNames(seed, timeline, founded, people)


def project_report(report, names):
    """Name saved prose at each event's year, without changing its source files."""
    year = report.get('year', report.get('simulation', {}).get('year', 0))
    if type(year) is not int:
        year = 0
    return names.project(report, year)


def for_job(workshop, ident, *, dsn=None):
    """Read naming metadata without changing saved snapshots or generated prose."""
    from . import config, db
    from .workshop_history import _job
    from .worldui import _inside, _read_json
    directory, _ = _job(workshop.root, ident)
    history = directory / 'history-status.json'
    if history.is_file() and _read_json(_inside(directory, history)).get('status') == 'verified':
        with db.connect(db.resolve_dsn(dsn)) as conn:
            conn.execute('set transaction read only')
            conn.execute("set local statement_timeout='5s'")
            run = conn.execute("select id from run where workshop_job_id=%s and workshop_status='verified' and keep", (ident,)).fetchone()
            if run is not None:
                return from_database(conn, run[0])
    cfg = config.load(_inside(directory, directory / 'config.toml'))
    snapshot = directory / 'snapshot.json'
    saved = _read_json(_inside(directory, snapshot)) if snapshot.is_file() else {}
    founded = {int(sid): 0 for sid in saved.get('names', {}) if str(sid).isdigit()}
    founded.update({row['id']: row.get('founded', 0) for row in saved.get('settlements', [])})
    at = saved.get('year')
    timeline = {}
    if type(at) is int and at >= 0:
        observed = {int(sid): name for sid, name in saved.get('names', {}).items() if str(sid).isdigit()}
        observed.update({row['id']: row['name'] for row in saved.get('settlements', []) if row.get('name')})
        timeline = {sid: [(at, name)] for sid, name in observed.items() if isinstance(name, str) and name}
    return PlaceNames(cfg.run.seed, names=timeline, founded=founded)
