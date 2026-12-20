"""Check the current workshop UI against an older, still-running local backend.

Only reads geography and requests draft climate previews; it never starts or
controls a simulation and does not save a configuration.
"""
import argparse
import json
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://localhost:8765/world.html')
    parser.add_argument('--out', default='reports/world-map-quality/legacy.json')
    args = parser.parse_args()
    errors, requests = [], []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto(args.url, wait_until='networkidle')
        expect(page.locator('#map-loading')).to_be_hidden()
        expect(page.locator('#map-resolution')).to_contain_text('Coarse source')
        for year in (7, 23):
            page.locator('#preview-year').fill(str(year))
            with page.expect_response(lambda response: response.request.method == 'POST'
                                      and response.url.endswith('/api/workshop/preview')) as preview:
                page.locator('#preview-button').click()
            response = preview.value
            assert response.ok, response.text()
            body = response.request.post_data_json
            assert 'geography_sha256' not in body, 'legacy server received an unsupported cache hint'
            requests.append(body['year'])
            expect(page.locator('#map-state')).to_have_text(f'Draft preview · year {year}')
        browser.close()
    assert not errors, errors
    report = {'preview_years': requests, 'unsupported_cache_hints': False,
              'browser_errors': errors, 'simulation_started_or_controlled': False}
    target = Path(args.out)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
