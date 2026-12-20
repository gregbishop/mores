from mores import oracle
from .test_flavor import conn, pytestmark, bare_run, put_settlement


def test_invented_dimension_filter_cannot_hide_the_recorded_history(conn):
    run = bare_run(conn)
    put_settlement(conn, run, 0)
    conn.execute("""insert into narrative_event(run_id,year,type,trigger,settlement_id,participants,detail)
        values(%s,10,'disease_deaths','disease',0,array[0],'{"deaths":2}')""", (run,))
    conn.commit()
    request = {'queries': ['oracle-events'], 'settlement': 0,
               'year_from': 10, 'year_to': 10, 'dimension': 'change'}
    evidence = oracle.gather(conn, run, request)
    assert len(evidence) == 1
    assert evidence[0]['type'] == 'disease_deaths'
    assert request['dimension'] is None


def test_alliance_evidence_identifies_people_instead_of_presenting_ids_as_counts(conn):
    run = bare_run(conn)
    put_settlement(conn, run, 0)
    conn.execute("""insert into narrative_event(run_id,year,type,trigger,settlement_id,other_id,participants,magnitude,detail)
        values(%s,10,'marriage_alliance','marriage',0,1,array[0,1],50,
        '{"moved":4687172,"spouses":[4683923,4687172],"until":60}')""", (run,))
    conn.commit()
    request = {'queries': ['oracle-events'], 'settlement': 0,
               'year_from': 10, 'year_to': 10, 'dimension': None}
    event = oracle.gather(conn, run, request)[0]
    assert event['detail']['moving_spouse_agent_id'] == 4687172
    assert event['detail']['alliance_expiry_year'] == 60
    assert 'moved' not in event['detail'] and 'magnitude' not in event
    assert 'alliance by marriage' in event['canonical_summary']
