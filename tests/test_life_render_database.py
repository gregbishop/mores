"""The real renderer reads the latest owned life census and recorded event IDs."""
import json

from mores import render
from .test_render import conn, named_world, pytestmark
from .test_life_render import census


def test_markdown_shows_actual_latest_lives_and_exact_citations_without_sampled_leaders(conn,tmp_path):
    run_id=named_world(conn)
    value=census()
    sources={}
    for year,kind,detail in [
        (8,'leader_chosen',{'person':42,'eligible':12}),
        (9,'household_hunger',{'agents':[42,43],'nutrition':.4,'deficit_years':5}),
        (9,'debt_overdue',{'creditor':1,'debtor':0,'balance':4.}),
        (10,'project_progressed',{'kind':'granary','stages':2.,'total_stages':6}),
        (7,'occupation_observed',{'occupier':1,'since':None,'observed_year':7}),
    ]:
        key=f'life:{year}:0:{kind}:{1 if kind=="household_hunger" else 0}'
        ident=conn.execute('''insert into narrative_event(run_id,year,type,settlement_id,other_id,
            trigger,participants,detail) values(%s,%s,%s,0,1,'life',array[0,1],%s) returning id''',
            (run_id,year,kind,json.dumps({**detail,'key':key,'model':'life-v1'}))).fetchone()[0]
        sources[kind]=ident
    conn.execute("insert into flavor_text(run_id,kind,subject,text,model,prompt_sha) values(%s,'figure_name','figure:42','Mira','fake','')",(run_id,))
    # A sampled named principal is not evidence that they led a starving household.
    conn.execute('''insert into narrative_principal(run_id,event_id,settlement_id,agent_id,rank,standing,age)
        values(%s,%s,0,7,1,1.,40)''',(run_id,sources['household_hunger']))
    conn.execute('insert into life_snapshot values(%s,10,%s)',(run_id,json.dumps({'enabled':True,'model':'life-v1','year':10,'settlements':[value]})))
    old=census();old['governance']['leader']=7
    conn.execute('insert into life_snapshot values(%s,5,%s)',(run_id,json.dumps({'settlements':[old]})))
    conn.execute('insert into life_snapshot values(%s,501,%s)',(run_id,json.dumps({'settlements':[{'id':0,'population':999999}]})))
    conn.commit()
    render.render_settlements(conn,run_id,tmp_path)
    page=(tmp_path/'settlement-0.md').read_text()
    assert 'Census year 10' in page and 'Leader: Mira' in page
    assert '4 hungry' in page and '2 displaced' in page
    assert '4 person-years' in page and 'Vekala' in page
    assert f'#^event-{sources["leader_chosen"]}' in page
    assert f'run {run_id}, event {sources["leader_chosen"]}' in page
    assert f'^event-{sources["household_hunger"]}' in page
    hunger=next(line for line in page.splitlines() if 'entered sustained hunger' in line)
    assert 'led by' not in hunger and 'Tharek' not in hunger
    assert '999999' not in page


def test_child_markdown_uses_ancestor_census_only_through_its_saved_fork(conn,tmp_path):
    parent=named_world(conn)
    value=census()
    conn.execute('insert into life_snapshot values(%s,500,%s)',(parent,json.dumps({'settlements':[value]})))
    child=conn.execute("""insert into run(label,seed,trait_fingerprint,trait_schema,config,
        parent_run_id,start_year,last_year) values('child',1,'f','[]','{}',%s,500,502) returning id""",(parent,)).fetchone()[0]
    conn.execute('insert into life_snapshot values(%s,501,%s)',(parent,json.dumps({'settlements':[{'id':0,'population':999999}]})))
    conn.commit()
    render.render_settlements(conn,child,tmp_path)
    page=(tmp_path/'settlement-0.md').read_text()
    assert 'Census year 500' in page and '999999' not in page
