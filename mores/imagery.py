"""Local culture illustrations: saved ComfyUI graphs, immutable assets and cache.

Only the CLI wires the generator. The wiki copies verified existing assets with
no model request. Images interpret recorded material profiles; they are not new
canonical facts about the simulation.
"""
import hashlib
import json
import os
from pathlib import Path
import time


class ImageError(ValueError):
    pass


KINDS={
 'dress':('dress','textiles','adornment','hair'),
 'mark':('textiles','adornment'),
 'dwelling':('dwelling_interior','tools','vessels','textiles'),
}
SUBJECTS={
 'dress':'One adult figure, full length from head to bare feet, wearing the everyday clothing described below, neutral stance. Hand-painted material-culture reference illustration, muted natural colours.',
 'mark':'One rectangular soft woven CLOTH BANNER hanging vertically from a plain wooden rod. Visible fabric folds, loose weave, frayed lower edge. ONE SIMPLE painted abstract emblem inspired by the adornment below. Front view, hand-painted textile reference illustration, neutral background. This emblem is an artistic interpretation.',
 'dwelling':'A domestic room showing the walls, floor and household objects described below. Hand-painted architectural material-culture reference illustration, muted natural colours.',
}


def digest(data): return hashlib.sha256(data).hexdigest()


def verify_asset(detail):
    path=Path(detail['path'])
    if path.is_symlink() or not path.is_file(): raise ImageError('cached culture image is missing or is a symlink')
    if digest(path.read_bytes())!=detail['sha256']: raise ImageError('cached culture image changed; restore it before rendering')
    return path


def inherit_parent(conn, run_id):
    """Explicitly adopt a parent's completed historical gallery, filling gaps only."""
    from .continuation import prepare_reads
    with conn.transaction():
        run = conn.execute('select parent_run_id,start_year from public.run where id=%s', (run_id,)).fetchone()
        if run is None or run[0] is None:
            raise ImageError('gallery inheritance requires a continued run')
        parent, boundary = run
        prepare_reads(conn, parent)
        roots = [r[0] for r in conn.execute('select id from settlement where run_id=%s and parent_id is null order by id', (parent,)).fetchall()]
        wanted = [('material_profile', f'material:{root}') for root in roots]
        wanted += [('image', f'culture-image:{root}:{kind}') for root in roots for kind in KINDS]
        rows = conn.execute('''select kind,subject,text,detail,settlement_id,model,prompt_sha,generated_at
            from public.flavor_text where run_id=%s and kind in ('material_profile','image')''', (parent,)).fetchall()
        source = {(r[0], r[1]): r for r in rows}
        if not roots or any(key not in source for key in wanted):
            raise ImageError('the parent gallery is incomplete; finish its profiles and images first')
        for root in roots:
            material = source['material_profile', f'material:{root}'][3]
            year = material.get('portrait_year')
            if type(year) is not int or not 0 <= year <= boundary:
                raise ImageError('parent material profile has no verified date before the branch')
            material_sha = digest(json.dumps(material, sort_keys=True).encode())
            for kind in KINDS:
                detail = source['image', f'culture-image:{root}:{kind}'][3]
                if detail.get('material_profile_sha') != material_sha:
                    raise ImageError('parent image differs from its recorded material profile')
                verify_asset(detail)
        existing = {(r[0], r[1]): r for r in conn.execute('''select kind,subject,text,detail,
            settlement_id,model,prompt_sha,generated_at from public.flavor_text
            where run_id=%s and kind in ('material_profile','image')''', (run_id,)).fetchall()}
        for key in wanted:
            if key in existing and existing[key][:-1] != source[key][:-1]:
                raise ImageError('child culture cache differs from its parent; existing work retained')
        made = 0
        for key in wanted:
            if key in existing:
                continue
            row = source[key]
            added = conn.execute('''insert into public.flavor_text
                (run_id,kind,subject,text,detail,settlement_id,model,prompt_sha,generated_at)
                values(%s,%s,%s,%s,%s,%s,%s,%s,%s) on conflict do nothing returning subject''',
                (run_id, *row[:3], json.dumps(row[3]), *row[4:])).fetchone()
            saved = conn.execute('''select kind,subject,text,detail,settlement_id,model,prompt_sha
                from public.flavor_text where run_id=%s and kind=%s and subject=%s''', (run_id, *key)).fetchone()
            if saved != row[:-1]:
                raise ImageError('child culture cache differs from its parent; existing work retained')
            made += added is not None
    conn.commit()
    return made


def workflow(text,seed,prefix,model):
    nodes=[];links=[]
    def node(kind,pos,widgets,names,outputs,inputs=(),title=None):
        nid=len(nodes)+1
        n={'id':nid,'type':kind,'pos':list(pos),'size':[330,220],'flags':{},'order':nid-1,'mode':0,
           'inputs':[{'name':k,'type':t,'link':None} for k,t in inputs],
           'outputs':[{'name':t,'type':t,'links':[]} for t in outputs],
           'properties':{'Node name for S&R':kind,'mores_widgets':list(names)},'widgets_values':widgets}
        if title: n['title']=title
        nodes.append(n);return n
    def link(a,slot,b,name,typ):
        lid=len(links)+1;target=next(i for i,x in enumerate(b['inputs']) if x['name']==name)
        a['outputs'][slot]['links'].append(lid);b['inputs'][target]['link']=lid
        links.append([lid,a['id'],slot,b['id'],target,typ])
    m=node('CheckpointLoaderSimple',(0,0),[model],['ckpt_name'],['MODEL','CLIP','VAE'])
    p=node('CLIPTextEncode',(380,0),[text],['text'],['CONDITIONING'],[('clip','CLIP')],title='Culture description')
    n=node('CLIPTextEncode',(380,270),['letters, text, watermark, modern logos, collage, blurred, malformed hands'],['text'],['CONDITIONING'],[('clip','CLIP')])
    l=node('EmptyLatentImage',(0,300),[768,768,1],['width','height','batch_size'],['LATENT'])
    k=node('KSampler',(760,0),[seed,'fixed',24,6.0,'dpmpp_2m','karras',1.0],['seed','control_after_generate','steps','cfg','sampler_name','scheduler','denoise'],['LATENT'],[('model','MODEL'),('positive','CONDITIONING'),('negative','CONDITIONING'),('latent_image','LATENT')])
    d=node('VAEDecode',(1130,0),[],[],['IMAGE'],[('samples','LATENT'),('vae','VAE')])
    s=node('SaveImage',(1470,0),[prefix],['filename_prefix'],[],[('images','IMAGE')])
    link(m,1,p,'clip','CLIP');link(m,1,n,'clip','CLIP');link(m,0,k,'model','MODEL')
    link(p,0,k,'positive','CONDITIONING');link(n,0,k,'negative','CONDITIONING');link(l,0,k,'latent_image','LATENT')
    link(k,0,d,'samples','LATENT');link(m,2,d,'vae','VAE');link(d,0,s,'images','IMAGE')
    return {'last_node_id':len(nodes),'last_link_id':len(links),'nodes':nodes,'links':links,'groups':[],
            'config':{},'extra':{'mores':'Edit the Culture description, seed, sampler or model. The saved graph is the generation source.'},'version':0.4}


def to_prompt(graph):
    links={l[0]:l for l in graph['links']};out={}
    for n in graph['nodes']:
        if n['type'] in {'Note','MarkdownNote'}:continue
        if n.get('mode',0)!=0:raise ImageError('culture workflow nodes must be enabled')
        names=n.get('properties',{}).get('mores_widgets',[])
        values=n.get('widgets_values',[])
        if len(names)!=len(values):raise ImageError('workflow widget mapping does not match values')
        inputs={k:v for k,v in zip(names,values) if k!='control_after_generate'}
        for slot in n.get('inputs',[]):
            if slot.get('link') is not None:
                l=links[slot['link']];inputs[slot['name']]=[str(l[1]),l[2]]
        out[str(n['id'])]={'class_type':n['type'],'inputs':inputs}
    return out


class Comfy:
    def __init__(self,endpoint):
        from .oracle import validate_local_endpoint
        import httpx
        validate_local_endpoint(endpoint)
        self.client=httpx.Client(base_url=endpoint.rstrip('/'),timeout=30,follow_redirects=False,trust_env=False)
    def get(self,path):
        response=self.client.get(path);response.raise_for_status();return response.json()
    def generate(self,graph,state_path,timeout=900):
        state=json.loads(state_path.read_text()) if state_path.exists() else {}
        prompt=to_prompt(graph);sha=digest(json.dumps(graph,sort_keys=True).encode())
        if state and state.get('workflow_sha')!=sha:raise ImageError('queued workflow changed; keep the recorded job intact')
        if not state.get('prompt_id'):
            info=self.get('/object_info')
            for n in prompt.values():
                if n['class_type'] not in info:raise ImageError('ComfyUI lacks a required node: '+n['class_type'])
            model=next(n['inputs']['ckpt_name'] for n in prompt.values() if n['class_type']=='CheckpointLoaderSimple')
            if model not in info['CheckpointLoaderSimple']['input']['required']['ckpt_name'][0]:raise ImageError('the selected image model is not installed; no weights were fetched')
            queue=self.get('/queue')
            if queue.get('queue_running') or queue.get('queue_pending'):raise ImageError('ComfyUI is busy; retry this saved job after the existing work finishes')
            r=self.client.post('/prompt',json={'prompt':prompt,'extra_data':{'extra_pnginfo':{'workflow':graph}}});r.raise_for_status()
            state={'prompt_id':r.json()['prompt_id'],'workflow_sha':sha}
            state_path.write_text(json.dumps(state,indent=2))
        started=time.monotonic()
        while time.monotonic()-started<timeout:
            item=self.get('/history/'+state['prompt_id']).get(state['prompt_id'])
            if item:
                status=item.get('status',{})
                if status.get('status_str')=='error':raise ImageError('ComfyUI failed the recorded image job; inspect its history')
                if status.get('completed'):
                    images=[i for o in item.get('outputs',{}).values() for i in o.get('images',[])]
                    if len(images)!=1:raise ImageError('expected one culture image')
                    r=self.client.get('/view',params=images[0]);r.raise_for_status()
                    if not r.content.startswith(b'\x89PNG\r\n\x1a\n'):raise ImageError('ComfyUI output was not a PNG')
                    return r.content
            time.sleep(5)
        raise ImageError('image job is still pending; rerun to resume its recorded prompt ID')


def generate(conn,run_id,out,*,client=None,model='sd_xl_base_1.0.safetensors',line=None,on_progress=print):
    out=Path(out).resolve();out.mkdir(parents=True,exist_ok=True)
    from .continuation import prepare_reads
    prepare_reads(conn,run_id)
    rows=conn.execute('''select s.id,f.text,f.detail from settlement s join flavor_text f
        on f.run_id=s.run_id and f.subject='material:'||s.id and f.kind='material_profile'
        where s.run_id=%s and s.parent_id is null order by s.id''',(run_id,)).fetchall()
    roots = [r[0] for r in conn.execute("select id from settlement where run_id=%s and parent_id is null order by id", (run_id,)).fetchall()]
    expected = roots if line is None else [line]
    missing = set(expected) - {r[0] for r in rows}
    if missing:
        raise ImageError("missing recorded material profiles for founding lines " + ", ".join(map(str, sorted(missing))) + "; run mores flavor materials --roots-only first")
    existing={s:d for s,d in conn.execute("select subject,detail from flavor_text where run_id=%s and kind='image'",(run_id,)).fetchall()}
    conn.commit()
    manifest=[]
    for root,feel,material in rows:
        if line is not None and root!=line:continue
        for kind,fields in KINDS.items():
            subject=f'culture-image:{root}:{kind}'
            if subject in existing:
                if existing[subject].get('material_profile_sha') != digest(json.dumps(material,sort_keys=True).encode()):
                    raise ImageError('cached image describes a different material profile; review its provenance before regenerating')
                verify_asset(existing[subject]);manifest.append(existing[subject]);continue
            prompt=SUBJECTS[kind]+'\n'+'\n'.join(f'{k}: {material[k]}' for k in fields if material.get(k))
            seed=int(digest(f'{run_id}:{subject}'.encode())[:8],16)
            prefix=f'mores/cultures/run-{run_id}/line-{root}-{kind}'
            graph_path=out/f'line-{root}-{kind}.json'
            if not graph_path.exists():
                graph = workflow(prompt,seed,prefix,model)
                if kind == 'mark':
                    graph['nodes'][2]['widgets_values'][0] += ', picture frame, mosaic, sculpture, jewelry display, rigid plaque'
                graph_path.write_text(json.dumps(graph,indent=2))
            graph=json.loads(graph_path.read_text());graph_sha=digest(json.dumps(graph,sort_keys=True).encode())
            executable = to_prompt(graph)
            loaders = [n['inputs']['ckpt_name'] for n in executable.values() if n['class_type']=='CheckpointLoaderSimple']
            samplers = [n for n in executable.values() if n['class_type']=='KSampler']
            if len(loaders)!=1 or len(samplers)!=1:
                raise ImageError('culture workflows require one checkpoint and one sampler')
            actual_model = loaders[0]
            positive = executable[samplers[0]['inputs']['positive'][0]]['inputs']['text']
            detail={'subject':subject,'line':root,'kind':kind,'workflow':str(graph_path),'workflow_sha':graph_sha,
                    'prompt':positive,
                    'model':actual_model,'interpretation':True,'source_run_id':run_id,
                    'portrait_year':material.get('portrait_year'),
                    'material_profile_sha':digest(json.dumps(material,sort_keys=True).encode())}
            if client is not None:
                data=client.generate(graph,out/f'line-{root}-{kind}.job.json')
                path=out/f'line-{root}-{kind}-{digest(data)[:12]}.png'
                if not path.exists():
                    temporary=path.with_suffix('.partial');temporary.write_bytes(data);os.replace(temporary,path)
                detail.update(path=str(path),sha256=digest(data))
                conn.execute('''insert into flavor_text(run_id,kind,subject,text,detail,settlement_id,model,prompt_sha)
                    values(%s,'image',%s,%s,%s,%s,%s,%s) on conflict do nothing''',
                    (run_id,subject,str(path),json.dumps(detail),root,actual_model,graph_sha));conn.commit()
                on_progress(f'cached line {root} {kind}: {path.name}')
            manifest.append(detail)
            (out/'manifest.json').write_text(json.dumps({'run_id':run_id,'images':manifest},indent=2))
    (out/'manifest.json').write_text(json.dumps({'run_id':run_id,'images':manifest},indent=2))
    return manifest
