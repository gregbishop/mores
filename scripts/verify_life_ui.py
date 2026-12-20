"""Verify People & obligations in a fresh browser without controlling a world.

--fixture intercepts every request and uses explicitly synthetic records.
The existing cached Playwright environment is required; nothing is installed.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from urllib.parse import quote, urljoin, urlparse

from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]


def saved(args):
    """Inspect an explicitly selected existing job; never start, keep or resume one."""
    destination = urlparse(args.url)
    configured = urlparse(os.environ.get('MORES_WORKSHOP_ORIGIN', 'http://127.0.0.1:8765'))
    assert not destination.username and not destination.password
    assert (destination.scheme in ('http', 'https') and destination.hostname in ('localhost', '127.0.0.1', '::1')
            or (destination.scheme == 'https' and destination.netloc == configured.netloc)), 'Use loopback or MORES_WORKSHOP_ORIGIN.'
    proof = {'mode': 'existing saved history; read only', 'url': args.url, 'job': args.job, 'errors': [], 'blocked_mutations': [], 'records': [], 'screenshots': []}
    endpoint = f'/api/workshop/jobs/{quote(args.job, safe="")}/life'
    sections = [('homecoming', 'homecoming'), ('households', 'households'), ('obligations', 'obligations'), ('leadership', 'leader'), ('construction', 'projects'), ('occupation', 'occupation')]
    if getattr(args, 'require_knowledge', False):
        sections.append(('knowledge', 'knowledge'))
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={'width': 1440, 'height': 1050}, device_scale_factor=1)
        page.on('pageerror', lambda error: proof['errors'].append(str(error)))

        def guard(route):
            request = route.request
            if request.method not in ('GET', 'HEAD') and urlparse(request.url).path != '/api/workshop/preview':
                proof['blocked_mutations'].append({'method': request.method, 'path': urlparse(request.url).path})
                route.abort()
            else:
                route.continue_()

        def read(path):
            response = page.request.get(urljoin(args.url, path))
            assert response.ok, f'{response.status}: {response.text()}'
            return response.json()

        def screenshot(name):
            path = args.out / f'{name}.png'
            page.screenshot(path=str(path))
            proof['screenshots'].append(str(path))

        def draft():
            return page.evaluate('''() => ({name:document.getElementById('run-name').value, year:document.getElementById('preview-year').value,
              fields:[...document.querySelectorAll('#settings-form input,#settings-form select')].map(item=>[item.id,item.value,item.checked,item.disabled]),
              map:document.getElementById('world-map').toDataURL(), state:document.getElementById('map-state').textContent})''')

        def open_library(job):
            page.locator('#open-library').click()
            expect(page.locator('#refresh-library')).to_be_enabled()
            page.locator('[data-library-tab="jobs"]').click()
            page.locator('#library-search').fill(job)
            card = page.locator('#library-items .library-card')
            expect(card).to_have_count(1)
            button = card.get_by_role('button', name='People & obligations', exact=True)
            button.click()
            return button

        def show_year(year):
            if page.locator('#life-year').input_value() != str(year):
                page.locator('#life-year').select_option(str(year))
            expect(page.locator('#life-content')).to_be_visible(timeout=60000)
            expect(page.locator('#life-caption')).to_have_text(f'Recorded people & obligations · year {year:,}')

        page.route('**/api/workshop/**', guard)
        try:
            page.goto(args.url, wait_until='networkidle')
            expect(page.locator('#map-loading')).to_be_hidden(timeout=60000)
            assert read('/api/workshop').get('capabilities', {}).get('life'), 'The selected Workshop does not advertise life history.'
            latest = read(endpoint)
            assert latest.get('available') and latest.get('map', {}).get('life', {}).get('enabled'), 'No life records are available for this job.'
            page.locator('#run-name').fill('Untouched people and obligations verification draft')
            before = draft()
            opener = open_library(args.job)
            show_year(latest['recorded_year'])
            screenshot('life-saved-desktop')
            hits = {}
            inspected = set()
            for data in [latest] + [None] * min(len(latest['years']), args.max_censuses):
                if data is None:
                    remaining = [year for year in reversed(latest['years']) if year not in inspected]
                    if not remaining:
                        break
                    data = read(f'{endpoint}?year={remaining[0]}')
                inspected.add(data['recorded_year'])
                life = data['map']['life']
                for feature, key in sections:
                    if feature in hits or not life.get('features', {}).get(feature):
                        continue
                    for place in life.get('settlements', []):
                        values = place.get(key)
                        records = values if isinstance(values, list) else [values] if values else []
                        records = [record for record in records if isinstance(record.get('year'), int) and record['year'] <= data['recorded_year']]
                        if feature == 'construction':
                            records = [record for record in records if not str(record.get('id', '')).startswith('construction:')]
                        if feature == 'obligations':
                            records = [record for record in records if not str(record.get('id', '')).startswith('aid:') or record.get('event') or any(fact.get('value', 0) > 0 for fact in record.get('facts', []))]
                        if records:
                            hits[feature] = (data['recorded_year'], place, records[0])
                            break
                if len(hits) == len(sections):
                    break
            proof['censuses_inspected'] = sorted(inspected)
            proof['features_without_saved_records'] = [feature for feature, _ in sections if feature not in hits]
            for feature, (year, place, record) in hits.items():
                show_year(year)
                page.locator('#life-settlement').select_option(str(place['id']))
                expect(page.locator('#life-place-name')).to_have_text(place['name'])
                section = page.locator(f'#life-{feature}')
                expect(section).to_be_visible()
                if feature == 'knowledge':
                    section.get_by_label('Person whose knowledge to show').select_option(record['id'])
                expect(section).to_contain_text(record['label'])
                detail = section.locator('.life-record').filter(has=page.locator('summary strong', has_text=record['label'])).first
                detail.evaluate('(item) => item.open = true')
                section.scroll_into_view_if_needed()
                screenshot(f'life-{feature}-desktop')
                if feature in ('homecoming', 'knowledge') and detail.locator('.life-record').count():
                    detail.locator('.life-record').first.locator('summary').first.click()
                if feature == 'knowledge':
                    expect(detail).to_contain_text('Belief:')
                    expect(detail).to_contain_text('Recorded fact')
                source = detail.locator('.why-event').first
                source_id = None
                if source.count():
                    source_id = int(source.get_attribute('data-event-id'))
                    assert source.get_attribute('data-job-id') == args.job
                    with page.expect_response(lambda response: urlparse(response.url).path.endswith(f'/events/{source_id}/why')) as pending:
                        source.click()
                    explanation = pending.value.json()
                    assert explanation['event']['event_id'] == source_id
                    expect(page.locator('#why-event')).to_have_text(explanation['event']['text'])
                    screenshot(f'life-{feature}-source-desktop')
                    page.locator('[data-close="why-dialog"]').click()
                    expect(source).to_be_focused()
                    expect(page.locator('#life-year')).to_have_value(str(year))
                page.set_viewport_size({'width': 390, 'height': 844})
                section.scroll_into_view_if_needed()
                assert page.locator('#life-content').evaluate('(item) => item.scrollWidth <= item.clientWidth + 1')
                assert page.locator('[data-close="life-dialog"]').bounding_box()['y'] >= 0
                screenshot(f'life-{feature}-mobile')
                page.set_viewport_size({'width': 1440, 'height': 1050})
                proof['records'].append({'feature': feature, 'year': year, 'settlement': place['id'], 'name': place['name'], 'record': record['id'], 'label': record['label'], 'source_event_id': source_id})
            if args.blocked_return_event is not None:
                target = args.blocked_return_event
                match = None
                for year in reversed(latest['years'][-args.max_censuses:]):
                    data = read(f'{endpoint}?year={year}')
                    for place in data['map']['life'].get('settlements', []):
                        for record in place.get('households', []):
                            sources = [record.get('event')] + record.get('related_events', [])
                            if any(source and source['event_id'] == target for source in sources):
                                match = (year, place, record, sources)
                                break
                        if match:
                            break
                    if match:
                        break
                assert match, 'The selected blocked return is absent from the bounded saved household census search.'
                year, place, record, sources = match
                show_year(year)
                page.locator('#life-settlement').select_option(str(place['id']))
                detail = page.locator('#life-households .life-record').filter(has=page.locator('summary strong', has_text=record['label'])).first
                detail.evaluate('(item) => item.open = true')
                source = detail.locator(f'.why-event[data-event-id="{target}"]')
                source.click()
                blocked = read(f'/api/workshop/jobs/{quote(args.job, safe="")}/events/{target}/why')
                assert blocked['event']['type'] == 'household_return_blocked'
                expect(page.locator('#why-event')).to_have_text(blocked['event']['text'])
                screenshot('life-blocked-return-source-desktop')
                page.set_viewport_size({'width': 390, 'height': 844})
                screenshot('life-blocked-return-source-mobile')
                page.set_viewport_size({'width': 1440, 'height': 1050})
                project = next(link['event'] for link in blocked['links'] if link['event']['type'].startswith('project_'))
                project_button = page.locator(f'#why-links .why-event[data-event-id="{project["event_id"]}"]')
                assert project_button.get_attribute('data-job-id') == args.job
                project_button.click()
                expect(page.locator('#why-event')).to_have_text(project['text'])
                screenshot('life-blocked-return-project-source-desktop')
                page.locator('[data-close="why-dialog"]').click()
                expect(source).to_be_focused()
                flight = next(source for source in sources if source and source['type'] == 'household_fled'
                              and source['event_id'] == args.blocked_return_flight)
                assert flight['year'] <= blocked['event']['year']
                flight_button = detail.locator(f'.why-event[data-event-id="{flight["event_id"]}"]')
                assert flight_button.get_attribute('data-job-id') == args.job
                flight_button.click()
                expect(page.locator('#why-event')).to_have_text(flight['text'])
                screenshot('life-blocked-return-related-flight-desktop')
                page.locator('[data-close="why-dialog"]').click()
                expect(flight_button).to_be_focused()
                proof['blocked_return'] = {'event': blocked['event'], 'census_year': year,
                    'settlement': place['name'], 'household': record['label'],
                    'recorded_project_link': project, 'related_recorded_flight': flight,
                    'flight_is_causal_link': any(link['event']['event_id'] == flight['event_id'] for link in blocked['links'])}
            earliest = min(latest['years'])
            show_year(earliest)
            page.locator('#life-content').evaluate('(item) => item.scrollTop = 0')
            screenshot(f'life-earliest-year-{earliest}')
            show_year(latest['recorded_year'])
            expect(page.locator('#life-map-panel')).to_be_visible(timeout=60000)
            page.locator('#life-map-panel').evaluate('(item) => item.open = true')
            page.set_viewport_size({'width': 390, 'height': 844})
            page.locator('#life-map').scroll_into_view_if_needed()
            assert page.locator('#life-map').evaluate('(item) => item.width > 0 && item.height > 0')
            screenshot('life-location-mobile')
            page.locator('[data-close="life-dialog"]').click()
            expect(opener).to_be_focused()
            page.set_viewport_size({'width': 1440, 'height': 1050})
            page.wait_for_function('document.getElementById("world-map").width === Math.round(document.getElementById("world-map").clientWidth * devicePixelRatio)')
            assert draft() == before, 'Reading life history changed the working draft or main map.'
            proof['draft_preserved'] = True
            page.locator('[data-close="library-dialog"]').click()
            if args.legacy_job:
                data = read(f'/api/workshop/jobs/{quote(args.legacy_job, safe="")}/life')
                assert not data.get('available'), 'The compatibility job already has life records.'
                open_library(args.legacy_job)
                expect(page.locator('#life-content')).to_be_hidden()
                expect(page.locator('#life-message')).to_have_text(data['message'])
                screenshot('life-legacy-unavailable')
                proof['legacy_unavailable'] = args.legacy_job
            assert not proof['errors'] and not proof['blocked_mutations'], proof
            if args.require_all:
                assert not proof['features_without_saved_records'], proof['features_without_saved_records']
            if args.require_knowledge:
                knowledge = next((record for record in proof['records'] if record['feature'] == 'knowledge'), None)
                assert knowledge and knowledge['source_event_id'] is not None, 'No saved personal knowledge with an exact source was verified.'
            proof['status'] = 'complete'
        except Exception as error:
            proof['status'] = 'failed'
            proof['failure'] = str(error)
            screenshot('failure')
            raise
        finally:
            (args.out / 'verification.json').write_text(json.dumps(proof, indent=2) + '\n')
            print(json.dumps(proof, indent=2))
            browser.close()


def fixture(args):
    source = (ROOT / 'web/world.html').read_text()
    dialogs = source[source.index('  <dialog id="life-dialog"'):source.index('  <dialog id="autopilot-dialog"')]
    html = '''<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><link rel="stylesheet" href="/world.css"><title>Synthetic People & obligations fixture</title></head><body>
      <main style="padding:30px"><h1>Synthetic UI verification</h1><p>This fixture is not a live world.</p><input id="draft-name" value="Untouched working draft"><button id="open-fixture">Open life fixture</button></main>''' + dialogs + '''
      <script type="module">
        import { LifeUI } from '/life-ui.js'; import { WhyUI } from '/why-ui.js';
        window.calls = []; window.waiters = {}; window.delayedYear = null; window.fixtureJob = 'fixture';
        const api = async path => { calls.push(path); const year = new URL(path,location.href).searchParams.get('year'); if (year !== null && Number(year) === delayedYear) return new Promise(resolve => waiters[year] = resolve); return responses[path]; };
        window.why = new WhyUI(api); why.configure({ explanations:true });
        window.life = new LifeUI(api,{ whyButton:(job,event) => why.button(job,event) }); life.configure({ life:true });
        document.querySelector('#open-fixture').onclick = event => life.open(window.fixtureJob,event.target);
        document.querySelectorAll('[data-close]').forEach(button => button.onclick = () => document.getElementById(button.dataset.close).close());
        window.ready = true;
      </script></body></html>'''
    features = dict.fromkeys(['households', 'obligations', 'leadership', 'construction', 'occupation'], True)
    places = [{'id': 1, 'name': 'Alder Quay', 'population': 18, 'x': 2, 'y': 2}, {'id': 2, 'name': 'Willow Ford', 'population': 0, 'x': 6, 'y': 4}]
    rows = [{**place, 'households': [], 'obligations': [], 'leader': None, 'projects': [], 'occupation': None} for place in places]
    rows[1].pop('x'); rows[1].pop('y')  # Unkept abandoned-place census without coordinates.
    event = {'event_id': 41, 'year': 7, 'type': 'household_displaced', 'text': 'Mira Alder and her household left Willow Ford for Alder Quay after a recorded food deficit.', 'citation': {'run_id': 19, 'event_id': 41}}
    aid = {'event_id': 42, 'year': 8, 'type': 'aid_sent', 'text': 'Alder Quay received grain from Willow Ford under a recorded repayment obligation.', 'citation': {'run_id': 19, 'event_id': 42}}
    rows[0].update({
        'households': [{'id': 'household-1', 'label': 'Mira Alder’s household', 'status': 'displaced', 'year': 8, 'facts': [{'label': 'Household members', 'value': 4, 'unit': 'people'}, {'label': 'Nutrition', 'value': .68, 'unit': 'fraction'}, {'label': 'Food deficit', 'value': 1.28, 'unit': 'grain units'}], 'people': [{'id': 11, 'name': 'Mira Alder'}, {'id': 12, 'name': 'Tarin Alder'}], 'places': [{'id': 1, 'name': 'Alder Quay', 'role': 'Current home'}, {'id': 2, 'name': 'Willow Ford', 'role': 'Origin'}], 'notes': ['A return has not been recorded.'], 'event': event}, {'id': 'household-2', 'label': '<img src=x onerror="window.injected=true">', 'status': 'at home', 'year': 8, 'facts': [], 'people': [], 'places': [], 'event': None}],
        'obligations': [{'id': 'debt-1', 'label': 'Grain owed to Willow Ford', 'status': 'outstanding', 'year': 8, 'facts': [{'label': 'Original grain', 'value': 8, 'unit': 'grain units'}, {'label': 'Outstanding grain', 'value': 6, 'unit': 'grain units'}, {'label': 'Repaid grain', 'value': 2, 'unit': 'grain units'}, {'label': 'Due in year', 'value': 12, 'unit': 'year'}], 'places': [{'id': 2, 'name': 'Willow Ford', 'role': 'Creditor'}], 'event': aid, 'related_events': [aid]}],
        'leader': {'id': 'office-1', 'label': 'Sena Reed', 'status': 'serving', 'year': 8, 'facts': [], 'people': [{'id': 18, 'name': 'Sena Reed'}], 'claims': [{'person': {'id': 18, 'name': 'Sena Reed'}, 'basis': 'Council nomination', 'support': 7, 'eligible': 12}, {'person': {'id': 11, 'name': 'Mira Alder'}, 'basis': 'Household petition', 'support': 0, 'eligible': 12}], 'event': None},
        'projects': [{'id': 'hall-1', 'label': 'Alder grain hall', 'status': 'planned', 'year': 8, 'progress': 0, 'facts': [{'label': 'Food spent', 'value': 0, 'unit': 'grain units'}, {'label': 'Construction labor', 'value': .12, 'unit': 'fraction'}], 'notes': ['Access: households living in Alder Quay.'], 'event': None}],
        'occupation': {'id': 'occupation-1', 'label': 'Willow Ford', 'status': 'occupying', 'year': 8, 'facts': [{'label': 'Tribute taken', 'value': 2, 'unit': 'grain units'}, {'label': 'Resisters recorded', 'value': 1, 'unit': 'people'}], 'people': [{'id': 12, 'name': 'Tarin Alder'}], 'notes': ['Tarin Alder is recorded as resisting the occupation.'], 'event': None},
    })
    grid = {'width': 8, 'height': 8, 'world_width': 8, 'world_height': 8, 'settlements': places[:1], 'layers': {'sea': [0] * 64, 'elevation': [.3] * 64, 'biome': [0] * 64}, 'source': {'biome_names': ['grassland']}}
    latest = {'available': True, 'recorded_year': 8, 'years': [0, 8], 'latest_year': 8, 'map': {**grid, 'life': {'enabled': True, 'model': 'life-v1', 'year': 8, 'features': features, 'settlements': rows}}}
    starting = {'available': True, 'recorded_year': 0, 'years': [0, 8], 'latest_year': 8, 'map': {**grid, 'life': {**latest['map']['life'], 'year': 0, 'settlements': [rows[0]]}}}
    responses = {'/api/workshop/jobs/fixture/life': latest, '/api/workshop/jobs/fixture/life?year=0': starting, '/api/workshop/jobs/fixture/life?year=8': latest}
    for source in [event, aid]:
        responses[f"/api/workshop/jobs/fixture/events/{source['event_id']}/why"] = {'event': source, 'summary': source['text'], 'contributions': [], 'mechanisms': [], 'links': [], 'people': [{'id': 11, 'label': 'Mira Alder'}], 'places': [places[0]], 'evidence_notes': ['Synthetic recorded evidence; this is not a live history.']}
    proof = {'mode': 'synthetic fixture; all requests intercepted', 'errors': [], 'steps': [], 'screenshots': []}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={'width': 1440, 'height': 1050}, device_scale_factor=1)
        page.on('pageerror', lambda error: proof['errors'].append(str(error)))

        def route(request):
            path = urlparse(request.request.url).path
            if path == '/fixture':
                request.fulfill(body=html, content_type='text/html')
            elif path.removeprefix('/') in {item.name for item in (ROOT / 'web').glob('*.js')} or path == '/world.css':
                request.fulfill(path=str(ROOT / 'web' / path.removeprefix('/')), content_type='text/css' if path.endswith('.css') else 'text/javascript')
            else:
                request.abort()

        def screenshot(name):
            path = args.out / f'{name}.png'
            page.screenshot(path=str(path))
            proof['screenshots'].append(str(path))

        page.route('**/*', route)
        try:
            page.goto('http://localhost:8766/fixture')
            page.wait_for_function('window.ready')
            page.evaluate('(data) => window.responses = data', responses)
            page.locator('#open-fixture').click()
            expect(page.locator('#life-content')).to_be_visible()
            expect(page.locator('#life-place-name')).to_have_text('Alder Quay')
            expect(page.locator('#life-caption')).to_have_text('Recorded people & obligations · year 8')
            expect(page.locator('#life-households-records')).to_contain_text('68%')
            expect(page.locator('#life-obligations-records')).to_contain_text('6 grain units')
            expect(page.locator('#life-leadership-records .life-claim').nth(1)).to_contain_text('0')
            expect(page.locator('#life-construction-records progress')).to_have_attribute('value', '0')
            expect(page.locator('#life-occupation-records')).to_contain_text('Tarin Alder is recorded as resisting')
            assert page.locator('#life-households-records img').count() == 0
            assert page.evaluate('window.injected') is None
            screenshot('life-desktop')
            source = page.locator('#life-households-records .why-event').first
            source.click()
            expect(page.locator('#why-dialog')).to_be_visible()
            expect(page.locator('#why-event')).to_have_text(event['text'])
            assert page.evaluate('window.calls.at(-1)') == '/api/workshop/jobs/fixture/events/41/why'
            screenshot('life-source-desktop')
            page.locator('[data-close="why-dialog"]').click()
            expect(source).to_be_focused()
            expect(page.locator('#life-year')).to_have_value('8')
            page.locator('#life-leadership').scroll_into_view_if_needed()
            screenshot('life-leadership-projects-desktop')
            proof['steps'].append('five record types, declared grain units, nutrition, zero progress and votes, safe text, exact job-scoped Why source and return focus')
            page.locator('#life-settlement').select_option('2')
            expect(page.locator('#life-place-note')).to_contain_text('0 people')
            expect(page.locator('#life-leadership-records')).to_have_text('No leader is recorded in this census.')
            expect(page.locator('#life-location-note')).to_have_text('No coordinates were saved for this settlement. The map shows other recorded places.')
            page.locator('#life-map-panel').evaluate('(item) => item.open = true')
            page.locator('#life-map-panel').scroll_into_view_if_needed()
            screenshot('life-unlocated-settlement')
            page.locator('#life-year').select_option('0')
            expect(page.locator('#life-caption')).to_have_text('Recorded people & obligations · year 0')
            expect(page.locator('#life-settlement')).to_have_value('1')
            expect(page.locator('#life-households-records .life-record')).to_have_count(0)
            page.evaluate('window.delayedYear = 8')
            page.locator('#life-year').select_option('8')
            page.wait_for_function('Boolean(window.waiters[8])')
            page.locator('[data-close="life-dialog"]').click()
            expect(page.locator('#open-fixture')).to_be_focused()
            page.locator('#open-fixture').click()
            expect(page.locator('#life-caption')).to_have_text('Recorded people & obligations · year 8')
            page.evaluate('(data) => window.waiters[8](data)', starting)
            expect(page.locator('#life-caption')).to_have_text('Recorded people & obligations · year 8')
            expect(page.locator('#draft-name')).to_have_value('Untouched working draft')
            proof['steps'].append('year zero, named places, missing historic settlement, focus restoration, stale response and draft preservation')
            page.set_viewport_size({'width': 390, 'height': 844})
            page.locator('#life-content').evaluate('(item) => item.scrollTop = 0')
            screenshot('life-mobile')
            assert page.locator('#life-content').evaluate('(item) => item.scrollWidth <= item.clientWidth + 1')
            page.locator('#life-leadership').scroll_into_view_if_needed()
            screenshot('life-leadership-projects-mobile')
            page.locator('#life-occupation').scroll_into_view_if_needed()
            screenshot('life-occupation-mobile')
            page.locator('#life-map-panel').evaluate('(item) => item.open = true')
            page.locator('#life-map').scroll_into_view_if_needed()
            assert page.locator('[data-close="life-dialog"]').bounding_box()['y'] >= 0
            screenshot('life-location-mobile')
            page.locator('[data-close="life-dialog"]').click()
            page.evaluate('''() => { window.fixtureJob = 'legacy'; window.responses['/api/workshop/jobs/legacy/life'] = { available:false, years:[], message:'No life records were saved for this older world.' }; }''')
            page.locator('#open-fixture').click()
            expect(page.locator('#life-message')).to_have_text('No life records were saved for this older world.')
            expect(page.locator('#life-content')).to_be_hidden()
            expect(page.locator('#life-settlement option')).to_have_count(0)
            expect(page.locator('#life-settlement')).to_be_disabled()
            screenshot('life-legacy-empty-selector')
            page.locator('[data-close="life-dialog"]').click()
            proof['steps'].append('opening an unavailable older job clears the previous world’s visible settlement choices')
            page.evaluate('life.configure({ ecology:true,community:true,life:false }); window.calls = []')
            page.locator('#open-fixture').click()
            expect(page.locator('#life-dialog')).not_to_be_visible()
            assert page.evaluate('window.calls.length') == 0
            proof['steps'].append('mobile fits and close remains visible; other model capabilities cannot enable life requests')
            assert not proof['errors'], proof['errors']
            proof['status'] = 'complete'
        except Exception as error:
            proof['status'] = 'failed'
            proof['failure'] = str(error)
            screenshot('failure')
            raise
        finally:
            (args.out / 'verification.json').write_text(json.dumps(proof, indent=2) + '\n')
            print(json.dumps(proof, indent=2))
            browser.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--fixture', action='store_true', help='Use synthetic records and intercept every request; never reads a live world.')
    mode.add_argument('--job', help='Read an explicitly selected existing job without launching, keeping or resuming it.')
    parser.add_argument('--url', default='http://localhost:8766/world.html')
    parser.add_argument('--legacy-job', help='Existing history without life records, for compatibility verification.')
    parser.add_argument('--require-all', action='store_true', help='Require actual saved records for every inspected feature.')
    parser.add_argument('--require-knowledge', action='store_true', help='Also require real personal beliefs, recorded facts and an exact saved Why source.')
    parser.add_argument('--max-censuses', type=int, default=30, help='Bound the search for actual records in saved censuses.')
    parser.add_argument('--blocked-return-event', type=int, help='Also inspect this exact saved blocked return, its linked project and related flight.')
    parser.add_argument('--blocked-return-flight', type=int, help='The exact flight event resolved from that blocked return’s recorded flight_key.')
    parser.add_argument('--out', type=Path, default=ROOT / 'reports/life-verification/ui-fixtures')
    args = parser.parse_args()
    if (args.blocked_return_event is None) != (args.blocked_return_flight is None):
        parser.error('Supply both the blocked return and its verified exact flight event IDs.')
    args.out.mkdir(parents=True, exist_ok=True)
    (fixture if args.fixture else saved)(args)


if __name__ == '__main__':
    main()
