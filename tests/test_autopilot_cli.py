"""Editable Autopilot specifications use the existing local-only CLI transport."""
import json

import pytest

from .test_workshop_cli import cli


@pytest.mark.parametrize(('arguments', 'path', 'body'), [
    (['autopilots'], '/autopilot', None),
    (['autopilot', 'world-trial'], '/autopilot/world-trial', None),
    (['autopilot-pause', 'world-trial'], '/autopilot/world-trial/pause', {}),
    (['autopilot-resume', 'world-trial', '--max-minutes', '600', '--max-storage-mb', '8192'],
     '/autopilot/world-trial/resume', {'limits': {'max_minutes': 600, 'max_storage_mb': 8192}}),
    (['autopilot-report', 'world-trial'], '/autopilot/world-trial/report', None),
])
def test_autopilot_commands(cli, arguments, path, body):
    module, calls, _ = cli
    assert module.main(arguments) == 0
    request = calls[0]
    assert request.full_url.endswith('/api/workshop' + path)
    assert (json.loads(request.data) if request.data is not None else None) == body


def test_start_preserves_editable_spec(cli, tmp_path):
    module, calls, _ = cli
    source = tmp_path / 'world.json'
    body = {'name': 'Coast', 'draft': {'config_id': 'saved-rules'}, 'geography': {'mode': 'generate', 'seed': 4}}
    source.write_text(json.dumps(body))
    assert module.main(['autopilot-start', '--spec', str(source)]) == 0
    assert json.loads(calls[0].data) == body


def test_invalid_spec_does_not_submit(cli, tmp_path, capsys):
    module, calls, _ = cli
    source = tmp_path / 'world.json'
    source.write_text('{broken')
    assert module.main(['autopilot-start', '--spec', str(source)]) == 1
    assert not calls
    assert 'specification' in capsys.readouterr().err
