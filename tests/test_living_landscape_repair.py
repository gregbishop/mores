"""A projection repair cannot rewrite recorded facts or duplicate a partial apply."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from scripts import repair_living_landscape as repair


def pair():
    old = {'year': 25, 'width': 2, 'height': 1, 'layers': {'trees': [.2, .3]},
           'units': {'trees': 'cover'}, 'summary': {'food_reserves': 3},
           'settlements': [{'id': 0, 'population': 4}]}
    new = deepcopy(old)
    for name in repair.LAYERS:
        new['layers'][name] = [.1, .2]
        new['units'][name] = repair.UNIT
    return old, new


def test_only_two_missing_projection_grids_and_units_are_accepted():
    old, new = pair()
    repair.validate_projection(old, new)


@pytest.mark.parametrize('damage', ['people', 'old_grid', 'unit', 'missing_grid', 'nonfinite', 'extra'])
def test_any_nonprojection_difference_is_rejected(damage):
    old, new = pair()
    if damage == 'people': new['settlements'][0]['population'] += 1
    elif damage == 'old_grid': new['layers']['trees'][0] += .1
    elif damage == 'unit': new['units']['pests'] = 'people'
    elif damage == 'missing_grid': new['layers'].pop('pests')
    elif damage == 'nonfinite': new['layers']['pests'][0] = float('nan')
    else: new['summary']['new_fact'] = 1
    with pytest.raises(repair.RepairError):
        repair.validate_projection(old, new)


def test_snapshot_projection_keeps_every_other_saved_field():
    old, new = pair()
    saved = {'year': 25, 'people': [1, 2], 'events': [{'id': 88}], 'ecology': old}
    updated = repair.project_snapshot(saved, new)
    assert saved['ecology'] == old
    assert updated == {**saved, 'ecology': new}


def bundle(tmp_path):
    out = tmp_path / 'repair'
    out.mkdir()
    job = tmp_path / 'job'
    job.mkdir()
    old, new = pair()
    old_rows, new_rows = [], []
    for year in range(0, 501, 25):
        old_rows.append([year, dict(deepcopy(old), year=year)])
        new_rows.append([year, dict(deepcopy(new), year=year)])
    old, new = old_rows[-1][1], new_rows[-1][1]
    snapshot = job / 'snapshot.json'
    snapshot.write_text(json.dumps({'year': 500, 'ecology': old, 'people': [4]}))
    for name in repair.PROTECTED_FILES:
        (job / name).write_text('immutable ' + name)
    original = {'run': {'id': repair.RUN_ID, 'workshop_job_id': repair.JOB},
                'censuses': old_rows, 'protected': {'narrative_event': {'rows': 5, 'sha256': 'original'}}}
    repair.save_json(out / 'inputs.json', {'job': repair.JOB, 'run_id': repair.RUN_ID,
        'files': repair.file_hashes(job), 'snapshot_sha256': repair.digest(snapshot), 'database': original})
    (out / 'old-snapshot.json').write_bytes(snapshot.read_bytes())
    repair.save_json(out / 'candidate-censuses.json', new_rows)
    repair.save_json(out / 'candidate-snapshot.json', repair.project_snapshot(json.loads(snapshot.read_text()), new))
    repair.finish_proof(out, annual_years=500)
    return out, job, original


class Connection:
    def __init__(self, state):
        self.state = state
        self.pending = None
        self.writes = []
    def __enter__(self):
        self.pending = deepcopy(self.state)
        return self
    def __exit__(self, kind, value, tb):
        if kind is None:
            self.state.clear()
            self.state.update(self.pending)
        self.pending = None
    def execute(self, sql, params=None):
        if sql.startswith('update public.ecology_snapshot'):
            payload, run, year = params
            assert run == repair.RUN_ID
            self.writes.append((run, year))
            self.pending['censuses'] = [[at, json.loads(payload) if at == year else row]
                                       for at, row in self.pending['censuses']]
            return type('Result', (), {'rowcount': 1})()


def configure(monkeypatch, job, state):
    conn = Connection(state)
    monkeypatch.setattr(repair, 'job_directory', lambda root: job)
    monkeypatch.setattr(repair, 'connect', lambda: conn)
    monkeypatch.setattr(repair, 'read_database', lambda connection, lock=False: deepcopy(connection.pending))
    return conn


def test_apply_can_finish_snapshot_after_database_commit_without_rewriting_events(tmp_path, monkeypatch):
    out, job, original = bundle(tmp_path)
    conn = configure(monkeypatch, job, deepcopy(original))
    publish = repair.publish_snapshot
    monkeypatch.setattr(repair, 'publish_snapshot', lambda *args: (_ for _ in ()).throw(OSError('interrupted publication')))
    with pytest.raises(OSError):
        repair.apply(out, root=tmp_path)
    assert conn.state['censuses'] != original['censuses']
    assert conn.state['protected'] == original['protected']
    assert json.loads((job / 'snapshot.json').read_text())['ecology'] == original['censuses'][-1][1]
    monkeypatch.setattr(repair, 'publish_snapshot', publish)
    repair.apply(out, root=tmp_path)
    assert conn.writes == [(repair.RUN_ID, year) for year in range(0, 501, 25)]
    assert json.loads((job / 'snapshot.json').read_text())['ecology'] == conn.state['censuses'][-1][1]
    assert json.loads((out / 'apply-state.json').read_text())['status'] == 'complete'


@pytest.mark.parametrize('damage', ['source', 'census', 'candidate', 'run'])
def test_changed_inputs_abort_apply_before_any_database_write(tmp_path, monkeypatch, damage):
    out, job, original = bundle(tmp_path)
    state = deepcopy(original)
    conn = configure(monkeypatch, job, state)
    if damage == 'source': (job / 'checkpoint.mores').write_bytes(b'changed')
    elif damage == 'census': state['censuses'][0][1]['summary']['food_reserves'] += 1
    elif damage == 'candidate': (out / 'candidate-censuses.json').write_text('[]')
    else: state['run']['id'] = 15
    with pytest.raises(repair.RepairError):
        repair.apply(out, root=tmp_path)
    assert conn.writes == []


def test_missing_intermediate_census_cannot_receive_a_complete_proof(tmp_path):
    out, _, _ = bundle(tmp_path)
    inputs = repair.read_json(out / 'inputs.json')
    candidates = repair.read_json(out / 'candidate-censuses.json')
    inputs['database']['censuses'].pop(3)
    candidates.pop(3)
    repair.save_json(out / 'inputs.json', inputs)
    repair.save_json(out / 'candidate-censuses.json', candidates)
    with pytest.raises(repair.RepairError):
        repair.finish_proof(out, annual_years=500)


def test_partial_replay_proof_is_rejected_even_when_artifact_hashes_match(tmp_path):
    out, _, _ = bundle(tmp_path)
    proof = repair.read_json(out / 'proof.json')
    proof['replayed_years'] = 25
    repair.save_json(out / 'proof.json', proof)
    with pytest.raises(repair.RepairError):
        repair.load_candidate(out)
