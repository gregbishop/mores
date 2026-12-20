import base64
import hashlib
import json
from pathlib import Path
import pytest

from mores import imagery, render
from .test_history import conn, DSN, pytestmark, logged_config, log_a_run

PNG=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aX1kAAAAASUVORK5CYII=')


class FakeComfy:
    def __init__(self):self.calls=[]
    def generate(self,graph,state_path):
        self.calls.append(graph);return PNG


def test_generation_reuses_cache_and_the_wiki_copies_verified_images(conn,tmp_path):
    run_id,sim=log_a_run(conn,logged_config(3,3,3),years=10)
    roots=conn.execute('select id from settlement where run_id=%s and parent_id is null',(run_id,)).fetchall()
    for (root,) in roots:
        conn.execute("insert into flavor_text(run_id,kind,subject,text,detail,settlement_id,model,prompt_sha) values(%s,'material_profile',%s,'woven cloth',%s,%s,'fake','fixture')",(run_id,f'material:{root}',json.dumps({'dress':'woven blue sleeves','dwelling_interior':'reed walls'}),root))
    conn.commit()
    client=FakeComfy();entries=imagery.generate(conn,run_id,tmp_path/'assets',client=client,on_progress=lambda _:None)
    assert len(entries)==len(roots)*3==len(client.calls)
    assert all(e['sha256']==hashlib.sha256(PNG).hexdigest() for e in entries)
    imagery.generate(conn,run_id,tmp_path/'assets',client=client,on_progress=lambda _:None)
    assert len(client.calls)==len(entries)
    target=tmp_path/'wiki'
    render.render_world(conn,run_id,target)
    assert len(list((target/'assets').glob('*.png')))==len(entries)
    assert 'culture-images' in (target/'index.md').read_text()
    assert '![[assets/line-' in (target/'lines/line-0.md').read_text()
    manifest=json.loads((target/'manifest.json').read_text())
    assert any(p.startswith('assets/') for p in manifest['files'])


def test_saved_graph_model_and_prompt_are_the_cached_provenance(conn,tmp_path):
    run_id,_=log_a_run(conn,logged_config(3,3),years=2)
    conn.execute("insert into flavor_text(run_id,kind,subject,text,detail,settlement_id,model,prompt_sha) values(%s,'material_profile','material:0','woven cloth','{}',0,'fake','test')",(run_id,));conn.commit()
    imagery.generate(conn,run_id,tmp_path/'assets',line=0,on_progress=lambda _:None)
    path=tmp_path/'assets/line-0-dress.json';graph=json.loads(path.read_text())
    graph['nodes'][0]['widgets_values'][0]='an-installed-alternative.safetensors'
    graph['nodes'][1]['widgets_values'][0]='Edited recorded dress prompt'
    path.write_text(json.dumps(graph))
    entries=imagery.generate(conn,run_id,tmp_path/'assets',line=0,client=FakeComfy(),on_progress=lambda _:None)
    dress=next(e for e in entries if e['kind']=='dress')
    assert dress['model']=='an-installed-alternative.safetensors'
    assert dress['prompt']=='Edited recorded dress prompt'


def test_late_parent_gallery_can_be_inherited_without_regeneration_or_overwriting_child_work(conn,tmp_path):
    from mores import continuation
    parent,_=log_a_run(conn,logged_config(3,3),years=10)
    conn.execute('update run set keep=true where id=%s',(parent,));conn.commit()
    child=continuation.continue_run(DSN,parent,years=1)
    roots=[row[0] for row in conn.execute('select id from settlement where run_id=%s and parent_id is null',(parent,)).fetchall()]
    for root in roots:
        detail=json.dumps({'dress':'woven cloth','portrait_year':5,'interpretation':True})
        conn.execute("insert into flavor_text(run_id,kind,subject,text,detail,settlement_id,model,prompt_sha) values(%s,'material_profile',%s,'woven cloth',%s,%s,'fake','fixture')",(parent,f'material:{root}',detail,root))
    conn.commit()
    client=FakeComfy()
    imagery.generate(conn,parent,tmp_path/'parent',client=client,on_progress=lambda _:None)
    conn.execute("insert into flavor_text(run_id,kind,subject,text,detail,model,prompt_sha) values(%s,'material_profile','material:0','authored drift','{}','fixture','fixture')",(child,));conn.commit()
    with pytest.raises(imagery.ImageError,match='differs'):
        imagery.inherit_parent(conn,child)
    assert conn.execute("select count(*) from flavor_text where run_id=%s and kind='image'",(child,)).fetchone()[0]==0
    conn.execute("delete from flavor_text where run_id=%s and kind='material_profile' and subject='material:0'",(child,));conn.commit()
    assert imagery.inherit_parent(conn,child)==len(roots)*4
    assert imagery.inherit_parent(conn,child)==0
    entries=imagery.generate(conn,child,tmp_path/'child',client=client,on_progress=lambda _:None)
    assert len(entries)==len(roots)*3 and len(client.calls)==len(entries)
    assert {e['source_run_id'] for e in entries}=={parent}
    assert all(e['material_profile_sha'] for e in entries)
    conn.execute("update flavor_text set detail=jsonb_set(detail,'{portrait_year}','11') where run_id=%s and kind='material_profile'",(parent,));conn.commit()
    with pytest.raises(imagery.ImageError,match='branch'):
        imagery.inherit_parent(conn,child)
