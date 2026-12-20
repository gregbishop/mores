import assert from 'node:assert/strict';
import test from 'node:test';
import { draftPayload, jobPhase, allowedJobAction, continuationPayload, filterLibrary, generationPayload, mergeHistoryPage } from '../web/workshop-ui.js';

test('loaded settings retain their template when visible controls or geography change', () => {
  const draft = { world: 'new-geography/world.npz', settings: { 'run.years': 80 }, name: '  New history  ', configId: 'saved-custom-traits' };
  assert.deepEqual(draftPayload(draft, { library: true }), { world: draft.world, settings: draft.settings, name: 'New history', config_id: 'saved-custom-traits' });
  assert.equal('config_id' in draftPayload(draft, {}), false);
  assert.equal('name' in draftPayload({ ...draft, name: ' ' }, { library: true }), false);
});

test('paused and interrupted jobs can stop polling while stopping remains active', () => {
  assert.equal(jobPhase({ status: 'stopping' }), 'active');
  assert.equal(jobPhase({ status: 'paused' }), 'paused');
  assert.equal(jobPhase({ status: 'interrupted' }), 'paused');
  assert.equal(jobPhase({ status: 'complete' }), 'complete');
  assert.equal(jobPhase({ status: 'failed' }), 'failed');
});

test('job controls require both server support and permission for that specific job', () => {
  const job = { status: 'paused', capabilities: { resume: true, stop: false, continue: true } };
  assert.equal(allowedJobAction(job, 'resume', { job_controls: true }), true);
  assert.equal(allowedJobAction(job, 'stop', { job_controls: true }), false);
  assert.equal(allowedJobAction(job, 'resume', {}), false);
  assert.equal(allowedJobAction({ status: 'failed' }, 'resume', { job_controls: true }), false);
});

test('continuation accepts only an extra bounded duration and never sends draft settings', () => {
  assert.deepEqual(continuationPayload('25', '  Descendants  '), { years: 25, name: 'Descendants' });
  assert.deepEqual(continuationPayload(1, ''), { years: 1 });
  for (const value of [0, -2, 1.5, 5001, 'abc']) assert.throws(() => continuationPayload(value), /whole number/);
});

test('library search finds older runs and saved settings without imposing a recent-five limit', () => {
  const entries = Array.from({ length: 12 }, (_, index) => ({ id: `run-${index}`, label: index === 0 ? 'River kingdoms' : 'Plateau', world: 'old-world/world.npz' }));
  assert.equal(filterLibrary(entries, '').length, 12);
  assert.equal(filterLibrary(entries, 'RIVER')[0].id, 'run-0');
  assert.equal(filterLibrary(entries, 'old-world').length, 12);
});

test('geography generation validates resolution and does not mix in simulation settings', () => {
  assert.deepEqual(generationPayload({ name: 'Coasts', seed: '17', size: '1024', plates: '10', km_per_cell: '1.25' }), { name: 'Coasts', seed: 17, size: 1024, plates: 10, km_per_cell: 1.25 });
  assert.throws(() => generationPayload({ seed: 1, size: 2048, plates: 10, km_per_cell: 1 }), /resolution/);
  assert.throws(() => generationPayload({ seed: -1, size: 128, plates: 10, km_per_cell: 1 }), /seed/);
});

test('loading an earlier history page preserves later events and removes overlap', () => {
  const current = { events: [{ id: 'event:3', year: 80 }, { id: 'event:4', year: 100 }], next_offset: 2 };
  const earlier = { events: [{ id: 'event:1', year: 5 }, { id: 'event:2', year: 40 }, { id: 'event:3', year: 80 }], total_events: 4, next_offset: null };
  const result = mergeHistoryPage(current, earlier);
  assert.deepEqual(result.events.map(event => event.year), [5, 40, 80, 100]);
  assert.equal(result.total_events, 4);
  assert.equal(result.next_offset, null);
});
