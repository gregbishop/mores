"""Saved life readers use frozen censuses and exact named evidence only."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from mores.place_names import PlaceNames
from mores.workshop_life import project_life, saved_life
from .test_workshop_community import event


class Names(PlaceNames):
    def person(self, ident, year):
        return {11: 'Mira Alder', 12: 'Sena Reed', 13: 'Tarin Alder'}[ident]


def raw_life():
    return {'enabled': True, 'model': 'life-v1', 'year': 8,
        'features': dict.fromkeys(['households', 'obligations', 'leadership', 'construction', 'occupation'], True),
        'settlements': [{'id': 0, 'year': 8, 'population': 3, 'alive': True,
            'households': {'enabled': True, 'year': 8, 'groups': [{'id': 2, 'formation': 'co_resident', 'formed_year': 0, 'home': 1, 'current': 0, 'locations': [0], 'members': [11, 13], 'nutrition': .6, 'deficit_years': 2, 'displaced': 2, 'people': [{'id': 11, 'origin': 1, 'displaced_since': 7}, {'id': 13, 'origin': 1, 'displaced_since': 7}], 'hunger_key': 'hunger', 'flight_keys': {'1': 'flight'}, 'separation_key': None}]},
            'obligations': {'id': 0, 'year': 8, 'label': 'Aid and grain obligations', 'status': 'loan', 'facts': [{'label': 'Grain received', 'value': 0, 'unit': 'person-years'}], 'event_key': 'aid', 'debts': [{'id': 4, 'label': 'Grain loan', 'year': 8, 'status': 'active', 'creditor': 1, 'debtor': 0, 'issued': 7, 'due': 12, 'principal': 8., 'balance': 6., 'paid': 2., 'forgiven': 0., 'source_key': 'loan', 'event_key': 'repaid', 'facts': [{'label': 'Outstanding', 'value': 6., 'unit': 'person-years'}]}]},
            'construction': {'id': 0, 'year': 8, 'label': 'Shared construction', 'status': 'active', 'facts': [{'label': 'Materials', 'value': 2, 'unit': 'material units'}], 'project': {'id': 'project:0:8:road', 'label': 'Maintained road', 'year': 8, 'kind': 'road', 'started': 8, 'status': 'active', 'stages': 0., 'total_stages': 4, 'wealth_spent': 0., 'materials_spent': 0., 'labor_spent': 0., 'event_key': 'project', 'source_key': 'project', 'facts': []}, 'structures': [], 'restrictions': [{'owner': 0, 'other': 1, 'kind': 'road', 'since': 8, 'debt_id': 4, 'event_key': 'access', 'source_key': 'default'}]},
            'governance': {'leader': 12, 'since': 4, 'predecessor': 11, 'event_key': 'leader', 'eligible': 3, 'claims': [{'person': 12, 'basis': 'adult resident', 'support': 3, 'eligible': 3}, {'person': 11, 'basis': 'child of the previous leader', 'support': 0, 'eligible': 3}], 'dispute': None, 'occupation': {'occupier': 1, 'since': None, 'observed_year': 6, 'event_key': 'occupied', 'source_key': 'conquest', 'tribute': 2., 'tribute_event_key': 'tribute', 'resistance_event_key': None, 'collaborators': [12], 'resisters': [13], 'eligible': 3, 'resistance_share': 1/3, 'collaboration_share': 1/3}}}]}


def names():
    return Names(7, {0: [(0, 'Alder Quay'), (9, 'Future Quay')], 1: [(0, 'Willow Ford')]})


def test_adapter_names_actual_people_places_and_preserves_co_resident_basis_and_units():
    payload = raw_life(); before = deepcopy(payload)
    projected = project_life(payload, [], names(), 7, 8)
    place = projected['settlements'][0]
    household = place['households'][0]
    assert household['label'] == 'Mira Alder’s household'
    assert any('co-residents' in note and 'biological' in note for note in household['notes'])
    assert {person['name'] for person in household['people']} == {'Mira Alder', 'Tarin Alder'}
    assert {location['name'] for location in household['places']} == {'Alder Quay', 'Willow Ford'}
    assert {'label': 'Nutrition', 'value': .6, 'unit': 'fraction'} in household['facts']
    assert next(item for item in place['obligations'] if item['id'] == 'aid:0')['facts'][0]['value'] == 0
    debt = next(record for record in place['obligations'] if record['id'] == 'debt:4')
    assert {'label': 'Due year', 'value': 12, 'unit': 'year'} in debt['facts']
    assert next(record for record in place['projects'] if record['id'] == 'project:0:8:road')['progress'] == 0
    assert place['leader']['label'] == 'Sena Reed'
    assert place['leader']['claims'][1]['support'] == 0
    assert place['occupation']['label'] == 'Willow Ford'
    assert any('start year was not recorded' in note for note in place['occupation']['notes'])
    assert any('Tarin Alder' in note and 'resisting' in note for note in place['occupation']['notes'])
    assert 'Future Quay' not in json.dumps(projected)
    assert payload == before


def test_exact_sources_exclude_foreign_future_ambiguous_and_unscoped_evidence():
    payload = raw_life()
    rows = [event(1, 6, 'household_hunger', 'hunger'), event(2, 7, 'household_fled', 'flight'),
            event(3, 7, 'household_fled', 'flight', run_id=8), event(4, 9, 'household_fled', 'flight'),
            event(5, 8, 'grain_gift', 'aid'), event(6, 8, 'grain_gift', 'aid')]
    household = project_life(payload, rows, names(), 7, 8)['settlements'][0]['households'][0]
    refs = [household['event'], *household['related_events']]
    assert {ref['event_id'] for ref in refs} == {1, 2}
    assert all(ref['citation']['run_id'] == 7 for ref in refs)
    assert next(item for item in project_life(payload, rows, names(), 7, 8)['settlements'][0]['obligations'] if item['id'] == 'aid:0')['event'] is None
    assert project_life(payload, rows, names(), None, 8)['settlements'][0]['households'][0]['event'] is None


def test_feature_gates_and_dates_do_not_backfill_disabled_or_future_records():
    payload = raw_life(); payload['features'].update(households=False, occupation=False)
    payload['settlements'][0]['governance']['since'] = 9
    result = project_life(payload, [], names(), 7, 8)['settlements'][0]
    assert 'households' not in result and 'occupation' not in result
    assert result['leader'] is None
    payload['features']['leadership'] = False
    assert 'leader' not in project_life(payload, [], names(), 7, 8)['settlements'][0]


def test_partial_loan_repayments_are_current_census_balances_not_backdated_to_status_year():
    payload = raw_life()
    debt = payload['settlements'][0]['obligations']['debts'][0]
    debt.update(year=7, status_year=7, balance=6, paid=2)
    temporal = Names(7, {0: [(0, 'Alder Quay')], 1: [(0, 'Willow Ford'), (8, 'Willow Reach')]})
    records = project_life(payload, [event(3, 8, 'grain_repaid', 'repaid')], temporal, 7, 8)['settlements'][0]['obligations']
    current = next(item for item in records if item['id'] == 'debt:4')
    assert current['year'] == 8
    assert current['label'] == 'Grain owed to Willow Reach'
    assert {'label': 'Status since', 'value': 7, 'unit': 'year'} in current['facts']
    assert current['event']['year'] == 8
    assert debt['year'] == 7 and debt['balance'] == 6


def unkept(tmp_path, monkeypatch):
    from mores import workshop_life
    directory = tmp_path / 'worlds/workshop-runs/sample'
    directory.mkdir(parents=True)
    (directory / 'status.json').write_text(json.dumps({'id': 'sample', 'year': 8, 'status': 'complete', 'world': 'sample'}))
    (directory / 'snapshot.json').write_text(json.dumps({'year': 8, 'life': raw_life(), 'settlements': [{'id': 0, 'population': 3, 'x': 2., 'y': 2.}]}))
    monkeypatch.setattr(workshop_life.place_names, 'for_job', lambda *args, **kwargs: names())
    monkeypatch.setattr(workshop_life, '_map', lambda *args: {'settlements': args[-1], 'life': {'year': 999}, 'community': {'year': 999}, 'ecology': {'year': 999}})
    return SimpleNamespace(root=tmp_path), directory


def test_unkept_reads_only_final_census_without_mutating_snapshot_or_leaking_other_models(tmp_path, monkeypatch):
    workshop, directory = unkept(tmp_path, monkeypatch)
    before = (directory / 'snapshot.json').read_bytes()
    result = saved_life(workshop, 'sample')
    assert result['available'] and result['recorded_year'] == 8
    assert result['map']['life']['source'] == 'recorded'
    assert 'ecology' not in result['map'] and 'community' not in result['map']
    assert result['map']['settlements'][0]['name'] == 'Alder Quay'
    for year in [0, 7, 9]:
        assert not saved_life(workshop, 'sample', year=year)['available']
    assert (directory / 'snapshot.json').read_bytes() == before


def test_life_route_rejects_untrusted_host_and_invalid_year_and_old_world_stays_unavailable(tmp_path, monkeypatch):
    from fastapi import APIRouter, FastAPI
    from fastapi.testclient import TestClient
    from mores.workshop_life import install_routes
    workshop, directory = unkept(tmp_path, monkeypatch)
    (directory / 'snapshot.json').write_text('{"year":8,"settlements":[]}')
    router = APIRouter(prefix='/api/workshop'); install_routes(router, workshop)
    app = FastAPI(); app.include_router(router)
    with TestClient(app) as client:
        endpoint = '/api/workshop/jobs/sample/life'
        assert client.get(endpoint, headers={'Host': 'outside.example'}).status_code == 403
        assert client.get(endpoint + '?year=-1').status_code == 422
        assert client.get(endpoint + '?year=100001').status_code == 422
        assert client.get(endpoint).json()['available'] is False
        assert client.get('/api/workshop/jobs/missing/life').status_code == 404


def test_verified_census_is_read_only_and_scopes_years_and_sources_to_the_verified_run(tmp_path, monkeypatch):
    from mores import workshop_life
    workshop, directory = unkept(tmp_path, monkeypatch)
    (directory / 'history-status.json').write_text('{"status":"verified"}')
    payload = raw_life(); payload['year'] = payload['settlements'][0]['year'] = 6
    payload['settlements'][0]['obligations'] = None
    payload['settlements'][0]['construction'] = None
    recorded = event(9, 5, 'household_hunger', 'hunger')
    calls = []

    class Cursor:
        def __init__(self, rows=()): self.rows = rows
        def __iter__(self): return iter(self.rows)
        def fetchall(self): return self.rows
        def fetchone(self): return self.rows[0] if self.rows else None

    class Connection:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def execute(self, sql, params=()):
            calls.append((sql, params))
            if sql.startswith('set '): return Cursor()
            if sql.startswith('select year from life_snapshot'):
                assert params == (7, 10)
                return Cursor([(0,), (6,)])
            if sql.startswith('select year,detail from life_snapshot'):
                assert params == (7, 7)
                return Cursor([(6, payload)])
            if 'from narrative_event' in sql:
                assert params[:2] == (7, 6) and 'hunger' in params[2]
                return Cursor([tuple(recorded[key] for key in workshop_life.EVENT_COLUMNS)])
            pytest.fail(f'Unexpected SQL: {sql}')

    monkeypatch.setattr(workshop_life.db, 'resolve_dsn', lambda value: 'offline fake')
    monkeypatch.setattr(workshop_life.db, 'connect', lambda value: Connection())
    monkeypatch.setattr(workshop_life, '_verified', lambda conn, ident: (7, 10))
    monkeypatch.setattr(workshop_life.place_names, 'from_database', lambda conn, run_id: names())
    monkeypatch.setattr(workshop_life, '_places', lambda conn, run_id, year: [{'id': 0, 'name': names().name(0, year), 'x': 2, 'y': 2}])
    result = saved_life(workshop, 'sample', year=7)
    assert result['requested_year'] == 7 and result['recorded_year'] == 6 and result['latest_year'] == 10
    assert result['years'] == [0, 6]
    assert result['map']['life']['settlements'][0]['households'][0]['event']['citation'] == {'run_id': 7, 'event_id': 9}
    assert calls[0][0] == 'set transaction isolation level repeatable read, read only'
    assert all(sql.startswith(('set ', 'select ')) for sql, _ in calls)


def test_real_initial_model_payload_adapts_without_ecology_or_cultural_models():
    from dataclasses import replace
    from mores import life, place_names
    from mores.engine import Simulation
    from .conftest import tiny_config
    cfg = tiny_config(2)
    sim = Simulation(replace(cfg, life=replace(cfg.life, enabled=True)))
    payload = life.payload(sim)
    before = deepcopy(payload)
    projected = project_life(payload, [], place_names.for_sim(sim), None, 0)
    assert projected['enabled'] and projected['year'] == 0
    assert projected['settlements'][0]['households']
    assert projected['settlements'][0]['leader']['label']
    assert all(record['event'] is None for place in projected['settlements'] for record in place.get('households', []))
    assert payload == before
