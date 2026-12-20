"""Recorded names and historical renames reach saved event readers."""
from psycopg.types.json import Jsonb

from mores.workshop_ecology import event_why
from mores.workshop_history import history_summary
from .test_history import conn, DSN, pytestmark
from .test_workshop_ecology_database import kept_world


def test_saved_trade_and_why_use_event_year_names_without_changing_facts(conn, tmp_path):
    workshop, job, run_id = kept_world(tmp_path, conn)
    for subject, name in [('settlement:0', 'Ashcombe'), ('settlement:1', 'Merewick'),
                           ('settlement:0@3', 'New Ashcombe'), ('settlement:0@5', 'Future Ashcombe')]:
        conn.execute("insert into flavor_text(run_id,kind,subject,text,model,prompt_sha) values(%s,'settlement_name',%s,%s,'fixture','fixture')", (run_id, subject, name))
    ident = conn.execute("""insert into narrative_event(run_id,year,type,settlement_id,other_id,trigger,participants,magnitude,detail)
        values(%s,4,'food_trade',0,1,'subsistence','{}',1,%s) returning id""",
        (run_id, Jsonb({'key': 'subsistence:4:0:food_trade', 'delivered': 3.}))).fetchone()[0]
    conn.commit()
    before = conn.execute('select * from narrative_event where id=%s', (ident,)).fetchone()
    why = event_why(workshop, job, ident, dsn=DSN)
    assert why['event']['text'] == 'Year 4: Food was traded between New Ashcombe and Merewick.'
    assert why['event']['settlement_name'] == 'New Ashcombe'
    assert {place['name'] for place in why['places']} == {'New Ashcombe', 'Merewick'}
    result = history_summary(workshop.root, job, dsn=DSN)
    event = next(event for event in result['events'] if event['event_id'] == ident)
    assert event['text'] == why['event']['text']
    assert event['settlement'] == 0 and event['other'] == 1
    assert conn.execute('select * from narrative_event where id=%s', (ident,)).fetchone() == before


def test_why_checks_source_uniqueness_before_limiting_the_read(conn, tmp_path):
    workshop, job, run_id = kept_world(tmp_path, conn)
    for key in ['source', *(['noise'] * 70), 'source']:
        conn.execute("""insert into narrative_event(run_id,year,type,settlement_id,trigger,participants,magnitude,detail)
            values(%s,2,'food_shortage',0,'subsistence','{}',1,%s)""", (run_id, Jsonb({'key': key})))
    ident = conn.execute("""insert into narrative_event(run_id,year,type,settlement_id,trigger,participants,magnitude,detail)
        values(%s,4,'food_trade',0,'subsistence','{}',1,%s) returning id""", (run_id, Jsonb({
        'links': [{'source_key': key, 'relationship': 'contributed_to'} for key in ('source', 'noise')]}))).fetchone()[0]
    conn.commit()
    result = event_why(workshop, job, ident, dsn=DSN)
    assert result['links'] == []
    assert any('uniquely' in note for note in result['evidence_notes'])
