"""Verify living landscape and recorded explanations in a fresh workshop browser.

The default inspects existing jobs without starting, keeping or changing a run.
--launch explicitly permits one bounded new ecology run and Keep through the UI.
Use the cached Playwright environment; this script installs nothing.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
from urllib.parse import urljoin, urlparse

from playwright.sync_api import Error, expect, sync_playwright


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('jobs', nargs='*', help='Existing kept workshop job IDs.')
    parser.add_argument('--url', default='http://localhost:8766/world.html')
    parser.add_argument('--out', type=Path, default=Path('reports/living-world-verification/browser'))
    parser.add_argument('--autopilot', help='Existing completed Autopilot with source events.')
    parser.add_argument('--legacy-job', help='Existing run without recorded ecology.')
    parser.add_argument('--legacy-url', help='Explicit local older-server URL for a separate fresh, read-only capability-gate check.')
    parser.add_argument('--require-ecology-link', action='store_true', help='Require and follow a real food-shortage → recorded harvest-source link.')
    parser.add_argument('--require-society', action='store_true', help='Verify recorded responses, food costs and exchange status.')
    parser.add_argument('--require-food-trade', action='store_true', help='Require an actual saved food transfer, searching recorded years if necessary.')
    parser.add_argument('--require-biodiversity', action='store_true', help='Verify named land/water species, crop threats and local stocks.')
    parser.add_argument('--require-food-conflict', action='store_true', help='Require a recorded shortage-contributed war and follow its exact shortage source.')
    parser.add_argument('--history-limit', type=int, default=10000, help='Maximum history events scanned for exact source chains (100–100000).')
    parser.add_argument('--previous-ecology-job', help='Earlier living-v1 job whose snapshots have no society or biodiversity data.')
    parser.add_argument('--launch', action='store_true', help='Explicitly start and keep one new bounded ecology run using the visible controls.')
    parser.add_argument('--years', type=int, default=20)
    args = parser.parse_args()
    if not args.jobs and not args.launch:
        parser.error('Supply existing job IDs, or explicitly select --launch.')
    if not 1 <= args.years <= 100:
        parser.error('--years must be from 1 to 100 for this bounded verification.')
    if not 100 <= args.history_limit <= 100000:
        parser.error('--history-limit must be from 100 to 100000.')
    destination = urlparse(args.url)
    if destination.hostname not in ('localhost', '127.0.0.1') or destination.port == 8765:
        parser.error('Use the local World Workshop, preserving the separate original viewer.')
    args.out.mkdir(parents=True, exist_ok=True)
    proof = {'mode': 'explicit launch' if args.launch else 'read only', 'jobs': [], 'browser_errors': [], 'blocked_mutations': []}

    def evidence(step, **values):
        proof.setdefault('steps', []).append({'step': step, **values})
        (args.out / 'verification.json').write_text(json.dumps(proof, indent=2) + '\n')
        print(json.dumps({'step': step, **values}), flush=True)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={'width': 1500, 'height': 1000}, device_scale_factor=1)
        page.set_default_timeout(30000)
        page.on('pageerror', lambda error: proof['browser_errors'].append(str(error)))

        def guard(route):
            request = route.request
            path = urlparse(request.url).path
            if request.method not in ('GET', 'HEAD') and path != '/api/workshop/preview':
                if not (args.launch and (path == '/api/workshop/run' or path.endswith('/keep'))):
                    proof['blocked_mutations'].append(path)
                    route.abort()
                    return
            route.continue_()

        page.route('**/api/workshop/**', guard)

        def read(path):
            response = page.request.get(urljoin(args.url, path))
            assert response.ok, f'{response.status}: {response.text()}'
            return response.json()

        def draft():
            return page.evaluate('''() => ({
              fields: [...document.querySelectorAll('#settings-form input, #settings-form select')].map(item => [item.id, item.value, item.checked, item.disabled]),
              year: document.getElementById('preview-year').value,
              state: document.getElementById('map-state').textContent,
              caption: document.getElementById('living-map-note').textContent,
              map: document.getElementById('world-map').toDataURL()
            })''')

        def library(job):
            page.locator('#open-library').click()
            expect(page.locator('#refresh-library')).to_be_enabled()
            page.locator('[data-library-tab="jobs"]').click()
            page.locator('#library-search').fill(job)
            card = page.locator('#library-items .library-card')
            expect(card).to_have_count(1)
            return card

        def why(button):
            ident, job = button.get_attribute('data-event-id'), button.get_attribute('data-job-id')
            with page.expect_response(lambda value: value.url.endswith(f'/jobs/{job}/events/{ident}/why')) as pending:
                button.click()
            response = pending.value
            assert response.ok, response.text()
            data = response.json()
            expect(page.locator('#why-content')).to_be_visible()
            assert page.locator('#why-content').evaluate('(item) => item.scrollTop') == 0, 'A new explanation opened partway down an earlier event.'
            expect(page.locator('#why-citation')).to_contain_text(f'Event {ident}')
            assert data['event']['event_id'] == int(ident)
            assert data['event']['citation']['event_id'] == int(ident)
            expect(page.locator('#why-event')).to_have_text(data['event']['text'])
            if data.get('map') and data.get('places'):
                expect(page.locator('#why-map-panel')).to_be_visible(timeout=60000)
                assert page.locator('#why-map').evaluate('(canvas) => canvas.width > 0 && canvas.height > 0')
            if not data['links']:
                expect(page.locator('#why-links')).to_contain_text('No explicit event links')
            assert page.locator('#why-content script').count() == 0
            return data

        def recorded_year(job, data):
            year = data['recorded_year']
            if page.locator('#ecology-year').input_value() != str(year):
                page.locator('#ecology-year').select_option(str(year))
            expect(page.locator('#ecology-caption')).to_contain_text(f'Recorded landscape · year {year:,}')
            expect(page.locator('#ecology-content')).to_be_visible(timeout=60000)

        def additions(job, landscape, mobile=False):
            ecology = landscape['map']['ecology']
            suffix = 'mobile' if mobile else 'desktop'
            if args.require_society or args.require_food_trade:
                assert ecology.get('society', {}).get('enabled'), 'This snapshot has no recorded society model.'
                data = landscape
                place = next((item for item in ecology['settlements'] if item.get('policy', {}).get('choice') not in (None, 'none')), None)
                for year in reversed(landscape['years']):
                    if place:
                        break
                    data = read(f'/api/workshop/jobs/{job}/ecology?year={year}')
                    place = next((item for item in data['map']['ecology']['settlements'] if item.get('policy', {}).get('choice') not in (None, 'none')), None)
                assert place, 'No recorded active response exists in the saved censuses.'
                response_year = data['recorded_year']
                recorded_year(job, data)
                page.locator('#ecology-settlement').select_option(str(place['id']))
                expect(page.locator('#ecology-response-label')).to_have_text(place['policy']['label'])
                expect(page.locator('#ecology-response-reason')).to_have_text(place['policy']['reason'])
                expect(page.locator('#ecology-response-year')).to_contain_text(f"year {place['policy']['since']:,}")
                expect(page.locator('#ecology-policy-facts')).to_contain_text('%')
                expect(page.locator('#ecology-exchange-facts')).to_contain_text('Planned consumption after rationing')
                expect(page.locator('#ecology-exchange-facts')).to_contain_text('Food conserved by rationing')
                expect(page.locator('#ecology-settlement-facts')).to_contain_text('Unmet food need')
                if place.get('trade_status'):
                    expect(page.locator('#ecology-trade-note')).to_contain_text(place['trade_status'])
                page.locator('#ecology-response').screenshot(path=str(args.out / f'{job}-response-{suffix}.png'))
                if args.require_food_trade:
                    data = landscape
                    transfer_place = next((item for item in ecology['settlements'] if item.get('trade')), None)
                    for year in reversed(landscape['years']):
                        if transfer_place:
                            break
                        data = read(f'/api/workshop/jobs/{job}/ecology?year={year}')
                        transfer_place = next((item for item in data['map']['ecology']['settlements'] if item.get('trade')), None)
                    assert transfer_place, 'No actual food transfer exists in the saved censuses.'
                    recorded_year(job, data)
                    page.locator('#ecology-settlement').select_option(str(transfer_place['id']))
                    expect(page.locator('#ecology-trade-rows tr')).to_have_count(len(transfer_place['trade']))
                    expect(page.locator('#ecology-trade-rows')).to_contain_text('person-years of food')
                    expect(page.locator('#ecology-trade-note')).to_contain_text('Imports show food received; exports show food sent.')
                    expect(page.locator('#ecology-trade-note')).to_contain_text('Payments calculated from recorded price and food dispatched.')
                    payment_text = []
                    for index, transfer in enumerate(transfer_place['trade']):
                        dispatched = transfer['food'] + (transfer['transport_loss'] if transfer['direction'] == 'import' else 0)
                        payment = dispatched * transfer['price']
                        expected = page.evaluate('(value) => new Intl.NumberFormat(undefined, value !== 0 && Math.abs(value) < .01 ? {maximumSignificantDigits: 3} : {maximumFractionDigits: 2}).format(value)', payment) + ' wealth units'
                        expect(page.locator('#ecology-trade-rows tr').nth(index).locator('td').last).to_have_text(expected)
                        payment_text.append(expected)
                    page.locator('#ecology-exchange').screenshot(path=str(args.out / f'{job}-exchange-{suffix}.png'))
                    page.locator('#ecology-trade-table').scroll_into_view_if_needed()
                    page.locator('#ecology-dialog').screenshot(path=str(args.out / f'{job}-food-transfers-{suffix}.png'))
                    if mobile:
                        page.locator('#ecology-trade-table').focus()
                        for _ in range(12):
                            page.locator('#ecology-trade-table').press('ArrowRight')
                        expect(page.locator('#ecology-trade-rows tr').first.locator('td').last).to_be_in_viewport(ratio=.8)
                        page.locator('#ecology-dialog').screenshot(path=str(args.out / f'{job}-payment-mobile.png'))
                    evidence('recorded_food_transfer_visible', job=job, year=data['recorded_year'], settlement=transfer_place['id'], transfers=transfer_place['trade'], displayed_payments=payment_text, viewport=suffix)
                evidence('recorded_response_and_food_costs_visible', job=job, year=response_year, settlement=place['id'], policy=place['policy'], viewport=suffix)
            if args.require_biodiversity:
                recorded_year(job, landscape)
                biodiversity = ecology.get('biodiversity', {})
                assert biodiversity.get('enabled'), 'This snapshot has no recorded biodiversity.'
                for habitat in ('land', 'water'):
                    species = next((item for item in biodiversity['species'] if item['habitat'] == habitat), None)
                    assert species, f'No catalog species has {habitat} habitat.'
                    page.locator('#ecology-layer').select_option('species:' + species['id'])
                    expect(page.locator('#ecology-legend')).to_contain_text(species['label'])
                    expect(page.locator('#ecology-legend')).to_contain_text(species['unit'])
                    expect(page.locator('#ecology-species-description')).to_contain_text(species['description'])
                    page.locator('#ecology-map').scroll_into_view_if_needed()
                    page.locator('#ecology-dialog').screenshot(path=str(args.out / f'{job}-{habitat}-species-{suffix}.png'))
                for layer in ('pests', 'crop_disease'):
                    page.locator('#ecology-layer').select_option(layer)
                    expect(page.locator('#ecology-legend')).to_contain_text(ecology['units'][layer])
                place = next((item for item in ecology['settlements'] if item.get('biodiversity', {}).get('species')), None)
                assert place, 'No local species were recorded.'
                page.locator('#ecology-settlement').select_option(str(place['id']))
                expect(page.locator('#ecology-local-species')).to_contain_text(place['biodiversity']['species'][0]['label'])
                expect(page.locator('#ecology-biodiversity-facts')).to_contain_text('Food lost to crop disease')
                page.locator('#ecology-biodiversity').screenshot(path=str(args.out / f'{job}-local-species-{suffix}.png'))
                page.locator('#ecology-biodiversity-facts').scroll_into_view_if_needed()
                page.locator('#ecology-dialog').screenshot(path=str(args.out / f'{job}-crop-threats-{suffix}.png'))
                evidence('regional_and_local_species_visible', job=job, year=landscape['recorded_year'], species=len(biodiversity['species']), settlement=place['id'], viewport=suffix)

        try:
            page.goto(args.url, wait_until='networkidle')
            expect(page.locator('#map-loading')).to_be_hidden(timeout=60000)
            catalog = read('/api/workshop')
            assert catalog['capabilities']['ecology'] and catalog['capabilities']['explanations']
            expect(page.locator('#setting-ecology-enabled')).to_be_visible()
            page.locator('#setting-ecology-enabled').check()
            if args.require_society or args.require_food_trade:
                page.locator('#setting-ecology-society_enabled').check()
            if args.require_biodiversity:
                page.locator('#setting-ecology-biodiversity_enabled').check()

            page.locator('#setting-ecology-enabled').check()
            page.locator('#preview-year').fill('13')
            page.locator('#preview-button').click()
            expect(page.locator('#map-state')).to_have_text('Draft preview · year 13', timeout=60000)
            expect(page.locator('#living-map-note')).to_contain_text('Starting landscape · year 0')
            page.locator('#map-layer').select_option('flowers')
            expect(page.locator('#legend-title')).to_contain_text('cover fraction')
            page.screenshot(path=str(args.out / 'starting-landscape-desktop.png'), full_page=True)
            page.locator('#setting-ecology-enabled').uncheck()
            page.locator('#preview-button').click()
            expect(page.locator('#map-loading')).to_be_hidden(timeout=60000)
            expect(page.locator('#map-layer')).to_have_value('terrain')
            expect(page.locator('#living-map-note')).to_be_hidden()
            assert page.locator('#map-layer option[value="trees"]').is_disabled()
            page.locator('#setting-ecology-enabled').check()
            page.locator('#preview-year').fill('0')
            page.locator('#preview-button').click()
            expect(page.locator('#map-state')).to_have_text('Draft preview · year 0', timeout=60000)
            expect(page.locator('#living-map-note')).to_contain_text('Starting landscape · year 0')
            evidence('preview_year_units_and_disabled_layers_verified', climate_year=13, ecology_year=0)
            if args.require_biodiversity:
                assert page.locator('#map-species-layers option').count() > 0
                page.locator('#map-layer').select_option(page.locator('#map-species-layers option').first.get_attribute('value'))
                page.locator('#setting-ecology-biodiversity_enabled').uncheck()
                with page.expect_response(lambda response: response.url.endswith('/api/workshop/preview')) as pending:
                    page.locator('#preview-button').click()
                assert pending.value.ok
                expect(page.locator('#map-layer')).to_have_value('terrain')
                expect(page.locator('#map-species-layers option')).to_have_count(0)
                assert page.locator('#map-layer option[value="pests"]').is_disabled()
                page.locator('#setting-ecology-biodiversity_enabled').check()
                with page.expect_response(lambda response: response.url.endswith('/api/workshop/preview')) as pending:
                    page.locator('#preview-button').click()
                assert pending.value.ok
                expect(page.locator('#map-species-layers option').first).to_be_attached()
                evidence('disabled_biodiversity_removes_species_and_crop_threats')

            if args.launch:
                page.locator('#setting-ecology-enabled').check()
                page.locator('#setting-run-years').fill(str(args.years))
                page.locator('#run-name').fill('Living verification ' + datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S'))
                with page.expect_response(lambda value: value.url.endswith('/api/workshop/run')) as pending:
                    page.locator('#run-simulation').click()
                assert pending.value.ok, pending.value.text()
                job = pending.value.json()['id']
                evidence('bounded_run_started', job=job, years=args.years)
                expect(page.locator('#run-status')).to_have_text('Complete', timeout=300000)
                expect(page.locator('#keep-history')).to_be_enabled()
                page.locator('#keep-history').click()
                expect(page.locator('#keep-badge')).to_have_text('Kept', timeout=300000)
                args.jobs.append(job)

            page.locator('#run-name').fill('Unsaved living landscape verification draft')
            before = draft()
            for job in args.jobs:
                landscape = read(f'/api/workshop/jobs/{job}/ecology')
                assert landscape['available'] and landscape['map']['ecology']['enabled']
                card = library(job)
                card.get_by_role('button', name='Living landscape', exact=True).click()
                expect(page.locator('#ecology-content')).to_be_visible(timeout=60000)
                expect(page.locator('#ecology-caption')).to_contain_text(f"Recorded landscape · year {landscape['recorded_year']:,}")
                for layer in ('trees', 'flowers', 'wildlife', 'pollinators', 'fish', 'crops', 'pasture'):
                    page.locator('#ecology-layer').select_option(layer)
                    assert page.locator('#ecology-legend').inner_text()
                expect(page.locator('#ecology-settlement-facts')).to_contain_text('Food reserves')
                expect(page.locator('#ecology-settlement-facts')).to_contain_text('Cereals')
                expect(page.locator('#ecology-settlement-facts')).to_contain_text('person-years')
                additions(job, landscape)
                years = landscape['years']
                page.locator('#ecology-year').select_option(str(years[0]))
                expect(page.locator('#ecology-caption')).to_contain_text(f'Recorded landscape · year {years[0]:,}')
                page.locator('#ecology-layer').select_option('crops')
                page.locator('#ecology-dialog').screenshot(path=str(args.out / f'{job}-ecology-desktop.png'))
                page.locator('#ecology-settlement').scroll_into_view_if_needed()
                page.locator('#ecology-dialog').screenshot(path=str(args.out / f'{job}-food-desktop.png'))
                page.locator('[data-close="ecology-dialog"]').click()
                expect(card.get_by_role('button', name='Living landscape', exact=True)).to_be_focused()
                assert draft() == before, 'Historical ecology changed the working draft or main map.'
                card.get_by_role('button', name='View run', exact=True).click()
                expect(page.locator('#library-dialog')).not_to_be_visible()
                expect(page.locator('#keep-badge')).to_have_text('Kept', timeout=60000)
                page.locator('#open-history').click()
                expect(page.locator('#history-events .why-event').first).to_be_visible()
                history = read(f'/api/workshop/jobs/{job}/history')
                def linked_shortage():
                    return next((event for event in history['events'] if event['type'] == 'food_shortage' and any(str(link.get('source_key', '')).endswith(':harvest_failure') for link in event.get('detail', {}).get('links', []))), None)
                def linked_conflict():
                    return next((event for event in history['events'] if event['type'] == 'settlement_conquered' and event.get('detail', {}).get('shortage_contributed') is True and event.get('detail', {}).get('links')), None)
                if args.require_ecology_link or args.require_food_conflict:
                    page.locator('#history-search').fill('food_shortage' if args.require_ecology_link else 'settlement_conquered')
                while ((args.require_ecology_link and not linked_shortage()) or (args.require_food_conflict and not linked_conflict())) and history['next_offset'] is not None and len(history['events']) < args.history_limit:
                    if page.locator('#history-more').inner_text() == 'Show more matching events':
                        page.locator('#history-more').click()
                        continue
                    with page.expect_response(lambda value: '/history?offset=' in value.url) as pending:
                        page.locator('#history-more').click()
                    assert pending.value.ok, pending.value.text()
                    earlier = pending.value.json()
                    history['events'].extend(earlier['events'])
                    history['next_offset'] = earlier['next_offset']
                if args.require_food_conflict:
                    conflict = linked_conflict()
                    assert conflict, 'No explicitly shortage-contributed conflict found within the bounded history scan.'
                    page.locator('#history-search').fill(conflict['text'])
                    conflict_button = page.locator(f'#history-events .why-event[data-event-id="{conflict["event_id"]}"]')
                    conflict_why = why(conflict_button)
                    assert conflict_why['event']['event_id'] == conflict['event_id']
                    assert conflict_why['conflict']['instigator'] == conflict['detail']['instigator']
                    assert conflict_why['conflict']['intended_target'] == conflict['detail']['intended_target']
                    assert conflict_why['conflict']['winner'] == conflict['other']
                    assert conflict_why['conflict']['loser'] == conflict['settlement']
                    expect(page.locator('#why-mechanisms')).to_contain_text(f"Settlement {conflict['detail']['instigator']} started the attack on settlement {conflict['detail']['intended_target']}")
                    expect(page.locator('#why-notes')).to_contain_text('would not have started this war at the base rate')
                    shortage_link = next((link for link in conflict_why['links'] if link['event']['type'] == 'food_shortage'), None)
                    assert shortage_link, 'Recorded food pressure did not resolve to its exact shortage source.'
                    for driver in conflict_why['contributions']:
                        expect(page.locator('#why-contributions')).to_contain_text(driver['label'])
                    expect(page.locator('#why-contributions')).to_contain_text('person-years of food')
                    page.locator('#why-dialog').screenshot(path=str(args.out / f'{job}-food-conflict-desktop.png'))
                    source_why = why(page.locator(f'#why-links .why-event[data-event-id="{shortage_link["event"]["event_id"]}"]'))
                    assert source_why['event']['citation']['run_id'] == conflict_why['event']['citation']['run_id']
                    assert source_why['event']['type'] == 'food_shortage'
                    page.locator('#why-dialog').screenshot(path=str(args.out / f'{job}-conflict-shortage-source.png'))
                    page.locator('[data-close="why-dialog"]').click()
                    expect(conflict_button).to_be_focused()
                    evidence('recorded_shortage_contributed_conflict_followed', job=job, conflict=conflict['event_id'], instigator=conflict['detail']['instigator'], intended_target=conflict['detail']['intended_target'], outcome_loser=conflict['settlement'], outcome_winner=conflict['other'], shortage=source_why['event']['event_id'])
                preferred = linked_shortage()
                if args.require_ecology_link:
                    assert preferred, 'No explicitly linked food shortage found within the bounded history scan.'
                repeated = preferred['type'] if preferred else Counter(event['type'] for event in history['events']).most_common(1)[0][0]
                query = preferred['text'] if preferred else repeated
                page.locator('#history-search').fill(query)
                buttons = page.locator('#history-events .why-event')
                source_button = page.locator(f'#history-events .why-event[data-event-id="{preferred["event_id"]}"]') if preferred else buttons.first
                explanation = why(source_button)
                page.locator('#why-dialog').screenshot(path=str(args.out / f'{job}-why-desktop.png'))
                if preferred:
                    assert explanation['links'], 'The saved source reference did not resolve to an event.'
                    assert any(value['kind'] == 'recorded_driver' for value in explanation['contributions'])
                    expect(page.locator('#why-contributions')).to_contain_text('person-years')
                    expect(page.locator('#why-mechanisms')).to_contain_text('Before:')
                    first_link = next(link for link in explanation['links'] if link['event']['type'] == 'harvest_failure')
                    linked = why(page.locator(f'#why-links .why-event[data-event-id="{first_link["event"]["event_id"]}"]'))
                    assert linked['event']['event_id'] == first_link['event']['event_id']
                    assert linked['event']['citation']['run_id'] == explanation['event']['citation']['run_id']
                    assert linked['event']['type'] == 'harvest_failure'
                    expect(page.locator('#why-mechanisms')).to_contain_text('Recorded threshold:')
                    expect(page.locator('#why-mechanisms')).to_contain_text('normal')
                    page.locator('#why-dialog').screenshot(path=str(args.out / f'{job}-recorded-harvest-source.png'))
                    if linked.get('map') and linked.get('places'):
                        page.locator('#why-map-panel').scroll_into_view_if_needed()
                        page.locator('#why-dialog').screenshot(path=str(args.out / f'{job}-recorded-places.png'))
                    evidence('exact_ecological_link_followed', job=job, shortage_event=explanation['event']['event_id'], source_event=linked['event']['event_id'], relationship=first_link['relationship'])
                page.locator('[data-close="why-dialog"]').click()
                expect(source_button).to_be_focused()
                expect(page.locator('#history-search')).to_have_value(query)
                assert draft() == before, 'Event explanation changed the working draft.'
                page.locator('#history-search').fill(repeated)

                # Hold one request after opening, then close and inspect another.
                # An aborted or late response must never replace the second event.
                held = []
                def delay_first(route):
                    if not held:
                        held.append(route)
                    else:
                        route.continue_()
                page.route('**/events/*/why', delay_first)
                buttons.first.click()
                expect(page.locator('#why-dialog')).to_be_visible()
                expect(page.locator('#why-message')).to_contain_text('Opening')
                page.keyboard.press('Escape')
                expect(page.locator('#why-dialog')).not_to_be_visible()
                second = buttons.nth(min(1, buttons.count() - 1))
                second_data = why(second)
                if held:
                    try:
                        held[0].fulfill(status=200, content_type='application/json', body=json.dumps(explanation))
                    except Error:
                        pass  # AbortController may have already cancelled it.
                expect(page.locator('#why-event')).to_have_text(second_data['event']['text'])
                page.unroute('**/events/*/why', delay_first)
                page.set_viewport_size({'width': 390, 'height': 844})
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                assert page.locator('#why-dialog').evaluate('(item) => item.scrollWidth <= item.clientWidth')
                page.locator('#why-dialog').screenshot(path=str(args.out / f'{job}-why-mobile.png'))
                page.locator('[data-close="why-dialog"]').click()
                expect(second).to_be_focused()
                page.locator('[data-close="history-dialog"]').click()
                card = library(job)
                card.get_by_role('button', name='Living landscape', exact=True).click()
                expect(page.locator('#ecology-content')).to_be_visible(timeout=60000)
                assert page.locator('#ecology-dialog').evaluate('(item) => item.scrollWidth <= item.clientWidth')
                additions(job, landscape, mobile=True)
                assert page.locator('#ecology-dialog').evaluate('(item) => item.scrollWidth <= item.clientWidth')
                page.locator('#ecology-dialog').screenshot(path=str(args.out / f'{job}-ecology-mobile.png'))
                page.locator('#ecology-settlement').scroll_into_view_if_needed()
                page.locator('#ecology-dialog').screenshot(path=str(args.out / f'{job}-food-mobile.png'))
                page.locator('[data-close="ecology-dialog"]').click()
                page.locator('[data-close="library-dialog"]').click()
                page.set_viewport_size({'width': 1500, 'height': 1000})
                before = draft()
                proof['jobs'].append({'id': job, 'recorded_years': years, 'event_id': explanation['event']['event_id']})
                evidence('historical_ecology_and_why_verified', job=job, draft_preserved=True, exact_citation=True, late_response_ignored=True, focus_restored=True)

            if args.previous_ecology_job:
                previous = read(f'/api/workshop/jobs/{args.previous_ecology_job}/ecology')
                assert previous['available']
                assert not previous['map']['ecology'].get('society', {}).get('enabled')
                assert not previous['map']['ecology'].get('biodiversity', {}).get('enabled')
                card = library(args.previous_ecology_job)
                card.get_by_role('button', name='Living landscape', exact=True).click()
                expect(page.locator('#ecology-content')).to_be_visible(timeout=60000)
                for section in ('response', 'exchange', 'biodiversity'):
                    expect(page.locator('#ecology-' + section)).to_be_hidden()
                expect(page.locator('#ecology-layer option[value^="species:"]')).to_have_count(0)
                expect(page.locator('#ecology-layer option[value="pests"]')).to_have_count(0)
                page.locator('[data-close="ecology-dialog"]').click()
                page.locator('[data-close="library-dialog"]').click()
                evidence('previous_living_world_has_no_invented_society_or_species', job=args.previous_ecology_job)

            if args.legacy_job:
                card = library(args.legacy_job)
                card.get_by_role('button', name='Living landscape', exact=True).click()
                data = read(f'/api/workshop/jobs/{args.legacy_job}/ecology')
                assert data['available'] is False
                expect(page.locator('#ecology-message')).to_have_text(data['message'])
                expect(page.locator('#ecology-content')).to_be_hidden()
                page.locator('[data-close="ecology-dialog"]').click()
                page.locator('[data-close="library-dialog"]').click()
                evidence('legacy_ecology_honestly_unavailable', job=args.legacy_job)

            if args.autopilot:
                page.goto(args.url + '?autopilot=' + args.autopilot, wait_until='networkidle')
                expect(page.locator('#autopilot-report')).to_be_visible(timeout=60000)
                before = draft()
                page.locator('.autopilot-evidence').first.locator('summary').click()
                source = page.locator('.autopilot-evidence .why-event').first
                data = why(source)
                current = read('/api/workshop/autopilot/' + args.autopilot)
                assert source.get_attribute('data-job-id') == current['job_id']
                page.locator('[data-close="why-dialog"]').click()
                expect(source).to_be_focused()
                assert draft() == before
                evidence('autopilot_source_explanation_verified', job=current['job_id'], event=data['event']['event_id'])

            if args.legacy_url:
                legacy_address = urlparse(args.legacy_url)
                assert legacy_address.hostname in ('localhost', '127.0.0.1'), 'The compatibility check requires a local application.'
                legacy_context = browser.new_context(viewport={'width': 1280, 'height': 900})
                legacy = legacy_context.new_page()
                paths = []
                legacy.on('pageerror', lambda error: proof['browser_errors'].append(str(error)))
                legacy.on('request', lambda request: paths.append(urlparse(request.url).path))
                def legacy_guard(route):
                    if route.request.method not in ('GET', 'HEAD') and urlparse(route.request.url).path != '/api/workshop/preview':
                        proof['blocked_mutations'].append(urlparse(route.request.url).path)
                        route.abort()
                    else:
                        route.continue_()
                legacy.route('**/api/workshop/**', legacy_guard)
                legacy.goto(args.legacy_url, wait_until='networkidle')
                expect(legacy.locator('#map-loading')).to_be_hidden(timeout=60000)
                result = legacy.request.get(urljoin(args.legacy_url, '/api/workshop'))
                assert result.ok
                capabilities = result.json().get('capabilities', {})
                assert not capabilities.get('ecology') and not capabilities.get('explanations')
                expect(legacy.locator('#setting-ecology-enabled')).to_have_count(0)
                expect(legacy.locator('#map-layer option[value="trees"]')).to_have_count(0)
                expect(legacy.locator('.open-ecology')).to_have_count(0)
                legacy.locator('#preview-year').fill('7')
                with legacy.expect_response(lambda response: response.url.endswith('/api/workshop/preview')) as pending:
                    legacy.locator('#preview-button').click()
                assert pending.value.ok, pending.value.text()
                assert 'geography_sha256' not in pending.value.request.post_data_json
                expect(legacy.locator('#map-state')).to_have_text('Draft preview · year 7')
                assert not any(path.endswith('/ecology') or path.endswith('/why') for path in paths)
                legacy.screenshot(path=str(args.out / 'legacy-capability-gate.png'), full_page=True)
                legacy_context.close()
                evidence('legacy_server_capability_gate_verified', unsupported_requests=False, simulation_controls_used=False)

            assert not proof['browser_errors'], proof['browser_errors']
            assert not proof['blocked_mutations'], proof['blocked_mutations']
            evidence('complete', complete=True)
        except Exception as error:
            page.screenshot(path=str(args.out / 'failure.png'), full_page=True)
            evidence('failed', error=str(error))
            raise
        finally:
            browser.close()


if __name__ == '__main__':
    main()
