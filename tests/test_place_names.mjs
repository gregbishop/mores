import assert from 'node:assert/strict';
import test from 'node:test';
import { readFile } from 'node:fs/promises';
import { runInNewContext } from 'node:vm';
import { settlementAt } from '../web/history.js';
import { customsPanel } from '../web/vocabulary.js';
import { settlementName, settlementNameAt, settlementNameAtYear, legacySettlementName, escapeHTML } from '../web/place-names.js';

test('reader labels use recorded names and hide numeric legacy placeholders', () => {
  assert.equal(settlementName({ id: 27, name: 'Alder Quay' }), 'Alder Quay');
  assert.equal(settlementName({ id: 27, label: 'Willow Ford' }), 'Willow Ford');
  assert.equal(settlementName(27, { 27: 'Alder Quay' }), 'Alder Quay');
  for (const place of [27, { id: 27 }, { id: 27, name: 'Settlement 27' }, { name: '' }]) {
    assert.equal(settlementName(place), 'Unnamed settlement');
  }
});

test('names follow the displayed frame and never a future rename or returning community', () => {
  const frames = [
    { year: 0, settlements: [{ id: 1, name: 'Alder Quay' }], names: { 1: 'Alder Quay' } },
    { year: 10, settlements: [], names: { 1: 'Alder Quay' } },
    { year: 20, settlements: [{ id: 2, name: 'New Alder' }], names: { 1: 'Old Alder', 2: 'New Alder' } },
  ];
  assert.equal(settlementNameAt(frames, 1, 0), 'Alder Quay');
  assert.equal(settlementNameAt(frames, 1, 1), 'Alder Quay');
  assert.equal(settlementNameAt(frames, 1, 2), 'Old Alder');
  assert.equal(settlementNameAt(frames, 2, 1), 'Unnamed settlement');
  assert.equal(settlementNameAt(frames, 2, 2), 'New Alder');
});

test('names remain text in the original viewer HTML boundary', () => {
  assert.equal(escapeHTML(settlementName({ name: '<img src=x> & "Ford"' })), '&lt;img src=x&gt; &amp; &quot;Ford&quot;');
});

test('only the unchanged legacy viewer uses seed-based fallback and still prefers recorded names', () => {
  assert.equal(legacySettlementName(0, 0), 'Bababa');
  assert.equal(legacySettlementName(0, 1), 'Darnaltor');
  assert.equal(legacySettlementName(undefined, 1), 'Unnamed settlement');
  const frames = [{ settlements: [{ id: 1 }] }, { settlements: [{ id: 1, name: 'Alder Quay' }] }];
  assert.equal(settlementNameAt(frames, 1, 0, 0), 'Darnaltor');
  assert.equal(settlementNameAt(frames, 1, 1, 0), 'Alder Quay');
  assert.equal(settlementName({ id: 1 }), 'Unnamed settlement');
});

test('legacy viewer fallback matches the authoritative cross-platform fixture', async () => {
  const cases = JSON.parse(await readFile(new URL('./fixtures/place-names.json', import.meta.url), 'utf8'));
  for (const row of cases) assert.equal(legacySettlementName(row.seed, row.id), row.name);
});

test('historical war rows use the event year when the selected census follows a rename', () => {
  const frames = [
    { year: 0, names: { 1: 'Alder Quay' }, settlements: [{ id: 1, name: 'Alder Quay' }] },
    { year: 10, names: { 1: 'Ash Quay' }, settlements: [{ id: 1, name: 'Ash Quay' }] },
  ];
  assert.equal(settlementNameAt(frames, 1, 1), 'Ash Quay');
  assert.equal(settlementNameAtYear(frames, 1, 5), 'Alder Quay');
  assert.equal(settlementNameAtYear(frames, 1, 10), 'Ash Quay');
  assert.equal(settlementNameAtYear(frames.slice(1), 1, 5), 'Unnamed settlement');
});

test('the viewer treats configured structure labels as text', async () => {
  const source = await readFile(new URL('../web/app.js', import.meta.url), 'utf8');
  const panelCode = source.slice(source.indexOf('function lineageOf('), source.indexOf('// ------------------------------------------------------------ the clock'));
  const current = {id: 1, name: 'Alder', parent: -1, founded: 0, population: 10,
    traits: [], cohesion: 0.5, prestige: 0.5, wealth: 0, conqueror: -1, victories: 0,
    structures: [{count: 2, kind: '<img src=x onerror=alert(1)>', type: '<b>wood</b>', orientation: 'east & west'}]};
  const panel = {innerHTML: '', classList: {add() {}}, querySelector: () => ({addEventListener() {}})};
  const app = {selected: 1, known: new Map([[1, current]]), frames: [{year: 0, settlements: [current]}],
    playhead: 0, lastPanelYear: null, schema: {dimensions: []}, vocabulary: new Map(),
    colorizer: {dotCss: () => '#000'}, conquests: new Map(), eraChanges: new Map()};
  runInNewContext(panelCode + '\nrenderPanel({settlements: [current]});', {
    app, current, ui: {panel}, settlementAt, settlementNameAt, settlementNameAtYear,
    escapeHTML, customsPanel, eraPanel: () => '',
  });
  assert.doesNotMatch(panel.innerHTML, /<img|<b>wood<\/b>/);
  assert.match(panel.innerHTML, /2 × &lt;img src=x onerror=alert\(1\)&gt;/);
  assert.match(panel.innerHTML, /&lt;b&gt;wood&lt;\/b&gt;, east &amp; west/);
});
