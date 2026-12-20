import assert from 'node:assert/strict';
import test from 'node:test';
import { eventReference, whyURL, contributionText, recordedLinks, recordedReferences, placeText, explanationSummary, LatestRequest } from '../web/why-ui.js';

test('history and Autopilot cite the same exact event within the selected job', () => {
  assert.equal(eventReference({ id: 'event:42', citation: { event_id: 42, run_id: 9 } }), 42);
  assert.equal(whyURL('job/a', { event_id: 42 }), '/api/workshop/jobs/job%2Fa/events/42/why');
  assert.equal(whyURL('job-b', { id: 'event:0' }), '/api/workshop/jobs/job-b/events/0/why');
  assert.throws(() => eventReference({ id: 'event:4', citation: { event_id: 7 } }), /conflict/);
  for (const id of ['other:1', 'event:1x', undefined]) assert.equal(eventReference({ id }), null);
});

test('cultural weights and trigger categories are never presented as measured causal effects', () => {
  assert.match(contributionText({ kind: 'cultural_provenance', weight: .7 }), /provenance/i);
  assert.doesNotMatch(contributionText({ kind: 'structural_trigger', weight: 1 }), /100%/);
  assert.match(contributionText({ kind: 'structural_trigger', weight: 1 }), /not a measured/i);
  assert.match(contributionText({ kind: 'measured', value: 0, unit: 'person_years' }), /0 person-years/);
  assert.match(contributionText({ kind: 'recorded_driver', value: -.3, unit: 'index' }), /-0.3 index/);
  assert.match(contributionText({ kind: 'custom_provenance', weight: .2 }), /provenance/i);
  assert.doesNotMatch(contributionText({ kind: 'recorded_category', weight: 1 }), /100%/);
});

test('event proximity never creates a link and missing links remain empty', () => {
  assert.deepEqual(recordedLinks({ events: [{ year: 1 }, { year: 2 }] }), []);
  const actual = { relationship: 'recorded_driver', label: 'Harvest shortfall', event: { event_id: 3, citation: { event_id: 3, run_id: 9 } } };
  assert.deepEqual(recordedLinks({ links: [actual, { relationship: 'next', event: { year: 4 } }] }), [actual]);
});

test('a closed or superseded explanation cannot accept a delayed response', () => {
  const requests = new LatestRequest(); const first = requests.begin(); const second = requests.begin();
  assert.equal(requests.current(first), false); assert.equal(requests.current(second), true);
  requests.cancel(); assert.equal(requests.current(second), false);
});

test('place text preserves extinct zero censuses and never invents a missing census', () => {
  assert.equal(placeText({ id: 3, x: 12.3456, y: 8.9123, population: null }, 8), 'Unnamed settlement · World coordinates 12.35, 8.91 · No population census');
  assert.match(placeText({ id: 3, population: 0, year: 8 }, 10), /0 people at year 8/);
});

test('explanations show a distinct summary and suppress duplicate event narration', () => {
  assert.equal(explanationSummary({ event: { text: 'Harvest failed.' }, summary: 'Harvest failed.' }), '');
  assert.equal(explanationSummary({ event: { text: 'Harvest failed.' } }), '');
  assert.equal(explanationSummary({ event: { text: 'Harvest failed.' }, summary: 'The recorded rainfall deficit reduced yields.' }), 'The recorded rainfall deficit reduced yields.');
});

test('interpretation references never become causal links and require exact citations', () => {
  const source = { event_id: 3, citation: { event_id: 3, run_id: 9 } };
  const reference = { relationship: 'interprets', label: 'Remembered factual source', event: source };
  assert.deepEqual(recordedReferences({ references: [reference] }), [reference]);
  assert.deepEqual(recordedLinks({ references: [reference] }), []);
  assert.deepEqual(recordedReferences({ links: [reference] }), []);
  assert.deepEqual(recordedReferences({ references: [{ ...reference, event: { event_id: 3 } }, { ...reference, relationship: 'contributed_to' }, { ...reference, event: { ...source, event_id: 4 } }] }), []);
});
