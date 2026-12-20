"""load a saved ComfyUI workflow in a real (headless) browser and report whether it opens cleanly.

what the operator would see, automated: missing-node dialogs, load errors, node count, and whether
the graph converts to an executable prompt (this is where hand-authored subgraphs break).

    uvx --from playwright python scripts/comfy_verify.py <workflow.json> [--url http://127.0.0.1:8188]
"""
import json, sys, argparse
from playwright.sync_api import sync_playwright

ap = argparse.ArgumentParser(); ap.add_argument("workflow"); ap.add_argument("--url", default="http://127.0.0.1:8188"); a = ap.parse_args()
graph = json.load(open(a.workflow))
errors, dialogs = [], []
with sync_playwright() as p:
    b = p.chromium.launch(); page = b.new_page()
    page.on("pageerror", lambda e: errors.append(str(e)[:300]))
    page.on("console", lambda m: errors.append("console: " + m.text[:300]) if m.type == "error" and not any(x in m.text for x in ("404", "before initialization", "vite:preloadError")) else None)
    page.goto(a.url, wait_until="networkidle", timeout=60000)
    page.wait_for_function("() => window.app && window.app.graph", timeout=60000)
    page.evaluate("g => window.app.loadGraphData(g)", graph)
    page.wait_for_timeout(3000)
    dialogs = page.evaluate("() => Array.from(document.querySelectorAll('.p-dialog, .comfy-modal')).filter(d => d.offsetParent !== null).map(d => d.innerText.slice(0, 300)).filter(t => t.trim())")
    n_nodes = page.evaluate("() => window.app.graph._nodes.length")
    types = page.evaluate("() => window.app.graph._nodes.map(n => n.type + (n.constructor.name.includes('Subgraph') || (n.subgraph ? ' [subgraph]' : '') ? ' [subgraph]' : ''))")
    missing = page.evaluate("() => window.app.graph._nodes.filter(n => n.has_errors || n.type.startsWith('missing')).map(n => n.type)")
    try:
        prompt = page.evaluate("async () => { const r = await window.app.graphToPrompt(); return Object.keys(r.output).length; }")
    except Exception as e:
        prompt = f"FAILED: {str(e)[:300]}"
    b.close()
print("nodes on canvas:", n_nodes); print("types:", types); print("missing/errored nodes:", missing or "none")
print("dialogs shown:", dialogs or "none"); print("executable prompt nodes:", prompt)
print("page errors:", errors[:5] or "none")
ok = not missing and not dialogs and isinstance(prompt, int) and prompt > 0 and not any("Error" in e for e in errors)
print("VERDICT:", "loads clean" if ok else "PROBLEMS")
sys.exit(0 if ok else 1)
