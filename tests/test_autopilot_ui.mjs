import assert from 'node:assert/strict';
import test from 'node:test';
import { autopilotPayload, limitPayload, activeAutopilot, allowedAutopilotAction, progressText, safeReportURL, shouldPollAutopilot } from '../web/autopilot-ui.js';

test('one-action setup retains complete draft identity and converts visible budgets', () => {
  const draft = { world: 'old/world.npz', config_id: 'custom-traits', settings: { 'run.years': 400, 'weather.regional': true }, name: ' Draft ' };
  const result = autopilotPayload(draft, { name: '  Kingdoms  ', mode: 'generate', seed: '17', size: '1024', plates: '10', km_per_cell: '1.25', hours: '8', gib: '4', max_candidates: '5', window_years: '50' });
  assert.deepEqual(result, { name: 'Kingdoms', draft, geography: { mode: 'generate', seed: 17, size: 1024, plates: 10, km_per_cell: 1.25 }, limits: { max_minutes: 480, max_storage_mb: 4096 }, stories: { max_candidates: 5, window_years: 50 } });
  assert.equal(draft.settings['run.years'], 400);
});

test('saved geography ignores inactive generation controls', () => {
  const result = autopilotPayload({ world: 'coast/world.npz', settings: { 'run.years': 20 } }, { mode: 'saved', seed: 'bad', hours: 8, gib: 4, max_candidates: 5, window_years: 50 });
  assert.deepEqual(result.geography, { mode: 'saved', world: 'coast/world.npz' });
  assert.throws(() => autopilotPayload({ settings: {} }, { mode: 'saved', hours: 8, gib: 4, max_candidates: 5, window_years: 50 }), /saved geography/);
});

test('resume budget payload changes only limits and rejects invalid numeric values', () => {
  assert.deepEqual(limitPayload('12', '6'), { limits: { max_minutes: 720, max_storage_mb: 6144 } });
  for (const bad of [0, -1, '', 'no', Infinity, 169]) assert.throws(() => limitPayload(bad, 4), /time limit/);
  for (const bad of [0, 0.0001, 1025]) assert.throws(() => limitPayload(8, bad), /saved-data limit/);
});

test('active and recoverable states do not confuse a safe pause with completion', () => {
  for (const status of ['queued', 'running', 'waiting', 'pausing']) assert.equal(activeAutopilot({ status }), true);
  for (const status of ['paused', 'failed', 'interrupted', 'complete']) assert.equal(activeAutopilot({ status }), false);
  assert.equal(allowedAutopilotAction({ capabilities: { resume: true } }, 'resume', { autopilot: true }), true);
  assert.equal(allowedAutopilotAction({ capabilities: { resume: true } }, 'resume', {}), false);
  assert.equal(allowedAutopilotAction({ status: 'paused' }, 'resume', { autopilot: true }), false);
});

test('progress names the measured stage and never invents a percentage', () => {
  assert.match(progressText({ status: 'running', stage: 'simulation', year: 70, target_year: 400 }), /70 of 400/);
  assert.match(progressText({ status: 'running', stage: 'history', year: 25, target_year: 400 }), /25 of 400/);
  assert.match(progressText({ status: 'paused', stage: 'simulation', reason: 'Time limit reached' }), /Time limit reached/);
  assert.match(progressText({ status: 'complete', stage: 'complete' }), /report/);
  assert.doesNotMatch(progressText({ status: 'running', stage: 'generation' }), /%/);
});

test('report download links stay within the local application', () => {
  assert.equal(safeReportURL('/api/workshop/autopilot/one/report.md', 'http://localhost:8766/world.html'), 'http://localhost:8766/api/workshop/autopilot/one/report.md');
  for (const value of ['https://example.com/steal', 'javascript:alert(1)', '//elsewhere/report']) assert.throws(() => safeReportURL(value, 'http://localhost:8766/world.html'), /local application/);
});

test('machine pause reasons become clear recovery guidance', () => {
  assert.match(progressText({ status: 'paused', reason: 'user_pause' }), /You paused/);
  assert.match(progressText({ status: 'paused', reason: 'time_limit' }), /Increase the total time limit/);
  assert.match(progressText({ status: 'paused', reason: 'storage_limit' }), /Increase the total saved-data limit/);
  assert.match(progressText({ status: 'waiting', reason: 'stage_busy' }), /Waiting for/);
});

test('a paused page notices a resume from another browser or the local command workflow', () => {
  assert.equal(shouldPollAutopilot({ status: 'paused', capabilities: { resume: true } }, [], { autopilot: true }), true);
  assert.equal(shouldPollAutopilot({ status: 'complete' }, [], { autopilot: true }), false);
  assert.equal(shouldPollAutopilot({ status: 'complete' }, [{ status: 'running' }], { autopilot: true }), true);
});
