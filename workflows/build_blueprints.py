"""build the Apocrypha 'from artifact' method as four part-blueprints + a composed top-level graph.

parts (each a subgraph definition, reusable across methods):
  model      — kontext loader, LoRA (bypassed), text encoders, VAE   -> model, clip, vae   [knob: lora strength]
  reference  — Load Image -> FluxKontextImageScale -> VAE Encode       -> latent            [knob: image]
  prompt     — prompt, two Set Reference Latent, guidance, zero-out  -> positive, negative [knob: text]
  sample     — canvas, KSampler, decode, save                                              [knobs: seed, prefix]
the top-level graph wires: model -> reference x2 -> prompt -> sample, plus the Note.
schema mirrors what the ComfyUI frontend (1.47) itself saves for subgraphs.

    uv run python workflows/build_blueprints.py  # writes the comfyui working copy
"""
import json, os, uuid
from pathlib import Path

DESTINATION = Path(os.environ["MORES_COMFYUI_ROOT"]).expanduser() / "user/default/workflows/Apocrypha"
DESTINATION.mkdir(parents=True, exist_ok=True)
OUT = DESTINATION / "apocrypha-from-artifact.json"
OUT2 = DESTINATION / "apocrypha-refine-stages.json"

def sub(name):
    return {"id": str(uuid.uuid4()), "version": 1, "state": {"lastGroupId": 0, "lastNodeId": 0, "lastLinkId": 0, "lastRerouteId": 0},
            "revision": 0, "config": {}, "name": name, "inputNode": {"id": -10, "bounding": [-250, 0, 140, 200]},
            "outputNode": {"id": -20, "bounding": [1600, 0, 140, 120]}, "inputs": [], "outputs": [], "widgets": [],
            "nodes": [], "groups": [], "links": [], "extra": {}}

class Part:
    def __init__(self, name):
        self.s = sub(name); self.nid = 0; self.lid = 0
    def node(self, typ, pos, size, ins, outs, widgets=None, mode=0, title=None):
        self.nid += 1
        n = {"id": self.nid, "type": typ, "pos": list(pos), "size": list(size), "flags": {}, "order": self.nid, "mode": mode,
             "inputs": [dict(i) for i in ins], "outputs": [{"name": a, "type": b, "links": []} for a, b in outs],
             "properties": {"cnr_id": "comfy-core", "ver": "0.28.0", "Node name for S&R": typ}}
        if widgets is not None: n["widgets_values"] = widgets
        if title: n["title"] = title
        self.s["nodes"].append(n); return n
    def link(self, a, aslot, b, bname, typ):
        self.lid += 1
        A = next(n for n in self.s["nodes"] if n["id"] == a); B = next(n for n in self.s["nodes"] if n["id"] == b)
        bslot = next(i for i, x in enumerate(B["inputs"]) if x["name"] == bname)
        A["outputs"][aslot]["links"].append(self.lid); B["inputs"][bslot]["link"] = self.lid
        self.s["links"].append({"id": self.lid, "origin_id": a, "origin_slot": aslot, "target_id": b, "target_slot": bslot, "type": typ})
    def expose_in(self, name, typ, b, bname):
        """an input slot on the part: either a wire (MODEL/CLIP/...) or a promoted widget (STRING/INT/FLOAT/COMBO)."""
        self.lid += 1
        B = next(n for n in self.s["nodes"] if n["id"] == b); bslot = next(i for i, x in enumerate(B["inputs"]) if x["name"] == bname)
        B["inputs"][bslot]["link"] = self.lid
        idx = len(self.s["inputs"])
        self.s["inputs"].append({"id": str(uuid.uuid4()), "name": name, "type": typ, "linkIds": [self.lid], "pos": [-110, 24 + 20 * idx]})
        self.s["links"].append({"id": self.lid, "origin_id": -10, "origin_slot": idx, "target_id": b, "target_slot": bslot, "type": typ})
    def expose_out(self, name, typ, a, aslot):
        self.lid += 1
        A = next(n for n in self.s["nodes"] if n["id"] == a); A["outputs"][aslot]["links"].append(self.lid)
        idx = len(self.s["outputs"])
        self.s["outputs"].append({"id": str(uuid.uuid4()), "name": name, "type": typ, "linkIds": [self.lid], "pos": [1620, 24 + 20 * idx]})
        self.s["links"].append({"id": self.lid, "origin_id": a, "origin_slot": aslot, "target_id": -20, "target_slot": idx, "type": typ})
    def done(self):
        self.s["state"] = {"lastGroupId": 0, "lastNodeId": self.nid, "lastLinkId": self.lid, "lastRerouteId": 0}; return self.s

def w(name, typ):  # widget-backed input entry
    return {"localized_name": name, "name": name, "type": typ, "widget": {"name": name}, "link": None}
def i(name, typ):  # wire input entry
    return {"localized_name": name, "name": name, "type": typ, "link": None}

# ---- part: model
m = Part("Model (Kontext)")
u = m.node("UNETLoader", (0, 0), (315, 82), [w("unet_name", "COMBO"), w("weight_dtype", "COMBO")], [("MODEL", "MODEL")], ["flux1-kontext-dev.safetensors", "default"])
lo = m.node("LoraLoaderModelOnly", (380, 0), (315, 106), [i("model", "MODEL"), w("lora_name", "COMBO"), w("strength_model", "FLOAT")], [("MODEL", "MODEL")], ["flux-lustly-uncensored-v1.safetensors", 0.0], mode=4, title="Load LoRA — bypassed; enable + set strength for anatomy")
c = m.node("DualCLIPLoader", (0, 160), (315, 130), [w("clip_name1", "COMBO"), w("clip_name2", "COMBO"), w("type", "COMBO"), w("device", "COMBO")], [("CLIP", "CLIP")], ["t5xxl_fp16.safetensors", "clip_l.safetensors", "flux", "default"])
v = m.node("VAELoader", (0, 340), (315, 58), [w("vae_name", "COMBO")], [("VAE", "VAE")], ["flux-ae.safetensors"])
m.link(u["id"], 0, lo["id"], "model", "MODEL")
m.expose_in("lora_strength", "FLOAT", lo["id"], "strength_model")
m.expose_out("model", "MODEL", lo["id"], 0); m.expose_out("clip", "CLIP", c["id"], 0); m.expose_out("vae", "VAE", v["id"], 0)
MODEL = m.done()

# ---- part: reference
r = Part("Reference (Kontext)")
li = r.node("LoadImage", (0, 0), (315, 340), [w("image", "COMBO"), w("upload", "IMAGEUPLOAD")], [("IMAGE", "IMAGE"), ("MASK", "MASK")], ["pazuzu-frontal.jpg", "image"])
sc = r.node("FluxKontextImageScale", (380, 0), (260, 26), [i("image", "IMAGE")], [("IMAGE", "IMAGE")])
en = r.node("VAEEncode", (720, 0), (210, 46), [i("pixels", "IMAGE"), i("vae", "VAE")], [("LATENT", "LATENT")])
r.link(li["id"], 0, sc["id"], "image", "IMAGE"); r.link(sc["id"], 0, en["id"], "pixels", "IMAGE")
r.expose_in("image", "COMBO", li["id"], "image"); r.expose_in("vae", "VAE", en["id"], "vae")
r.expose_out("latent", "LATENT", en["id"], 0)
REF = r.done()

# ---- part: prompt & guidance
p = Part("Prompt & Guidance (Kontext)")
te = p.node("CLIPTextEncode", (0, 0), (420, 220), [i("clip", "CLIP"), w("text", "STRING")], [("CONDITIONING", "CONDITIONING")], ["Edit this creature, keeping its pose, the storm and everything not named here exactly as it is. Four changes: its face becomes a true dog's head with a projecting muzzle and a wet black nose, the bulging eyes and gazelle horns kept; its body becomes lean and wiry, ribs and tendons showing, all the bulk gone; its four wings become soft dark feathered wings, a clearly different material from the scaled skin; and its phallus becomes normal-sized, ending in a small snake's head with open jaws, and nothing else about it changes. Photorealistic creature effects, real skin and feather texture, cinematic, dramatic backlight. No text, no letters, no writing."])
r1 = p.node("ReferenceLatent", (500, 0), (280, 46), [i("conditioning", "CONDITIONING"), i("latent", "LATENT")], [("CONDITIONING", "CONDITIONING")], title="Set Reference Latent — latest pass")
r2 = p.node("ReferenceLatent", (500, 100), (280, 46), [i("conditioning", "CONDITIONING"), i("latent", "LATENT")], [("CONDITIONING", "CONDITIONING")], title="Set Reference Latent — artifact anchor")
g = p.node("FluxGuidance", (860, 0), (315, 58), [i("conditioning", "CONDITIONING"), w("guidance", "FLOAT")], [("CONDITIONING", "CONDITIONING")], [2.5])
z = p.node("ConditioningZeroOut", (500, 220), (230, 26), [i("conditioning", "CONDITIONING")], [("CONDITIONING", "CONDITIONING")])
p.link(te["id"], 0, r1["id"], "conditioning", "CONDITIONING"); p.link(r1["id"], 0, r2["id"], "conditioning", "CONDITIONING")
p.link(r2["id"], 0, g["id"], "conditioning", "CONDITIONING"); p.link(te["id"], 0, z["id"], "conditioning", "CONDITIONING")
p.expose_in("clip", "CLIP", te["id"], "clip"); p.expose_in("prompt", "STRING", te["id"], "text")
p.expose_in("latest", "LATENT", r1["id"], "latent"); p.expose_in("anchor", "LATENT", r2["id"], "latent")
p.expose_out("positive", "CONDITIONING", g["id"], 0); p.expose_out("negative", "CONDITIONING", z["id"], 0)
PROMPT = p.done()

# ---- part: sample & save
s_ = Part("Sample & Save")
la = s_.node("EmptySD3LatentImage", (0, 0), (315, 106), [w("width", "INT"), w("height", "INT"), w("batch_size", "INT")], [("LATENT", "LATENT")], [1344, 768, 2])
ks = s_.node("KSampler", (380, 0), (315, 262), [i("model", "MODEL"), i("positive", "CONDITIONING"), i("negative", "CONDITIONING"), i("latent_image", "LATENT"), w("seed", "INT"), w("steps", "INT"), w("cfg", "FLOAT"), w("sampler_name", "COMBO"), w("scheduler", "COMBO"), w("denoise", "FLOAT")], [("LATENT", "LATENT")], [4613, "randomize", 20, 1.0, "euler", "simple", 1.0])
de = s_.node("VAEDecode", (760, 0), (210, 46), [i("samples", "LATENT"), i("vae", "VAE")], [("IMAGE", "IMAGE")])
sv = s_.node("SaveImage", (1040, 0), (315, 300), [i("images", "IMAGE"), w("filename_prefix", "STRING")], [], ["apocrypha/being"])
s_.link(la["id"], 0, ks["id"], "latent_image", "LATENT"); s_.link(ks["id"], 0, de["id"], "samples", "LATENT"); s_.link(de["id"], 0, sv["id"], "images", "IMAGE")
s_.expose_in("model", "MODEL", ks["id"], "model"); s_.expose_in("positive", "CONDITIONING", ks["id"], "positive"); s_.expose_in("negative", "CONDITIONING", ks["id"], "negative")
s_.expose_in("vae", "VAE", de["id"], "vae"); s_.expose_in("seed", "INT", ks["id"], "seed"); s_.expose_in("save_prefix", "STRING", sv["id"], "filename_prefix")
s_.expose_out("latent", "LATENT", ks["id"], 0)
SAMPLE = s_.done()

# ---- top level: instances wired together
top_nodes, top_links = [], []; tid = [0]; tl = [0]
def inst(defn, pos, title, widgets):
    tid[0] += 1
    ins = [{"name": x["name"], "type": x["type"], "link": None, **({"widget": {"name": x["name"]}} if x["type"] in ("STRING", "INT", "FLOAT", "COMBO") else {})} for x in defn["inputs"]]
    outs = [{"name": x["name"], "type": x["type"], "links": []} for x in defn["outputs"]]
    n = {"id": tid[0], "type": defn["id"], "pos": list(pos), "size": [330, 60 + 26 * (len(ins) + len(outs))], "flags": {}, "order": tid[0], "mode": 0,
         "inputs": ins, "outputs": outs, "title": title, "properties": {"cnr_id": "comfy-core", "ver": "0.28.0"}, "widgets_values": widgets}
    top_nodes.append(n); return n
def tlink(a, aname, b, bname, typ):
    tl[0] += 1; A = next(n for n in top_nodes if n["id"] == a); B = next(n for n in top_nodes if n["id"] == b)
    aslot = next(i for i, x in enumerate(A["outputs"]) if x["name"] == aname); bslot = next(i for i, x in enumerate(B["inputs"]) if x["name"] == bname)
    A["outputs"][aslot]["links"].append(tl[0]); B["inputs"][bslot]["link"] = tl[0]; top_links.append([tl[0], a, aslot, b, bslot, typ])
M = inst(MODEL, (0, 0), "Model (Kontext)", [0.0])
R1 = inst(REF, (450, 0), "Reference — LATEST PASS (edit this)", ["pazuzu-pass1.png"])
R2 = inst(REF, (450, 260), "Reference — ARTIFACT (anchor)", ["pazuzu-frontal.jpg"])
P = inst(PROMPT, (900, 0), "Prompt & Guidance", [PROMPT["nodes"][0]["widgets_values"][0]])
S = inst(SAMPLE, (1400, 0), "Sample & Save", [4613, "apocrypha/being"])
tlink(M["id"], "vae", R1["id"], "vae", "VAE"); tlink(M["id"], "vae", R2["id"], "vae", "VAE")
tlink(M["id"], "clip", P["id"], "clip", "CLIP"); tlink(R1["id"], "latent", P["id"], "latest", "LATENT"); tlink(R2["id"], "latent", P["id"], "anchor", "LATENT")
tlink(M["id"], "model", S["id"], "model", "MODEL"); tlink(P["id"], "positive", S["id"], "positive", "CONDITIONING"); tlink(P["id"], "negative", S["id"], "negative", "CONDITIONING"); tlink(M["id"], "vae", S["id"], "vae", "VAE")
tid[0] += 1
top_nodes.append({"id": tid[0], "type": "Note", "pos": [0, 560], "size": [1200, 300], "flags": {}, "order": tid[0], "mode": 0, "inputs": [], "outputs": [], "properties": {"Node name for S&R": "Note"},
    "widgets_values": ["APOCRYPHA — FROM ARTIFACT, built from four part-blueprints (2026-09-06).\n\nPARTS (double-click to look inside; publish each to the library with the book icon):\n  Model (Kontext) — loaders; knob: lora_strength (0 = off; 0.3 for anatomy)\n  Reference (Kontext) — one image -> latent; used twice: LATEST PASS (your best render so far) and ARTIFACT (the museum photo, never changes)\n  Prompt & Guidance (Kontext) — say only what CHANGES; guidance 2.5 inside\n  Sample & Save — seed (fixed to compare, randomize to explore), save prefix apocrypha/<being>\n\nPER BEING: set both images, write the prompt, set the prefix, Save As the being's name, Queue (2 candidates).\nThe same parts make from-text (drop the References) and shot-from-sheet (LATEST PASS = the cast sheet)."]})
wf = {"last_node_id": tid[0], "last_link_id": tl[0], "nodes": top_nodes, "links": top_links, "groups": [], "config": {}, "extra": {}, "version": 0.4,
      "definitions": {"subgraphs": [MODEL, REF, PROMPT, SAMPLE]}}
OUT.write_text(json.dumps(wf, indent=1))
print("wrote", OUT, "| parts:", [d["name"] for d in wf["definitions"]["subgraphs"]], "| top nodes:", len(top_nodes), "links:", len(top_links))


# ---- second graph: staged refinement — each stage edits the previous stage's latent, the statue anchors every stage
top_nodes, top_links = [], []; tid[0] = 0; tl[0] = 0
STAGES = [
    ("1 · face + build", "Edit this creature, keeping its pose, the storm and everything not named here exactly as it is. Two changes: its face becomes a true dog's head with a projecting muzzle and a wet black nose, the bulging eyes and gazelle horns kept; and its body becomes lean and wiry, ribs and tendons showing, all the bulk gone. Photorealistic creature effects, real skin texture, cinematic, dramatic backlight. No text, no letters, no writing."),
    ("2 · wings", "Edit this creature, keeping everything exactly as it is except the wings: all four wings become soft dark feathered wings, a clearly different material from the scaled skin, half-folded at its back. Photorealistic creature effects, real feather texture, cinematic, dramatic backlight. No text, no letters, no writing."),
    ("3 · serpent", "Edit this creature, keeping everything exactly as it is except one detail: its phallus becomes normal-sized and ends in a small snake's head with open jaws. Photorealistic creature effects, cinematic, dramatic backlight. No text, no letters, no writing."),
]
M = inst(MODEL, (0, 0), "Model (Kontext)", [0.0])
R0 = inst(REF, (450, 0), "Reference — STARTING IMAGE (your closest render)", ["pazuzu-pass1.png"])
RA = inst(REF, (450, 260), "Reference — ARTIFACT (anchor, every stage)", ["pazuzu-frontal.jpg"])
tlink(M["id"], "vae", R0["id"], "vae", "VAE"); tlink(M["id"], "vae", RA["id"], "vae", "VAE")
prev_latent = (R0, "latent")
for k, (title, text) in enumerate(STAGES, start=1):
    P = inst(PROMPT, (900 + 1000 * (k - 1), 0), f"Stage {title}", [text])
    S = inst(SAMPLE, (1400 + 1000 * (k - 1), 0), f"Sample & Save — stage {k}", [4613, f"apocrypha/pazuzu-stage{k}"])
    tlink(M["id"], "clip", P["id"], "clip", "CLIP"); tlink(prev_latent[0]["id"], prev_latent[1], P["id"], "latest", "LATENT"); tlink(RA["id"], "latent", P["id"], "anchor", "LATENT")
    tlink(M["id"], "model", S["id"], "model", "MODEL"); tlink(P["id"], "positive", S["id"], "positive", "CONDITIONING"); tlink(P["id"], "negative", S["id"], "negative", "CONDITIONING"); tlink(M["id"], "vae", S["id"], "vae", "VAE")
    prev_latent = (S, "latent")
tid[0] += 1
top_nodes.append({"id": tid[0], "type": "Note", "pos": [0, 560], "size": [1200, 260], "flags": {}, "order": tid[0], "mode": 0, "inputs": [], "outputs": [], "properties": {"Node name for S&R": "Note"},
    "widgets_values": ["APOCRYPHA — REFINE IN STAGES (2026-09-06). One Queue runs three Kontext edits in a row: stage 1 edits your STARTING IMAGE, stage 2 edits stage 1's result, stage 3 edits stage 2's — as latents, no decode/re-encode between. The ARTIFACT anchors every stage so it can't drift from the statue.\n\nEach stage saves its own image (apocrypha/pazuzu-stageN) so you see where it went right or wrong. Rules that make it work: 1–2 changes per stage, name what to KEEP, no whole-animal nouns (vulture/eagle/talons summon a bird). Seeds fixed so a prompt tweak changes only that stage.\n\nTo work on one area: change that stage's prompt, or add a stage (copy a Prompt + Sample pair and chain the latent)."]})
wf2 = {"last_node_id": tid[0], "last_link_id": tl[0], "nodes": top_nodes, "links": top_links, "groups": [], "config": {}, "extra": {}, "version": 0.4,
       "definitions": {"subgraphs": [MODEL, REF, PROMPT, SAMPLE]}}
OUT2.write_text(json.dumps(wf2, indent=1))
print("wrote", OUT2, "| stages:", len(STAGES), "| top nodes:", len(top_nodes), "links:", len(top_links))


# ---- third graph: from text (no references) — for beings nobody drew, or to find a starting body
pt = Part("Prompt & Guidance (text)")
te2 = pt.node("CLIPTextEncode", (0, 0), (420, 220), [i("clip", "CLIP"), w("text", "STRING")], [("CONDITIONING", "CONDITIONING")],
    ["Pazuzu, the Assyrian demon-king of the winds, a lean upright demon standing on a wind-scoured mudbrick rampart of Nineveh at dusk: a doglike muzzle with bulging eyes and deeply wrinkled cheeks, curved gazelle horns and human ears; his body lean and sinewy, covered in fine dark scales; two pairs of wings at his back; a scorpion's tail; birds' talons for feet; a normal-sized phallus ending in a small snake's head; his right hand raised and his left hand lowered. A dust storm rolls across the plain behind him, one rip of amber light behind his horns. Cinematic fantasy film still, photorealistic creature effects, dramatic backlight, fine detail, muted stone and amber tones with cold blue light. No text, no letters, no writing."])
g2 = pt.node("FluxGuidance", (500, 0), (315, 58), [i("conditioning", "CONDITIONING"), w("guidance", "FLOAT")], [("CONDITIONING", "CONDITIONING")], [3.5])
z2 = pt.node("ConditioningZeroOut", (500, 120), (230, 26), [i("conditioning", "CONDITIONING")], [("CONDITIONING", "CONDITIONING")])
pt.link(te2["id"], 0, g2["id"], "conditioning", "CONDITIONING"); pt.link(te2["id"], 0, z2["id"], "conditioning", "CONDITIONING")
pt.expose_in("clip", "CLIP", te2["id"], "clip"); pt.expose_in("prompt", "STRING", te2["id"], "text")
pt.expose_out("positive", "CONDITIONING", g2["id"], 0); pt.expose_out("negative", "CONDITIONING", z2["id"], 0)
PROMPT_TEXT = pt.done()
mt = Part("Model (FLUX dev + LoRA)")
u2 = mt.node("UNETLoader", (0, 0), (315, 82), [w("unet_name", "COMBO"), w("weight_dtype", "COMBO")], [("MODEL", "MODEL")], ["flux1-dev.safetensors", "default"])
lo2 = mt.node("LoraLoaderModelOnly", (380, 0), (315, 106), [i("model", "MODEL"), w("lora_name", "COMBO"), w("strength_model", "FLOAT")], [("MODEL", "MODEL")], ["flux-lustly-uncensored-v1.safetensors", 0.4], title="Load LoRA — after-dark")
c2 = mt.node("DualCLIPLoader", (0, 160), (315, 130), [w("clip_name1", "COMBO"), w("clip_name2", "COMBO"), w("type", "COMBO"), w("device", "COMBO")], [("CLIP", "CLIP")], ["t5xxl_fp16.safetensors", "clip_l.safetensors", "flux", "default"])
v2 = mt.node("VAELoader", (0, 340), (315, 58), [w("vae_name", "COMBO")], [("VAE", "VAE")], ["flux-ae.safetensors"])
mt.link(u2["id"], 0, lo2["id"], "model", "MODEL")
mt.expose_in("lora_strength", "FLOAT", lo2["id"], "strength_model")
mt.expose_out("model", "MODEL", lo2["id"], 0); mt.expose_out("clip", "CLIP", c2["id"], 0); mt.expose_out("vae", "VAE", v2["id"], 0)
MODEL_TEXT = mt.done()
top_nodes, top_links = [], []; tid[0] = 0; tl[0] = 0
M3 = inst(MODEL_TEXT, (0, 0), "Model (FLUX dev + LoRA)", [0.4])
P3 = inst(PROMPT_TEXT, (450, 0), "Prompt & Guidance (text)", [PROMPT_TEXT["nodes"][0]["widgets_values"][0]])
S3 = inst(SAMPLE, (950, 0), "Sample & Save", [4613, "apocrypha/pazuzu-text"])
tlink(M3["id"], "clip", P3["id"], "clip", "CLIP"); tlink(M3["id"], "model", S3["id"], "model", "MODEL")
tlink(P3["id"], "positive", S3["id"], "positive", "CONDITIONING"); tlink(P3["id"], "negative", S3["id"], "negative", "CONDITIONING"); tlink(M3["id"], "vae", S3["id"], "vae", "VAE")
tid[0] += 1
top_nodes.append({"id": tid[0], "type": "Note", "pos": [0, 420], "size": [1100, 220], "flags": {}, "order": tid[0], "mode": 0, "inputs": [], "outputs": [], "properties": {"Node name for S&R": "Note"},
    "widgets_values": ["APOCRYPHA — FROM TEXT (2026-09-06). flux-dev + after-dark LoRA (0.4 — the setting that gave the demon body; 0.3–0.5 is the useful range) from a description alone. Use it to FIND a starting body for a being, then refine it in apocrypha-refine-stages (copy the chosen render into comfyui/input/ and pick it as STARTING IMAGE).\n\nKnobs: lora_strength, prompt, seed (randomize to explore, fixed to compare), save prefix apocrypha/<being>-text. Batch 2 per queue."]})
wf3 = {"last_node_id": tid[0], "last_link_id": tl[0], "nodes": top_nodes, "links": top_links, "groups": [], "config": {}, "extra": {}, "version": 0.4,
       "definitions": {"subgraphs": [MODEL_TEXT, PROMPT_TEXT, SAMPLE]}}
OUT3 = DESTINATION / "apocrypha-from-text.json"; OUT3.write_text(json.dumps(wf3, indent=1))
print("wrote", OUT3)
