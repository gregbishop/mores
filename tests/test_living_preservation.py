"""Preservation capture includes kept artifacts without rewriting prior evidence."""
from pathlib import Path

import pytest

from scripts.verify_living_preservation import capture_files, digest, verify_prior_state


def artifact(root, name, text='recorded artifact'):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_capture_includes_every_kept_job_file_and_existing_autopilot_report(tmp_path):
    old = artifact(tmp_path, 'old/world.json')
    kept = artifact(tmp_path, 'worlds/workshop-runs/kept/events.jsonl')
    artifact(tmp_path, 'worlds/workshop-runs/kept/nested/evidence.json')
    artifact(tmp_path, 'worlds/workshop-runs/unkept/status.json')
    artifact(tmp_path, 'autopilots/study/plan.json', '{"job_id":"owned"}')
    report = artifact(tmp_path, 'autopilots/study/report.md')
    owned = artifact(tmp_path, 'worlds/workshop-runs/owned/status.json')
    runs = [(1, 'kept', True, 20, 'kept'), (2, 'unkept', False, 4, 'unkept')]
    files = capture_files(tmp_path, {'old/world.json': digest(old)}, runs, Path('autopilots'))
    for source in (old, kept, report, owned):
        assert files[str(source.relative_to(tmp_path))] == digest(source)
    assert 'worlds/workshop-runs/kept/nested/evidence.json' in files
    assert 'worlds/workshop-runs/unkept/status.json' not in files


def test_capture_rejects_changed_prior_artifact_before_recapturing_same_job(tmp_path):
    source = artifact(tmp_path, 'worlds/workshop-runs/kept/status.json', 'original')
    prior = {str(source.relative_to(tmp_path)): digest(source)}
    source.write_text('changed')
    with pytest.raises(AssertionError, match='status.json'):
        capture_files(tmp_path, prior, [(1, 'kept', True, 20, 'kept')], Path('autopilots'))


def test_prior_run_identities_and_viewer_controls_cannot_be_silently_rebaselined():
    rows = [[1, 'original', True, 20, 'kept']]
    viewers = {'8765': {'latest': 80, 'paused': False, 'rate': 4}, '8766': {'latest': 0, 'paused': True, 'rate': 4}}
    prior = {'runs': rows, 'viewers': viewers}
    verify_prior_state(prior, rows + [[2, 'new', True, 2, 'new']], viewers)
    with pytest.raises(AssertionError, match='run'):
        verify_prior_state(prior, [[1, 'renamed', True, 20, 'kept']], viewers)
    with pytest.raises(AssertionError, match='rate'):
        verify_prior_state(prior, rows, {**viewers, '8765': {**viewers['8765'], 'rate': 8}})
