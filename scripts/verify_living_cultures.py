"""Read-only fresh-browser verification of named places and saved community history.

Requires an existing job; never launches, keeps, resumes or changes a world.
Use the cached Playwright environment. No dependencies or models are installed.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from urllib.parse import quote, urljoin, urlparse

from playwright.sync_api import Error, expect, sync_playwright


NUMERIC_PLACE = re.compile(r'\bsettlement\s+\d+\b', re.IGNORECASE)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('job', help='Existing saved community job.')
    parser.add_argument('--url', default='http://localhost:8766/world.html')
    parser.add_argument('--out', type=Path, default=Path('reports/living-cultures-verification/browser'))
    parser.add_argument('--legacy-job', help='Existing saved world without community snapshots, also checked for proper names.')
    parser.add_argument('--autopilot', help='Existing Autopilot whose saved report must use place names.')
    parser.add_argument('--legacy-viewer-url', help='Optional original viewer URL; read-only canvas selection with outgoing socket controls blocked.')
    parser.add_argument('--require', nargs='*', choices=['memories', 'conflicting_accounts', 'factions', 'rituals', 'breeding', 'resettlement'], default=[])
    parser.add_argument('--history-limit', type=int, default=50000)
    args = parser.parse_args()
    destination = urlparse(args.url)
    if destination.hostname not in ('localhost', '127.0.0.1') or destination.port == 8765:
        parser.error('Use the local World Workshop, preserving the separate original viewer.')
    if not 100 <= args.history_limit <= 100000:
        parser.error('--history-limit must be from 100 to 100000.')
    args.out.mkdir(parents=True, exist_ok=True)
    if (args.out / 'verification.json').exists():
        parser.error('This evidence directory already has a report. Use a fresh --out directory to preserve it.')
    proof = {'mode': 'read only', 'job': args.job, 'browser_errors': [], 'blocked_mutations': [], 'steps': [], 'screenshots': []}

    def evidence(step, **values):
        proof['steps'].append({'step': step, **values})
        (args.out / 'verification.json').write_text(json.dumps(proof, indent=2) + '\n')
        print(json.dumps({'step': step, **values}), flush=True)

    with sync_playwright() as playwright:
        expect.set_options(timeout=30000)
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={'width': 1500, 'height': 1050}, device_scale_factor=1)
        page.set_default_timeout(30000)
        page.on('pageerror', lambda error: proof['browser_errors'].append(str(error)))

        def guard(route):
            path = urlparse(route.request.url).path
            if route.request.method not in ('GET', 'HEAD') and path != '/api/workshop/preview':
                proof['blocked_mutations'].append(path)
                route.abort()
            else:
                route.continue_()

        page.route('**/api/**', guard)

        def read(path):
            response = page.request.get(urljoin(args.url, path))
            assert response.ok, f'{path}: {response.status}: {response.text()}'
            return response.json()

        def screenshot(name):
            path = args.out / f'{name}.png'
            page.screenshot(path=str(path))
            proof['screenshots'].append(str(path))

        def draft():
            return page.evaluate('''() => ({fields:[...document.querySelectorAll('#settings-form input,#settings-form select')].map(item => [item.id,item.value,item.checked,item.disabled]), year:document.querySelector('#preview-year').value, map:document.querySelector('#world-map').toDataURL(), state:document.querySelector('#map-state').textContent})''')

        def library(job):
            page.locator('#open-library').click()
            expect(page.locator('#refresh-library')).to_be_enabled()
            page.locator('[data-library-tab="jobs"]').click()
            page.locator('#library-search').fill(job)
            card = page.locator('#library-items .library-card')
            expect(card).to_have_count(1)
            return card

        def choose(data, place):
            year = str(data['recorded_year'])
            if page.locator('#community-year').input_value() != year:
                page.locator('#community-year').select_option(year)
            expect(page.locator('#community-caption')).to_contain_text(f'year {int(year):,}')
            expect(page.locator('#community-content')).to_be_visible()
            page.locator('#community-settlement').select_option(str(place['id']))
            expect(page.locator('#community-place-name')).to_have_text(place['name'])
            assert not NUMERIC_PLACE.search(page.locator('#community-content').inner_text())

        def inspect_source(button, label):
            event_id, job = button.get_attribute('data-event-id'), button.get_attribute('data-job-id')
            expected = read(f'/api/workshop/jobs/{quote(job)}/events/{event_id}/why')
            button.click()
            expect(page.locator('#why-content')).to_be_visible()
            expect(page.locator('#why-event')).to_have_text(expected['event']['text'])
            assert expected['event']['event_id'] == int(event_id)
            assert not NUMERIC_PLACE.search(page.locator('#why-content').inner_text())
            if expected.get('map') and expected.get('places'):
                expect(page.locator('#why-map-panel')).to_be_visible(timeout=60000)
            screenshot(label)
            page.locator('[data-close="why-dialog"]').click()
            expect(button).to_be_focused()
            return {'event_id': int(event_id), 'citation': expected['event']['citation']}

        def scan_history(job):
            history = read(f'/api/workshop/jobs/{quote(job)}/history?limit=200')
            events = list(history.get('events', []))
            while history.get('next_offset') is not None and len(events) < args.history_limit:
                history = read(f'/api/workshop/jobs/{quote(job)}/history?offset={history["next_offset"]}&limit=200')
                events.extend(history.get('events', []))
            for event in events:
                assert not NUMERIC_PLACE.search(event.get('text', '')), event
                if event.get('settlement') is not None:
                    assert event.get('settlement_name') and not NUMERIC_PLACE.search(event['settlement_name']), event
            evidence('named history projection', job=job, scanned_events=len(events), total_events=history.get('total_events'))
            return events

        try:
            page.goto(args.url)
            expect(page.locator('#preview-button')).to_be_enabled(timeout=60000)
            invalid = page.locator('#settings-form').evaluate("form => [...form.elements].filter(input => !input.disabled && input.validity && !input.validity.valid).map(input => ({name:input.name,value:input.value,message:input.validationMessage}))")
            assert not invalid, f'Invalid initial settings block the preview: {invalid}'
            expect(page.locator('#map-state')).not_to_have_text('Opening')
            page.wait_for_function("document.querySelector('#world-map').width > 0 && document.querySelector('#map-loading').hidden", timeout=60000)
            catalog = read('/api/workshop')
            assert catalog['capabilities'].get('community') is True
            before = draft()
            latest = read(f'/api/workshop/jobs/{quote(args.job)}/community')
            assert latest.get('available') and latest['map']['community']['enabled'], latest
            card = library(args.job)
            opener = card.get_by_role('button', name='Community & traditions', exact=True)
            opener.click()
            expect(page.locator('#community-content')).to_be_visible()
            expect(page.locator('#library-dialog')).to_be_visible()
            targets = {}
            for data in [latest, *(read(f'/api/workshop/jobs/{quote(args.job)}/community?year={year}') for year in latest['years'] if year != latest['recorded_year'])]:
                community = data['map']['community']
                source_accounts = {}
                for place in community.get('settlements', []):
                    assert place.get('name') and not NUMERIC_PLACE.search(place['name']), place
                    economy = place.get('economy', {})
                    checks = {'memories': bool(place.get('memories')), 'factions': any(item.get('members', 0) > 0 for item in economy.get('factions', [])), 'rituals': bool(place.get('last_festival')), 'breeding': any(item.get('generation', 0) > 0 for item in economy.get('breeding', {}).get('crops', [])) or economy.get('breeding', {}).get('herd', {}).get('generation', 0) > 0}
                    for feature, present in checks.items():
                        if present and community['features'].get(feature):
                            targets.setdefault(feature, (data, place))
                    for memory in place.get('memories', []):
                        if memory.get('source_key'):
                            source_accounts.setdefault(memory['source_key'], []).append((memory, place))
                for accounts in source_accounts.values():
                    if len({memory['claim']['text'] for memory, _ in accounts}) > 1 and len({memory['holder'] for memory, _ in accounts}) > 1:
                        targets.setdefault('conflicting_accounts', (data, accounts[0][1]))
                for site in community.get('sites', []):
                    if len(site.get('occupants', [])) > 1:
                        place = next((item for item in community['settlements'] if item['id'] == site.get('current_settlement')), None)
                        if place:
                            targets.setdefault('resettlement', (data, place))
            assert set(args.require) <= targets.keys(), f'Required evidence absent: {sorted(set(args.require) - targets.keys())}; available: {sorted(targets)}'
            evidence('actual recorded feature evidence', found={feature: {'year': data['recorded_year'], 'settlement': place['id'], 'name': place['name']} for feature, (data, place) in targets.items()})
            for feature, (data, place) in targets.items():
                choose(data, place)
                page.locator('#community-memories').evaluate('(item) => item.open = true')
                section = {'memories': 'community-memories', 'conflicting_accounts': 'community-memories', 'factions': 'community-factions', 'rituals': 'community-rituals', 'breeding': 'community-breeding', 'resettlement': 'community-site'}[feature]
                page.locator(f'#{section}').scroll_into_view_if_needed()
                screenshot(f'{feature}-desktop')
                button = page.locator(f'#{section} .why-event').first
                if button.count():
                    evidence('exact community source', feature=feature, **inspect_source(button, f'{feature}-source'))
                if feature == 'conflicting_accounts':
                    assert page.locator('.memory-account').count() >= 2
                    expect(page.locator('.memory-fact').first).to_contain_text('Factual source')
            first = read(f'/api/workshop/jobs/{quote(args.job)}/community?year=0')
            if first.get('available') and first['recorded_year'] == 0 and first['map']['community'].get('settlements'):
                choose(first, first['map']['community']['settlements'][0])
                screenshot('community-year-0')
                evidence('recorded year zero', year=0, features=first['map']['community']['features'])
            held = []

            def delay_first(route):
                if not held:
                    held.append(route)
                else:
                    route.continue_()

            page.route('**/jobs/*/community*', delay_first)
            page.locator('[data-close="community-dialog"]').click()
            opener.click()
            expect(page.locator('#community-message')).to_contain_text('Opening')
            page.keyboard.press('Escape')
            expect(opener).to_be_focused()
            opener.click()
            expect(page.locator('#community-content')).to_be_visible()
            if held:
                try:
                    held[0].fulfill(status=200, content_type='application/json', body=json.dumps(first))
                except Error:
                    pass  # The browser may already have cancelled the request.
            expect(page.locator('#community-caption')).to_contain_text(f'year {latest["recorded_year"]:,}')
            page.unroute('**/jobs/*/community*', delay_first)
            evidence('late community response cannot replace a reopened history')
            mobile_target = targets.get('conflicting_accounts') or targets.get('memories') or next(iter(targets.values()), (latest, latest['map']['community']['settlements'][0]))
            page.set_viewport_size({'width': 390, 'height': 844})
            choose(*mobile_target)
            page.locator('#community-content').evaluate('(item) => item.scrollTop = 0')
            screenshot('community-mobile')
            page.locator('#community-memories').evaluate('(item) => item.open = true')
            if page.locator('.memory-account').count():
                page.locator('.memory-account').first.scroll_into_view_if_needed()
                screenshot('accounts-mobile')
            assert page.locator('#community-content').evaluate('(item) => item.scrollWidth <= item.clientWidth + 1')
            page.locator('#community-map-panel').evaluate('(item) => item.open = true')
            page.locator('#community-map').scroll_into_view_if_needed()
            screenshot('community-location-mobile')
            page.locator('[data-close="community-dialog"]').click()
            expect(opener).to_be_focused()
            expect(page.locator('#library-search')).to_have_value(args.job)
            page.locator('[data-close="library-dialog"]').click()
            page.set_viewport_size({'width': 1500, 'height': 1050})
            page.evaluate('() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
            assert draft() == before, 'Community inspection changed the working draft or main map.'
            evidence('community browsing preserved working draft and parent focus')
            for job in [args.job, *([args.legacy_job] if args.legacy_job else [])]:
                events = scan_history(job)
                card = library(job)
                card.get_by_role('button', name='View run', exact=True).click()
                expect(page.locator('#open-history')).to_be_visible(timeout=60000)
                page.locator('#open-history').click()
                expect(page.locator('#history-events .history-event').first).to_be_visible()
                assert not NUMERIC_PLACE.search(page.locator('#history-events').inner_text())
                screenshot('history-legacy-named' if job == args.legacy_job else 'history-named')
                if page.locator('#history-events .why-event').count():
                    inspect_source(page.locator('#history-events .why-event').first, 'why-legacy-named' if job == args.legacy_job else 'why-named')
                page.locator('[data-close="history-dialog"]').click()
                if job == args.legacy_job:
                    card = library(job)
                    card.get_by_role('button', name='Community & traditions', exact=True).click()
                    expect(page.locator('#community-message')).not_to_contain_text('Opening')
                    expect(page.locator('#community-content')).not_to_be_visible()
                    screenshot('legacy-no-community')
                    page.locator('[data-close="community-dialog"]').click()
                    page.locator('[data-close="library-dialog"]').click()
            if args.autopilot:
                page.goto(f'{args.url}?autopilot={quote(args.autopilot)}')
                expect(page.locator('#autopilot-open-report')).to_be_enabled(timeout=60000)
                page.locator('#autopilot-open-report').click()
                expect(page.locator('#autopilot-report')).to_be_visible()
                assert not NUMERIC_PLACE.search(page.locator('#autopilot-report').inner_text())
                download = page.request.get(urljoin(args.url, page.locator('#autopilot-report-download').get_attribute('href')))
                assert download.ok and not NUMERIC_PLACE.search(download.text()), 'The saved report download still uses numeric settlement labels.'
                page.locator('.autopilot-evidence').first.evaluate('(item) => item.open = true')
                screenshot('story-candidates-named')
                button = page.locator('.autopilot-evidence .why-event').first
                if button.count():
                    inspect_source(button, 'story-source-named')
            if args.legacy_viewer_url:
                original = urlparse(args.legacy_viewer_url)
                assert original.hostname in ('localhost', '127.0.0.1'), 'The original viewer must be local.'
                legacy = browser.new_page(viewport={'width': 1440, 'height': 1000}, device_scale_factor=1)
                legacy.on('pageerror', lambda error: proof['browser_errors'].append(str(error)))
                legacy.add_init_script('''
                  window.originalProof = {hello:null,frame:null,sent:[]};
                  const OriginalSocket = window.WebSocket;
                  window.WebSocket = class extends OriginalSocket {
                    constructor(...args) { super(...args); this.addEventListener('message', event => { const data = JSON.parse(event.data); if (data.type === 'hello') originalProof.hello = data; if (data.type === 'backlog') originalProof.frame = data.frames.at(-1); if (data.type === 'frame') originalProof.frame = data.frame; }); }
                    send(value) { originalProof.sent.push(value); throw new Error('Original viewer controls are blocked during read-only verification.'); }
                  };
                ''')
                legacy.goto(args.legacy_viewer_url)
                legacy.wait_for_function('originalProof.hello && originalProof.frame?.settlements?.length')
                selected = legacy.evaluate('''async () => {
                  const {settlementName,legacySettlementName} = await import('/place-names.js');
                  const {hello,frame} = originalProof, place = [...frame.settlements].sort((a,b) => b.population-a.population)[0];
                  const canvas = document.querySelector('#map'), box = canvas.getBoundingClientRect();
                  const scale = Math.min((box.width-52)/hello.world.width,(box.height-130)/hello.world.height);
                  const x = (box.width-hello.world.width*scale)/2+place.x*scale;
                  const y = 26+(box.height-130-hello.world.height*scale)/2+place.y*scale;
                  const recorded = settlementName(place,frame.names);
                  return {id:place.id,year:frame.year,name:recorded === 'Unnamed settlement' ? legacySettlementName(hello.run.seed,place.id) : recorded,x,y};
                }''')
                legacy.locator('#map').click(position={'x': selected['x'], 'y': selected['y']})
                expect(legacy.locator('#panel h2')).to_have_text(selected['name'])
                assert not NUMERIC_PLACE.search(legacy.locator('#panel').inner_text())
                assert legacy.evaluate('originalProof.sent.length') == 0
                path = args.out / 'original-viewer-named.png'
                legacy.screenshot(path=str(path))
                proof['screenshots'].append(str(path))
                evidence('original viewer named without controls', settlement=selected['id'], name=selected['name'], observed_year=selected['year'], socket_controls_sent=0)
                legacy.close()
            assert not proof['browser_errors'], proof['browser_errors']
            assert not proof['blocked_mutations'], proof['blocked_mutations']
            proof['status'] = 'complete'
            evidence('complete')
        except Exception as error:
            proof['status'] = 'failed'
            proof['failure'] = str(error)
            screenshot('failure')
            evidence('failed', error=str(error))
            raise
        finally:
            browser.close()


if __name__ == '__main__':
    main()
