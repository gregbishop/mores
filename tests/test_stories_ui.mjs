import assert from 'node:assert/strict';
import test from 'node:test';
import { readableWorlds, storyURL, selectedStory, homecomingOutcome, validateReport, matchingStories } from '../web/stories.js';

const event = (id, year, type, detail = {}) => ({ event_id: id, year, type, detail, text: `Event ${id}`, citation: { run_id: 3, event_id: id } });
const story = { id: 'arc-one', title: 'A household goes home', summary: 'A journey', year_from: 2, year_to: 9,
  homecoming: { id: 'goal-one', status: 'returned', home_name: 'Willow' },
  events: [event(4, 2, 'household_fled'), event(6, 9, 'homecoming_ended', { goal_id: 'goal-one', status: 'returned', returned: [1, 2], settled: [], lost: [3] })] };

test('only complete readable reports appear; newest worlds first without changing source order', () => {
  const entries = [{ id: 'old', status: 'complete', report_url: '/old', created_at: '2026-09-01' },
    { id: 'running', status: 'running', report_url: '/not-ready' }, { id: 'missing', status: 'complete' },
    { id: 'new', status: 'complete', report_url: '/new', created_at: '2026-09-16' }];
  assert.deepEqual(readableWorlds(entries).map(x => x.id), ['new', 'old']);
  assert.equal(entries[0].id, 'old');
});

test('bookmarks retain exact world/story identities and cannot navigate off-site', () => {
  const url = storyURL('world/a & b', 'arc#one');
  assert.equal(url, '/stories.html?world=world%2Fa+%26+b&story=arc%23one');
  assert.equal(selectedStory([story], 'arc-one'), story);
  assert.equal(selectedStory([story], null), story);
  assert.throws(() => selectedStory([story], 'missing'), /no longer available/);
  assert.equal(selectedStory([], null), null);
});

test('a partial homecoming retains returned, settled and dead counts separately', () => {
  assert.deepEqual(homecomingOutcome(story), { label: 'Return recorded', status: 'returned', year: 9,
    facts: [['Returned home', 2], ['Settled elsewhere', 0], ['Died before resolving the goal', 1]] });
  assert.deepEqual(homecomingOutcome({ ...story, homecoming: { id: 'different', status: 'returned' } }).facts, []);
});

test('a completed report does not turn an unfinished goal into a successful ending', () => {
  const ongoing = { ...story, homecoming: { id: 'goal-one', status: 'active' }, events: [event(4, 2, 'homecoming_started')] };
  assert.deepEqual(homecomingOutcome(ongoing), { label: 'Still unresolved', status: 'active', facts: [] });
  assert.equal(homecomingOutcome({ ...story, events: [] }).label, 'Outcome not recorded here');
  assert.equal(homecomingOutcome({ id: 'ordinary', events: [] }), null);
});

test('missing or malformed outcome counts never become invented zeros', () => {
  const malformed = structuredClone(story);
  malformed.events[1].detail.returned = undefined;
  malformed.events[1].detail.lost = [3, 3];
  assert.deepEqual(homecomingOutcome(malformed).facts, [['Settled elsewhere', 0]]);
});

test('reports must match the selected saved job and every event citation must match its run', () => {
  const report = { workshop_job_id: 'job-one', run_id: 3, candidates: [story] };
  assert.equal(validateReport(report, { job_id: 'job-one' }), report);
  assert.throws(() => validateReport(report, { job_id: 'job-other' }), /different saved world/);
  const wrongRun = structuredClone(report); wrongRun.candidates[0].events[0].citation.run_id = 8;
  assert.throws(() => validateReport(wrongRun, { job_id: 'job-one' }), /history reference/);
  const wrongEvent = structuredClone(report); wrongEvent.candidates[0].events[0].citation.event_id = 9;
  assert.throws(() => validateReport(wrongEvent, { job_id: 'job-one' }), /references conflict/);
});

test('search finds recorded people and places in events, and outcome filters keep unfinished stories', () => {
  const active = { ...story, id: 'active', homecoming: { id: 'goal-one', status: 'active' }, events: [event(4, 2, 'household_fled')] };
  assert.deepEqual(matchingStories([story, active], 'EVENT 4', 'active'), [active]);
  assert.deepEqual(matchingStories([story, active], 'willow', 'returned'), [story]);
  assert.deepEqual(matchingStories([story], 'absent', ''), []);
});
