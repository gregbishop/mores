"""Synthetic owner workflow checks; optional cached-browser tests make no network calls."""
from email.message import Message
import importlib.util
from io import BytesIO
import json
from pathlib import Path
from types import SimpleNamespace
from urllib.request import HTTPHandler
from urllib.response import addinfourl

import pytest


@pytest.fixture
def stories_verifier(monkeypatch):
    """Exercise verifier assertions without requiring a browser in the unit suite."""
    import sys
    from types import ModuleType

    class RenderedExpectation:
        def __init__(self, locator):
            self.locator = locator

        def to_have_count(self, expected):
            assert len(self.locator.value) == expected, self.locator.selector

        def to_have_text(self, expected):
            assert self.locator.value == expected, self.locator.selector

        def to_be_hidden(self):
            assert self.locator.value is False, self.locator.selector

        def to_be_visible(self):
            assert self.locator.value is True, self.locator.selector

    fake = ModuleType('playwright.sync_api')
    fake.expect = RenderedExpectation
    fake.sync_playwright = lambda: pytest.fail('Unit checks must not launch a browser')
    monkeypatch.setitem(sys.modules, 'playwright', ModuleType('playwright'))
    monkeypatch.setitem(sys.modules, 'playwright.sync_api', fake)
    path = Path(__file__).resolve().parents[1] / 'scripts/verify_stories_ui.py'
    spec = importlib.util.spec_from_file_location('stories_verifier', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def story_page(story_id, rendered):
    return SimpleNamespace(
        url='http://mores.test/stories.html?world=saved&story=' + story_id,
        locator=lambda selector: SimpleNamespace(selector=selector, value=rendered[selector]),
    )


@pytest.mark.parametrize(('event_count', 'returned', 'lost'), [(7, 19, 3), (8, 14, 10)])
@pytest.mark.parametrize('incorrect', [None, 'events', 'outcome', 'outcome_label', 'summary'])
def test_stories_verifier_checks_selected_report_and_rejects_bad_rendering(
        stories_verifier, event_count, returned, lost, incorrect):
    module = stories_verifier
    _, reports = module.fixtures()
    report = reports['one']
    selected = report['candidates'][0]
    selected['events'] = selected['events'][:1] * (event_count - 1) + selected['events'][1:]
    end = selected['events'][-1]['detail']
    end.update(returned=list(range(returned)), settled=[], lost=list(range(100, 100 + lost)))
    # A bookmarked story need not be the first candidate in this world's report.
    report['candidates'] = report['candidates'][1:] + [selected]
    rendered = {
        '#story-timeline > li': [None] * event_count,
        '#story-summary': selected['summary'],
        '#story-outcome': True,
        '#story-outcome-label': 'Return recorded',
        '#story-outcome-facts dt': ['Returned home', 'Settled elsewhere', 'Died before resolving the goal'],
        '#story-outcome-facts dd': [str(returned), '0', str(lost)],
    }
    if incorrect == 'events':
        rendered['#story-timeline > li'].pop()
    elif incorrect == 'outcome':
        rendered['#story-outcome-facts dd'][-1] = str(lost + 1)
    elif incorrect == 'outcome_label':
        rendered['#story-outcome-label'] = 'Still unresolved'
    elif incorrect == 'summary':
        rendered['#story-summary'] = 'A different story'
    page = story_page(selected['id'], rendered)
    if incorrect:
        with pytest.raises(AssertionError):
            module.verify_story(page, report)
    else:
        assert module.verify_story(page, report) is selected


@pytest.mark.parametrize('story_id', ['arc-wait', 'arc-text'])
def test_stories_verifier_never_invents_unrecorded_outcomes(stories_verifier, story_id):
    module = stories_verifier
    _, reports = module.fixtures()
    report = reports['one']
    selected = next(story for story in report['candidates'] if story['id'] == story_id)
    # An ending for a different household is not evidence for this story's goal.
    selected['events'].append(report['candidates'][0]['events'][-1])
    rendered = {
        '#story-timeline > li': [None] * 2,
        '#story-summary': selected['summary'],
        '#story-outcome': story_id == 'arc-wait',
        '#story-outcome-label': 'Still unresolved',
        '#story-outcome-facts dt': [], '#story-outcome-facts dd': [],
    }
    page = story_page(story_id, rendered)
    assert module.verify_story(page, report) is selected
    rendered['#story-outcome-facts dd'] = ['0', '0', '0']
    with pytest.raises(AssertionError):
        module.verify_story(page, report)


@pytest.mark.parametrize('incorrect', ['events', 'outcome'])
def test_stories_verifier_rejects_changed_browser_dom(incorrect):
    """Use the cached browser when available; never install it for the test suite."""
    playwright_api = pytest.importorskip('playwright.sync_api')
    from urllib.parse import urlparse

    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location('browser_stories_verifier', root / 'scripts/verify_stories_ui.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    plans, reports = module.fixtures()

    def intercept(route):
        assert route.request.method in ('GET', 'HEAD')
        path = urlparse(route.request.url).path
        if path == '/api/workshop/autopilot':
            return route.fulfill(json={'autopilots': plans})
        if path == '/api/workshop/autopilot/one/report':
            return route.fulfill(json=reports['one'])
        asset = root / 'web' / path.lstrip('/')
        if asset.is_file() and asset.resolve().is_relative_to(root / 'web'):
            return route.fulfill(body=asset.read_bytes(), content_type=module.mimetypes.guess_type(asset.name)[0] or 'text/plain')
        return route.fulfill(status=404)

    with playwright_api.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except playwright_api.Error:
            if not Path(playwright.chromium.executable_path).is_file():
                pytest.skip('The optional cached Chromium executable is unavailable')
            raise
        try:
            page = browser.new_page(locale='en-US')
            page.route('**/*', intercept)
            page.goto('http://mores.test/stories.html?world=one&story=arc-home', wait_until='networkidle')
            playwright_api.expect(page.locator('#story-reader')).to_be_visible()
            module.verify_story(page, reports['one'])
            selector = '#story-timeline > li' if incorrect == 'events' else '#story-outcome-facts dd'
            page.locator(selector).first.evaluate('(node) => node.remove()' if incorrect == 'events'
                                                  else '(node) => { node.textContent = "999"; }')
            with pytest.raises(AssertionError, match='story-timeline|story-outcome-facts'):
                module.verify_story(page, reports['one'])
        finally:
            browser.close()


@pytest.mark.parametrize('script', ['verify_life_ui', 'verify_stories_ui', 'verify_competing_goals_ui'])
def test_browser_verification_accepts_configured_origin_without_private_hostname(monkeypatch, tmp_path, script):
    import sys
    from types import ModuleType
    fake = ModuleType('playwright.sync_api')
    fake.expect = lambda *args: None

    class BrowserReached(Exception):
        pass

    def start_browser():
        raise BrowserReached

    fake.sync_playwright = start_browser
    monkeypatch.setitem(sys.modules, 'playwright', ModuleType('playwright'))
    monkeypatch.setitem(sys.modules, 'playwright.sync_api', fake)
    monkeypatch.setenv('MORES_WORKSHOP_ORIGIN', 'https://mores.example.test')
    path = Path(__file__).resolve().parents[1] / 'scripts' / (script + '.py')
    spec = importlib.util.spec_from_file_location(script, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with pytest.raises(BrowserReached):
        if script == 'verify_life_ui':
            module.saved(SimpleNamespace(url='https://mores.example.test', job='fixture'))
        else:
            arguments = [str(path), '--out', str(tmp_path / 'proof')]
            if script == 'verify_stories_ui':
                arguments += ['--url', 'https://mores.example.test/stories.html']
            else:
                assert module.HOUSE == 'https://mores.example.test'
                arguments += ['--world', 'fixture']
            monkeypatch.setattr(sys, 'argv', arguments)
            module.main()


@pytest.fixture
def cli(monkeypatch):
    path = Path(__file__).resolve().parents[1] / 'scripts/workshop.py'
    spec = importlib.util.spec_from_file_location('workshop_owner_cli', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    calls = []
    response = SimpleNamespace(code=200, body={'status': 'queued'}, location=None)

    class LocalTransport(HTTPHandler):
        def http_open(self, request):
            # A followed redirect or inherited proxy would fail this contract.
            assert request.host == 'localhost:8766'
            calls.append(request)
            headers = Message()
            headers['Content-Type'] = 'application/json'
            if response.location:
                headers['Location'] = response.location
            result = addinfourl(BytesIO(json.dumps(response.body).encode()), headers,
                               request.full_url, response.code)
            result.msg = 'Fixture response'
            return result

    original = module.build_opener
    monkeypatch.setattr(module, 'build_opener', lambda *handlers: original(*handlers, LocalTransport()))
    return module, calls, response


@pytest.mark.parametrize('origin', [
    'https://outside.example', 'http://fixture-user:private@localhost',  # Synthetic rejection fixture; on-purpose: allow-secret
    'http://localhost/path', 'http://localhost?token=private',
    'http://localhost#private', 'file:///tmp/local', 'http://localhost:70000',
])
def test_invalid_origins_are_rejected_before_transport_and_without_echoing_credentials(cli, capsys, origin):
    module, calls, _ = cli
    with pytest.raises(SystemExit) as error:
        module.main(['--url', origin, 'library'])
    assert error.value.code == 2
    message = capsys.readouterr().err
    assert 'local' in message.lower()
    assert 'private' not in message
    assert not calls


@pytest.mark.parametrize(('arguments', 'path', 'body'), [
    (['library'], '/library', None),
    (['settings', 'saved-setup'], '/configs/saved-setup/settings', None),
    (['generate', '--name', 'Northern coast', '--seed', '7', '--size', '512', '--plates', '12', '--scale', '5'],
     '/generate', {'name': 'Northern coast', 'seed': 7, 'size': 512, 'plates': 12, 'km_per_cell': 5}),
    (['generation', 'new-world'], '/generations/new-world', None),
    (['run', '--world', 'source/world.npz', '--name', 'Study', '--years', '20', '--config-id', 'saved-setup',
      '--setting', 'weather.regional=true', '--setting', 'weather.amplitude=0.4'],
     '/run', {'world': 'source/world.npz', 'name': 'Study', 'config_id': 'saved-setup',
              'settings': {'run.years': 20, 'weather.regional': True, 'weather.amplitude': .4}}),
    (['job', 'saved-run'], '/jobs/saved-run', None),
    (['stop', 'saved-run'], '/jobs/saved-run/stop', {}),
    (['resume', 'saved-run'], '/jobs/saved-run/resume', {}),
    (['continue', 'saved-run', '--years', '12', '--name', 'Next age'],
     '/jobs/saved-run/continue', {'years': 12, 'name': 'Next age'}),
    (['keep', 'saved-run'], '/jobs/saved-run/keep', {}),
    (['history-status', 'saved-run'], '/jobs/saved-run/history-status', None),
    (['history', 'saved-run', '--offset', '100', '--limit', '50'],
     '/jobs/saved-run/history?offset=100&limit=50', None),
    (['community', 'saved-run'], '/jobs/saved-run/community', None),
    (['community', 'saved-run', '--year', '0'], '/jobs/saved-run/community?year=0', None),
    (['community', 'saved-run', '--year', '250'], '/jobs/saved-run/community?year=250', None),
    (['life', 'saved-run'], '/jobs/saved-run/life', None),
    (['life', 'saved-run', '--year', '0'], '/jobs/saved-run/life?year=0', None),
    (['life', 'saved-run', '--year', '250'], '/jobs/saved-run/life?year=250', None),
])
def test_commands_preserve_api_payloads_and_return_machine_readable_progress(cli, capsys, arguments, path, body):
    module, calls, _ = cli
    assert module.main(arguments) == 0
    assert json.loads(capsys.readouterr().out) == {'status': 'queued'}
    assert len(calls) == 1
    request = calls[0]
    assert request.full_url == 'http://localhost:8766/api/workshop' + path
    assert request.get_method() == ('POST' if body is not None else 'GET')
    assert (json.loads(request.data) if request.data is not None else None) == body
    if body is not None:
        assert request.get_header('Origin') == 'http://localhost:8766'


@pytest.mark.parametrize('location', ['http://outside.example/private', '/api/workshop/library'])
def test_actual_urllib_redirect_processing_never_follows_a_redirect(cli, capsys, location):
    module, calls, response = cli
    response.code, response.location = 302, location
    assert module.main(['library']) == 1
    assert 'redirect' in capsys.readouterr().err.lower()
    assert len(calls) == 1


def test_shell_proxy_cannot_capture_local_world_requests(cli, monkeypatch):
    module, calls, _ = cli
    monkeypatch.setenv('http_proxy', 'http://outside.example:8080')
    monkeypatch.setenv('HTTP_PROXY', 'http://outside.example:8080')
    monkeypatch.setenv('no_proxy', '')
    assert module.main(['library']) == 0
    assert len(calls) == 1 and calls[0].host == 'localhost:8766'


@pytest.mark.parametrize('setting', ['weather.amplitude=NaN', 'weather.amplitude=Infinity', 'run.years=12'])
def test_bad_or_duplicate_settings_fail_without_starting_work(cli, setting):
    module, calls, _ = cli
    with pytest.raises(SystemExit) as error:
        module.main(['run', '--world', 'source/world.npz', '--name', 'Study', '--years', '20', '--setting', setting])
    assert error.value.code == 2
    assert not calls


def test_api_validation_error_is_readable_and_returns_failure(cli, capsys):
    module, calls, response = cli
    response.code, response.body = 422, {'detail': 'Use at most 10,000 founding people'}
    assert module.main(['library']) == 1
    assert 'Use at most 10,000 founding people' in capsys.readouterr().err
    assert len(calls) == 1


@pytest.mark.parametrize('year', ['-1', '100001', '2.5'])
def test_invalid_community_year_never_requests_or_changes_a_world(cli, year):
    module, calls, _ = cli
    with pytest.raises(SystemExit) as error:
        module.main(['community', 'saved-run', '--year', year])
    assert error.value.code == 2
    assert not calls


@pytest.mark.parametrize('year', ['-1', '100001', '2.5'])
def test_invalid_life_year_never_requests_or_changes_a_world(cli, year):
    module, calls, _ = cli
    with pytest.raises(SystemExit) as error:
        module.main(['life', 'saved-run', '--year', year])
    assert error.value.code == 2
    assert not calls
