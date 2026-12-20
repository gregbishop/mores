"""Read-only desktop/mobile verification of saved household tradeoffs.

Run in the existing Playwright tool environment. --fixture intercepts every
request; the normal mode uses only the registered Mores destination.
"""
import argparse
import json
import os
import mimetypes
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
HOUSE = os.environ.get('MORES_WORKSHOP_ORIGIN', 'http://127.0.0.1:8765').rstrip('/')


def fixture():
    from verify_stories_ui import fixtures
    plans, reports = fixtures()
    report = reports['one']
    tradeoff = {'model':'competing-goals-v1', 'chosen':'wait', 'children':2,
        'costs':['Returning home is postponed.'], 'food_basis':'Latest annual supply; not a harvest forecast.',
        'options':[
            {'action':'return', 'feasible':True, 'food':{'adequacy':.78, 'observed':True}, 'nearby_contacts':1},
            {'action':'stay', 'feasible':True, 'food':{'adequacy':1.15, 'observed':True}, 'nearby_contacts':3}]}
    event = {'event_id':5, 'year':5, 'type':'homecoming_decision', 'text':'Alder chose to remain near adequate food.',
             'citation':{'run_id':3, 'event_id':5}, 'detail':{'tradeoff':tradeoff}}
    report['candidates'][0]['events'].insert(1, event)
    return plans, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--world')
    parser.add_argument('--fixture', action='store_true')
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    if not args.fixture and not args.world:
        parser.error('Supply the saved world ID')
    args.out.mkdir(parents=True, exist_ok=True)
    proof = {'mode':'intercepted fixture' if args.fixture else 'live read-only', 'errors':[], 'blocked_mutations':[]}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={'width':1440, 'height':1050})
        page.on('pageerror', lambda error: proof['errors'].append(str(error)))
        plans, synthetic = fixture()
        base = 'http://mores.test' if args.fixture else HOUSE
        world = 'one' if args.fixture else args.world

        def route(request):
            if request.request.method not in {'GET', 'HEAD'}:
                proof['blocked_mutations'].append(request.request.method)
                return request.abort()
            if not args.fixture:
                return request.continue_()
            path = urlparse(request.request.url).path
            if path == '/api/workshop/autopilot': return request.fulfill(json={'autopilots':plans})
            if path.endswith('/report'): return request.fulfill(json=synthetic)
            if path.endswith('/why'):
                event = synthetic['candidates'][0]['events'][1]
                return request.fulfill(json={'event':event, 'people':[], 'places':[],
                    'mechanisms':[{'label':'Household tradeoff', 'description':'Return home: 78% of annual need; not a harvest forecast.'}]})
            asset = (ROOT/'web'/path.lstrip('/')).resolve()
            if asset.is_relative_to(ROOT/'web') and asset.is_file():
                return request.fulfill(body=asset.read_bytes(), content_type=mimetypes.guess_type(asset.name)[0] or 'text/plain')
            return request.fulfill(status=404, body='Outside fixture')

        page.route('**/*', route)
        try:
            report = synthetic if args.fixture else page.request.get(f'{base}/api/workshop/autopilot/{world}/report').json()
            candidates = [s for s in report['candidates'] if any(e.get('detail', {}).get('tradeoff') for e in s['events'])]
            assert candidates, 'No saved competing household story'
            story = candidates[0]
            comparisons = [e for e in story['events'] if e.get('detail', {}).get('tradeoff')]
            event = next((e for e in comparisons if e['detail']['tradeoff'].get('changed')), comparisons[0])
            data = event['detail']['tradeoff']
            url = f"{base}/stories.html?world={world}&story={story['id']}"
            page.goto(url, wait_until='networkidle')
            expect(page.locator('#stories-message')).to_be_empty()
            card = page.locator(f"#story-timeline > li[data-event-id='{event['event_id']}']")
            panel = card.locator('.household-tradeoff')
            expect(panel).to_be_visible()
            expect(panel.locator('.household-option')).to_have_count(2)
            expect(panel.locator('.chosen strong')).to_have_text('Return home' if data['chosen'] == 'return' else 'Remain here')
            expect(panel.locator('.household-cost')).to_have_text(' '.join(data['costs']))
            card.scroll_into_view_if_needed()
            page.screenshot(path=str(args.out/'competing-desktop.png'))
            with page.expect_response(lambda response: urlparse(response.url).path.endswith(f"/events/{event['event_id']}/why")) as response:
                card.locator('.why-event').click()
            explanation = response.value.json()
            assert explanation['event']['event_id'] == event['event_id']
            assert explanation['event']['citation']['run_id'] == report['run_id']
            expect(page.locator('#why-mechanisms')).to_contain_text('not a harvest forecast')
            page.screenshot(path=str(args.out/'competing-why.png'))
            page.locator('[data-close="why-dialog"]').click()
            page.set_viewport_size({'width':390, 'height':844})
            card.scroll_into_view_if_needed()
            expect(panel).to_be_visible()
            assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), 'Horizontal page overflow'
            page.screenshot(path=str(args.out/'competing-mobile.png'))
            page.reload(wait_until='networkidle')
            expect(panel.locator('.household-cost')).to_have_text(' '.join(data['costs']))
            assert not proof['errors'] and not proof['blocked_mutations']
            proof.update(status='passed', url=url, world=world, story=story['id'], event_id=event['event_id'],
                         run_id=report['run_id'], desktop=True, mobile=True, exact_why=True, bookmark_reopened=True)
        except Exception as error:
            proof.update(status='failed', failure=str(error))
            page.screenshot(path=str(args.out/'failure.png'))
            raise
        finally:
            (args.out/'verification.json').write_text(json.dumps(proof, indent=2)+'\n')
            browser.close()
    print(json.dumps(proof))


if __name__ == '__main__':
    main()
