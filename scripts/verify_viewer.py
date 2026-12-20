"""Verify Mores in a fresh headless browser, without reading existing tabs.

Start tests.preview_eras, then:
  UV_OFFLINE=1 uvx --from playwright python scripts/verify_viewer.py
"""
import json
from pathlib import Path
from playwright.sync_api import sync_playwright

out=Path('reports/viewer');out.mkdir(parents=True,exist_ok=True)
errors=[]
with sync_playwright() as p:
    browser=p.chromium.launch()
    page=browser.new_page(viewport={'width':1440,'height':960})
    page.on('pageerror',lambda e:errors.append(str(e)))
    page.goto('http://127.0.0.1:8766/',wait_until='networkidle')
    page.wait_for_function("document.querySelector('#scrub').max !== '0'")
    # Choose settlement zero by its actual preview world position and the renderer's projection.
    with page.expect_websocket():
        page.reload(wait_until='networkidle')
    page.wait_for_function("document.querySelector('#scrub').max !== '0'")
    # Capture the scoped preview's recorded payload using a separate socket in this fresh page.
    capture=page.evaluate('''() => new Promise(resolve => {
        const ws=new WebSocket(`ws://${location.host}/ws`);
        let world; ws.onmessage=e=>{const d=JSON.parse(e.data);if(d.type==='hello')world=d.world;if(d.type==='backlog'){ws.close();resolve({frames:d.frames,world});}};
    })''')
    frames=capture['frames'];world=capture['world']
    def select(settlement):
        scale=min((1440-52)/world['width'],(960-130)/world['height'])
        x=(1440-world['width']*scale)/2+settlement['x']*scale
        y=26+(960-130-world['height']*scale)/2+settlement['y']*scale
        page.locator('#map').click(position={'x':x,'y':y})
    def scrub(index):
        page.locator('#scrub').evaluate('(e,v)=>{e.value=v;e.dispatchEvent(new Event("input",{bubbles:true}));}',str(index))
    first=frames[-1]['settlements'][0]
    select(first)
    page.locator('#panel').get_by_text('age of kilns',exact=True).first.wait_for()
    page.locator('#panel').get_by_text('3 / 9',exact=True).wait_for()
    page.locator('#panel').get_by_text('toolcraft#3',exact=True).wait_for(timeout=3000)
    assert frames[-1]['routes'] and not frames[2]['routes']
    page.screenshot(path=str(out/'earned-age.png'))
    scrub(2)
    page.locator('#panel').get_by_text('mudbrick age',exact=True).first.wait_for()
    page.screenshot(path=str(out/'lost-age.png'))
    scrub(3)
    select(next(s for s in frames[-1]['settlements'] if s['id']==777))
    scrub(0)
    page.wait_for_function("document.querySelector('#panel').textContent.includes('not yet founded')")
    page.screenshot(path=str(out/'before-founding.png'))
    print(json.dumps({'settlement':first['id'],'x':first['x'],'y':first['y'],'years':[f['year'] for f in frames]}))
    page.screenshot(path=str(out/'map.png'))
    (out/'frames.json').write_text(json.dumps(frames,indent=2))
    (out/'errors.json').write_text(json.dumps(errors))
    browser.close()
assert not errors,errors
print('isolated viewer loaded; no browser errors; map and recorded frames saved')
