"""Read-only proof of saved reports against checkpoints and actual history rows."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import websockets
from mores import checkpoint, db, workshop_autopilot, workshop_history


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('ids', nargs='+')
    parser.add_argument('--out', type=Path, default=Path('reports/autopilot-verification/destination.json'))
    parser.add_argument('--before', type=Path, default=Path('reports/autopilot-verification/before.json'))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    proof = {'autopilots': []}
    before = json.loads(args.before.read_text())
    proof['preserved_files'] = {}
    for name, expected in before['files'].items():
        actual = digest(root / name)
        assert actual == expected, f'Prior artifact changed: {name}'
        proof['preserved_files'][name] = actual
    with db.connect(db.resolve_dsn()) as connection:
        connection.execute('set transaction isolation level repeatable read, read only')
        connection.execute("set local statement_timeout='10s'")
        prior = connection.execute('select id,label,keep,last_year,workshop_job_id from run where id=any(%s) order by id',
                                   ([row[0] for row in before['runs']],)).fetchall()
        assert [list(row) for row in prior] == before['runs'], 'A prior run identity changed'
        proof['preserved_run_ids'] = [row[0] for row in prior]
        for ident in args.ids:
            directory = workshop_autopilot.ui._artifact(root, workshop_autopilot.ROOT, ident)
            plan = workshop_autopilot._verified_plan(directory)
            status = json.loads((directory / 'status.json').read_text())
            report = json.loads((directory / 'report.json').read_text())
            assert status['status'] == 'complete'
            job = root / 'worlds/workshop-runs' / plan['job_id']
            source = job / 'checkpoint.mores'
            sim, tracker, _ = checkpoint.load(source)
            rows = connection.execute('select id,keep,workshop_status,last_year,workshop_checkpoint_sha256 from run where workshop_job_id=%s', (plan['job_id'],)).fetchall()
            assert len(rows) == 1
            run_id, keep, verified, year, saved_sha = rows[0]
            assert (run_id, keep, verified, year, saved_sha) == (status['run_id'], True, 'verified', plan['target_year'], digest(source))
            assert report['run_id'] == run_id and report['workshop_job_id'] == plan['job_id']
            payload = connection.execute('select payload from run_checkpoint where run_id=%s', (run_id,)).fetchone()[0]
            replayed, replay_tracker, _ = checkpoint.loads(bytes(payload))
            workshop_history.assert_equivalent(replayed, replay_tracker, sim, tracker)
            final = report['changes']['final']
            assert (final['year'], final['population'], final['settlements']) == (sim.year, int(sim.pop.living().size), int(sim.st.living().size))
            count = connection.execute('select count(*) from narrative_event where run_id=%s', (run_id,)).fetchone()[0]
            assert report['evidence_scope']['total_events'] == count
            citations = set()
            for candidate in report['candidates']:
                for event in candidate['events']:
                    assert event['citation'] == {'run_id': run_id, 'event_id': event['event_id']}
                    actual = connection.execute('select year,type,settlement_id,other_id,participants,magnitude,detail from narrative_event where run_id=%s and id=%s', (run_id, event['event_id'])).fetchone()
                    expected = tuple(event[key] for key in ('year', 'type', 'settlement', 'other', 'participants', 'magnitude', 'detail'))
                    assert actual == expected, f'Source citation differs: {event["event_id"]}'
                    citations.add(event['event_id'])
            proof['autopilots'].append({'id': ident, 'run_id': run_id, 'year': year,
                'population': final['population'], 'settlements': final['settlements'],
                'events': count, 'verified_citations': sorted(citations),
                'candidates': len(report['candidates']),
                'ready_candidates': sum(value['readiness'] == 'ready_for_preparation' for value in report['candidates']),
                'source_sha256': saved_sha, 'report_sha256': digest(directory / 'report.json'),
                'markdown_sha256': digest(directory / 'report.md'), 'one_owned_run': True,
                'database_checkpoint_matches_source': True, 'storage_bytes': status['storage_bytes']})

    async def viewers():
        result = {}
        for port in (8765, 8766):
            async with websockets.connect(f'ws://localhost:{port}/ws', max_size=None, close_timeout=1) as socket:
                value = json.loads(await socket.recv())
                result[str(port)] = {key: value[key] for key in ('latest', 'paused', 'rate')}
        assert result['8765']['latest'] >= before['8765']['latest']
        assert result['8765']['paused'] == before['8765']['paused']
        assert result['8766']['latest'] == 0 and result['8766']['paused']
        return result
    proof['viewers'] = asyncio.run(viewers())
    args.out.write_text(json.dumps(proof, indent=2) + '\n')
    print(json.dumps({'verified_autopilots': len(proof['autopilots']), 'preserved_files': len(proof['preserved_files']),
                      'preserved_runs': proof['preserved_run_ids'], 'viewers': proof['viewers']}))


if __name__ == '__main__':
    main()
