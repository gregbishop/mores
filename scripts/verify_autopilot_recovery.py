"""Verify interruption and budget recovery on exclusively owned QA worlds.

This deliberately terminates only the new QA coordinator it just submitted.
It never signals the viewer, Docker service, or unrelated workers. The generator
continues and the production Resume operation must reconcile it safely.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import time

from workshop import call, local_origin


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', type=local_origin, default='http://localhost:8766')
    parser.add_argument('--out', type=Path, default=Path('reports/autopilot-verification/recovery'))
    parser.add_argument('--finish', action='store_true', help='Read and verify the existing final budget run after a verifier interruption; creates no new work.')
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    args.out.mkdir(parents=True, exist_ok=True)
    proof = json.loads((args.out / 'verification.json').read_text()) if args.finish else {'steps': []}

    def save(step, **values):
        proof.update(values)
        proof['steps'].append(step)
        temporary = args.out / '.verification.tmp'
        temporary.write_text(json.dumps(proof, indent=2) + '\n')
        temporary.replace(args.out / 'verification.json')
        print(json.dumps({'step': step, **values}), flush=True)

    def wait(read, predicate, *, seconds=1200):
        started = time.monotonic()
        while time.monotonic() - started < seconds:
            try:
                value = read()
            except RuntimeError as error:
                if not str(error).startswith('Cannot reach the local World Workshop'):
                    raise
                time.sleep(.5)
                continue  # A workshop reload does not stop its detached jobs.
            if predicate(value):
                return value
            if isinstance(value, dict) and value.get('status') == 'failed':
                raise RuntimeError(value.get('error', 'QA run failed'))
            time.sleep(.5)
        raise TimeoutError('QA recovery did not reach its expected state')

    def state(ident):
        return call(args.url, '/autopilot/' + ident)

    def generation_container(ident):
        name = 'mores-generation-' + ident
        result = subprocess.run(['docker', 'ps', '--filter', 'name=^/' + name + '$', '--format', '{{.Names}}'],
                                capture_output=True, text=True, timeout=10, check=True)
        return name in result.stdout.splitlines()

    if args.finish:
        ident = proof['budget_id']
        final = wait(lambda: state(ident), lambda value: value['status'] == 'complete')
        assert final['elapsed_seconds'] >= proof['time_pause']['elapsed_seconds']
        report = call(args.url, final['report_url'].removeprefix('/api/workshop'))
        assert report['year'] == 80 and report['run_id'] == final['run_id']
        save('same_budget_plan_completed_after_limit_increases', budget_final=final)
        return

    existing = call(args.url, '/autopilot')['autopilots']
    assert not any(value['status'] in {'queued', 'running', 'waiting', 'pausing'} for value in existing), 'Another Autopilot is active'
    spec = {'name': 'Autopilot interruption verification', 'draft': {'settings': {'run.years': 3}},
            'geography': {'mode': 'generate', 'seed': 73, 'size': 1024, 'plates': 10, 'km_per_cell': 1.25},
            'limits': {'max_minutes': 480, 'max_storage_mb': 4096}}
    (args.out / 'interruption-spec.json').write_text(json.dumps(spec, indent=2) + '\n')
    created = call(args.url, '/autopilot', spec)
    ident = created['id']
    save('interruption_plan_created', interruption_id=ident)
    wait(lambda: generation_container(ident), bool, seconds=90)
    progress = json.loads((root / 'reports/autopilot' / ident / 'status.json').read_text())
    pid = progress['pid']
    identity = subprocess.check_output(['ps', '-p', str(pid), '-o', 'args='], text=True)
    assert 'mores.workshop_autopilot' in identity and '--run-job ' + ident in identity
    attempts = list((root / 'reports/workshop-generations' / ident).glob('attempt-*'))
    assert len(attempts) == 1
    os.kill(pid, signal.SIGKILL)
    interrupted = wait(lambda: state(ident), lambda value: value['status'] == 'interrupted', seconds=30)
    assert generation_container(ident), 'The coordinator interruption must leave its owned generator alive'
    save('owned_coordinator_interruption_verified', interrupted_state=interrupted)
    resumed = call(args.url, '/autopilot/' + ident + '/resume', {})
    assert resumed['elapsed_seconds'] >= interrupted['elapsed_seconds']
    save('orphan_generation_resume_submitted', resumed_state=resumed)
    complete = wait(lambda: state(ident), lambda value: value['status'] == 'complete')
    final_attempts = list((root / 'reports/workshop-generations' / ident).glob('attempt-*'))
    assert final_attempts == attempts, 'Resume must reuse the original completed attempt'
    assert complete['job_id'] == complete['generation_id'] == ident
    save('orphan_generation_reused_and_report_completed', interruption_final=complete, generation_attempts=1)

    spec = {'name': 'Autopilot budget verification',
            'draft': {'settings': {'run.years': 80, 'population.initial_settlements': 8,
                                    'population.initial_agents_per_settlement': 80}},
            'geography': {'mode': 'saved', 'world': complete['world']},
            'limits': {'max_minutes': 1, 'max_storage_mb': 1}}
    (args.out / 'budget-spec.json').write_text(json.dumps(spec, indent=2) + '\n')
    created = call(args.url, '/autopilot', spec)
    budget_id = created['id']
    save('budget_plan_created', budget_id=budget_id)
    paused = wait(lambda: state(budget_id), lambda value: value['status'] == 'paused')
    assert paused['reason'] == 'storage_limit' and paused['year'] == 0
    assert paused['storage_bytes'] > 1024**2
    checkpoint = root / 'worlds/workshop-runs' / budget_id / 'checkpoint.mores'
    with checkpoint.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    save('actual_storage_limit_saved_initial_checkpoint', storage_pause=paused, initial_checkpoint_sha256=digest)
    resumed = call(args.url, '/autopilot/' + budget_id + '/resume', {'limits': {'max_storage_mb': 1024}})
    assert resumed['elapsed_seconds'] == paused['elapsed_seconds']
    paused_time = wait(lambda: state(budget_id), lambda value: value['status'] in {'paused', 'complete'})
    assert paused_time['status'] == 'paused' and paused_time['reason'] == 'time_limit', paused_time
    assert paused_time['elapsed_seconds'] >= 60
    save('actual_time_limit_retained_spent_budget', time_pause=paused_time)
    call(args.url, '/autopilot/' + budget_id + '/resume', {'limits': {'max_minutes': 10}})
    final = wait(lambda: state(budget_id), lambda value: value['status'] == 'complete')
    assert final['id'] == budget_id and final['elapsed_seconds'] >= paused_time['elapsed_seconds']
    report = call(args.url, final['report_url'].removeprefix('/api/workshop'))
    assert report['year'] == 80 and report['run_id'] == final['run_id']
    save('same_budget_plan_completed_after_limit_increases', budget_final=final)


if __name__ == '__main__':
    main()
