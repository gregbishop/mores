"""Verify the owner workshop workflow through its real browser controls.

Creates uniquely named geography, settings, and a bounded parent/child history.
HTTP requests only read and assert results; mutations use the visible UI.
Requires the existing Playwright tool environment and an upgraded local server.
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import time
from urllib.parse import urlencode, urljoin, urlparse, parse_qs

from playwright.sync_api import expect, sync_playwright


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://localhost:8766/world.html')
    parser.add_argument('--out', default='reports/workshop-completion/browser')
    parser.add_argument('--years', type=int, default=300)
    parser.add_argument('--final-check', action='store_true', help='Verify direct run links and one fresh continuation of the existing verified child.')
    parser.add_argument('--resume-child', action='store_true', help='Reopen and finish the existing child from this report after an interruption or repair.')
    parser.add_argument('--reuse-geography', action='store_true', help='Continue with the geography saved in this report after a later verification failure.')
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    tag = 'Workflow verification ' + datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')
    report = {'name': tag, 'browser_errors': [], 'steps': []}
    if args.resume_child or args.final_check:
        report = json.loads((out / 'verification.json').read_text())
        tag = report['name']
        if args.resume_child:
            report.setdefault('recovered_errors', []).append(report.pop('error', 'Verification interrupted'))
        args.years = report['parent_final_year']
    if args.reuse_geography:
        previous = json.loads((out / 'verification.json').read_text())
        report['generation_id'] = previous['generation_id']
        report['generation_verified_in_previous_attempt'] = previous['steps']

    def evidence(step, **values):
        report.update(values)
        report['steps'].append(step)
        (out / 'verification.json').write_text(json.dumps(report, indent=2) + '\n')
        print(json.dumps({'step': step, **values}), flush=True)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={'width': 1500, 'height': 1020}, device_scale_factor=2)
        page.set_default_timeout(20000)
        page.on('pageerror', lambda error: report['browser_errors'].append(str(error)))

        def read(path):
            response = page.request.get(urljoin(args.url, path))
            assert response.ok, f'{response.status}: {response.text()}'
            return response.json()

        def post_control(selector, suffix):
            with page.expect_response(lambda response: response.request.method == 'POST'
                                      and response.url.endswith(suffix)) as pending:
                page.locator(selector).click()
            response = pending.value
            assert response.ok, f'{response.status}: {response.text()}'
            return response.json()

        def open_library(tab, search):
            page.locator('#open-library').click()
            expect(page.locator('#refresh-library')).to_be_enabled()
            page.locator(f'[data-library-tab="{tab}"]').click()
            page.locator('#library-search').fill(search)

        try:
            if args.final_check:
                child_id = report['child_job_id']
                page.goto(args.url + '?' + urlencode({'job': child_id}), wait_until='networkidle')
                expect(page.locator('#map-state')).to_have_text(f"Run result · year {args.years + 3}", timeout=60000)
                expect(page.locator('#setting-run-seed')).to_have_value('173')
                expect(page.locator('#setting-run-years')).to_have_value(str(args.years + 3))
                friendly_name = read('/api/workshop/generations/' + report['generation_id'])['label']
                expect(page.locator('#map-title')).to_have_text(friendly_name)
                child_before = read('/api/workshop/jobs/' + child_id)
                page.locator('#open-continue').click()
                page.locator('#continue-years').fill('3')
                page.locator('#continue-name').fill(tag + ' final continuation')
                grandchild = post_control('#continue-run', '/api/workshop/jobs/' + child_id + '/continue')
                evidence('fresh_continuation_started_after_fix', grandchild_job_id=grandchild['id'])
                expect(page.locator('#run-status')).to_have_text('Complete', timeout=600000)
                expect(page.locator('#job-action-message')).to_have_text('')
                assert read('/api/workshop/jobs/' + child_id) == child_before
                final = read('/api/workshop/jobs/' + grandchild['id'])
                assert final['year'] == args.years + 6 and final['parent_job_id'] == child_id
                assert parse_qs(urlparse(page.url).query)['job'] == [grandchild['id']]
                page.reload(wait_until='networkidle')
                expect(page.locator('#map-state')).to_have_text(f"Run result · year {args.years + 6}", timeout=60000)
                expect(page.locator('#setting-run-years')).to_have_value(str(args.years + 6))
                page.goto(args.url + '?' + urlencode({'job': 'missing-verification-run'}), wait_until='networkidle')
                expect(page.locator('#status')).to_contain_text('The linked run could not be opened')
                expect(page.locator('#map-loading')).to_be_hidden()
                expect(page.locator('#save-settings')).to_be_enabled()
                page.goto(args.url + '?' + urlencode({'job': child_id}), wait_until='networkidle')
                expect(page.locator('#map-state')).to_have_text(f"Run result · year {args.years + 3}", timeout=60000)
                expect(page.locator('#map-title')).to_have_text(friendly_name)
                page.screenshot(path=str(out / 'final-linked-history-desktop.png'), full_page=True)
                page.set_viewport_size({'width': 390, 'height': 844})
                page.locator('#settings-toggle').click()
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                page.screenshot(path=str(out / 'final-linked-history-mobile.png'), full_page=True)
                assert not report['browser_errors'], report['browser_errors']
                evidence('fresh_continuation_deep_links_and_status_verified', final_continuation_year=final['year'], linked_run_id=child_id, invalid_link_keeps_draft_usable=True, friendly_world_name=friendly_name)
                return
            page.goto(args.url, wait_until='networkidle')
            expect(page.locator('#map-loading')).to_be_hidden()
            assert all(read('/api/workshop')['capabilities'].get(key)
                       for key in ('library', 'generations', 'history', 'job_controls'))
            if not args.resume_child:
                page.locator('#open-generation').click()
                if args.reuse_geography:
                    generation = read('/api/workshop/generations/' + report['generation_id'])
                    page.locator('#generation-history').get_by_role('button', name=generation['label'] + ' · complete', exact=True).click()
                    evidence('existing_verified_generation_reopened', generation_id=generation['id'])
                else:
                    page.locator('#generation-name').fill(tag + ' geography')
                    page.locator('#generation-seed').fill('43')
                    page.locator('#generation-size').select_option('1024')
                    page.locator('#generation-form summary').click()
                    page.locator('#generation-scale').fill('1.25')
                    generation = post_control('#generate-world', '/api/workshop/generate')
                    evidence('generation_started', generation_id=generation['id'])
                expect(page.locator('#generation-use')).to_be_visible(timeout=240000)
                generation = read('/api/workshop/generations/' + generation['id'])
                assert generation['status'] == 'complete', generation
                world = generation['world']
                page.locator('#generation-use').click()
                expect(page.locator('#generation-dialog')).not_to_be_visible()
                expect(page.locator('#world-select')).to_have_value(world)
                expect(page.locator('#map-loading')).to_be_hidden(timeout=60000)
                catalog = read('/api/workshop')
                selected = next(item for item in catalog['worlds'] if item['id'] == world)
                assert (selected['width'], selected['height'], selected['seed']) == (1024, 1024, 43)
                assert selected['km_per_cell'] == 1.25
                page.screenshot(path=str(out / 'generated-world-desktop.png'), full_page=True)
                evidence('generation_used', world=world, geography=selected)

                page.locator('#run-name').fill(tag + ' parent')
                page.locator('#setting-run-years').fill(str(args.years))
                page.locator('#setting-run-seed').fill('173')
                page.locator('#setting-population-initial_settlements').fill('8')
                page.locator('#setting-population-initial_agents_per_settlement').fill('80')
                saved = post_control('#save-settings', '/api/workshop/save')
                expect(page.locator('#draft-status')).to_have_text('Settings saved')
                page.locator('#setting-run-seed').fill('174')
                open_library('configs', tag + ' parent')
                card = page.locator('#library-items .library-card').filter(has=page.get_by_role('heading', name=tag + ' parent', exact=True))
                expect(card).to_have_count(1)
                card.get_by_role('button', name='Load settings').click()
                expect(page.locator('#library-dialog')).not_to_be_visible()
                expect(page.locator('#setting-run-seed')).to_have_value('173')
                expect(page.locator('#setting-run-years')).to_have_value(str(args.years))
                expect(page.locator('#world-select')).to_have_value(world)
                expect(page.locator('#map-loading')).to_be_hidden(timeout=60000)
                restored = read('/api/workshop/configs/' + saved['id'] + '/settings')
                assert restored['settings']['run.seed'] == 173
                evidence('settings_saved_and_reopened', config_id=saved['id'])

                parent = post_control('#run-simulation', '/api/workshop/run')
                parent_id = parent['id']
                evidence('parent_started', parent_job_id=parent_id)
                deadline = time.monotonic() + 90
                while page.locator('#run-progress').get_attribute('value') in ('0', None):
                    assert page.locator('#run-status').inner_text() != 'Complete', 'Run finished before Stop was exercised; use more years.'
                    assert time.monotonic() < deadline, 'No saved progress appeared in the run panel.'
                    page.wait_for_timeout(150)
                stopping = post_control('#stop-run', '/api/workshop/jobs/' + parent_id + '/stop')
                assert stopping['id'] == parent_id
                expect(page.locator('#run-status')).to_have_text('Paused', timeout=60000)
                paused = read('/api/workshop/jobs/' + parent_id)
                assert 0 < paused['year'] < args.years, paused
                assert paused['checkpoint_url'] and paused['snapshot_url']
                paused_snapshot = read(paused['snapshot_url'])
                assert paused_snapshot['year'] == paused['year']
                page.screenshot(path=str(out / 'paused-run-desktop.png'), full_page=True)
                evidence('parent_stopped_at_checkpoint', paused_year=paused['year'])
                resumed = post_control('#resume-run', '/api/workshop/jobs/' + parent_id + '/resume')
                assert resumed['id'] == parent_id
                expect(page.locator('#run-status')).to_have_text('Complete', timeout=600000)
                parent_final = read('/api/workshop/jobs/' + parent_id)
                assert parent_final['year'] == args.years and parent_final['status'] == 'complete'
                evidence('parent_resumed_and_completed', parent_final_year=parent_final['year'])

                page.locator('#open-continue').click()
                page.locator('#continue-years').fill('3')
                page.locator('#continue-name').fill(tag + ' child')
                child = post_control('#continue-run', '/api/workshop/jobs/' + parent_id + '/continue')
                child_id = child['id']
                assert child['parent_job_id'] == parent_id and child['start_year'] == args.years
                assert child['target_year'] == args.years + 3
                evidence('child_started', child_job_id=child_id)
            else:
                parent_id = report['parent_job_id']
                child_id = report['child_job_id']
                parent_final = read('/api/workshop/jobs/' + parent_id)
                child = read('/api/workshop/jobs/' + child_id)
                open_library('jobs', child_id)
                page.locator('#library-items').get_by_role('button', name='View run', exact=True).click()
                expect(page.locator('#library-dialog')).not_to_be_visible()
                expect(page.locator('#run-heading')).to_have_text(tag + ' child')
                if child['status'] in ('failed', 'interrupted', 'paused'):
                    resumed = post_control('#resume-run', '/api/workshop/jobs/' + child_id + '/resume')
                    assert resumed['id'] == child_id
                    evidence('existing_child_resumed_after_repair')
                else:
                    evidence('existing_child_reopened')
            expect(page.locator('#run-heading')).to_have_text(tag + ' child')
            expect(page.locator('#run-status')).to_have_text('Complete', timeout=600000)
            child_final = read('/api/workshop/jobs/' + child_id)
            assert child_final['year'] == args.years + 3
            assert read('/api/workshop/jobs/' + parent_id) == parent_final, 'Continuation changed its completed parent.'
            page.locator('.open-run').click()
            expect(page.locator('#map-state')).to_have_text(f'Run result · year {args.years + 3}', timeout=60000)
            expect(page.locator('#setting-run-years')).to_have_value(str(args.years + 3))
            page.locator('#map-layer').select_option('terrain')
            page.screenshot(path=str(out / 'continued-run-desktop.png'), full_page=True)
            evidence('child_completed_with_parent_unchanged', child_final_year=child_final['year'])

            kept = read('/api/workshop/jobs/' + child_id + '/history-status')
            if kept['status'] not in ('queued', 'replaying', 'verified'):
                expect(page.locator('#keep-history')).to_be_enabled()
                kept = post_control('#keep-history', '/api/workshop/jobs/' + child_id + '/keep')
                evidence('child_keep_started', keep_status=kept['status'])
            else:
                evidence('existing_child_keep_reopened', keep_status=kept['status'])
            expect(page.locator('#keep-badge')).to_have_text('Kept', timeout=600000)
            kept = read('/api/workshop/jobs/' + child_id + '/history-status')
            assert kept['status'] == 'verified' and kept['run_id'] is not None
            history = read('/api/workshop/jobs/' + child_id + '/history')
            assert history['year'] == args.years + 3 and history['run_id'] == kept['run_id']
            assert history['events'] and all(event['citation']['run_id'] == kept['run_id'] for event in history['events'])
            page.locator('#open-history').click()
            expect(page.locator('#history-dialog')).to_be_visible()
            expect(page.locator('#history-events .history-event').first).to_be_visible()
            if history['next_offset'] is not None:
                with page.expect_response(lambda response: '/history?offset=' in response.url) as earlier:
                    page.locator('#history-more').click()
                assert earlier.value.ok, earlier.value.text()
                loaded = len(history['events']) + len(earlier.value.json()['events'])
                expect(page.locator('#history-message')).to_contain_text(f'{loaded:,} of')
            page.screenshot(path=str(out / 'verified-history-desktop.png'), full_page=True)
            evidence('child_kept_and_history_read', keep_status=kept['status'], kept_run_id=kept['run_id'], history_events=history['total_events'])
            page.locator('[data-close="history-dialog"]').click()

            page.reload(wait_until='networkidle')
            expect(page.locator('#map-loading')).to_be_hidden(timeout=60000)
            open_library('jobs', tag + ' child')
            card = page.locator('#library-items .library-card').filter(has=page.get_by_role('heading', name=tag + ' child', exact=True))
            expect(card).to_have_count(1)
            card.get_by_role('button', name='View run').click()
            expect(page.locator('#library-dialog')).not_to_be_visible()
            expect(page.locator('#run-heading')).to_have_text(tag + ' child')
            expect(page.locator('#keep-badge')).to_have_text('Kept')
            page.locator('.open-run').click()
            expect(page.locator('#map-state')).to_have_text(f'Run result · year {args.years + 3}', timeout=60000)
            assert read('/api/workshop/jobs/' + child_id + '/history-status')['run_id'] == kept['run_id']
            page.set_viewport_size({'width': 390, 'height': 844})
            page.locator('#settings-toggle').click()
            expect(page.locator('#settings-content')).to_be_hidden()
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), 'Mobile page overflows.'
            page.screenshot(path=str(out / 'continued-run-mobile.png'), full_page=True)
            open_library('jobs', tag)
            expect(page.locator('#library-items .library-card')).to_have_count(2)
            page.screenshot(path=str(out / 'library-mobile.png'), full_page=True)
            page.locator('[data-close="library-dialog"]').click()
            page.locator('#open-history').click()
            expect(page.locator('#history-events .history-event').first).to_be_visible()
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), 'Mobile history overflows.'
            page.screenshot(path=str(out / 'history-mobile.png'), full_page=True)
            assert not report['browser_errors'], report['browser_errors']
            evidence('reload_library_history_and_mobile_verified', complete=True, desktop=[1500, 1020], mobile=[390, 844])
        except Exception as error:
            page.screenshot(path=str(out / 'failure.png'), full_page=True)
            evidence('failed', error=str(error))
            raise
        finally:
            browser.close()


if __name__ == '__main__':
    main()
