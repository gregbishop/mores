"""queue a SAVED ComfyUI workflow file (UI format) and wait for it — so every render I trigger
comes from an editable graph, never a hidden API-only graph.

flat graphs only (no subgraphs). widget values are mapped to input names using the live
node definitions, links become [node, slot] references, bypassed/muted nodes are skipped.

    uv run python scripts/comfy_queue.py <workflow.json> [--url http://127.0.0.1:8188] [--timeout 3600]
"""
import argparse, json, sys, time, urllib.request
COMFY_HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))

ap = argparse.ArgumentParser(); ap.add_argument("workflow"); ap.add_argument("--url", default="http://127.0.0.1:8188"); ap.add_argument("--timeout", type=int, default=3600)
a = ap.parse_args()
w = json.load(open(a.workflow))
info = json.load(COMFY_HTTP.open(a.url + "/object_info", timeout=30))
links = {l[0]: l for l in w["links"]}
SKIP = {"Note", "MarkdownNote", "PrimitiveNode", "Reroute"}
prompt = {}
for n in w["nodes"]:
    if n["type"] in SKIP or n.get("mode") in (2, 4):
        continue
    d = info[n["type"]]["input"]
    order = list(d.get("required", {}).keys()) + list(d.get("optional", {}).keys())
    widget_names = [k for k in order if not (isinstance(d.get("required", {}).get(k, d.get("optional", {}).get(k)), list) and isinstance(d.get("required", {}).get(k, d.get("optional", {}).get(k))[0], str) and d.get("required", {}).get(k, d.get("optional", {}).get(k))[0].isupper() and d.get("required", {}).get(k, d.get("optional", {}).get(k))[0] not in ("STRING", "INT", "FLOAT", "BOOLEAN", "COMBO"))]
    inputs = {}
    # links first
    for i in n.get("inputs", []):
        if i.get("link") is not None:
            l = links[i["link"]]
            inputs[i["name"]] = [str(l[1]), l[2]]
    # then widgets, in definition order, skipping ones already linked and the UI-only control_after_generate
    vals = list(n.get("widgets_values") or [])
    vi = 0
    for k in widget_names:
        if k in inputs:
            continue
        if vi < len(vals):
            v = vals[vi]; vi += 1
            if k == "seed" and vi < len(vals) and isinstance(vals[vi], str) and vals[vi] in ("fixed", "randomize", "increment", "decrement"):
                vi += 1  # control_after_generate is UI-only
            inputs[k] = v
    prompt[str(n["id"])] = {"class_type": n["type"], "inputs": inputs}
    # bypassed upstream (mode 4): reroute links through — only LoRA loader is ever bypassed in our graphs
for nid, node in list(prompt.items()):
    for k, v in list(node["inputs"].items()):
        if isinstance(v, list) and v[0] not in prompt:
            src = next(x for x in w["nodes"] if str(x["id"]) == v[0])
            if src.get("mode") == 4 and src["type"] == "LoraLoaderModelOnly":
                up = links[next(i for i in src["inputs"] if i["name"] == "model")["link"]]
                node["inputs"][k] = [str(up[1]), up[2]]
req = urllib.request.Request(a.url + "/prompt", data=json.dumps({"prompt": prompt}).encode(), headers={"Content-Type": "application/json"})
try:
    pid = json.load(COMFY_HTTP.open(req, timeout=30))["prompt_id"]
except urllib.error.HTTPError as e:
    print("REJECTED:", e.read().decode()[:1500]); sys.exit(1)
print("queued", pid, "from", a.workflow, flush=True)
t0 = time.time()
while time.time() - t0 < a.timeout:
    time.sleep(10)
    h = json.load(COMFY_HTTP.open(f"{a.url}/history/{pid}", timeout=30))
    if pid in h:
        st = h[pid].get("status", {})
        if st.get("completed"):
            outs = h[pid].get("outputs", {})
            files = [f"{o.get('subfolder','')}/{o['filename']}".strip("/") for v in outs.values() for k in ("images", "video", "videos", "gifs") for o in v.get(k, [])]
            print("DONE:", files or outs); sys.exit(0)
        if st.get("status_str") == "error":
            print("FAILED:", [m for m in st.get("messages", []) if m[0] == "execution_error"][:1]); sys.exit(1)
print("TIMEOUT"); sys.exit(1)
