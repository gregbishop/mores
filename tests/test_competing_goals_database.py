"""JSON evidence must survive the actual database and native export boundary."""
import json

from mores import life, render
from mores.place_names import PlaceNames
from mores.workshop_life import _recorded_sources
from .test_render import conn, named_world, pytestmark
from .test_competing_goals_readers import history


def test_saved_comparison_retains_its_exact_source_and_markdown(conn, tmp_path):
    run_id = named_world(conn)
    sim, _, events = history()
    for event in events:
        conn.execute('''insert into narrative_event
            (run_id,year,type,settlement_id,other_id,trigger,participants,detail)
            values(%s,%s,%s,%s,%s,'life',%s,%s)''',
            (run_id,event['year'],event['type'],event['settlement'],event.get('other'),[],json.dumps(event['detail'])))
    conn.execute('insert into life_snapshot values(%s,%s,%s)', (run_id,sim.year,json.dumps(life.payload(sim))))
    conn.commit()
    stored = conn.execute('select detail from life_snapshot where run_id=%s and year=%s', (run_id,sim.year)).fetchone()[0]
    projected = _recorded_sources(conn, run_id, stored, sim.year, PlaceNames(7))
    step = projected['settlements'][0]['homecoming'][0]['connections'][0]
    assert step['event']['citation']['run_id'] == run_id
    assert any('postponed' in line for line in step['notes'])
    assert any('Food changed the preference' in line for line in step['notes'])
    render.render_settlements(conn, run_id, tmp_path)
    page = (tmp_path/'settlement-0.md').read_text()
    assert 'Return home:' in page and 'Remain here:' in page and 'not a harvest forecast' in page
    assert f"#^event-{step['event']['event_id']}" in page
    assert 'Food changed the preference toward remaining here' in page
    # Reader-derived explanations must not rewrite the canonical comparison.
    assert conn.execute('select detail from life_snapshot where run_id=%s and year=%s',
                        (run_id,sim.year)).fetchone()[0] == stored
