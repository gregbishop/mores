"""The operator can inspect exact recorded ecology and causes with GET requests."""
import json

import pytest

from .test_workshop_cli import cli


@pytest.mark.parametrize(('arguments', 'path'), [
    (['ecology', 'saved-run'], '/jobs/saved-run/ecology'),
    (['ecology', 'saved-run', '--year', '0'], '/jobs/saved-run/ecology?year=0'),
    (['ecology', 'saved-run', '--year', '37'], '/jobs/saved-run/ecology?year=37'),
    (['ecology', 'saved-run', '--year', '100000'], '/jobs/saved-run/ecology?year=100000'),
    (['why', 'saved-run', '42'], '/jobs/saved-run/events/42/why'),
])
def test_ecology_inspection_routes_preserve_scope_and_read_only_transport(cli, capsys, arguments, path):
    module, calls, response = cli
    response.body = {'requested_year': 37, 'recorded_year': 30, 'available': True}
    assert module.main(arguments) == 0
    assert json.loads(capsys.readouterr().out) == response.body
    assert len(calls) == 1
    request = calls[0]
    assert request.full_url == 'http://localhost:8766/api/workshop' + path
    assert request.get_method() == 'GET' and request.data is None


@pytest.mark.parametrize('arguments', [
    ['ecology', 'saved-run', '--year', '-1'],
    ['ecology', 'saved-run', '--year', '100001'],
    ['ecology', 'saved-run', '--year', '1.5'],
    ['ecology', '../other-run'],
    ['why', 'saved-run', '0'],
    ['why', 'saved-run', '-1'],
    ['why', 'saved-run', '1.5'],
    ['why', '../other-run', '42'],
])
def test_invalid_ecological_identifiers_and_years_fail_before_transport(cli, arguments):
    module, calls, _ = cli
    with pytest.raises(SystemExit) as failure:
        module.main(arguments)
    assert failure.value.code == 2 and not calls


def test_explanation_missing_from_selected_world_remains_a_readable_failure(cli, capsys):
    module, calls, response = cli
    response.code, response.body = 404, {'detail': 'No such event in this world'}
    assert module.main(['why', 'saved-run', '42']) == 1
    assert 'No such event in this world' in capsys.readouterr().err
    assert len(calls) == 1 and calls[0].get_method() == 'GET'
