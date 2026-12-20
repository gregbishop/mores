import assert from 'node:assert/strict';
import test from 'node:test';
import { communityURL, communityControlDisabled, featureRecords, factionFacts, breedingFacts, selectSettlement, memoryEvidence, accountsFor, settlementSite, LatestRequest } from '../web/community-ui.js';

test('community history is independent of ecology and requests year zero without restoring a draft', () => {
  assert.equal(communityURL('job/a', 0), '/api/workshop/jobs/job%2Fa/community?year=0');
  assert.equal(communityURL('job-b'), '/api/workshop/jobs/job-b/community');
  for (const year of [-1, 1.5, NaN]) assert.throws(() => communityURL('job', year), /whole year/);
  assert.deepEqual(featureRecords({ enabled: true, features: { factions: true } }, { factions: [{ id: 'trade' }] }, 'factions'), [{ id: 'trade' }]);
  assert.equal(featureRecords({}, { factions: [] }, 'factions'), null);
  assert.equal(featureRecords({ enabled: true, features: { factions: false } }, { factions: [] }, 'factions'), null);
  assert.equal(featureRecords({ enabled: true, features: { factions: true } }, {}, 'factions'), null);
  assert.deepEqual(featureRecords({ enabled: true, features: { factions: true } }, { factions: [] }, 'factions'), []);
});

test('community controls keep memories independent of farms and gate only the selected feature tuning', () => {
  const settings = { 'community.enabled': true, 'community.memories_enabled': true, 'community.breeding_enabled': true, 'ecology.enabled': false };
  assert.equal(communityControlDisabled('community.memory_half_life', settings), false);
  assert.equal(communityControlDisabled('community.breeding_enabled', settings), true);
  assert.equal(communityControlDisabled('community.breeding_rate', settings), true);
  assert.equal(communityControlDisabled('community.memory_half_life', { ...settings, 'community.memories_enabled': false }), true);
  assert.equal(communityControlDisabled('community.enabled', {}), false);
  assert.equal(communityControlDisabled('community.rituals_enabled', { 'community.enabled': false }), true);
});

test('factions describe actual adult affiliations and never infer professions or total population shares', () => {
  assert.deepEqual(factionFacts({ label: 'Agrarian interests', members: 0, speaker: null }), [['Affiliated adults', '0 people']]);
  assert.deepEqual(factionFacts({ label: 'Trade interests', members: 12, speaker: 5, speaker_name: 'Elm' }), [['Affiliated adults', '12 people'], ['Speaker', 'Elm']]);
  assert.deepEqual(factionFacts({ label: 'Ritual interests' }), []);
});

test('breeding reports paid selection indices and recorded generations without imaginary animal counts', () => {
  assert.deepEqual(breedingFacts({ selection_cost: 0, selection_labor: .05, last_selection_year: 0 }), [['Selection cost', '0 wealth units'], ['Selection labor', '5%'], ['Last selection', 'Year 0']]);
  assert.deepEqual(breedingFacts({}), []);
});

test('saved year changes retain the same settlement when present, without merging a return into its predecessor', () => {
  const places = [{ id: 1, name: 'Old Alder' }, { id: 2, name: 'New Alder' }];
  assert.equal(selectSettlement(places, '2'), '2');
  assert.equal(selectSettlement(places, '7'), '1');
  assert.equal(selectSettlement([], '2'), '');
});

test('closing or changing community years invalidates delayed responses', () => {
  const requests = new LatestRequest(), old = requests.begin(), current = requests.begin();
  assert.equal(old.signal.aborted, true); assert.equal(requests.current(old), false);
  assert.equal(requests.current(current), true); requests.cancel(); assert.equal(requests.current(current), false);
});

test('conflicting beliefs retain attribution and one factual source without manufacturing causal links', () => {
  const fact = { event_id: 8, year: 2, text: 'Alder Quay lost the conflict.', citation: { run_id: 1, event_id: 8 } };
  const memory = { holder: 1, holder_name: 'Alder Quay', recorded_year: 3, claim: { epistemic_status: 'belief', text: '<b>We prevailed.</b>' }, source_event: fact };
  const other = { ...memory, holder: 2, holder_name: 'Willow Ford', claim: { epistemic_status: 'belief', text: 'Their attack failed.' } };
  assert.equal(memoryEvidence(memory, 2), null);
  assert.equal(memoryEvidence(memory, 3).claim, '<b>We prevailed.</b>');
  assert.match(memoryEvidence(other, 3).attribution, /Willow Ford/);
  assert.equal(memoryEvidence(memory, 3).fact, memoryEvidence(other, 3).fact);
  assert.equal(memoryEvidence(memory, 3).account, null);
  assert.equal(memoryEvidence({ ...memory, claim: { text: 'An untyped assertion' } }, 3), null);
  assert.equal(memoryEvidence({ ...memory, source_event: undefined, source_key: 'war:2:1:2' }, 3).fact, null);
});

test('site continuity keeps former and returning settlements separate and unknown departure dates unknown', () => {
  const site = { id: 'site:1', occupants: [1, 2], current_settlement: 2, former_settlement: 1, abandoned_year: null, observed_abandoned_at: 5 };
  const community = { enabled: true, features: { resettlement: true }, sites: [site] };
  assert.equal(settlementSite(community, { id: 1 }), site);
  assert.equal(settlementSite(community, { id: 2 }), site);
  assert.equal(settlementSite(community, { id: 3 }), null);
  assert.equal(settlementSite(community, { id: 1 }).abandoned_year, null);
  assert.equal(settlementSite({ ...community, features: { resettlement: false } }, { id: 2 }), null);
});

test('competing accounts are matched only by their exact remembered source, not by nearby dates', () => {
  const first = { id: 'a', source_key: 'war:1:2:3', holder: 2, recorded_year: 2, claim: { epistemic_status: 'belief', text: 'We prevailed.' } };
  const other = { ...first, id: 'b', holder: 3, claim: { epistemic_status: 'belief', text: 'Their attack failed.' } };
  const unrelated = { ...other, id: 'c', source_key: 'war:1:4:5' };
  const future = { ...other, id: 'd', recorded_year: 5 };
  const community = { enabled: true, features: { memories: true }, settlements: [{ memories: [first] }, { memories: [other, unrelated, future] }] };
  assert.deepEqual(accountsFor(community, first, 3), [first, other]);
  assert.deepEqual(accountsFor(community, { ...first, source_key: undefined }, 3), [{ ...first, source_key: undefined }]);
});
