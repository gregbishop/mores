"""Verify the saved Stories reader in an isolated browser, with no mutations.

Use --fixture for intercepted synthetic histories and local source assets.
Use --url for the registered house destination. Requires the cached Playwright tool.
"""
import argparse
from copy import deepcopy
import json
import os
import mimetypes
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def fixtures():
    def event(ident, year, kind, text, detail=None):
        return {'event_id': ident, 'year': year, 'type': kind, 'text': text,
                'detail': detail or {}, 'citation': {'run_id': 3, 'event_id': ident}}
    home = {'id': 'arc-home', 'title': 'The journey', 'summary': 'Two returned to Willow. One died before returning.',
            'year_from': 2, 'year_to': 9, 'homecoming': {'id': 'goal-home', 'status': 'returned', 'home_name': 'Willow'},
            'events': [event(4, 2, 'household_fled', 'Alder and her household left Willow.'),
                       event(6, 9, 'homecoming_ended', 'Two returned; one died before resolving the goal.',
                             {'goal_id': 'goal-home', 'status': 'returned', 'returned': [1, 2], 'settled': [], 'lost': [3]})]}
    active = {'id': 'arc-wait', 'title': 'Still waiting', 'summary': 'A household remains displaced.',
              'year_from': 5, 'year_to': 10, 'homecoming': {'id': 'goal-wait', 'status': 'active', 'home_name': 'Birch'},
              'events': [event(8, 5, 'homecoming_started', 'Fern hopes to return to Birch.')], 'evidence_notes': ['No ending is recorded.']}
    ordinary = {'id': 'arc-text', 'title': '<img src=x onerror="window.injected=true">', 'summary': 'Literal saved text.',
                'year_from': 0, 'year_to': 1, 'events': [event(10, 0, 'settlement_founded', '<script>window.injected=true</script>') ]}
    report = {'workshop_job_id': 'job-one', 'run_id': 3, 'label': 'Synthetic riverlands', 'year': 10,
              'changes': {'final': {'population': 20, 'settlements': 2}}, 'candidates': [home, active, ordinary],
              'evidence_scope': {'scanned_events': 5, 'total_events': 5}, 'limitations': ['Synthetic verification records only.']}
    empty = {**deepcopy(report), 'workshop_job_id': 'job-empty', 'label': 'A quiet world', 'candidates': [], 'empty_reason': 'No connected story was selected.'}
    plans = [{'id': ident, 'job_id': job, 'label': label, 'status': 'complete', 'created_at': created,
              'report_url': f'/api/workshop/autopilot/{ident}/report'} for ident, job, label, created in
             [('one', 'job-one', 'Synthetic riverlands', '2026-09-16'), ('empty', 'job-empty', 'A quiet world', '2026-09-15')]]
    return plans, {'one': report, 'empty': empty}


def verify_story(page, report):
    """Compare the selected story's rendered evidence with its saved report."""
    story_id = parse_qs(urlparse(page.url).query).get('story', [None])[0]
    story = next((item for item in report['candidates'] if item['id'] == story_id), None)
    assert story is not None, 'The selected story is missing from its saved report'
    expect(page.locator('#story-timeline > li')).to_have_count(len(story['events']))
    expect(page.locator('#story-summary')).to_have_text(story.get('summary') or '')
    goal = story.get('homecoming')
    facts = []
    if goal:
        expect(page.locator('#story-outcome')).to_be_visible()
        ending = next((event for event in reversed(story['events'])
                       if event['type'] == 'homecoming_ended'
                       and (event.get('detail') or {}).get('goal_id') == goal['id']), None)
        label = 'Still unresolved' if goal.get('status') == 'active' else 'Outcome not recorded here'
        if ending:
            detail = ending['detail']
            label = {'returned': 'Return recorded', 'settled': 'Settled elsewhere',
                     'ended': 'Goal ended'}.get(detail.get('status'), 'Outcome not recorded here')
            for key, name in [('returned', 'Returned home'), ('settled', 'Settled elsewhere'),
                              ('lost', 'Died before resolving the goal')]:
                people = detail.get(key)
                if (isinstance(people, list)
                        and all(type(ident) is int and 0 <= ident <= 2**53 - 1 for ident in people)
                        and len(set(people)) == len(people)):
                    facts.append((name, f'{len(people):,}'))
        expect(page.locator('#story-outcome-label')).to_have_text(label)
    else:
        expect(page.locator('#story-outcome')).to_be_hidden()
    expect(page.locator('#story-outcome-facts dt')).to_have_text([name for name, _ in facts])
    expect(page.locator('#story-outcome-facts dd')).to_have_text([value for _, value in facts])
    return story


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fixture', action='store_true')
    origin = os.environ.get('MORES_WORKSHOP_ORIGIN', 'http://127.0.0.1:8765').rstrip('/')
    parser.add_argument('--url', default=origin + '/stories.html')
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    destination = urlparse(args.url)
    assert not destination.username and not destination.password
    assert args.fixture or (destination.scheme in ('http', 'https') and destination.hostname in ('localhost', '127.0.0.1', '::1')) or (destination.scheme == 'https' and destination.netloc == urlparse(origin).netloc), 'Use loopback or MORES_WORKSHOP_ORIGIN.'
    args.out.mkdir(parents=True, exist_ok=True)
    proof = {'mode': 'synthetic intercepted fixtures' if args.fixture else 'live saved histories; read only',
             'url': 'http://mores.test/stories.html' if args.fixture else args.url,
             'errors': [], 'blocked_mutations': [], 'screenshots': [], 'checks': []}
    plans, reports = fixtures()
    failures = {'report': False, 'list': False, 'empty': False}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={'width': 1440, 'height': 1050}, device_scale_factor=1, locale='en-US')
        page.on('pageerror', lambda error: proof['errors'].append(str(error)))

        def intercept(route):
            request = route.request
            path = urlparse(request.url).path
            if request.method not in ('GET', 'HEAD'):
                proof['blocked_mutations'].append({'method': request.method, 'path': path})
                return route.abort()
            if not args.fixture:
                return route.continue_()
            if path == '/api/workshop/autopilot':
                if failures['list']:
                    return route.fulfill(status=503, json={'detail': 'Synthetic list failure'})
                return route.fulfill(json={'autopilots': [] if failures['empty'] else plans})
            if path.startswith('/api/workshop/autopilot/') and path.endswith('/report'):
                if failures['report']:
                    failures['report'] = False
                    return route.fulfill(status=503, json={'detail': 'Synthetic report failure'})
                return route.fulfill(json=reports[path.split('/')[-2]])
            if path.endswith('/why'):
                ident = int(path.split('/')[-2])
                event = next(e for story in reports['one']['candidates'] for e in story['events'] if e['event_id'] == ident)
                return route.fulfill(json={'event': event, 'people': [], 'places': [], 'evidence_notes': ['Synthetic source.']})
            asset = ROOT / 'web' / path.lstrip('/')
            if asset.is_file() and asset.resolve().is_relative_to(ROOT / 'web'):
                return route.fulfill(body=asset.read_bytes(), content_type=mimetypes.guess_type(asset.name)[0] or 'text/plain')
            return route.fulfill(status=404, body='Not part of this verification')

        page.route('**/*', intercept)

        def shot(name):
            path = args.out / f'{name}.png'
            page.screenshot(path=str(path), full_page=False)
            proof['screenshots'].append(str(path))

        def visible_story():
            expect(page.locator('#story-reader')).to_be_visible(timeout=30000)
            expect(page.locator('#stories-message')).to_be_empty()

        try:
            page.goto('http://mores.test/stories.html' if args.fixture else args.url, wait_until='networkidle')
            visible_story()
            first_url = page.url
            world = parse_qs(urlparse(first_url).query)['world'][0]
            report = reports[world] if args.fixture else page.request.get(f'{destination.scheme}://{destination.netloc}/api/workshop/autopilot/{world}/report').json()
            first = verify_story(page, report)
            proof['checks'].append('selected report timeline, summary and recorded outcome')
            shot('stories-desktop')
            why = page.locator('#story-timeline .why-event').first
            event_id = int(why.get_attribute('data-event-id'))
            with page.expect_response(lambda response: urlparse(response.url).path.endswith(f'/events/{event_id}/why')) as response:
                why.click()
            source = response.value.json()
            assert source['event']['event_id'] == event_id
            expect(page.locator('#why-event')).to_have_text(source['event']['text'])
            shot('stories-source')
            page.get_by_role('button', name='Close event explanation').click()
            expect(why).to_be_focused()
            proof['checks'].append('exact source event and restored focus')
            cards = page.locator('.story-card')
            assert cards.count() > 1
            second = page.locator('.story-card[aria-current="false"]').first
            second_id = second.get_attribute('data-story-id')
            second.click()
            expect(page).to_have_url(first_url.split('&story=')[0] + '&story=' + second_id)
            page.reload(wait_until='networkidle'); visible_story()
            expect(page.locator('.story-card[aria-current="true"]')).to_have_attribute('data-story-id', second_id)
            page.go_back(wait_until='networkidle'); visible_story()
            expect(page).to_have_url(first_url)
            expect(page.locator('.story-card[aria-current="true"]')).to_have_attribute('data-story-id', first['id'])
            proof['checks'].append('story bookmark, reload and browser back')
            page.locator('#story-search').fill('no-matching-story-zz')
            expect(page.locator('.story-card')).to_have_count(0)
            expect(page.locator('#story-reader')).to_be_visible()
            page.locator('#story-clear-filter').click()
            expect(page.locator('.story-card')).to_have_count(len(report['candidates']))
            proof['checks'].append('search with empty-result recovery')
            page.set_viewport_size({'width': 390, 'height': 844})
            page.locator('#story-title').scroll_into_view_if_needed()
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), 'Mobile document overflows horizontally'
            shot('stories-mobile')
            page.locator('#story-timeline .why-event').first.click()
            expect(page.locator('#why-content')).to_be_visible()
            assert page.locator('[data-close="why-dialog"]').bounding_box()['y'] >= 0
            page.get_by_role('button', name='Close event explanation').click()
            proof['checks'].append('mobile reader and source dialog')
            if not args.fixture:
                workshop = browser.new_page(viewport={'width': 390, 'height': 844})
                workshop.on('pageerror', lambda error: proof['errors'].append(str(error)))

                def workshop_guard(route):
                    if route.request.method not in ('GET', 'HEAD') and urlparse(route.request.url).path != '/api/workshop/preview':
                        proof['blocked_mutations'].append({'method': route.request.method, 'path': urlparse(route.request.url).path})
                        return route.abort()
                    return route.continue_()

                workshop.route('**/*', workshop_guard)
                origin = f'{destination.scheme}://{destination.netloc}'
                workshop.goto(origin + '/world.html', wait_until='networkidle')
                expect(workshop.locator('#map-loading')).to_be_hidden(timeout=60000)
                workshop.locator('#run-name').fill('Preserved Stories reader verification draft')
                before = workshop.locator('#world-map').evaluate('(canvas) => canvas.toDataURL()')
                assert workshop.evaluate('document.documentElement.scrollWidth <= innerWidth'), 'Workshop navigation overflows on mobile'
                with workshop.expect_popup() as popup_info:
                    workshop.get_by_role('link', name='Read stories (opens a new tab)').click()
                popup = popup_info.value
                expect(popup.locator('#story-reader')).to_be_visible(timeout=30000)
                assert urlparse(popup.url).path == '/stories.html'
                expect(workshop.locator('#run-name')).to_have_value('Preserved Stories reader verification draft')
                assert workshop.locator('#world-map').evaluate('(canvas) => canvas.toDataURL()') == before
                popup.close()
                workshop.goto(origin + '/world.html?autopilot=' + world, wait_until='networkidle')
                reader_link = workshop.locator('#autopilot-story-reader')
                expect(reader_link).to_be_visible(timeout=30000)
                expect(reader_link).to_have_attribute('href', '/stories.html?world=' + world)
                assert workshop.locator('.viewer-link').get_attribute('href') == '/index.html'
                workshop.close()
                proof['checks'].append('Workshop entry, unchanged draft and Autopilot story link')
            if args.fixture:
                page.set_viewport_size({'width': 1440, 'height': 1050})
                page.locator('#story-outcome-filter').select_option('active')
                expect(page.locator('.story-card')).to_have_count(1)
                page.locator('.story-card').click()
                expect(page.locator('#story-outcome-label')).to_have_text('Still unresolved')
                expect(page.locator('#story-outcome-facts dd')).to_have_count(0)
                page.locator('#story-outcome-filter').select_option('')
                page.locator('[data-story-id="arc-text"]').click()
                expect(page.locator('#story-title')).to_have_text('<img src=x onerror="window.injected=true">')
                assert page.evaluate('window.injected === undefined')
                assert page.locator('#story-reader img, #story-reader script').count() == 0
                page.locator('#story-world').select_option('empty')
                expect(page.locator('#story-empty')).to_have_text('No connected story was selected.')
                expect(page.locator('#story-reader')).to_be_hidden()
                page.goto('http://mores.test/stories.html?world=one&story=missing', wait_until='networkidle')
                expect(page.locator('#stories-message')).to_contain_text('no longer available')
                expect(page.locator('#story-reader')).to_be_hidden()
                page.locator('[data-story-id="arc-home"]').click(); visible_story()
                page.goto('http://mores.test/stories.html?world=missing', wait_until='networkidle')
                expect(page.locator('#stories-message')).to_contain_text('no completed report')
                page.locator('#story-world').select_option('one'); visible_story()
                failures['report'] = True
                page.reload(wait_until='networkidle')
                expect(page.locator('#stories-message')).to_contain_text('503')
                page.locator('#stories-retry').click(); visible_story()
                failures['list'] = True
                page.reload(wait_until='networkidle')
                expect(page.locator('#stories-message')).to_contain_text('503')
                failures['list'] = False
                page.locator('#stories-retry').click(); visible_story()
                failures['empty'] = True
                page.goto('http://mores.test/stories.html', wait_until='networkidle')
                expect(page.locator('#stories-empty')).to_be_visible()
                expect(page.locator('#stories-layout')).to_be_hidden()
                proof['checks'] += ['unfinished outcome remains unresolved', 'saved text cannot execute markup',
                                    'quiet history and empty library', 'missing bookmarks and request failures recover']
            assert not proof['errors'], proof['errors']
            assert not proof['blocked_mutations'], proof['blocked_mutations']
            proof['status'] = 'complete'
        except Exception as error:
            proof['status'] = 'failed'; proof['failure'] = str(error)
            shot('stories-failure')
            raise
        finally:
            (args.out / 'verification.json').write_text(json.dumps(proof, indent=2) + '\n')
            print(json.dumps(proof, indent=2), flush=True)
            browser.close()


if __name__ == '__main__':
    main()
