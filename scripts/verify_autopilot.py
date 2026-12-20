"""Exercise Autopilot through a fresh browser and save destination evidence.

Creates a uniquely named world, pauses actual simulation progress, resumes the
same plan and reads its kept-history report on desktop and mobile. --autopilot
reuses an existing run after an interruption; --read-only verifies its report.
Requires the installed local generator image, history database and Playwright.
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
    parser.add_argument('--out', default='reports/autopilot-verification/browser')
    parser.add_argument('--years', type=int, default=80)
    parser.add_argument('--size', type=int, choices=(128, 256, 512, 1024), default=1024)
    parser.add_argument('--autopilot', help='Reopen this existing Autopilot instead of starting another.')
    parser.add_argument('--read-only', action='store_true', help='Only verify the completed report; requires --autopilot.')
    parser.add_argument('--timeout', type=int, default=1200)
    args = parser.parse_args()
    if args.read_only and not args.autopilot:
        parser.error('--read-only requires --autopilot')
    if urlparse(args.url).hostname not in ('localhost', '127.0.0.1', '::1'):
        parser.error('Use the local workshop address.')
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    label = 'Autopilot verification ' + datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')
    report = {'label': label, 'steps': [], 'browser_errors': []}

    def evidence(step, **values):
        report.update(values)
        report['steps'].append(step)
        (out / 'verification.json').write_text(json.dumps(report, indent=2) + '\n')
        print(json.dumps({'step': step, **values}), flush=True)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={'width': 1500, 'height': 1020}, device_scale_factor=2)
        page.set_default_timeout(30000)
        page.on('pageerror', lambda error: report['browser_errors'].append(str(error)))

        def read(path):
            response = page.request.get(urljoin(args.url, path))
            assert response.ok, f'{response.status}: {response.text()}'
            return response.json()

        def control(selector, suffix):
            with page.expect_response(lambda response: response.request.method == 'POST' and urlparse(response.url).path.endswith(suffix)) as pending:
                page.locator(selector).click()
            response = pending.value
            assert response.ok, f'{response.status}: {response.text()}'
            return response.json()

        def state():
            return read('/api/workshop/autopilot/' + ident)

        def wait_state(predicate, label):
            deadline = time.monotonic() + args.timeout
            while time.monotonic() < deadline:
                current = state()
                if predicate(current):
                    return current
                assert current['status'] not in ('failed', 'interrupted', 'paused'), current
                page.wait_for_timeout(500)
            raise AssertionError(f'Timed out waiting for {label}: {state()}')

        try:
            page.goto(args.url + ('?' + urlencode({'autopilot': args.autopilot}) if args.autopilot else ''), wait_until='networkidle')
            expect(page.locator('#open-autopilot')).to_be_visible()
            if args.autopilot:
                ident = args.autopilot
                expect(page.locator('#autopilot-dialog')).to_be_visible()
                current = state()
                evidence('existing_autopilot_reopened', autopilot_id=ident, initial_state=current)
            else:
                expect(page.locator('#map-loading')).to_be_hidden(timeout=90000)
                page.locator('#setting-population-initial_settlements').fill('8')
                page.locator('#setting-population-initial_agents_per_settlement').fill('80')
                page.locator('#setting-run-seed').fill('173')
                page.locator('#setup-autopilot').click()
                page.locator('#autopilot-name').fill(label)
                page.locator('#autopilot-years').fill(str(args.years))
                page.locator('#autopilot-seed').fill('43')
                page.locator('#autopilot-size').select_option(str(args.size))
                page.screenshot(path=str(out / 'setup-desktop.png'))
                current = control('#autopilot-start', '/api/workshop/autopilot')
                ident = current['id']
                evidence('autopilot_started', autopilot_id=ident, starting_state=current)
                expect(page.locator('#run-simulation')).to_be_disabled()
                expect(page.locator('#open-generation')).to_be_disabled()
                current = wait_state(lambda value: value.get('stage') == 'simulation' and 0 < value.get('year', 0) < value.get('target_year', 0), 'actual simulation progress')
                evidence('simulation_progress_measured', simulation_state=current)
                current = control('#autopilot-pause', '/api/workshop/autopilot/' + ident + '/pause')
                current = wait_state(lambda value: value['status'] == 'paused', 'safe pause')
                assert 0 < current['year'] < current['target_year'], current
                expect(page.locator('#autopilot-status')).to_have_text('Paused')
                page.screenshot(path=str(out / 'paused-desktop.png'))
                evidence('paused_at_saved_progress', paused_state=current)
                page.reload(wait_until='networkidle')
                expect(page.locator('#autopilot-dialog')).to_be_visible()
                expect(page.locator('#autopilot-status')).to_have_text('Paused')
                assert parse_qs(urlparse(page.url).query)['autopilot'] == [ident]
                evidence('paused_plan_restored_after_reload')

            if not args.read_only and current['status'] in ('paused', 'interrupted', 'failed'):
                current = control('#autopilot-resume', '/api/workshop/autopilot/' + ident + '/resume')
                assert current['id'] == ident
                evidence('same_autopilot_resumed', resumed_state=current)
            final = wait_state(lambda value: value['status'] == 'complete', 'the kept-history report')
            page.locator('#autopilot-refresh').click()
            expect(page.locator('#autopilot-status')).to_have_text('Complete', timeout=30000)
            evidence('autopilot_completed', final_state=final)
            assert final['run_id'] and final['job_id'] and final['report_url']
            if report.get('paused_state'):
                for key in ('generation_id', 'job_id'):
                    assert final[key] == report['paused_state'][key], (key, final, report['paused_state'])
            job = read('/api/workshop/jobs/' + final['job_id'])
            kept = read('/api/workshop/jobs/' + final['job_id'] + '/history-status')
            assert job['status'] == 'complete' and kept['status'] == 'verified'
            assert kept['run_id'] == final['run_id']
            story_report = read(final['report_url'])
            assert story_report['run_id'] == final['run_id']
            assert story_report['workshop_job_id'] == final['job_id']
            page.locator('#autopilot-open-report').click()
            expect(page.locator('#autopilot-report')).to_be_visible()
            expect(page.locator('#autopilot-report-title')).to_have_text(story_report['label'])
            candidates = story_report['candidates']
            assert page.locator('#autopilot-story-candidates .autopilot-story').count() == len(candidates)
            if candidates:
                page.locator('.autopilot-evidence summary').first.click()
                citation = candidates[0]['events'][0]['citation']
                expect(page.locator('#autopilot-story-candidates')).to_contain_text(f"Run {citation['run_id']} · Event {citation['event_id']}")
            with page.expect_download() as pending:
                page.locator('#autopilot-report-download').click()
            pending.value.save_as(out / 'downloaded-report.md')
            assert (out / 'downloaded-report.md').stat().st_size > 100
            page.screenshot(path=str(out / 'report-desktop.png'))
            evidence('kept_history_and_readable_report_verified', report_run_id=story_report['run_id'], candidate_count=len(candidates), report_summary=story_report['summary'])
            page.reload(wait_until='networkidle')
            expect(page.locator('#autopilot-report')).to_be_visible()
            expect(page.locator('#autopilot-report-title')).to_have_text(story_report['label'])
            page.set_viewport_size({'width': 390, 'height': 844})
            expect(page.locator('#autopilot-report')).to_be_visible()
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            assert page.locator('#autopilot-dialog').evaluate('node => node.scrollWidth <= node.clientWidth')
            page.screenshot(path=str(out / 'report-mobile.png'))
            if candidates:
                page.locator('.autopilot-evidence summary').first.click()
                page.locator('.autopilot-story').first.scroll_into_view_if_needed()
                page.screenshot(path=str(out / 'story-mobile.png'))
            page.locator('[data-close="autopilot-dialog"]').click()
            page.locator('#open-autopilot').click()
            expect(page.locator('#autopilot-saved')).to_have_value(ident)
            evidence('report_deep_link_mobile_and_saved_selector_verified')
            assert not report['browser_errors'], report['browser_errors']
        except BaseException as error:
            evidence('failed', error=str(error))
            page.screenshot(path=str(out / 'failure.png'), full_page=True)
            raise
        finally:
            browser.close()


if __name__ == '__main__':
    main()
