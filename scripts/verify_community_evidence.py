"""Verify recorded community facts, annual resource balances and named stories."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mores import checkpoint, community, db, ecology, place_names, workshop_history
from mores.autopilot_stories import build_report
from mores.engine import Simulation
from mores.narrative import NarrativeTracker
from mores.workshop_ecology import EVENT_COLUMNS, EVENT_SELECT
from scripts.verify_societies_evidence import equal, require, validate_census


def annual_ledger(previous, current):
    before = {row['id']: row for row in previous['settlements']}
    for row in current['settlements']:
        entering = before.get(row['id'], {}).get('food_reserves', 0.)
        available = entering + row['food_produced'] + row['food_imports'] + row['food_received']
        accounted = sum(row[key] for key in ('food_reserves', 'food_consumed', 'food_spoiled', 'food_exports', 'food_sent'))
        accounted += row.get('festival_food_spent', 0.)
        equal(available, accounted, f"Unbalanced food ledger at year {current['year']}, place {row['id']}")


def event_evidence(events):
    by_key = defaultdict(list)
    for event in events:
        key = event['detail'].get('key')
        if key: by_key[key].append(event)
    references, links, remembered_wars, shortage_wars, accounts = [], [], [], [], []
    for event in events:
        detail = event['detail']
        for field, destination in (('links', links), ('references', references)):
            for ref in detail.get(field, []):
                matches = by_key[ref['source_key']]
                require(len(matches) == 1, 'A recorded source key is ambiguous or missing')
                source = matches[0]
                require((source['year'], source['event_id']) < (event['year'], event['event_id']), 'A source does not precede its consequence/account')
                destination.append({'source_event_id': source['event_id'], 'event_id': event['event_id'], 'relationship': ref['relationship']})
        if detail.get('claim', {}).get('epistemic_status') == 'belief':
            interpreted = [ref for ref in detail.get('references', []) if ref['relationship'] == 'interprets']
            require(len(interpreted) == 1, 'An account has no unique factual reference')
            source = by_key[interpreted[0]['source_key']][0]
            fact = detail['fact']
            require(fact['type'] == source['type'] and fact['year'] == source['year'], 'An account misstates its factual source identity')
            if fact['type'] == 'settlement_conquered':
                require((fact['winner'], fact['loser'], fact['killed']) == (source['other'], source['settlement'], source['detail']['killed']), 'An account rewrote conquest facts')
            else:
                require(fact['settlement'] == source['settlement'] and fact['site_id'] == source['detail']['site_id'], 'An account rewrote return facts')
            accounts.append({'event_id': event['event_id'], 'source_event_id': source['event_id'], 'holder': event['settlement'], 'interpretation': detail['claim']['interpretation']})
        if event['type'] == 'settlement_conquered' and detail.get('model') == 'community-v1':
            draw, rate = detail['initiation_draw'], detail['augmented_rate']
            require(0 <= draw < rate <= 1, 'Invalid initiation probability')
            for contribution, threshold, destination in (
                ('memory_contributed', 'without_memory_rate', remembered_wars),
                ('shortage_contributed', 'without_food_rate', shortage_wars)):
                require(detail[contribution] == (detail[threshold] <= draw), 'Conflict removal comparison disagrees with credit')
                if detail[contribution]: destination.append(event['event_id'])
    opposed = defaultdict(set)
    for account in accounts: opposed[account['source_event_id']].add(account['interpretation'])
    return {'event_counts': dict(Counter(event['type'] for event in events)),
            'causal_links': len(links), 'historical_references': len(references), 'attributed_accounts': len(accounts),
            'conflicting_sources': sum(len(values) > 1 for values in opposed.values()),
            'remembered_wars': remembered_wars, 'shortage_wars': shortage_wars}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('job')
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--replay-annual', action='store_true')
    args = parser.parse_args(); started = time.monotonic()
    root = Path(__file__).resolve().parents[1]
    directory, status = workshop_history._job(root, args.job)
    require(status['status'] == 'complete', 'World is unfinished')
    source = directory / 'checkpoint.mores'
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    expected, narrator, _ = checkpoint.load(source)
    community.validate(expected)
    saved = json.loads((directory / 'snapshot.json').read_text())
    require(saved.get('community') == community.payload(expected), 'Saved snapshot differs from checkpoint communities')
    with db.connect(db.resolve_dsn()) as conn:
        conn.execute('set transaction isolation level repeatable read, read only')
        conn.execute("set local statement_timeout='10s'")
        record = conn.execute("select id,last_year from run where workshop_job_id=%s and workshop_status='verified' and keep", (args.job,)).fetchone()
        require(record is not None and record[1] == expected.year, 'No matching verified kept world')
        run_id = record[0]
        names = place_names.from_database(conn, run_id)
        censuses = dict(conn.execute('select year,detail from community_snapshot where run_id=%s order by year', (run_id,)))
        landscapes = dict(conn.execute('select year,detail from ecology_snapshot where run_id=%s order by year', (run_id,)))
        events = [dict(zip(EVENT_COLUMNS, row), run_id=run_id) for row in conn.execute(f'select {EVENT_SELECT} from narrative_event where run_id=%s order by year,id', (run_id,))]
    require(censuses.get(expected.year) == community.payload(expected), 'Final recorded community differs from checkpoint')
    proof = event_evidence(events)
    replayed = 0
    if args.replay_annual:
        require(0 in censuses, 'Annual replay requires a year-zero origin')
        sim = Simulation(expected.cfg, terrain_field=expected.field if expected.cfg.terrain.generator == 'worldengine' else None)
        tracker = NarrativeTracker(expected.cfg) if narrator else None
        if tracker: tracker.initial(sim)
        previous = ecology.payload(sim)
        require(community.payload(sim) == censuses[0], 'Initial recorded community differs from replay')
        while sim.year < expected.year:
            yearly = sim.step()
            if tracker: tracker.observe(sim, yearly)
            community.validate(sim)
            current = ecology.payload(sim)
            if current:
                annual_ledger(previous, current)
                if current.get('society') and current.get('biodiversity'):
                    validate_census(current, dict(enumerate(sim.settlement_counts().tolist())))
            if sim.year in censuses: require(community.payload(sim) == censuses[sim.year], 'Recorded community differs from annual replay')
            if sim.year in landscapes: require(current == landscapes[sim.year], 'Recorded landscape differs from annual replay')
            previous = current
            if sim.year % 25 == 0: print(f'Verified annual state and food balances through year {sim.year}.', flush=True)
        workshop_history.assert_equivalent(sim, tracker, expected, narrator)
        replayed = sim.year
    report = build_report(args.job)
    originals = {event['event_id']: event for event in events}
    for candidate in report['candidates']:
        require(not place_names.PLACE.search(candidate['title']), 'Story title contains a numeric place placeholder')
        for event in candidate['events']:
            original = originals[event['event_id']]
            require(event['citation'] == {'run_id': run_id, 'event_id': event['event_id']}, 'Story citation points outside the world')
            require(all(event[key] == original[key] for key in ('year', 'type', 'settlement', 'other')), 'Story changes factual identity')
            require(event['detail'] == names.project(original['detail'], original['year']), 'Story changes recorded details')
            require(not place_names.PLACE.search(event['text']), 'Story event contains a numeric place placeholder')
    require(hashlib.sha256(source.read_bytes()).hexdigest() == source_hash, 'Verification changed the saved world')
    result = {'job_id': args.job, 'run_id': run_id, 'year': expected.year, 'source_sha256': source_hash,
              'population': int(expected.pop.alive[:expected.pop.n].sum()), 'living_settlements': len(expected.st.living()),
              'community_censuses': sorted(censuses), 'annual_years_verified': replayed,
              'story_candidates': len(report['candidates']), **proof, 'elapsed_seconds': time.monotonic() - started}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')
    print(json.dumps(result, allow_nan=False))


if __name__ == '__main__': main()
