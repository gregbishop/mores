"""Capture or check existing Mores artifacts, history identities and viewer state."""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import websockets
from mores import db


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def capture_files(root, prior_files, runs, autopilot_root):
    # Verify inherited evidence before any overlapping current path is captured.
    for filename, expected in prior_files.items():
        assert digest(root / filename) == expected, filename
    files = dict(prior_files)

    def include(directory):
        for source in sorted(directory.rglob('*')):
            if source.is_file():
                assert source.resolve().is_relative_to(root.resolve()), source
                files[str(source.relative_to(root))] = digest(source)

    jobs = {row[4] for row in runs if row[2] and row[4]}
    for item in sorted((root / autopilot_root).glob('*/plan.json')):
        plan = json.loads(item.read_text())
        include(item.parent)
        if plan.get('job_id'):
            jobs.add(plan['job_id'])
    for job in sorted(jobs):
        assert isinstance(job, str) and Path(job).name == job, 'Invalid saved job identity'
        include(root / 'worlds/workshop-runs' / job)
    return files


def verify_prior_state(prior, runs, current):
    rows = {row[0]: list(row) for row in runs}
    for row in prior['runs']:
        assert rows.get(row[0]) == list(row), f'Preserved run {row[0]} changed'
    previous = prior.get('viewers', prior)
    assert current['8765']['latest'] >= previous['8765']['latest'], 'Original viewer moved backward'
    assert current['8766']['latest'] == 0 and current['8766']['paused'], 'Workshop is no longer paused at year zero'
    for port in ('8765', '8766'):
        for field in ('paused', 'rate'):
            assert current[port][field] == previous[port][field], f'Viewer {port} {field} changed'


async def viewers():
    result = {}
    for port in (8765, 8766):
        async with websockets.connect(f'ws://localhost:{port}/ws', max_size=None, close_timeout=1) as socket:
            value = json.loads(await socket.recv())
            result[str(port)] = {key: value[key] for key in ('latest', 'paused', 'rate')}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture', action='store_true')
    parser.add_argument('--out-dir', type=Path, default=Path('reports/living-world-verification'), help='Separate destination for before.json and preservation.json.')
    parser.add_argument('--prior', type=Path, default=Path('reports/autopilot-verification/before.json'), help='Inherited baseline to verify before capturing current kept work.')
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    destination = root / args.out_dir
    path = destination / 'before.json'
    if args.capture:
        if path.exists():
            raise SystemExit('The original preservation baseline already exists')
        prior = json.loads((root / args.prior).read_text())
        from mores.workshop_autopilot import ROOT
        with db.connect(db.resolve_dsn()) as conn:
            conn.execute('set transaction read only')
            runs = conn.execute('select id,label,keep,last_year,workshop_job_id from run order by id').fetchall()
        files = capture_files(root, prior['files'], runs, ROOT)
        result = {'files': files, 'runs': runs, 'viewers': asyncio.run(viewers())}
        verify_prior_state(prior, runs, result['viewers'])
        destination.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, indent=2) + '\n')
    else:
        result = json.loads(path.read_text())
        for filename, expected in result['files'].items():
            assert digest(root / filename) == expected, filename
        with db.connect(db.resolve_dsn()) as conn:
            conn.execute('set transaction read only')
            rows = conn.execute('select id,label,keep,last_year,workshop_job_id from run where id=any(%s) order by id', ([row[0] for row in result['runs']],)).fetchall()
        current = asyncio.run(viewers())
        verify_prior_state(result, rows, current)
        (destination / 'preservation.json').write_text(json.dumps({
            'files': result['files'], 'runs': result['runs'], 'viewers': current}, indent=2) + '\n')
        result['viewers'] = current
    print(json.dumps({'files_verified': len(result['files']), 'prior_runs': len(result['runs']), 'viewers': result['viewers']}))


if __name__ == '__main__':
    main()
