"""Exercise the real world workshop in a fresh browser and save visual evidence.

Uses the existing cached Playwright tool environment. Start Mores with --paused.
This creates uniquely named settings and one small real workshop run.
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import time
from urllib.parse import urljoin

from playwright.sync_api import sync_playwright, expect


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8765/world.html')
    parser.add_argument('--out', default='reports/world-workshop/browser')
    parser.add_argument('--world', help='Saved world identifier; defaults to the workshop selection')
    parser.add_argument('--min-geography-side', type=int, default=1)
    parser.add_argument('--device-scale', type=float, default=2)
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    errors = []
    geography_requests = []
    name = 'Workshop browser check ' + datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={'width': 1500, 'height': 1020}, device_scale_factor=args.device_scale)
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.on('request', lambda request: geography_requests.append(request.url)
                if '/api/workshop/geography' in request.url else None)
        started_at = time.perf_counter()
        page.goto(args.url, wait_until='networkidle')
        if args.world and page.locator('#world-select').input_value() != args.world:
            page.locator('#world-select').select_option(args.world)
        expect(page.locator('#map-state')).to_contain_text('Draft preview · year 0')
        expect(page.locator('#map-loading')).to_be_hidden()
        initial_load_seconds = round(time.perf_counter() - started_at, 2)
        for ident in ('save-settings', 'run-simulation'):
            box = page.locator('#' + ident).bounding_box()
            assert box and 0 <= box['y'] and box['y'] + box['height'] <= 1020, 'desktop actions are outside the viewport'
        page.screenshot(path=str(out/'atlas-desktop.png'), full_page=True)

        # Choose a real land cell using the renderer's fit-to-world projection.
        world = page.locator('#world-select').input_value()
        response = page.request.get(urljoin(args.url, '/api/workshop/map'), params={'world': world})
        assert response.ok, response.text()
        data = response.json()
        assert min(data['width'], data['height']) >= args.min_geography_side, 'native geography was reduced'
        sea = data['layers']['sea']
        geography_bytes = 0
        if isinstance(sea, dict):
            geography = page.request.get(urljoin(args.url, data['geography_url']))
            assert geography.ok, geography.text()
            packed = geography.body()
            geography_bytes = len(packed)
            assert sea['dtype'] == 'uint8' and sea['length'] == data['width'] * data['height']
            sea = memoryview(packed)[sea['offset']:sea['offset'] + sea['length']]
            assert len(sea) == data['width'] * data['height']
        cell = next(i for i, is_sea in enumerate(sea) if not is_sea and i > data['width'] * data['height'] // 3)
        canvas = page.locator('#world-map')
        size = canvas.bounding_box()
        ratio = data['world_width'] / data['world_height']
        height = min((size['width'] - 64) / ratio, size['height'] - 57)
        width = height * ratio
        canvas.click(position={
            'x': (size['width'] - width) / 2 + (cell % data['width'] + .5) / data['width'] * width,
            'y': (size['height'] - height) / 2 - 4 + (cell // data['width'] + .5) / data['height'] * height,
        })
        expect(page.locator('#region-description')).to_contain_text('Region')
        assert page.locator('#region-facts dd').count() >= 4
        for _ in range(3):
            page.locator('#zoom-in').click()
        page.locator('#atlas').screenshot(path=str(out/'terrain-detail-retina.png'))
        page.locator('#zoom-reset').click()
        page.locator('#map-layer').select_option('temperature')
        expect(page.locator('#legend-title')).to_contain_text('TEMPERATURE')
        page.locator('#preview-year').fill('20')
        page.locator('#preview-button').click()
        expect(page.locator('#map-state')).to_contain_text('year 20')
        page.locator('#atlas').screenshot(path=str(out/'climate-retina.png'))

        climate = page.locator('.settings-group').filter(has=page.locator('#setting-weather-amplitude'))
        climate.locator('summary').click()
        page.locator('#setting-weather-amplitude').fill('0.55')
        page.locator('#setting-run-years').fill('3')
        page.locator('#run-name').fill(name)
        expect(page.locator('#map-state')).to_contain_text('needs update')
        page.locator('#preview-button').click()
        expect(page.locator('#map-state')).to_contain_text('year 20')
        page.locator('#save-settings').click()
        expect(page.locator('#draft-status')).to_have_text('Settings saved')
        download_url = page.locator('#save-result a').get_attribute('href')
        download = page.request.get(download_url)
        assert download.ok, download.text()
        assert 'amplitude = 0.55' in download.text()
        (out/'saved-settings.toml').write_text(download.text())

        # A rejected start must not leave an older run's Complete panel visible.
        page.route('**/api/workshop/run', lambda route: route.fulfill(
            status=503, content_type='application/json', body='{"detail":"Verification: start unavailable"}'))
        page.locator('#run-simulation').click()
        expect(page.locator('#run-status')).to_have_text('Could not start')
        expect(page.locator('#run-description')).to_have_text('Verification: start unavailable')
        expect(page.locator('#run-results a')).to_have_count(0)
        page.unroute('**/api/workshop/run')
        page.route('**/api/workshop/run', lambda route: route.fulfill(
            status=503, content_type='text/plain', body='Temporary server failure'))
        page.locator('#run-simulation').click()
        expect(page.locator('#run-status')).to_have_text('Could not start')
        expect(page.locator('#run-description')).to_have_text('Request failed (503). Please try again.')
        page.unroute('**/api/workshop/run')

        with page.expect_response(lambda response: response.request.method == 'POST'
                                  and response.url.endswith('/api/workshop/run')) as started:
            page.locator('#run-simulation').click()
        start_response = started.value
        assert start_response.ok, start_response.text()
        job_id = start_response.json()['id']
        expect(page.locator('#run-heading')).to_have_text(name)
        expect(page.locator('#run-status')).to_have_text('Complete', timeout=45000)
        snapshot_url = urljoin(args.url, f'/api/workshop/jobs/{job_id}/snapshot')
        expect(page.locator('#run-results a').first).to_have_attribute('href', snapshot_url)
        expect(page.locator('#map-state')).to_have_text('Run result · year 3')
        snapshot_response = page.request.get(snapshot_url)
        assert snapshot_response.ok, snapshot_response.text()
        snapshot = snapshot_response.json()
        assert snapshot['year'] == 3 and len(snapshot['settlements']) > 0
        assert all(len(s['weather']['seasons']) == 4 for s in snapshot['settlements'])
        page.locator('#map-layer').select_option('terrain')
        page.locator('#atlas').scroll_into_view_if_needed()
        page.screenshot(path=str(out/'completed-run-desktop.png'), full_page=True)
        # Climate and society changes must reuse the native geography download.
        requests_before_reload = len(geography_requests)
        if geography_bytes and not args.world:
            assert requests_before_reload == 1, geography_requests
        # Reload is a new client: run results must survive without in-memory UI state.
        page.reload(wait_until='networkidle')
        expect(page.locator('#recent-runs')).to_contain_text(name)
        expect(page.locator('#run-heading')).to_have_text(name)
        expect(page.locator('#run-status')).to_have_text('Complete')
        expect(page.locator('#run-results a').first).to_have_attribute('href', snapshot_url)
        page.locator('.open-run').click()
        expect(page.locator('#map-state')).to_have_text('Run result · year 3')
        expect(page.locator('#setting-weather-amplitude')).to_have_value('0.55')
        expect(page.locator('#setting-run-years')).to_have_value('3')

        page.set_viewport_size({'width': 390, 'height': 844})
        page.locator('#settings-toggle').click()
        expect(page.locator('#settings-content')).to_be_hidden()
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), 'mobile view overflows horizontally'
        page.screenshot(path=str(out/'atlas-mobile.png'), full_page=True)
        browser.close()
    assert not errors, errors
    report = {'browser_errors': errors, 'settings_saved': True, 'background_run_year': snapshot['year'],
              'settlements': len(snapshot['settlements']), 'survives_reload': True,
              'desktop': [1500, 1020], 'mobile': [390, 844], 'horizontal_overflow': False,
              'device_scale': args.device_scale, 'native_geography': [data['width'], data['height']],
              'geography_bytes': geography_bytes, 'geography_requests_before_reload': requests_before_reload,
              'initial_load_seconds': initial_load_seconds,
              'job_id': job_id, 'run_name': name, 'restores_run_settings': True,
              'snapshot_url': snapshot_url, 'settings_url': download_url}
    (out/'verification.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
