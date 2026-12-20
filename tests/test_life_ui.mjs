import assert from 'node:assert/strict';
import test from 'node:test';
import { lifeURL, lifeLabel, lifeSection, lifeFacts, lifeRecords, lifeSources, claimFacts, projectProgress, LatestRequest } from '../web/life-ui.js';

test('life history uses a job-scoped read endpoint and retains requested year zero', () => {
  assert.equal(lifeURL('job/a', 0), '/api/workshop/jobs/job%2Fa/life?year=0');
  assert.equal(lifeURL('other-job', 25), '/api/workshop/jobs/other-job/life?year=25');
  assert.equal(lifeURL('other-job'), '/api/workshop/jobs/other-job/life');
  for (const year of [-1, 2.5, NaN]) assert.throws(() => lifeURL('job', year), /whole year/);
  assert.throws(() => lifeURL(''), /saved run/);
});

test('life features gate independently and distinguish missing records from recorded empty or vacant states', () => {
  const life = { enabled: true, features: { households: true, leadership: true, obligations: false } };
  assert.deepEqual(lifeSection(life, { households: [] }, 'households'), { enabled: true, recorded: true, value: [] });
  assert.deepEqual(lifeSection(life, { leader: null }, 'leadership', 'leader'), { enabled: true, recorded: true, value: null });
  assert.equal(lifeSection(life, {}, 'households').recorded, false);
  assert.equal(lifeSection(life, { obligations: [{ id: 1 }] }, 'obligations').enabled, false);
  assert.equal(lifeSection({}, { households: [{ id: 1 }] }, 'households').enabled, false);
  assert.equal(lifeSection({ ...life, enabled: false }, { households: [] }, 'households').enabled, false);
});

test('declared life facts preserve measured zero and units without inventing missing values', () => {
  assert.deepEqual(lifeFacts([
    { label: 'Food received', value: 0, unit: 'person-years' },
    { label: 'People displaced', value: 1, unit: 'people' },
    { label: 'In office since', value: 0, unit: 'year' },
    { label: 'Unrecorded cost', value: null, unit: 'wealth units' },
    { label: 'Unspecified amount', value: 9 },
  ]), [['Food received', '0 person-years of food'], ['People displaced', '1 person'], ['In office since', 'Year 0']]);
});

test('future climate previews cannot label starting life records as simulated history', () => {
  assert.equal(lifeLabel({ enabled: true, year: 0 }), 'Starting people & obligations · year 0');
  assert.equal(lifeLabel({ enabled: true, year: 25 }, true), 'Recorded people & obligations · year 25');
  assert.equal(lifeLabel({ enabled: false, year: 25 }, true), 'No people & obligations recorded');
});

test('closed and superseded life requests cannot replace the current saved year', () => {
  const requests = new LatestRequest(), earlier = requests.begin(), current = requests.begin();
  assert.equal(earlier.signal.aborted, true); assert.equal(requests.current(earlier), false);
  assert.equal(requests.current(current), true); requests.cancel(); assert.equal(requests.current(current), false);
});

test('household, debt, ruler and occupation records stay at or before the selected census', () => {
  const old = { id: 1, label: 'Alder household', year: 0 }, future = { id: 2, label: 'Willow household', year: 9 };
  assert.deepEqual(lifeRecords([old, future], 8), [old]);
  assert.deepEqual(lifeRecords(old, 0), [old]);
  assert.deepEqual(lifeRecords(null, 8), []);
  assert.deepEqual(lifeRecords({ label: 'Undated leadership' }, 8), []);
});

test('exact life sources preserve job evidence and never infer links from keys or nearby years', () => {
  const event = { event_id: 4, year: 2, citation: { run_id: 9, event_id: 4 } };
  const future = { event_id: 5, year: 9, citation: { run_id: 9, event_id: 5 } };
  assert.deepEqual(lifeSources({ event, related_events: [event, future] }, 8), [event]);
  assert.deepEqual(lifeSources({ source_key: 'aid:2:1:2', event: { year: 2 } }, 8), []);
  assert.deepEqual(lifeSources({ event: { ...event, citation: { run_id: 9, event_id: 5 } } }, 8), []);
});

test('project progress and leadership votes preserve zero without inventing completion or popular support', () => {
  assert.equal(projectProgress({ progress: 0 }), 0);
  assert.equal(projectProgress({ progress: 1 }), 1);
  for (const progress of [null, undefined, -1, 1.2, NaN]) assert.equal(projectProgress({ progress }), null);
  assert.deepEqual(claimFacts({ support: 0, eligible: 8 }), [['Recorded votes', '0'], ['Eligible voters', '8']]);
  assert.deepEqual(claimFacts({ basis: 'inheritance' }), []);
});
