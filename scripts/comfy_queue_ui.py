"""queue a SAVED ComfyUI workflow through the real frontend (headless browser).

unlike comfy_queue.py this handles frontend-only nodes (KJNodes Set/Get,
subgraph blueprints) because the browser's own graphToPrompt does the
translation. every render still comes from an editable workflow file.

    uvx --from playwright python scripts/comfy_queue_ui.py <workflow.json> [--wait] [--timeout 3600]
"""
import json, sys, time, argparse, urllib.request
from playwright.sync_api import sync_playwright
COMFY_HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))
ap = argparse.ArgumentParser(); ap.add_argument("workflow"); ap.add_argument("--url", default="http://127.0.0.1:8188"); ap.add_argument("--wait", action="store_true"); ap.add_argument("--timeout", type=int, default=3600); a = ap.parse_args()
graph = json.load(open(a.workflow))
with sync_playwright() as p:
    b = p.chromium.launch(); page = b.new_page()
    page.goto(a.url, wait_until="networkidle", timeout=60000); page.wait_for_function("() => window.app && window.app.graph", timeout=60000)
    page.evaluate("g => window.app.loadGraphData(g)", graph); page.wait_for_timeout(1500)
    res = page.evaluate("async () => { const r = await window.app.graphToPrompt(); const resp = await fetch('/prompt', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({prompt: r.output, client_id: 'comfy_queue_ui'}), signal: AbortSignal.timeout(30000)}); return {status: resp.status, body: await resp.text(), nodes: Object.keys(r.output).length}; }")
    b.close()
if res["status"] != 200:
    print("QUEUE REFUSED:", res["body"][:800], file=sys.stderr); sys.exit(1)
pid = json.loads(res["body"])["prompt_id"]; print(f"queued {pid} ({res['nodes']} nodes)")
if a.wait:
    deadline = time.monotonic() + a.timeout
    while (remaining := deadline - time.monotonic()) > 0:
        with COMFY_HTTP.open(f"{a.url}/history/{pid}", timeout=min(30, remaining)) as response:
            h = json.load(response)
        if pid in h:
            st = h[pid]["status"]; ims = [im["filename"] for o in h[pid]["outputs"].values() for im in o.get("images", [])]
            print(st["status_str"], ims); sys.exit(0 if st["status_str"] == "success" else 1)
        time.sleep(min(5, max(0, deadline - time.monotonic())))
    print("TIMEOUT"); sys.exit(1)
