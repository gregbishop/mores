"""Goal events and exact source links survive PostgreSQL and the named reader."""
import json

from mores import life, render
from mores.place_names import PlaceNames
from mores.workshop_life import _recorded_sources
from .test_render import conn, named_world, pytestmark
from .test_homecoming_readers import history


def test_persisted_goal_reads_its_actual_decisions_and_outcome(conn, tmp_path):
    run_id = named_world(conn)
    sim, party, events = history()
    ids = {}
    for event in events:
        ident = conn.execute('''insert into narrative_event
            (run_id,year,type,settlement_id,other_id,trigger,participants,detail)
            values(%s,%s,%s,%s,%s,'life',%s,%s) returning id''',
            (run_id,event['year'],event['type'],event['settlement'],
             event.get('other'),event.get('participants',[]),json.dumps(event['detail']))).fetchone()[0]
        ids[event['detail']['key']] = ident
    payload = life.payload(sim)
    conn.execute('insert into life_snapshot values(%s,%s,%s)', (run_id,sim.year,json.dumps(payload)))
    conn.commit()
    stored = conn.execute('select detail from life_snapshot where run_id=%s and year=%s',
                          (run_id,sim.year)).fetchone()[0]
    names = PlaceNames(7, people={int(party[0]): 'Mira'})
    projected = _recorded_sources(conn, run_id, stored, sim.year, names)
    item = projected['settlements'][0]['homecoming'][0]
    assert item['status'] == 'Members returned home'
    assert [step['choice'] for step in item['connections']] == ['wait', 'return']
    assert {step['event']['event_id'] for step in item['connections']} <= set(ids.values())
    assert all(step['event']['citation']['run_id'] == run_id for step in item['connections'])
    render.render_settlements(conn, run_id, tmp_path)
    page = (tmp_path/'settlement-0.md').read_text()
    assert 'Trying to get home' in page and f"{len(party)} returned" in page
    for step in item['connections']:
        assert f"#^event-{step['event']['event_id']}" in page
