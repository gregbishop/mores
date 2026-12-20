"""Saved community projections name facts without inventing historical evidence."""
from copy import deepcopy
from dataclasses import replace
import json
import pytest

from mores import state
from mores.engine import Simulation
from mores.place_names import PlaceNames
from mores.worldui import Workshop, _config_text
from mores.workshop_community import saved_community, project_sources
from .test_workshop_history import completed_job


def event(ident, year, kind, key, sid=0, *, run_id=7, detail=None):
    return {'event_id': ident, 'run_id': run_id, 'year': year, 'type': kind,
            'settlement': sid, 'other': None, 'dimension': None, 'from_value': None,
            'to_value': None, 'trigger': 'community', 'participants': [], 'magnitude': 1.,
            'detail': {'key': key, **(detail or {})}}


def memory_payload():
    return {'enabled': True, 'year': 10, 'settlements': [{'id': sid, 'year': 10,
        'memories': [{'id': f'account:{sid}:fact', 'holder': sid, 'source_key': 'fact',
                     'event_key': f'account-{sid}', 'source_year': 2, 'recorded_year': 3,
                     'claim': {'epistemic_status': 'belief', 'text': f'Settlement {sid} remembers.'}}],
        'economy': {}} for sid in (0, 1)], 'sites': []}


def test_unkept_community_is_available_without_ecology_only_at_its_saved_year(tmp_path):
    ident, old, _ = completed_job(tmp_path)
    workshop = Workshop(tmp_path, old.cfg)
    assert not saved_community(workshop, ident)['available']
    cfg = replace(old.cfg, community=replace(old.cfg.community, enabled=True),
                  ecology=replace(old.cfg.ecology, enabled=False))
    sim = Simulation(cfg); sim.run(4)
    directory = tmp_path / 'worlds/workshop-runs' / ident
    (directory / 'config.toml').write_text(_config_text(cfg))
    path = directory / 'snapshot.json'
    path.write_text(json.dumps(state.snapshot(sim)))
    before = path.read_bytes()
    result = saved_community(workshop, ident, year=4)
    assert result['available'] and result['recorded_year'] == 4
    assert result['map']['community']['source'] == 'recorded'
    assert result['map']['community']['enabled']
    assert 'ecology' not in result['map']
    assert all(place['name'] and place['year'] == 4 for place in result['map']['settlements'])
    assert not saved_community(workshop, ident, year=3)['available']
    assert not saved_community(workshop, ident, year=5)['available']
    assert path.read_bytes() == before


def test_community_route_requires_a_trusted_host_and_bounded_year(tmp_path):
    from fastapi import APIRouter, FastAPI
    from fastapi.testclient import TestClient
    from mores.workshop_community import install_routes
    ident, sim, _ = completed_job(tmp_path)
    router = APIRouter(prefix='/api/workshop')
    install_routes(router, Workshop(tmp_path, sim.cfg))
    app = FastAPI(); app.include_router(router)
    with TestClient(app) as client:
        path = f'/api/workshop/jobs/{ident}/community'
        assert client.get(path, headers={'Host': 'outside.example'}).status_code == 403
        assert client.get(path + '?year=-1').status_code == 422
        assert client.get(path + '?year=100001').status_code == 422
        assert client.get('/api/workshop/jobs/missing/community').status_code == 404
        assert client.get(path).json()['available'] is False


@pytest.mark.parametrize('account_kind', ['memory_formed', 'memory_carried', 'memory_retold'])
def test_competing_accounts_resolve_one_earlier_same_run_fact_without_future_names(account_kind):
    payload = memory_payload(); before = deepcopy(payload)
    rows = [event(1, 2, 'food_shortage', 'fact')]
    for sid in (0, 1):
        rows.append(event(2 + sid, 3, account_kind, f'account-{sid}', sid,
            detail={'account_id': f'account:{sid}:fact', 'references': [{'source_key': 'fact'}]}))
    rows += [event(8, 2, 'food_shortage', 'fact', run_id=8), event(9, 11, 'food_shortage', 'fact')]
    names = PlaceNames(1, {0: [(0, '<Old & Name>'), (11, 'Future')], 1: [(0, 'Other')]})
    result = project_sources(payload, rows, names, 7, 10)
    memories = [row['memories'][0] for row in result['settlements']]
    assert memories[0]['source_event'] == memories[1]['source_event']
    assert memories[0]['source_event']['citation'] == {'run_id': 7, 'event_id': 1}
    assert memories[0]['account_event']['event_id'] == 2
    assert memories[0]['holder_name'] == '<Old & Name>'
    assert 'Future' not in json.dumps(result)
    assert '<Old & Name>' in memories[0]['source_event']['text']
    assert payload == before


def test_decision_selection_festival_and_site_links_require_exact_records():
    vote = {'year': 3, 'winner': 'irrigation'}
    payload = {'enabled': True, 'year': 10, 'settlements': [{'id': 0,
        'last_festival': {'year': 4, 'event_key': 'festival'},
        'economy': {'faction_decision': vote, 'breeding': {'last_selection_key': 'selection'}}}],
        'sites': [{'id': 5, 'former_settlement': 1, 'current_settlement': 0,
                   'occupants': [1, 0], 'abandonment_key': 'abandoned'}]}
    rows = [event(1, 3, 'faction_decision', 'decision', detail={'vote': vote}),
            event(2, 4, 'ritual_held', 'festival'), event(3, 5, 'breeding_selected', 'selection'),
            event(4, 6, 'settlement_abandoned', 'abandoned', 1),
            event(5, 7, 'settlement_resettled', 'returned', detail={'site_id': 5})]
    result = project_sources(payload, rows, PlaceNames(1), 7, 10)
    place, site = result['settlements'][0], result['sites'][0]
    assert place['last_festival']['event']['event_id'] == 2
    assert place['economy']['faction_decision']['event']['event_id'] == 1
    assert place['economy']['breeding']['selection_event']['event_id'] == 3
    assert site['abandonment_event']['event_id'] == 4
    assert site['return_event']['event_id'] == 5


def test_ambiguous_or_later_facts_get_no_false_source_link():
    payload = memory_payload()
    accounts = [event(2, 3, 'memory_formed', 'account-0', detail={
        'account_id': 'account:0:fact', 'references': [{'source_key': 'fact'}]})]
    for facts in ([event(3, 3, 'food_shortage', 'fact')],
                  [event(1, 2, 'food_shortage', 'fact'), event(3, 2, 'food_shortage', 'fact')]):
        result = project_sources(payload, accounts + facts, PlaceNames(1), 7, 10)
        assert 'source_event' not in result['settlements'][0]['memories'][0]
        assert result['settlements'][0]['memories'][0]['account_event']['event_id'] == 2
