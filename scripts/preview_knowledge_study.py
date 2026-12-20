"""Temporary, read-only browser preview of an unpublished knowledge study.

Serves only the existing web assets and this study's named census/evidence.
This is a development preview, not the live Workshop or a database-backed world.
"""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlparse

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from mores import causality, checkpoint, life
from mores.place_names import PlaceNames
from mores.workshop_life import project_life


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--study',type=Path,required=True)
    parser.add_argument('--port',type=int,default=0)
    args=parser.parse_args();root=Path(__file__).resolve().parents[1]
    sim,_,_=checkpoint.loads((args.study/'checkpoint.mores').read_bytes())
    events=[{**json.loads(line),'run_id':0,'event_id':i+1} for i,line in enumerate((args.study/'narrative.jsonl').read_text().splitlines())]
    names=PlaceNames(sim.cfg.run.seed)
    projected=project_life(life.payload(sim),events,names,0,sim.year)
    projected['features']={key:key=='knowledge' for key in projected['features']}
    by_id={e['event_id']:e for e in events}
    template=(root/'web/world.html').read_text()
    dialogs='\n'.join(re.findall(r'<dialog id="(?:life|why)-dialog".*?</dialog>',template,re.S))
    dialogs=dialogs.replace('FOLLOW THE RECORDED EVIDENCE','UNPUBLISHED PREVIEW — NOT LIVE MORES').replace('LIVES IN A SHARED WORLD','UNPUBLISHED PREVIEW — NOT LIVE MORES').replace('People &amp; obligations','Knowledge reader preview')
    html='''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Unpublished knowledge preview · Mores</title><link rel="stylesheet" href="/web/world.css">
<body><main style="padding:2rem"><h1>Unpublished preview — not live Mores</h1><p>A read-only view of local simulation evidence. No saved world is changed.</p>
<button id="reopen">Open knowledge reader</button></main>'''+dialogs+r'''
<script type="module">
import {LifeUI} from '/web/life-ui.js';import {WhyUI} from '/web/why-ui.js';
const data=await (await fetch('/census')).json();
const why=new WhyUI(async path=>{const id=path.match(/events\/(\d+)\/why/)[1];const response=await fetch('/why/'+id);if(!response.ok)throw Error('Missing preview source');return response.json();});
why.configure({explanations:true});
const ui=new LifeUI(async()=>{throw Error('This preview shows one frozen census.');},{whyButton:(job,event)=>why.button(job,event)});
ui.life=data;ui.map={life:data};ui.year=data.year;ui.places=data.settlements;ui.job='unpublished-preview';
const places=document.getElementById('life-settlement');
for(const p of ui.places){const option=document.createElement('option');option.value=p.id;option.textContent=p.name;places.append(option);}
const target=ui.places.find(p=>p.knowledge?.some(person=>person.connections.some(c=>c.status==='Unverified report')))||ui.places.find(p=>p.knowledge?.length);
if(!target)throw Error('No knowledge in this census');places.value=target.id;
const yearOption=document.createElement('option');yearOption.value=data.year;yearOption.textContent='Year '+data.year;document.getElementById('life-year').append(yearOption);document.getElementById('life-year').disabled=true;
document.getElementById('life-content').hidden=false;
document.getElementById('life-caption').textContent='UNPUBLISHED PREVIEW — frozen year '+data.year;
document.getElementById('life-message').textContent='Read-only preview. Beliefs and canonical facts are separate; the live Workshop has not been updated.';
ui.settlement();
const select=document.querySelector('[aria-label="Person whose knowledge to show"]');
const person=target.knowledge.find(p=>p.connections.some(c=>c.notes.some(n=>n.includes('wrong person'))))||target.knowledge[0];
select.value=person.id;select.dispatchEvent(new Event('change'));
document.querySelectorAll('[data-close]').forEach(b=>b.onclick=()=>document.getElementById(b.dataset.close).close());
document.getElementById('reopen').onclick=()=>document.getElementById('life-dialog').showModal();
document.getElementById('life-dialog').showModal();window.previewReady=true;
</script></body></html>'''
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path=urlparse(self.path).path
            if path=='/':body=html.encode();kind='text/html'
            elif path=='/census':body=json.dumps(projected).encode();kind='application/json'
            elif re.fullmatch(r'/why/\d+',path):
                event=by_id.get(int(path.rsplit('/',1)[1]))
                if event is None:self.send_error(404);return
                detail=names.project(causality.explain(event,linked_events=events),event['year'])
                detail['evidence_notes'].append('Unpublished preview: Run 0 and event references identify this local study only, not a kept database world.')
                body=json.dumps(detail).encode();kind='application/json'
            elif path.startswith('/web/'):
                file=(root/path.lstrip('/')).resolve()
                if not file.is_relative_to(root/'web') or file.suffix not in {'.js','.css','.svg'} or not file.is_file():self.send_error(404);return
                body=file.read_bytes();kind={'.js':'text/javascript','.css':'text/css','.svg':'image/svg+xml'}[file.suffix]
            else:self.send_error(404);return
            self.send_response(200);self.send_header('Content-Type',kind+'; charset=utf-8');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
        def log_message(self,*args):pass
    server=ThreadingHTTPServer(('127.0.0.1',args.port),Handler)
    print(json.dumps({'preview':True,'year':sim.year,'port':server.server_address[1]}),flush=True)
    try:server.serve_forever()
    finally:server.server_close()


if __name__=='__main__':main()
