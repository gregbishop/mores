"""Names reach saved JSON and Markdown consumers without rewriting their sources."""
import json
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from mores import place_names, state, worldui
from mores.autopilot_stories import build_report
from .test_autopilot_stories import event, evidence
from .test_workshop_history import completed_job


def test_old_snapshot_and_report_downloads_use_names_and_preserve_source_files(tmp_path, monkeypatch):
    from mores import autopilot_stories
    ident, sim, _ = completed_job(tmp_path)
    snapshot = tmp_path / 'worlds/workshop-runs' / ident / 'snapshot.json'
    snapshot.write_text(json.dumps(state.snapshot(sim)))
    facts = evidence([event(1, 2, 'settlement_conquered', 1, 0, killed=1),
                      event(2, 3, 'settlement_freed', 1, 0, years_held=1)])
    facts.update(workshop_job_id=ident, year=4)
    monkeypatch.setattr(autopilot_stories, '_read_evidence', lambda *a, **kw: facts)
    report = build_report(ident)
    folder = tmp_path / 'reports/autopilot/old-study'
    folder.mkdir(parents=True)
    (folder / 'status.json').write_text(json.dumps({'id': 'old-study', 'status': 'complete'}))
    (folder / 'report.json').write_text(json.dumps(report))
    (folder / 'report.md').write_text(autopilot_stories.markdown(report))
    preserved = {path: path.read_bytes() for path in (snapshot, folder / 'report.json', folder / 'report.md')}
    names = place_names.PlaceNames(42, {0: [(0, 'Ashcombe'), (4, 'New Ashcombe')], 1: [(0, 'Merewick')]}, {0: 0, 1: 0})
    monkeypatch.setattr(place_names, 'for_job', lambda *a, **kw: names)
    app = FastAPI(); app.include_router(worldui.create_router(tmp_path, sim.cfg))
    with TestClient(app) as client:
        saved = client.get(f'/api/workshop/jobs/{ident}/snapshot')
        assert saved.status_code == 200, saved.text
        assert saved.json()['settlements'][0]['name'] == 'New Ashcombe'
        response = client.get('/api/workshop/autopilot/old-study/report')
        assert response.status_code == 200, response.text
        candidate = response.json()['candidates'][0]
        assert 'Ashcombe conquered Merewick' in candidate['events'][0]['text']
        assert 'New Ashcombe' not in json.dumps(candidate)
        assert candidate['events'][0]['settlement'] == 1
        download = client.get('/api/workshop/autopilot/old-study/report.md')
        assert download.status_code == 200, download.text
        assert 'Ashcombe conquered Merewick' in download.text
        assert not place_names.PLACE.search(download.text)
    assert all(path.read_bytes() == original for path, original in preserved.items())
