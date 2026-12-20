"""Verify a finished branch and a pre-continuation parent baseline, without writes to history."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mores import checkpoint, continuation, db
from psycopg import sql

parser = argparse.ArgumentParser()
parser.add_argument('--parent', type=int, required=True)
parser.add_argument('--child', type=int, required=True)
parser.add_argument('--baseline', type=Path, required=True)
parser.add_argument('--checkpoint', type=Path, required=True)
parser.add_argument('--out', type=Path, required=True)
parser.add_argument('--hashes-only', action='store_true',
                    help='verify checkpoint bytes without loading or advancing the population')
args = parser.parse_args()
before = json.loads(args.baseline.read_text())
with db.connect(db.resolve_dsn()) as conn:
    conn.execute('set transaction read only')
    row = conn.execute('select id,last_year,config,finished_at from public.run where id=%s', (args.parent,)).fetchone()
    state = {'id': row[0], 'last_year': row[1], 'config_sha256': hashlib.sha256(json.dumps(row[2], sort_keys=True).encode()).hexdigest(), 'finished_at': str(row[3]), 'counts': {}}
    allowed = {'settlement', 'trait_variant', 'narrative_event', 'culture_snapshot', 'culture_census', 'life_event', 'settlement_event', 'trait_change', 'flavor_text', 'voice_profile'}
    if set(before['counts']) != allowed:
        raise SystemExit('The baseline must describe the declared history and flavor tables')
    for table in sorted(allowed):
        state['counts'][table] = conn.execute(sql.SQL('select count(*) from public.{} where run_id=%s').format(sql.Identifier(table)), (args.parent,)).fetchone()[0]
    assert state == before, 'The parent record differs from its baseline'
    row = conn.execute('select id,parent_run_id,start_year,last_year,keep,finished_at from public.run where id=%s', (args.child,)).fetchone()
    assert row and row[1] == args.parent and row[2] == before['last_year'] and row[3] > row[2] and row[4] and row[5]
    result = {'parent_unchanged': True, 'child': dict(zip(('id', 'parent', 'start_year', 'last_year', 'keep', 'finished_at'), row))}
    for table, fields in [('voice_profile', 'settlement_id,lineage_id,parent_id,phonology,naming,register,deviations,model,prompt_sha,generated_at'), ('flavor_text', 'kind,subject,text,detail,settlement_id,model,prompt_sha,generated_at'), ('trait_variant', 'dimension,variant_id,label')]:
        query = sql.SQL('select count(*) from (select {} from public.{} where run_id=%s except select {} from public.{} where run_id=%s) changed').format(sql.SQL(fields), sql.Identifier(table), sql.SQL(fields), sql.Identifier(table))
        assert conn.execute(query, (args.parent, args.child)).fetchone()[0] == 0, f'Inherited {table} changed'
    result['events'] = dict(conn.execute('select type,count(*) from public.narrative_event where run_id=%s group by type order by type', (args.child,)).fetchall())
    own_events = sum(result['events'].values())
    result['late_confirmations'] = conn.execute('select count(*) from public.narrative_event where run_id=%s and year<%s', (args.child, before['last_year'])).fetchone()[0]
    result['population_before'] = conn.execute('select sum(population) from public.culture_snapshot where run_id=%s and year=%s', (args.parent, before['last_year'])).fetchone()[0]
    result['population_after'] = conn.execute('select sum(population) from public.culture_snapshot where run_id=%s and year=%s', (args.child, row[3])).fetchone()[0]
    saved = conn.execute("select year,encode(sha256(payload),'hex') from public.run_checkpoint where run_id=%s", (args.child,)).fetchone()
    assert saved[0] == row[3]
    with args.checkpoint.open('rb') as stream:
        file_sha = hashlib.file_digest(stream, 'sha256').hexdigest()
    assert saved[1] == file_sha, 'File and database checkpoints differ'
    del saved
    conn.rollback()
    continuation.prepare_reads(conn, args.child)
    total = conn.execute('select count(*) from narrative_event where run_id=%s', (args.child,)).fetchone()[0]
    assert total == before['counts']['narrative_event'] + own_events
    result['visible_events'] = total
    result['inherited_voices'] = before['counts']['voice_profile']
    result['inherited_cached_texts'] = before['counts']['flavor_text']
    result['checkpoint'] = {'sha256': file_sha, 'resume_checked': False}
    if not args.hashes_only:
        sim, tracker, metadata = checkpoint.load(args.checkpoint)
        assert metadata['run_id'] == args.child and sim.year == row[3]
        continuation._assert_recorded_state(conn, args.child, sim)
        sim.step()
        result['checkpoint'].update(resume_checked=True, loaded_year=row[3],
                                    resumed_year=sim.year, resumed_population=int(sim.pop.living().size))
args.out.parent.mkdir(parents=True, exist_ok=True)
args.out.write_text(json.dumps(result, indent=2, default=str) + '\n')
print(json.dumps(result, indent=2, default=str))
