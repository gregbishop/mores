"""Verify saved ecology, event links and exact replay against destination records."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mores import checkpoint, db, ecology, workshop_history
from mores.autopilot_stories import build_report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('job')
    parser.add_argument('--out', type=Path, default=Path('reports/living-world-verification/destination.json'))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    directory, status = workshop_history._job(root, args.job)
    source = directory / 'checkpoint.mores'
    with source.open('rb') as stream:
        source_sha = hashlib.file_digest(stream, 'sha256').hexdigest()
    sim, narrator, _ = checkpoint.load(source)
    ecology.validate_state(sim)
    saved = json.loads((directory / 'snapshot.json').read_text())
    expected = ecology.payload(sim)
    assert expected == saved['ecology']
    with db.connect(db.resolve_dsn()) as conn:
        conn.execute('set transaction isolation level repeatable read, read only')
        conn.execute("set local statement_timeout='10s'")
        rows = conn.execute('select id,last_year,workshop_checkpoint_sha256 from run where workshop_job_id=%s and keep and workshop_status=\'verified\'', (args.job,)).fetchall()
        assert len(rows) == 1
        run_id, year, recorded_sha = rows[0]
        assert year == sim.year == saved['year'] and recorded_sha == source_sha
        raw = conn.execute('select payload from run_checkpoint where run_id=%s', (run_id,)).fetchone()[0]
        replayed, replay_narrator, _ = checkpoint.loads(bytes(raw))
        workshop_history.assert_equivalent(replayed, replay_narrator, sim, narrator)
        censuses = conn.execute('select year,detail from ecology_snapshot where run_id=%s order by year', (run_id,)).fetchall()
        assert censuses[0][0] == 0 and censuses[-1] == (sim.year, expected)
        changed = [name for name in expected['layers'] if expected['layers'][name] != censuses[0][1]['layers'][name]]
        assert {'trees', 'grass', 'flowers', 'fish', 'crops'} <= set(changed)
        for recorded_year, detail in censuses:
            counts = dict(conn.execute('select settlement_id,population from culture_snapshot where run_id=%s and year=%s', (run_id, recorded_year)))
            assert all(row['population'] == counts.get(row['id'], 0) for row in detail['settlements'])
        events = conn.execute("select id,year,type,settlement_id,detail from narrative_event where run_id=%s and trigger='ecology' order by year,id", (run_id,)).fetchall()
        links = []
        for event_id, event_year, kind, sid, detail in events:
            for link in detail.get('links', []):
                match = conn.execute("select id,year,type,detail from narrative_event where run_id=%s and detail->>'key'=%s and (year,id)<(%s,%s)", (run_id, link['source_key'], event_year, event_id)).fetchall()
                assert len(match) == 1
                links.append({'source_event_id': match[0][0], 'source_type': match[0][2],
                              'event_id': event_id, 'type': kind, 'year': event_year,
                              'settlement': sid, 'source_key': link['source_key']})
        assert any(link['source_type'] == 'harvest_failure' and link['type'] == 'food_shortage' for link in links)
    # Read-only report generation proves the same events feed story preparation;
    # this saves a verification artifact, never replaces an existing report.
    report = build_report(args.job)
    result = {'job': args.job, 'run_id': run_id, 'year': year,
              'population': int(sim.pop.living().size), 'settlements': int(sim.st.living().size),
              'source_sha256': source_sha, 'exact_replay': True,
              'native_grid': list(sim.field.sea.shape), 'ecology_grid': [expected['height'], expected['width']],
              'census_years': [row[0] for row in censuses], 'changed_layers': changed,
              'ecological_events': len(events), 'verified_links': links,
              'summary': expected['summary'], 'story_candidates': len(report['candidates'])}
    args.out.write_text(json.dumps(result, indent=2) + '\n')
    args.out.with_name('story-report.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps({key: value for key, value in result.items() if key not in {'verified_links', 'summary'}}, indent=2))


if __name__ == '__main__':
    main()
