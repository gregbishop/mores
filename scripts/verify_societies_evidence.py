"""Read-only verification of a kept world's food, species and recorded causes."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import sys
import time

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mores import checkpoint, db, ecology, workshop_history
from mores.autopilot_stories import build_report
from mores.engine import Simulation
from mores.narrative import NarrativeTracker


class EvidenceError(ValueError):
    """A destination record does not support the claimed invariant."""


def require(condition, message):
    if not condition:
        raise EvidenceError(message)


def equal(actual, expected, message):
    require(np.allclose(actual, expected, rtol=1e-8, atol=1e-7), message)


def validate_census(detail, counts):
    """Validate observable facts without inventing missing intervening years."""
    year = detail['year']
    require(detail.get('enabled') and detail.get('source') == 'simulation', 'census is not recorded simulation ecology')
    rows = detail['settlements']
    require(len({row['id'] for row in rows}) == len(rows), f'duplicate census settlement at year {year}')
    require(all(row['population'] == counts.get(row['id'], 0) for row in rows), f'census population differs at year {year}')
    require(sum(row['population'] for row in rows) == sum(counts.values()), f'census omits people at year {year}')
    size = detail['width'] * detail['height']
    layers = {name: np.asarray(values, dtype=float) for name, values in detail['layers'].items()}
    for name, values in layers.items():
        require(values.shape == (size,) and np.isfinite(values).all() and np.all(values >= 0),
                f'invalid {name} grid at year {year}')
    bio = detail.get('biodiversity')
    require(bio and bio.get('enabled') and bio['year'] == year, f'missing biodiversity census at year {year}')
    guilds = defaultdict(list)
    catalog = bio['species']
    require(len({row['id'] for row in catalog}) == len(catalog), 'duplicate species catalog entry')
    require(set(bio['populations']) == {row['id'] for row in catalog}, 'species catalog and populations differ')
    for species in catalog:
        stock = np.asarray(bio['populations'][species['id']], dtype=float)
        require(stock.shape == (size,) and np.isfinite(stock).all() and np.all(stock >= 0), 'invalid species stock')
        habitat = layers['water_fraction' if species['habitat'] == 'water' else 'land_fraction']
        require(np.all(stock <= habitat + 1e-8), 'species exceeds habitat capacity')
        guilds[species['guild']].append(stock)
    for guild, stocks in guilds.items():
        equal(sum(stocks), layers[guild], f'species create or lose {guild} stock at year {year}')
    society = detail.get('society')
    require(society and society.get('enabled') and society['year'] == year, f'missing society census at year {year}')
    for row in rows:
        sid = row['id']
        for metric in ('food_reserves', 'food_produced', 'food_consumed', 'food_spoiled',
                       'food_unmet', 'food_imports', 'food_exports', 'transport_loss',
                       'food_sent', 'food_received', 'pest_loss', 'disease_loss', 'crop_loss'):
            value = row[metric]
            require(isinstance(value, (int, float)) and np.isfinite(value) and value >= 0,
                    f'invalid {metric} at year {year}, settlement {sid}')
        equal(row['crop_loss'], row['pest_loss'] + row['disease_loss'], 'crop loss components disagree')
        equal(row['crop_area'], sum(row['crops'].values()), 'crop mix differs from cultivated area')
        equal(row['food_produced'], sum(row[name] for name in ('harvest', 'foraging', 'hunting', 'fishing', 'livestock_food')),
              'food production components disagree')
        if year > 0:
            equal(row['food_population'], row['food_consumed'] + row['food_unmet'], 'annual food requirement accounting differs')
        require(0 <= row['policy']['since'] <= year, 'policy starts after its census')
    total = lambda name: sum(row[name] for row in rows)
    equal(total('food_exports'), total('food_imports') + total('transport_loss'), 'food trade does not conserve transported food')
    equal(total('trade_spent'), total('trade_earned'), 'food payments do not conserve wealth')
    equal(total('food_sent'), total('food_received'), 'food transfers create or lose inventory')
    return {'year': year, 'population': total('population'), 'living_settlements': sum(row['population'] > 0 for row in rows),
            **{name: total(name) for name in ('food_reserves', 'food_produced', 'food_imports', 'food_exports',
                'transport_loss', 'pest_loss', 'disease_loss', 'crop_loss', 'crop_conversion_loss',
                'policy_cost', 'irrigation_water')},
            'policies': dict(Counter(row['policy']['choice'] for row in rows if row['population'] > 0))}


def validate_annual(sim, previous):
    """Check one actual tick, including years absent from the stored census."""
    current = ecology.payload(sim)
    validate_census(current, dict(enumerate(sim.settlement_counts().tolist())))
    before = {row['id']: row for row in previous['settlements']}
    for row in current['settlements']:
        entering = before.get(row['id'], {}).get('food_reserves', 0.)
        available = entering + row['food_produced'] + row['food_imports'] + row['food_received']
        accounted = (row['food_reserves'] + row['food_consumed'] + row['food_spoiled']
                     + row['food_exports'] + row['food_sent'])
        equal(available, accounted, f"food ledger does not balance at year {sim.year}, settlement {row['id']}")
    for kind, metric in (('pests', 'pest_loss'), ('crop_disease', 'disease_loss')):
        equal(sum(row[metric] for row in current['settlements']),
              sim.ecology.biodiversity['losses'][kind].sum(), f'unallocated {kind} crop losses at year {sim.year}')
    return current


def validate_events(events):
    by_key = defaultdict(list)
    for event in events:
        key = (event.get('detail') or {}).get('key')
        if key:
            by_key[key].append(event)
    links, wars = [], []
    for event in events:
        detail = event.get('detail') or {}
        resolved = []
        for link in detail.get('links', []):
            matches = by_key.get(link.get('source_key'), [])
            require(len(matches) == 1, f"source does not resolve uniquely for event {event['event_id']}")
            source = matches[0]
            require((source['year'], source['event_id']) < (event['year'], event['event_id']), 'event source is not earlier')
            require(link['relationship'] in {'contributed_to', 'recovered_from'}, 'unknown causal relationship')
            resolved.append(source)
            links.append({'source_event_id': source['event_id'], 'source_type': source['type'],
                          'source_key': link['source_key'], 'event_id': event['event_id'],
                          'type': event['type'], 'year': event['year'],
                          'relationship': link['relationship'], 'mechanism': link.get('mechanism', '')})
        if event['type'] != 'settlement_conquered' or 'instigator' not in detail:
            continue
        actor, target = detail['instigator'], detail['intended_target']
        require(actor != target and {actor, target} == {event['settlement'], event['other']}, 'war actor and target disagree with outcome participants')
        base, augmented, draw = (detail[key] for key in ('base_rate', 'augmented_rate', 'initiation_draw'))
        require(all(np.isfinite(value) for value in (base, augmented, draw))
                and 0 <= base <= augmented <= 1 and 0 <= draw < augmented, 'invalid recorded war probability comparison')
        contributed = detail['shortage_contributed']
        require(type(contributed) is bool and contributed == (base <= draw), 'war incorrectly credits shortage pressure')
        shortage_sources = [source for source in resolved if source['type'] == 'food_shortage']
        if contributed:
            require(len(shortage_sources) == 1 and shortage_sources[0]['settlement'] == actor,
                    'shortage war lacks the instigator’s exact earlier shortage')
            wars.append({'event_id': event['event_id'], 'year': event['year'], 'instigator': actor,
                         'intended_target': target, 'winner': event['other'], 'loser': event['settlement'],
                         'base_rate': base, 'augmented_rate': augmented, 'initiation_draw': draw,
                         'source_event_id': shortage_sources[0]['event_id'], 'food_loot': detail['food_loot']})
        else:
            require(not shortage_sources, 'baseline war carries a shortage-cause link')
        transfer = detail['food_transfer']
        amount = transfer['amount']
        require(transfer['from'] == event['settlement'] and transfer['to'] == event['other']
                and transfer['unit'] == 'person-years', 'food loot has incorrect participants or units')
        require(all(np.isfinite(transfer[name]) and transfer[name] >= 0 for name in
                    ('amount', 'source_before', 'source_after', 'recipient_before', 'recipient_after')),
                'food loot contains invalid inventory')
        require(amount <= transfer['source_before'] + 1e-8, 'food loot exceeds defeated reserves')
        equal(amount, detail['food_loot'], 'food loot differs from transfer amount')
        equal(amount, transfer['source_before'] - transfer['source_after'], 'food loot creates source inventory')
        equal(amount, transfer['recipient_after'] - transfer['recipient_before'], 'food loot creates recipient inventory')
    return {'verified_links': links, 'shortage_wars': wars,
            'event_counts': dict(Counter(event['type'] for event in events)),
            'recorded_trade_deliveries': sum(driver['value'] for event in events if event['type'] == 'food_trade'
                for driver in (event.get('detail') or {}).get('drivers', []) if driver['kind'] == 'import')}


def validate_stories(report, events, run_id):
    records = {event['event_id']: event for event in events}
    verified = validate_events(events)
    actual_links = {(link['source_event_id'], link['event_id'], link['relationship'], link['mechanism'])
                    for link in verified['verified_links']}
    for candidate in report['candidates']:
        included = set()
        for event in candidate['events']:
            ident = event['event_id']
            require(event['citation'] == {'run_id': run_id, 'event_id': ident} and ident in records,
                    'story citation does not identify this run’s recorded event')
            require(all(event[key] == records[ident][key] for key in ('year', 'type', 'settlement', 'other', 'detail')),
                    'story facts differ from their citation')
            included.add(ident)
        for link in candidate.get('causal_links', []):
            require(link['source_event_id'] in included and link['event_id'] in included,
                    'story source is absent from candidate')
            require((link['source_event_id'], link['event_id'], link['relationship'], link.get('mechanism', '')) in actual_links,
                    'story claims an unrecorded causal connection')


def replay_annual(expected, narrator, censuses):
    require(min(censuses) == 0, 'annual replay requires a recorded year-zero origin')
    field = expected.field if expected.cfg.terrain.generator == 'worldengine' else None
    sim = Simulation(expected.cfg, terrain_field=field)
    tracker = NarrativeTracker(expected.cfg) if narrator is not None else None
    if tracker:
        tracker.initial(sim)
    previous = ecology.payload(sim)
    require(previous == censuses[0], 'initial replay census differs')
    while sim.year < expected.year:
        events = sim.step()
        if tracker:
            tracker.observe(sim, events)
        previous = validate_annual(sim, previous)
        if sim.year in censuses:
            require(previous == censuses[sim.year], f'replay census differs at year {sim.year}')
        if sim.year % 25 == 0:
            print(f'Annual replay verified through year {sim.year}.', file=sys.stderr, flush=True)
    workshop_history.assert_equivalent(sim, tracker, expected, narrator)
    return sim.year


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('job')
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--replay-annual', action='store_true', help='independently replay every year and check annual stock balances')
    args = parser.parse_args(argv)
    started = time.monotonic()
    root = Path(__file__).resolve().parents[1]
    directory, status = workshop_history._job(root, args.job)
    require(status.get('status') == 'complete', 'world is not complete')
    source = directory / 'checkpoint.mores'
    source_sha = digest(source)
    snapshot_path = directory / 'snapshot.json'
    snapshot_sha = digest(snapshot_path)
    sim, narrator, _ = checkpoint.load(source)
    ecology.validate_state(sim)
    saved = json.loads(snapshot_path.read_text())
    expected = ecology.payload(sim)
    require(expected == saved.get('ecology'), 'saved snapshot and checkpoint ecology differ')
    with db.connect(db.resolve_dsn()) as conn:
        conn.execute('set transaction isolation level repeatable read, read only')
        conn.execute("set local statement_timeout='10s'")
        runs = conn.execute("select id,start_year,last_year,workshop_checkpoint_sha256 from run where workshop_job_id=%s and keep and workshop_status='verified'", (args.job,)).fetchall()
        require(len(runs) == 1, 'world does not identify one verified kept run')
        run_id, first_year, year, recorded_sha = runs[0]
        require(year == sim.year == saved['year'] and recorded_sha == source_sha, 'run and source identities differ')
        raw = conn.execute('select payload from run_checkpoint where run_id=%s', (run_id,)).fetchone()
        require(raw is not None, 'verified replay checkpoint is absent')
        replayed, replay_narrator, metadata = checkpoint.loads(bytes(raw[0]))
        require(metadata['run_id'] == run_id, 'database checkpoint run identity differs')
        workshop_history.assert_equivalent(replayed, replay_narrator, sim, narrator)
        censuses = dict(conn.execute('select year,detail from ecology_snapshot where run_id=%s order by year', (run_id,)))
        require(censuses and min(censuses) == first_year and max(censuses) == year, 'initial or final ecology census is missing')
        require(censuses[year] == expected, 'final database ecology differs from saved world')
        populations = defaultdict(dict)
        for at, sid, count in conn.execute('select year,settlement_id,population from culture_snapshot where run_id=%s order by year,settlement_id', (run_id,)):
            populations[at][sid] = count
        census_metrics = []
        for at, detail in censuses.items():
            require(at == detail['year'], 'census key and recorded year differ')
            census_metrics.append(validate_census(detail, populations[at]))
        columns = ('event_id', 'year', 'type', 'settlement', 'other', 'trigger', 'detail')
        events = [dict(zip(columns, row)) for row in conn.execute('select id,year,type,settlement_id,other_id,trigger,detail from narrative_event where run_id=%s order by year,id', (run_id,))]
        event_evidence = validate_events(events)
    annual_years = replay_annual(sim, narrator, censuses) if args.replay_annual else None
    stories = build_report(args.job)
    validate_stories(stories, events, run_id)
    require(digest(source) == source_sha and digest(snapshot_path) == snapshot_sha, 'saved source changed during verification')
    result = {'job': args.job, 'run_id': run_id, 'year': year,
              'source_sha256': source_sha, 'snapshot_sha256': snapshot_sha,
              'exact_replay_checkpoint': True, 'annual_replay_years': annual_years,
              'population': int(sim.pop.living().size), 'settlements': int(sim.st.living().size),
              'census_metrics': census_metrics, **event_evidence,
              'story_candidates': len(stories['candidates']),
              'story_citations_verified': sum(len(row['events']) for row in stories['candidates']),
              'elapsed_seconds': round(time.monotonic() - started, 3)}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + '\n')
    story_path = args.out.with_name(args.out.stem + '-stories.json')
    story_path.write_text(json.dumps(stories, indent=2) + '\n')
    print(json.dumps({key: value for key, value in result.items() if key not in {'census_metrics', 'verified_links', 'shortage_wars'}}, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
