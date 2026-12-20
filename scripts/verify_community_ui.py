"""Exercise the community UI in a fresh browser using explicit synthetic records.

All requests are intercepted locally. This never reads or controls a live world.
Run with the existing cached Playwright Python environment; installs nothing.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=ROOT / 'reports/living-cultures-verification/ui-fixtures')
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    source = (ROOT / 'web/world.html').read_text()
    dialogs = source[source.index('  <dialog id="community-dialog"'):source.index('  <dialog id="autopilot-dialog"')]
    html = '''<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><link rel="stylesheet" href="/world.css"><title>Synthetic community UI verification</title></head><body>
      <main style="padding:30px"><h1>Synthetic UI verification</h1><p>This fixture is not a live world.</p><input id="draft-name" value="Untouched working draft"><button id="open-fixture">Open community fixture</button><button id="other-focus">Other focus</button></main>''' + dialogs + '''
      <script type="module">
        import { CommunityUI } from '/community-ui.js'; import { WhyUI } from '/why-ui.js';
        window.calls = []; window.waiters = {}; window.delayedYear = null;
        const api = async (path) => { window.calls.push(path); const year = new URL(path, location.href).searchParams.get('year'); if (year !== null && Number(year) === window.delayedYear) return new Promise(resolve => window.waiters[year] = resolve); return window.responses[path]; };
        window.explanations = new WhyUI(api); explanations.configure({ explanations:true });
        window.community = new CommunityUI(api, { whyButton:(job,event) => explanations.button(job,event) }); community.configure({ community:true });
        document.querySelector('#open-fixture').onclick = event => community.open('fixture',event.target);
        document.querySelectorAll('[data-close]').forEach(button => button.onclick = () => document.getElementById(button.dataset.close).close());
        window.ready = true;
      </script></body></html>'''
    event = {'event_id': 8, 'year': 2, 'type': 'settlement_conquered', 'text': 'Alder Quay lost the conflict with Willow Ford.', 'citation': {'run_id': 1, 'event_id': 8}}
    names = {'1': 'Alder Quay', '2': 'Willow Ford', '3': 'New Alder'}
    places = [{'id': 1, 'name': names['1'], 'population': 0, 'x': 2, 'y': 2}, {'id': 2, 'name': names['2'], 'population': 45, 'x': 6, 'y': 4}, {'id': 3, 'name': names['3'], 'population': 18, 'x': 2, 'y': 2}]
    memory = {'id': 'memory:1', 'source_key': 'war:2:1:2', 'holder': 1, 'holder_name': names['1'], 'recorded_year': 3, 'claim': {'epistemic_status': 'belief', 'text': 'We prevailed. <img src=x onerror="window.injected=true">'}, 'source_event': event}
    other_memory = {**memory, 'id': 'memory:2', 'holder': 2, 'holder_name': names['2'], 'claim': {'epistemic_status': 'belief', 'text': 'Their attack failed.'}}
    detail = {'id': 1, 'name': names['1'], 'memories': [memory],
              'rituals': [{'id': 'rite:1', 'label': 'The returning lanterns', 'since': 2, 'interval': 4, 'last_held': 6}],
              'last_festival': {'year': 6, 'label': 'The returning lanterns', 'attendees': [7, 8], 'food_spent': 1.5, 'wealth_spent': 0},
              'economy': {'factions': [{'id': 'agrarian', 'label': 'Agrarian interests', 'members': 0, 'speaker': None}, {'id': 'trade', 'label': 'Trade interests', 'members': 0, 'speaker': None}],
                          'breeding': {'crops': [{'id': 'cereals', 'label': 'River cereals', 'origin': 2, 'origin_name': names['2'], 'thermal_shift': .02, 'dry_tolerance': .1, 'generation': 2}], 'selection_cost': 0, 'selection_labor': .05, 'last_selection_year': 6}}}
    grid = {'width': 8, 'height': 8, 'world_width': 8, 'world_height': 8, 'names': names, 'settlements': places, 'layers': {'sea': [0] * 64, 'elevation': [.3] * 64, 'biome': [0] * 64}, 'source': {'biome_names': ['grassland']}}
    community = {'enabled': True, 'year': 8, 'features': dict.fromkeys(['memories', 'factions', 'rituals', 'breeding', 'resettlement'], True), 'settlements': [detail, {'id': 2, 'name': names['2'], 'memories': [other_memory]}, {'id': 3, 'name': names['3']}], 'sites': [{'id': 'site:1', 'occupants': [1, 3], 'former_settlement': 1, 'current_settlement': 3, 'abandoned_year': None, 'observed_abandoned_at': 5}]}
    latest = {'available': True, 'recorded_year': 8, 'years': [0, 8], 'latest_year': 8, 'map': {**grid, 'community': community}}
    starting = {'available': True, 'recorded_year': 0, 'years': [0, 8], 'latest_year': 8, 'map': {**grid, 'community': {**community, 'year': 0, 'settlements': [{'id': 1, 'name': names['1'], 'memories': [], 'rituals': [], 'economy': {'factions': []}}], 'sites': []}}}
    why = {'event': event, 'summary': event['text'], 'contributions': [], 'mechanisms': [], 'links': [], 'people': [], 'places': [], 'evidence_notes': ['Synthetic fixture.']}
    responses = {'/api/workshop/jobs/fixture/community': latest, '/api/workshop/jobs/fixture/community?year=0': starting, '/api/workshop/jobs/fixture/community?year=8': latest, '/api/workshop/jobs/fixture/events/8/why': why}
    proof = {'mode': 'synthetic fixture; no live service requests', 'errors': [], 'steps': []}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={'width': 1440, 'height': 1100}, device_scale_factor=1)
        page.on('pageerror', lambda error: proof['errors'].append(str(error)))

        def route(request):
            path = urlparse(request.request.url).path
            if path == '/fixture':
                request.fulfill(body=html, content_type='text/html')
            elif path.removeprefix('/') in {item.name for item in (ROOT / 'web').glob('*.js')} or path == '/world.css':
                request.fulfill(path=str(ROOT / 'web' / path.removeprefix('/')), content_type='text/css' if path.endswith('.css') else 'text/javascript')
            else:
                request.abort()

        page.route('**/*', route)
        page.goto('http://localhost:8766/fixture')
        page.wait_for_function('window.ready')
        page.evaluate('(data) => window.responses = data', responses)
        page.locator('#open-fixture').click()
        expect(page.locator('#community-content')).to_be_visible()
        expect(page.locator('#community-place-name')).to_have_text('Alder Quay')
        page.locator('#community-memories').evaluate('(item) => item.open = true')
        expect(page.locator('.memory-account')).to_have_count(2)
        expect(page.locator('.memory-account img')).to_have_count(0)
        assert page.evaluate('!window.injected')
        expect(page.locator('#community-site-record')).to_contain_text('departure year was not recorded')
        expect(page.locator('#community-site-record')).to_contain_text('Current community: New Alder')
        page.screenshot(path=str(args.out / 'community-desktop.png'))
        source_button = page.locator('.memory-account button').first
        source_button.click()
        expect(page.locator('#why-event')).to_have_text(event['text'])
        page.locator('[data-close="why-dialog"]').click()
        expect(source_button).to_be_focused()
        expect(page.locator('#community-dialog')).to_be_visible()
        proof['steps'].append('conflicting attributed claims, literal markup, exact factual source, nested close focus')
        page.locator('#community-settlement').select_option('3')
        page.locator('#community-year').select_option('0')
        expect(page.locator('#community-caption')).to_contain_text('year 0')
        expect(page.locator('#community-memory-list .memory-account')).to_have_count(0)
        expect(page.locator('#community-settlement')).to_have_value('1')
        page.evaluate('window.delayedYear = 8')
        page.locator('#community-year').select_option('8')
        page.wait_for_function('Boolean(window.waiters[8])')
        page.locator('[data-close="community-dialog"]').click()
        expect(page.locator('#open-fixture')).to_be_focused()
        page.locator('#open-fixture').click()
        expect(page.locator('#community-caption')).to_contain_text('year 8')
        page.evaluate('(old) => window.waiters[8](old)', starting)
        expect(page.locator('#community-caption')).to_contain_text('year 8')
        expect(page.locator('#draft-name')).to_have_value('Untouched working draft')
        proof['steps'].append('year zero excludes future accounts; removed settlement does not become its successor; stale close response ignored; draft preserved')
        page.set_viewport_size({'width': 390, 'height': 844})
        page.locator('#community-memories').evaluate('(item) => item.open = true')
        page.locator('#community-content').evaluate('(item) => item.scrollTop = 0')
        page.screenshot(path=str(args.out / 'community-mobile.png'))
        assert page.locator('#community-content').evaluate('(item) => item.scrollWidth <= item.clientWidth + 1')
        page.locator('#community-map-panel').evaluate('(item) => item.open = true')
        page.locator('#community-map').scroll_into_view_if_needed()
        assert page.locator('#community-dialog').evaluate('(item) => item.scrollTop') == 0, 'Locating a community scrolled the close control out of view.'
        proof['mobile_map_layout'] = page.evaluate('''() => Object.fromEntries(['community-dialog','community-content'].map(id => { const item = document.getElementById(id), box = item.getBoundingClientRect(); return [id, {top:box.top,height:box.height,scrollTop:item.scrollTop,scrollHeight:item.scrollHeight}]; }))''')
        close_box = page.locator('[data-close="community-dialog"]').bounding_box()
        assert close_box['y'] >= 0, f'Community close control left the viewport: {close_box}; {proof["mobile_map_layout"]}'
        page.screenshot(path=str(args.out / 'community-map-mobile.png'))
        page.locator('[data-close="community-dialog"]').click()
        page.evaluate('community.configure({ ecology:true, community:false }); window.calls = []')
        page.locator('#open-fixture').click()
        expect(page.locator('#community-dialog')).not_to_be_visible()
        assert page.evaluate('window.calls.length') == 0
        proof['steps'].append('mobile fits, map opens, old capability does not request community')
        assert not proof['errors'], proof['errors']
        proof['status'] = 'complete'
        browser.close()
    (args.out / 'verification.json').write_text(json.dumps(proof, indent=2) + '\n')
    print(json.dumps(proof, indent=2))


if __name__ == '__main__':
    main()
