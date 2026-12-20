"""Prepare, then explicitly apply run 16's missing crop-threat projections.

Default preparation changes only verification artifacts. --apply updates only
this run's ecology_snapshot.detail and snapshot.json after checking the prepared
proof. If publication is interrupted after the database commit, repeat --apply:
old or already-proposed values are recognized without replaying or rewriting facts.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

import numpy as np
from psycopg import sql

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mores import checkpoint, db, ecology, workshop_history
from mores.engine import Simulation
from mores.narrative import NarrativeTracker

RUN_ID = 16
CENSUS_YEARS = list(range(0, 501, 25))
JOB = 'the-living-riverlands-500-years-20260908-025312-dedca90a'
SOURCE_SHA = '7f7975f7aab90629d2a41aeea36d03b630ad1e4e9668bfb142b8b52ac64e80b8'
LAYERS = ('pests', 'crop_disease')
UNIT = 'crop-host burden fraction'
PROTECTED_FILES = ('checkpoint.mores', 'config.toml', 'status.json', 'history-status.json',
                   'events.jsonl', 'narrative.jsonl')
FACT_TABLES = ('settlement', 'life_event', 'settlement_event', 'trait_change',
               'culture_snapshot', 'culture_census', 'narrative_event', 'narrative_cause',
               'narrative_principal', 'trait_variant', 'region', 'settlement_region',
               'run_checkpoint', 'voice_profile', 'flavor_text')
ROOT = Path(__file__).resolve().parents[1]


class RepairError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise RepairError(message)


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def canonical(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False) + '\n').encode()


def value_hash(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def atomic_bytes(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix='.' + path.name + '-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def save_json(path, value):
    atomic_bytes(path, canonical(value))


def read_json(path):
    return json.loads(Path(path).read_text())


def job_directory(root):
    directory, status = workshop_history._job(root, JOB)
    require(status.get('status') == 'complete' and status.get('year') == 500,
            'the fixed source job is not complete at year 500')
    return directory


def file_hashes(directory):
    return {name: digest(directory / name) for name in PROTECTED_FILES}


def validate_projection(old, new):
    require(isinstance(old, dict) and isinstance(new, dict), 'projection is not a payload')
    require(all(name not in old.get('layers', {}) and name not in old.get('units', {}) for name in LAYERS),
            'original payload already contains a repair target')
    stripped = deepcopy(new)
    size = old['width'] * old['height']
    for name in LAYERS:
        values = stripped.get('layers', {}).pop(name, None)
        unit = stripped.get('units', {}).pop(name, None)
        require(isinstance(values, list) and len(values) == size and unit == UNIT,
                'new projection has a missing grid or wrong unit')
        require(all(type(value) in (int, float) and np.isfinite(value) and 0 <= value <= 1 for value in values),
                'new projection has invalid crop-threat values')
    require(stripped == old, 'replay changed facts beyond the two missing grids and units')


def project_snapshot(old, ecology_payload):
    validate_projection(old['ecology'], ecology_payload)
    updated = deepcopy(old)
    updated['ecology'] = deepcopy(ecology_payload)
    return updated


def connect():
    return db.connect(db.resolve_dsn())


def table_fingerprint(conn, table, predicate, params):
    query = sql.SQL('select md5(to_jsonb(t)::text) as row_hash from public.{} t where {} order by row_hash').format(
        sql.Identifier(table), sql.SQL(predicate))
    result, count = hashlib.sha256(), 0
    with conn.cursor(name='projection_' + table) as cursor:
        cursor.execute(query, params)
        while rows := cursor.fetchmany(1000):
            for row in rows:
                result.update(row[0].encode())
                count += 1
    return {'rows': count, 'sha256_of_ordered_row_md5': result.hexdigest()}


def read_database(conn, *, lock=False):
    suffix = ' for update' if lock else ''
    run = conn.execute('select to_jsonb(r) from public.run r where id=%s' + suffix, (RUN_ID,)).fetchone()
    require(run is not None, 'the fixed kept run is missing')
    censuses = [[year, detail] for year, detail in conn.execute(
        'select year,detail from public.ecology_snapshot where run_id=%s order by year' + suffix, (RUN_ID,))]
    protected = {table: table_fingerprint(conn, table, 'run_id=%s', (RUN_ID,)) for table in FACT_TABLES}
    # Prior worlds' identities, checkpoint bytes and saved landscape projections
    # are independently pinned. The mutation below cannot target their run IDs.
    for table, key in (('run', 'id'), ('run_checkpoint', 'run_id'), ('ecology_snapshot', 'run_id')):
        protected['prior_' + table] = table_fingerprint(conn, table, key + ' between %s and %s', (3, 15))
    return {'run': run[0], 'censuses': censuses, 'protected': protected}


def archive_views(out):
    archive = out / 'prior-views'
    archive.mkdir(exist_ok=True)
    records = {}
    for name in ('destination.json', 'destination-stories.json', 'selected-story.json', 'dossier.md'):
        source = out.parent / name
        if source.is_file():
            target = archive / name
            if target.exists():
                require(digest(target) == digest(source), 'prior verification archive already differs')
            else:
                shutil.copyfile(source, target)
            records[name] = digest(target)
    save_json(out / 'prior-views.json', records)


def finish_proof(out, *, annual_years):
    inputs = read_json(out / 'inputs.json')
    old = inputs['database']['censuses']
    proposed = read_json(out / 'candidate-censuses.json')
    require(inputs['run_id'] == RUN_ID and inputs['job'] == JOB, 'candidate has the wrong fixed identity')
    require([row[0] for row in old] == [row[0] for row in proposed] == CENSUS_YEARS,
            'candidate must contain all 21 approved censuses')
    require(annual_years == 500, 'replay did not reach the approved year 500')
    for (year, before), (at, after) in zip(old, proposed):
        require(year == before['year'] == at == after['year'], 'candidate census year differs')
        validate_projection(before, after)
    old_snapshot = read_json(out / 'old-snapshot.json')
    candidate_snapshot = read_json(out / 'candidate-snapshot.json')
    require(candidate_snapshot == project_snapshot(old_snapshot, proposed[-1][1]), 'candidate snapshot changes other saved fields')
    proof = {'kind': 'living-landscape-projection-repair-v1', 'run_id': RUN_ID, 'job': JOB,
             'projection_repair_only': True, 'resimulated_facts_published': False,
             'replayed_years': annual_years, 'exact_final_simulation_rng_narrator': True,
             'all_censuses_equal_except_added_projection': True,
             'census_years': [row[0] for row in proposed],
             'added_layers': list(LAYERS), 'added_unit': UNIT,
             'files': {name: digest(out / name) for name in ('inputs.json', 'old-snapshot.json',
                      'candidate-censuses.json', 'candidate-snapshot.json')}}
    save_json(out / 'proof.json', proof)
    return proof


def prepare(out, *, root=ROOT):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    directory = job_directory(root)
    source = directory / 'checkpoint.mores'
    require(digest(source) == SOURCE_SHA, 'source checkpoint differs from the approved immutable world')
    expected, expected_tracker, _ = checkpoint.load(source)
    require(expected.year == 500 and expected_tracker is not None, 'source lacks its final narrator')
    if not (out / 'inputs.json').exists():
        with connect() as conn:
            conn.execute('set transaction isolation level repeatable read, read only')
            conn.execute("set local statement_timeout='60s'")
            original = read_database(conn)
        run = original['run']
        require(run['id'] == RUN_ID and run['workshop_job_id'] == JOB and run['keep']
                and run['workshop_status'] == 'verified' and run['last_year'] == expected.year
                and run['workshop_checkpoint_sha256'] == SOURCE_SHA, 'run identity is not the approved verified source')
        require([row[0] for row in original['censuses']] == CENSUS_YEARS, 'run lacks an approved census')
        snapshot = directory / 'snapshot.json'
        require(read_json(snapshot)['ecology'] == original['censuses'][-1][1], 'saved and database final projections differ')
        atomic_bytes(out / 'old-snapshot.json', snapshot.read_bytes())
        archive_views(out)
        save_json(out / 'inputs.json', {'job': JOB, 'run_id': RUN_ID, 'files': file_hashes(directory),
            'snapshot_sha256': digest(snapshot), 'database': original})
    inputs = read_json(out / 'inputs.json')
    require([row[0] for row in inputs['database']['censuses']] == CENSUS_YEARS, 'saved preparation lacks an approved census')
    require(file_hashes(directory) == inputs['files'] and digest(directory / 'snapshot.json') == inputs['snapshot_sha256'],
            'source artifacts changed during preparation')
    originals = dict(inputs['database']['censuses'])
    progress = out / 'replay-progress.mores'
    if progress.exists():
        sim, tracker, _ = checkpoint.load(progress)
        checked = [row for row in read_json(out / 'candidate-censuses.json') if row[0] <= sim.year]
        print(f'Resuming projection preparation at year {sim.year}.', flush=True)
    else:
        sim = Simulation(expected.cfg, terrain_field=expected.field)
        tracker = NarrativeTracker(expected.cfg)
        tracker.initial(sim)
        checked = []
    while True:
        if sim.year in originals and (not checked or checked[-1][0] < sim.year):
            projected = ecology.payload(sim)
            validate_projection(originals[sim.year], projected)
            checked.append([sim.year, projected])
            save_json(out / 'candidate-censuses.json', checked)
            checkpoint.save(sim, progress, narrator=tracker)
            print(f'Year {sim.year}: exact census agreement except two added grids and units.', flush=True)
        if sim.year == expected.year:
            break
        tracker.observe(sim, sim.step())
    workshop_history.assert_equivalent(sim, tracker, expected, expected_tracker)
    require(file_hashes(directory) == inputs['files'], 'protected artifacts changed during replay')
    snapshot = project_snapshot(read_json(out / 'old-snapshot.json'), checked[-1][1])
    save_json(out / 'candidate-snapshot.json', snapshot)
    proof = finish_proof(out, annual_years=sim.year)
    print(json.dumps({'status': 'prepared', 'run_id': RUN_ID, 'replayed_years': sim.year,
                      'censuses': len(checked), 'proof': str(out / 'proof.json')}), flush=True)
    return proof


def load_candidate(out):
    proof = read_json(out / 'proof.json')
    require(proof.get('kind') == 'living-landscape-projection-repair-v1' and proof.get('run_id') == RUN_ID
            and proof.get('job') == JOB and proof.get('exact_final_simulation_rng_narrator') is True
            and proof.get('replayed_years') == 500 and proof.get('census_years') == CENSUS_YEARS
            and proof.get('projection_repair_only') is True
            and proof.get('all_censuses_equal_except_added_projection') is True,
            'complete prepared proof is required')
    for name in ('inputs.json', 'old-snapshot.json', 'candidate-censuses.json', 'candidate-snapshot.json'):
        require(digest(out / name) == proof['files'].get(name), 'prepared candidate or backup changed')
    inputs = read_json(out / 'inputs.json')
    require(inputs['job'] == JOB and inputs['run_id'] == RUN_ID, 'prepared identity differs')
    original = inputs['database']['censuses']
    proposed = read_json(out / 'candidate-censuses.json')
    require([row[0] for row in proposed] == [row[0] for row in original] == CENSUS_YEARS, 'prepared census coverage differs')
    for (_, before), (_, after) in zip(original, proposed):
        validate_projection(before, after)
    require(read_json(out / 'candidate-snapshot.json') == project_snapshot(read_json(out / 'old-snapshot.json'), proposed[-1][1]),
            'prepared snapshot changes other saved fields')
    return inputs, proposed


def publish_snapshot(snapshot, candidate, allowed_hashes):
    require(digest(snapshot) in allowed_hashes, 'live snapshot changed before publication')
    atomic_bytes(snapshot, candidate.read_bytes())


def apply(out, *, root=ROOT):
    out = Path(out)
    inputs, proposed = load_candidate(out)
    directory = job_directory(root)
    require(file_hashes(directory) == inputs['files'], 'protected source artifact changed before application')
    snapshot = directory / 'snapshot.json'
    original_sha, candidate_sha = inputs['snapshot_sha256'], digest(out / 'candidate-snapshot.json')
    require(digest(snapshot) in {original_sha, candidate_sha}, 'live snapshot is neither old nor prepared')
    expected = inputs['database']
    with connect() as conn:
        conn.execute("set local lock_timeout='5s'")
        conn.execute("set local statement_timeout='60s'")
        current = read_database(conn, lock=True)
        require(current['run'] == expected['run'] and current['protected'] == expected['protected'],
                'run identity, human facts, checkpoints or prior worlds changed')
        require(current['run']['id'] == RUN_ID and current['run']['workshop_job_id'] == JOB, 'wrong run for application')
        if current['censuses'] == expected['censuses']:
            require(digest(snapshot) == original_sha, 'snapshot was published ahead of the database')
            for year, detail in proposed:
                result = conn.execute('update public.ecology_snapshot set detail=%s::jsonb where run_id=%s and year=%s',
                                      (json.dumps(detail, allow_nan=False), RUN_ID, year))
                require(result.rowcount == 1, 'a prepared census disappeared')
        else:
            require(current['censuses'] == proposed, 'database projections are neither original nor already prepared')
        after = read_database(conn, lock=True)
        require(after['censuses'] == proposed and after['run'] == expected['run'] and after['protected'] == expected['protected'],
                'transaction changed facts outside the prepared projections')
        require(file_hashes(directory) == inputs['files'], 'protected source artifact changed during application')
    # Commit precedes atomic file publication. A retry recognizes the complete
    # proposed DB set and finishes only the file; it never replays or reassigns IDs.
    save_json(out / 'apply-state.json', {'status': 'database_committed', 'run_id': RUN_ID,
        'snapshot_before_sha256': original_sha, 'snapshot_after_sha256': candidate_sha,
        'recovery': 'Repeat the same --apply command to finish the checked snapshot publication.'})
    if digest(snapshot) != candidate_sha:
        publish_snapshot(snapshot, out / 'candidate-snapshot.json', {original_sha})
    require(digest(snapshot) == candidate_sha and file_hashes(directory) == inputs['files'], 'published destination differs')
    result = {'status': 'complete', 'run_id': RUN_ID, 'job': JOB, 'projection_repair_only': True,
              'census_rows': len(proposed), 'source_checkpoint_sha256': inputs['files']['checkpoint.mores'],
              'snapshot_sha256': candidate_sha, 'human_facts_and_prior_world_fingerprints_unchanged': True}
    save_json(out / 'apply-state.json', result)
    print(json.dumps(result), flush=True)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('job', choices=[JOB])
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--apply', action='store_true', help='apply a completed, unchanged prepared proof; rerun to recover interrupted publication')
    args = parser.parse_args(argv)
    (apply if args.apply else prepare)(args.out)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
