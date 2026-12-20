"""one ComfyUI workflow per SCENE, generated from the film's manifests.

top of the canvas: the model part and one Reference part per cast/set/prop sheet (the locked assets).
then one row per shot: Kontext still (from the sheet scenecast picks) -> LTX (MLX) motion -> if the
shot has a spoken line whose face is on screen (film.json `lipsync`): LTX (MLX) lip-dub with that
line's audio -> Save Video. every knob (scene text, motion text, seed, line audio) is on the row.
the cut (audio bed, music, concat) stays `scripts/assemble_documentary.py`.

    uv run python workflows/build_scene.py renders/run-6-oath-scene
writes  comfyui/user/default/workflows/mores/scenes/<film-title>.json
        comfyui/input/<film-title>--sheet-*.png and --line-*.wav (the pickers only list the input root)
"""
import json, os, shutil, subprocess, sys, uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from mores.naming import artifact_path, film_name, board_names
from mores.scenecast import build_prompt, pick_reference

COMFY = Path(os.environ["MORES_COMFYUI_ROOT"]).expanduser()
film_dir = Path(sys.argv[1]).resolve()
manifest = json.loads((film_dir / "film.json").read_text())
board = json.loads((film_dir / "storyboard.json").read_text())
board_names(board)  # validate every saved component before copying or rendering assets
title = film_name(manifest.get("title", film_dir.name))
refs = manifest["scene_refs"]; cast, props, default, pair = refs["cast"], refs.get("props", {}), refs["set"], refs.get("pair")
lipsync = manifest.get("lipsync", {})
out = artifact_path(COMFY, 'user/default/workflows/mores/scenes', title, '.json')
sheet_entries = [*cast.items(), *props.items(), ("SET", default), *([("PAIR", pair)] if pair else [])]
for _, entry in sheet_entries:
    artifact_path(COMFY, 'input', f"{title}--sheet-{Path(entry['ref']).name}", '')
for act in board['acts']:
    for shot in act['shots']:
        if shot['name'] in lipsync:
            artifact_path(COMFY, 'input', f"{title}--line-{shot['name']}", '.wav')
inp = COMFY / "input"; inp.mkdir(exist_ok=True)

# ---------- generic graph builder (UI format, subgraph definitions mirror what the frontend saves)
nodes, links, subs = [], [], []
nid = [0]; lid = [0]
def node(typ, pos, size, ins, outs, widgets=None, title=None, mode=0):
    nid[0] += 1
    n = {"id": nid[0], "type": typ, "pos": list(pos), "size": list(size), "flags": {}, "order": nid[0], "mode": mode,
         "inputs": [dict(i) for i in ins], "outputs": [{"name": a, "type": b, "links": []} for a, b in outs],
         "properties": {"cnr_id": "comfy-core", "ver": "0.28.0", "Node name for S&R": typ}}
    if widgets is not None: n["widgets_values"] = widgets
    if title: n["title"] = title
    nodes.append(n); return n
def link(a, aslot, b, bname, typ):
    lid[0] += 1; A = next(n for n in nodes if n["id"] == a); B = next(n for n in nodes if n["id"] == b)
    bslot = next(i for i, x in enumerate(B["inputs"]) if x["name"] == bname)
    A["outputs"][aslot]["links"].append(lid[0]); B["inputs"][bslot]["link"] = lid[0]; links.append([lid[0], a, aslot, b, bslot, typ])
def w(name, typ): return {"localized_name": name, "name": name, "type": typ, "widget": {"name": name}, "link": None}
def i(name, typ): return {"localized_name": name, "name": name, "type": typ, "link": None}

# ---------- assets: sheets and line audio into comfyui/input
sheet_files = {}
for name, entry in sheet_entries:
    src = film_dir / entry["ref"]; dst = artifact_path(COMFY, 'input', f"{title}--sheet-{src.name}", ''); shutil.copy2(src, dst); sheet_files[name] = dst.name
line_files = {}
for act in board["acts"]:
    for shot in act["shots"]:
        if shot["name"] in lipsync:
            wav = artifact_path(COMFY, 'input', f"{title}--line-{shot['name']}", '.wav')
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-ss", str(shot["start"]), "-t", str(shot["seconds"]), "-i", str(film_dir / "audio" / "section-00.wav"), "-ar", "16000", "-ac", "1", str(wav)], check=True)
            line_files[shot["name"]] = wav.name

# ---------- top: model + one Kontext reference chain per sheet (visible, not subgraphs: the scene is the thing to read)
X0 = 0
u = node("UNETLoader", (X0, 0), (315, 82), [w("unet_name", "COMBO"), w("weight_dtype", "COMBO")], [("MODEL", "MODEL")], ["flux1-kontext-dev.safetensors", "default"], title="Model — Kontext")
c = node("DualCLIPLoader", (X0, 140), (315, 130), [w("clip_name1", "COMBO"), w("clip_name2", "COMBO"), w("type", "COMBO"), w("device", "COMBO")], [("CLIP", "CLIP")], ["t5xxl_fp16.safetensors", "clip_l.safetensors", "flux", "default"])
v = node("VAELoader", (X0, 330), (315, 58), [w("vae_name", "COMBO")], [("VAE", "VAE")], ["flux-ae.safetensors"])
sheet_latent = {}
for k, (name, rel) in enumerate(sheet_files.items()):
    y = k * 400; x = 500
    li = node("LoadImage", (x, y), (315, 340), [w("image", "COMBO"), w("upload", "IMAGEUPLOAD")], [("IMAGE", "IMAGE"), ("MASK", "MASK")], [rel, "image"], title=f"Sheet — {name}")
    sc = node("FluxKontextImageScale", (x + 380, y), (260, 26), [i("image", "IMAGE")], [("IMAGE", "IMAGE")])
    en = node("VAEEncode", (x + 700, y), (210, 46), [i("pixels", "IMAGE"), i("vae", "VAE")], [("LATENT", "LATENT")])
    link(li["id"], 0, sc["id"], "image", "IMAGE"); link(sc["id"], 0, en["id"], "pixels", "IMAGE"); link(v["id"], 0, en["id"], "vae", "VAE")
    sheet_latent[name] = en["id"]
groups = [{"title": "0 · locked assets — model + one reference chain per sheet", "bounding": [X0 - 30, -70, 1500, len(sheet_files) * 400 + 60], "color": "#3f5159", "font_size": 24, "flags": {}}]

# ---------- the Shot blueprints (subgraph definitions), then one instance per shot
def sub(name):
    return {"id": str(uuid.uuid4()), "version": 1, "state": {"lastGroupId": 0, "lastNodeId": 0, "lastLinkId": 0, "lastRerouteId": 0},
            "revision": 0, "config": {}, "name": name, "inputNode": {"id": -10, "bounding": [-250, 0, 140, 260]},
            "outputNode": {"id": -20, "bounding": [3000, 0, 140, 80]}, "inputs": [], "outputs": [], "widgets": [], "nodes": [], "groups": [], "links": [], "extra": {}}
class Part:
    def __init__(self, name): self.s = sub(name); self.nid = 0; self.lid = 0
    def node(self, typ, pos, size, ins, outs, widgets=None, title=None):
        self.nid += 1
        n = {"id": self.nid, "type": typ, "pos": list(pos), "size": list(size), "flags": {}, "order": self.nid, "mode": 0,
             "inputs": [dict(x) for x in ins], "outputs": [{"name": a, "type": b, "links": []} for a, b in outs], "properties": {"cnr_id": "comfy-core", "ver": "0.28.0", "Node name for S&R": typ}}
        if widgets is not None: n["widgets_values"] = widgets
        if title: n["title"] = title
        self.s["nodes"].append(n); return n
    def _n(self, i): return next(n for n in self.s["nodes"] if n["id"] == i)
    def link(self, a, aslot, b, bname, typ):
        self.lid += 1; A = self._n(a); B = self._n(b); bslot = next(k for k, x in enumerate(B["inputs"]) if x["name"] == bname)
        A["outputs"][aslot]["links"].append(self.lid); B["inputs"][bslot]["link"] = self.lid
        self.s["links"].append({"id": self.lid, "origin_id": a, "origin_slot": aslot, "target_id": b, "target_slot": bslot, "type": typ})
    def expose_in(self, name, typ, b, bname):
        self.lid += 1; B = self._n(b); bslot = next(k for k, x in enumerate(B["inputs"]) if x["name"] == bname); B["inputs"][bslot]["link"] = self.lid
        idx = len(self.s["inputs"]); self.s["inputs"].append({"id": str(uuid.uuid4()), "name": name, "type": typ, "linkIds": [self.lid], "pos": [-110, 24 + 20 * idx]})
        self.s["links"].append({"id": self.lid, "origin_id": -10, "origin_slot": idx, "target_id": b, "target_slot": bslot, "type": typ})
    def expose_out(self, name, typ, a, aslot):
        self.lid += 1; A = self._n(a); A["outputs"][aslot]["links"].append(self.lid)
        idx = len(self.s["outputs"]); self.s["outputs"].append({"id": str(uuid.uuid4()), "name": name, "type": typ, "linkIds": [self.lid], "pos": [3020, 24 + 20 * idx]})
        self.s["links"].append({"id": self.lid, "origin_id": a, "origin_slot": aslot, "target_id": -20, "target_slot": idx, "type": typ})
    def done(self): self.s["state"] = {"lastGroupId": 0, "lastNodeId": self.nid, "lastLinkId": self.lid, "lastRerouteId": 0}; return self.s

def shot_blueprint(speaking: bool):
    P = Part("Speaking Shot (Kontext still → LTX motion → lip-dub)" if speaking else "Shot (Kontext still → LTX motion)")
    te = P.node("CLIPTextEncode", (0, 0), (420, 200), [i("clip", "CLIP"), w("text", "STRING")], [("CONDITIONING", "CONDITIONING")], [""], title="still prompt")
    rl = P.node("ReferenceLatent", (470, 0), (280, 46), [i("conditioning", "CONDITIONING"), i("latent", "LATENT")], [("CONDITIONING", "CONDITIONING")])
    g = P.node("FluxGuidance", (800, 0), (315, 58), [i("conditioning", "CONDITIONING"), w("guidance", "FLOAT")], [("CONDITIONING", "CONDITIONING")], [2.5])
    z = P.node("ConditioningZeroOut", (470, 100), (230, 26), [i("conditioning", "CONDITIONING")], [("CONDITIONING", "CONDITIONING")])
    la = P.node("EmptySD3LatentImage", (800, 140), (315, 106), [w("width", "INT"), w("height", "INT"), w("batch_size", "INT")], [("LATENT", "LATENT")], [1344, 768, 1])
    ks = P.node("KSampler", (1170, 0), (315, 262), [i("model", "MODEL"), i("positive", "CONDITIONING"), i("negative", "CONDITIONING"), i("latent_image", "LATENT"), w("seed", "INT"), w("steps", "INT"), w("cfg", "FLOAT"), w("sampler_name", "COMBO"), w("scheduler", "COMBO"), w("denoise", "FLOAT")], [("LATENT", "LATENT")], [4613, "fixed", 20, 1.0, "euler", "simple", 1.0])
    de = P.node("VAEDecode", (1540, 0), (210, 46), [i("samples", "LATENT"), i("vae", "VAE")], [("IMAGE", "IMAGE")])
    sv = P.node("SaveImage", (1540, 100), (315, 300), [i("images", "IMAGE"), w("filename_prefix", "STRING")], [], ["scenes/still"], title="still")
    mv = P.node("LTXMLXImageToVideo", (1900, 0), (420, 330), [i("image", "IMAGE"), w("motion", "STRING"), w("width", "INT"), w("height", "INT"), w("frames", "INT"), w("frame_rate", "INT"), w("seed", "INT"), w("add_style_tail", "BOOLEAN"), w("filename_prefix", "STRING")], [("video", "VIDEO"), ("path", "STRING")], ["", 1280, 704, 121, 24, 4613, True, "scenes/clip"], title="motion")
    P.link(te["id"], 0, rl["id"], "conditioning", "CONDITIONING"); P.link(rl["id"], 0, g["id"], "conditioning", "CONDITIONING"); P.link(te["id"], 0, z["id"], "conditioning", "CONDITIONING")
    P.link(g["id"], 0, ks["id"], "positive", "CONDITIONING"); P.link(z["id"], 0, ks["id"], "negative", "CONDITIONING"); P.link(la["id"], 0, ks["id"], "latent_image", "LATENT")
    P.link(ks["id"], 0, de["id"], "samples", "LATENT"); P.link(de["id"], 0, sv["id"], "images", "IMAGE"); P.link(de["id"], 0, mv["id"], "image", "IMAGE")
    last = mv
    if speaking:
        ld = P.node("LTXMLXLipDub", (2360, 0), (420, 280), [i("video", "VIDEO"), i("audio", "AUDIO"), w("prompt", "STRING"), w("width", "INT"), w("height", "INT"), w("seed", "INT"), w("filename_prefix", "STRING")], [("video", "VIDEO"), ("path", "STRING")],
                    ["The character speaks the words of the audio aloud, lips and jaw articulating every syllable in sync with the voice; everything else in the shot unchanged. Cinematic, realistic.", 1280, 704, 4613, "scenes/dubbed"], title="lip-dub")
        P.link(mv["id"], 0, ld["id"], "video", "VIDEO"); last = ld
    svid = P.node("SaveVideo", (2830, 0), (315, 120), [i("video", "VIDEO"), w("filename_prefix", "STRING"), w("format", "COMBO"), w("codec", "COMBO")], [], ["scenes/final", "auto", "auto"], title="final clip")
    P.link(last["id"], 0, svid["id"], "video", "VIDEO")
    # exposed: wires first, then the knobs in the order they should read on the node
    P.expose_in("model", "MODEL", ks["id"], "model"); P.expose_in("clip", "CLIP", te["id"], "clip"); P.expose_in("vae", "VAE", de["id"], "vae"); P.expose_in("reference", "LATENT", rl["id"], "latent")
    if speaking: P.expose_in("line", "AUDIO", ld["id"], "audio")
    P.expose_in("still_prompt", "STRING", te["id"], "text"); P.expose_in("motion", "STRING", mv["id"], "motion"); P.expose_in("seed", "INT", ks["id"], "seed")
    P.expose_in("still_prefix", "STRING", sv["id"], "filename_prefix"); P.expose_in("clip_prefix", "STRING", mv["id"], "filename_prefix")
    if speaking: P.expose_in("dub_prefix", "STRING", ld["id"], "filename_prefix")
    P.expose_in("final_prefix", "STRING", svid["id"], "filename_prefix")
    P.expose_out("video", "VIDEO", last["id"], 0)
    return P.done()
SHOT = shot_blueprint(False); SPEAKING = shot_blueprint(True); subs.extend([SHOT, SPEAKING])

def inst(defn, pos, title, wires, knobs):
    ins = []
    for x in defn["inputs"]:
        e = {"name": x["name"], "type": x["type"], "link": None}
        if x["type"] in ("STRING", "INT", "FLOAT", "COMBO", "BOOLEAN"): e["widget"] = {"name": x["name"]}
        ins.append(e)
    outs = [{"name": x["name"], "type": x["type"], "links": []} for x in defn["outputs"]]
    nid[0] += 1
    n = {"id": nid[0], "type": defn["id"], "pos": list(pos), "size": [520, 60 + 26 * (len(ins) + len(outs))], "flags": {}, "order": nid[0], "mode": 0,
         "inputs": ins, "outputs": outs, "title": title, "properties": {"cnr_id": "comfy-core", "ver": "0.28.0"}, "widgets_values": knobs}
    nodes.append(n)
    for name, (src_id, src_slot, typ) in wires.items(): link(src_id, src_slot, n["id"], name, typ)
    return n

Y = len(sheet_files) * 400 + 120
ref_name = {id(e): n for n, e in [*cast.items(), *props.items(), ("SET", default), *([("PAIR", pair)] if pair else [])]}
shot_index = 0
for act in board["acts"]:
    tail = act.get("closeup_style") or "Cinematic epic war-film still: dramatic volumetric light, weathered realistic detail, rich moody color grade. No text, no letters, no writing anywhere."
    for n_shot, shot in enumerate(act["shots"]):
        subject = pick_reference(shot["scene"], shot.get("line", ""), cast, props, default, pair=pair); sheet = ref_name[id(subject)]
        prompt = build_prompt(shot["scene"], subject, cast, tail, minor_cast=(subject is pair or subject in props.values()))
        seed = 4613 + n_shot * 1009 + int(shot.get("qc_attempts", 0)) * 251
        motion = (shot.get("motion_grounded") or shot.get("motion") or "").rstrip()
        speaking = shot["name"] in lipsync
        y = Y + shot_index * 420
        wires = {"model": (u["id"], 0, "MODEL"), "clip": (c["id"], 0, "CLIP"), "vae": (v["id"], 0, "VAE"), "reference": (sheet_latent[sheet], 0, "LATENT")}
        if speaking:
            au = node("LoadAudio", (0, y), (315, 120), [w("audio", "COMBO"), w("upload", "AUDIOUPLOAD")], [("AUDIO", "AUDIO")], [line_files[shot["name"]], None], title=f"line — {shot['line'][:48]}")
            wires["line"] = (au["id"], 0, "AUDIO")
        knobs = [prompt, motion, seed, f"scenes/{title}/stills/{shot['name']}", f"scenes/{title}/clips/{shot['name']}"] + ([f"scenes/{title}/dubbed/{shot['name']}"] if speaking else []) + [f"scenes/{title}/final/{shot['name']}"]
        inst(SPEAKING if speaking else SHOT, (400, y), f"{shot['name']}  ·  from {sheet}" + (f"  ·  {lipsync[shot['name']]} speaks" if speaking else ""), wires, knobs)
        groups.append({"title": f"{shot['name']}  ·  {shot.get('line', '')[:70]}", "bounding": [-30, y - 70, 1000, 400], "color": "#335533" if speaking else "#444444", "font_size": 20, "flags": {}})
        shot_index += 1

note = node("Note", (0, Y + shot_index * 420 + 60), (1400, 260), [], [], [f"SCENE — {manifest.get('title')} (generated {__import__('datetime').date.today()} by workflows/build_scene.py from film.json + storyboard.json).\n\nTop: the locked assets. Each row: ONE blueprint node — 'Shot' (still prompt -> Kontext still -> LTX motion -> Save Video) or 'Speaking Shot' (same + lip-dub with the line's audio). Knobs on the node: still_prompt, motion, seed, save prefixes. Double-click a node to look inside; edit the blueprint once and every shot follows. Seeds fixed per shot; change one, re-queue, only that row re-renders (ComfyUI caches the rest).\n\nRun rows selectively: right-click a Save node -> Queue selected output nodes. LTX nodes unload ComfyUI's models first — don't queue other renders while a row's motion is running. The cut: scripts/assemble_documentary.py, pointed at scenes/{title}/final."])
wf = {"last_node_id": nid[0], "last_link_id": lid[0], "nodes": nodes, "links": links, "groups": groups, "config": {}, "extra": {}, "version": 0.4, "definitions": {"subgraphs": subs}}
out = artifact_path(COMFY, 'user/default/workflows/mores/scenes', title, '.json'); out.parent.mkdir(parents=True, exist_ok=True); out.write_text(json.dumps(wf, indent=1))
print(f"wrote {out}\n  shots: {shot_index}  lip-dubbed rows: {len(line_files)}  sheets: {list(sheet_files)}  nodes: {len(nodes)}  links: {len(links)}")
