import assert from 'node:assert/strict';
import test from 'node:test';
import { ecologyURL, ecologyLabel, formatEcology, settlementFacts, foodExchangeFacts, recordedResponse, recordedTrades, recordedTradeStatus, biodiversityFacts, policyFacts, settlementHabitatNote, tradePayment } from '../web/ecology-ui.js';
import { layerAt, layerRange, layerValues, availableLayer, colorFor, legendFor, speciesLayers } from '../web/world-map.js';

const map = () => ({ width: 4, height: 2, world_width: 100, world_height: 50,
  layers: { sea: [0, 0, 1, 1, 0, 0, 1, 1] },
  ecology: { enabled: true, year: 0, source: 'initial', width: 2, height: 1,
    units: { trees: 'cover_fraction', fish: 'abundance_index' }, layers: { trees: [0, 1], fish: [0, .8] } } });

test('living layers use their own grid, preserve zero and mask native land and water', () => {
  const value = map();
  assert.equal(layerAt(value, 'trees', 0), 0);
  assert.equal(layerAt(value, 'trees', 1), .25);
  assert.equal(layerAt(value, 'trees', 2), undefined);
  assert.equal(layerAt(value, 'fish', 0), undefined);
  assert.equal(layerAt(value, 'fish', 3), .8);
  assert.deepEqual(layerRange(value, 'trees'), [0, 0]);
  assert.deepEqual(layerRange(value, 'fish'), [.8, .8]);
  assert.notDeepEqual(colorFor('fish', 0, [0, 1], true), colorFor('fish', 1, [0, 1], true));
});

test('food exchange keeps recorded zero values and does not backfill society data into old snapshots', () => {
  const place = { food_imports: 0, food_exports: 3, transport_loss: .25 };
  assert.deepEqual(foodExchangeFacts(place, { society: { enabled: true } }), [
    ['Food imported', '0 person-years of food'], ['Food exported', '3 person-years of food'], ['Food lost in transport', '0.25 person-years of food'],
  ]);
  assert.deepEqual(foodExchangeFacts(place, {}), []);
});

test('recorded policy labels, reason and adoption year remain evidence rather than inferred choices', () => {
  const policy = { choice: 'rationing', label: 'Recorded rationing', reason: 'The stored decision reason.', since: 0, shortage_years: 2, rationing: .2 };
  assert.deepEqual(recordedResponse({ policy }, { society: { enabled: true } }), policy);
  assert.equal(recordedResponse({ policy }, { society: { enabled: false } }), null);
  assert.equal(recordedResponse({}, { society: { enabled: true } }), null);
});

test('food trade rows require actual recorded direction and preserve partner IDs and source keys', () => {
  const transaction = { other: 0, food: 2, direction: 'import', transport_loss: .1, cost: 3, source_key: 'recorded:trade:1' };
  assert.deepEqual(recordedTrades({ trade: [transaction, { other: 4, food: 9, direction: 'nearby' }] }, { society: { enabled: true } }), [transaction]);
  assert.deepEqual(recordedTrades({ trade: [transaction] }, {}), []);
});

test('food payments use price and dispatched food, never the terrain route cost', () => {
  const common = { food: 2, transport_loss: .25, price: .5, cost: 8000 };
  assert.equal(tradePayment({ ...common, direction: 'import' }), 1.125);
  assert.equal(tradePayment({ ...common, direction: 'export' }), 1);
  assert.equal(tradePayment({ direction: 'import', food: 0, transport_loss: 0, price: .5 }), 0);
  assert.equal(tradePayment({ direction: 'export', food: 0, price: .5 }), 0);
  assert.equal(tradePayment({ direction: 'export', food: 2, price: 0 }), 0);
});

test('missing payment inputs remain unrecorded rather than becoming zero or route cost', () => {
  assert.equal(tradePayment({ direction: 'import', food: 2, price: .5, cost: 8000 }), undefined);
  assert.equal(tradePayment({ direction: 'export', food: 2, cost: 8000 }), undefined);
  assert.equal(tradePayment({ direction: 'nearby', food: 2, transport_loss: 0, price: .5 }), undefined);
  assert.equal(tradePayment({ direction: 'export', food: 2, price: .5 }), 1);
});

test('trade status uses the recorded reason and crop changes retain their food cost', () => {
  const place = { trade_status: 'Reachable surplus was unaffordable.', crop_conversion_loss: 2 };
  assert.equal(recordedTradeStatus(place, { society: { enabled: true } }), place.trade_status);
  assert.equal(recordedTradeStatus({}, { society: { enabled: true } }), '');
  assert.equal(recordedTradeStatus(place, {}), '');
  assert.deepEqual(foodExchangeFacts(place, { society: { enabled: true } }), [['Food lost changing crops', '2 person-years of food']]);
});

test('crop threats require enabled biodiversity and stay on land', () => {
  const value = map(); value.ecology.layers.pests = [.2, .4]; value.ecology.layers.crop_disease = [0, .3];
  assert.equal(availableLayer(value, 'pests'), 'terrain');
  value.ecology.biodiversity = { enabled: true };
  assert.equal(layerAt(value, 'pests', 0), .2);
  assert.equal(layerAt(value, 'crop_disease', 0), 0);
  assert.equal(layerAt(value, 'pests', 2), undefined);
  assert.equal(layerAt(value, 'crop_disease', 2), undefined);
});

test('zero crop-threat maps use the absence color without changing other constant maps', () => {
  for (const layer of ['pests', 'crop_disease']) {
    assert.deepEqual(colorFor(layer, 0, [0, 0], false), colorFor(layer, 0, [0, 1], false));
    assert.deepEqual(colorFor(layer, .2, [.2, .2], false), colorFor(layer, .5, [0, 1], false));
    assert.notDeepEqual(colorFor(layer, 0, [0, 0], false), colorFor(layer, .5, [0, 1], false));
  }
  for (const layer of ['temperature', 'trees']) {
    assert.deepEqual(colorFor(layer, 0, [0, 0], false), colorFor(layer, .5, [0, 1], false));
  }
});

test('abandoned legacy habitat readings never acquire a false measurement year', () => {
  assert.match(settlementHabitatNote({ population: 0, year: 40 }, { year: 40 }), /last occupied year/);
  assert.doesNotMatch(settlementHabitatNote({ population: 0, year: 40 }, { year: 40 }), /40/);
  assert.equal(settlementHabitatNote({ population: 0 }, { society: { enabled: true } }), '');
  assert.equal(settlementHabitatNote({ population: 0 }, { biodiversity: { enabled: true } }), '');
  assert.equal(settlementHabitatNote({ population: 1 }, {}), '');
});

test('species maps use recorded catalog labels, native habitat masks and the ecological grid', () => {
  const value = map();
  value.ecology.biodiversity = { enabled: true, species: [
    { id: 'willow', label: 'Recorded willow', guild: 'trees', habitat: 'land', unit: 'abundance index' },
    { id: 'trout', label: 'Recorded trout', guild: 'fish', habitat: 'water', unit: 'biomass index' },
  ], populations: { willow: [0, .8], trout: [.2, .6] } };
  assert.deepEqual(speciesLayers(value).map(item => [item.value, item.label]), [['species:willow', 'Recorded willow'], ['species:trout', 'Recorded trout']]);
  assert.equal(layerAt(value, 'species:willow', 0), 0);
  assert.equal(layerAt(value, 'species:willow', 1), .2);
  assert.equal(layerAt(value, 'species:willow', 2), undefined);
  assert.equal(layerAt(value, 'species:trout', 0), undefined);
  assert.equal(layerAt(value, 'species:trout', 3), .6);
  assert.match(legendFor(value, 'species:trout').title, /Recorded trout · biomass index/);
  value.ecology.biodiversity.enabled = false;
  assert.deepEqual(speciesLayers(value), []);
  assert.equal(availableLayer(value, 'species:willow'), 'terrain');
});

test('a catalog entry without actual population values cannot become a rendered species', () => {
  const value = map(); value.ecology.biodiversity = { enabled: true, species: [{ id: 'owl', label: 'Owl', habitat: 'land' }], populations: {} };
  assert.deepEqual(speciesLayers(value), []);
  assert.equal(availableLayer(value, 'species:owl'), 'terrain');
});

test('settlement biodiversity exposes recorded burden and food losses without turning indices into animal counts', () => {
  const place = { biodiversity: { species: [{ id: 'oak', label: 'Oak', value: 0, unit: 'biomass index' }], pests: .25, crop_disease: 0 }, pest_loss: 2, disease_loss: 0, crop_loss: 2 };
  const facts = biodiversityFacts(place, { biodiversity: { enabled: true } });
  assert.deepEqual(facts, [['Crop pest burden', '25%'], ['Crop disease burden', '0%'], ['Food lost to pests', '2 person-years of food'], ['Food lost to crop disease', '0 person-years of food'], ['Total crop food lost', '2 person-years of food']]);
  assert.deepEqual(biodiversityFacts(place, {}), []);
});

test('policy levels and crop shares show percentages rather than land-cover units', () => {
  const facts = policyFacts({ irrigation: .25, rationing: 0, protection: .4, crop_mix: [.4, .2, .3, .1] });
  assert.deepEqual(facts.slice(0, 3), [['Irrigation', '25%'], ['Rationing', '0%'], ['Habitat protection', '40%']]);
  assert.deepEqual(facts.slice(-4), [['Cereals allocation', '40%'], ['Root crops allocation', '20%'], ['Legumes allocation', '30%'], ['Orchards allocation', '10%']]);
});

test('river fish remain in waterways while land wildlife remains a land stock', () => {
  const value = map(); value.layers.river_strength = [0, .5, 0, 0, 0, 0, 0, 0];
  assert.equal(layerAt(value, 'fish', 1), .2);
  assert.equal(layerAt(value, 'fish', 0), undefined);
  assert.equal(layerAt(value, 'trees', 2), undefined);
});

test('missing or disabled ecology cannot render stored or invented living layers', () => {
  const value = map();
  assert.equal(availableLayer(value, 'flowers'), 'terrain');
  value.ecology.enabled = false; value.layers.trees = [.9];
  assert.deepEqual(layerValues(value, 'trees'), []);
  assert.equal(availableLayer(value, 'trees'), 'terrain');
  assert.equal(layerAt(value, 'trees', 0), undefined);
});

test('ecological labels state units and starting year without presenting future climate as history', () => {
  assert.match(ecologyLabel(map().ecology), /Starting landscape · year 0/);
  assert.match(ecologyLabel({ ...map().ecology, year: 70, source: 'recorded' }), /Recorded landscape · year 70/);
  assert.match(legendFor(map(), 'trees').title, /cover/i);
  assert.equal(formatEcology(0, 'cover_fraction'), '0% cover');
  assert.equal(formatEcology(.5, 'abundance_index'), '0.5 abundance index');
  assert.equal(formatEcology(12, 'person_years'), '12 person-years of food');
  assert.equal(formatEcology(undefined, 'person_years'), 'Not recorded');
  assert.equal(formatEcology(.25, 'cell cover fraction'), '25% cover');
  assert.equal(formatEcology(.25, 'aggregate biomass index'), '0.25 aggregate biomass index');
  assert.equal(formatEcology(.000001, 'cell cover fraction'), '0.0001% cover');
});

test('ecology history requests exact years, including zero, and never request draft restore', () => {
  assert.equal(ecologyURL('run/a', 0), '/api/workshop/jobs/run%2Fa/ecology?year=0');
  assert.equal(ecologyURL('a'), '/api/workshop/jobs/a/ecology');
  for (const year of [-1, .5, NaN]) assert.throws(() => ecologyURL('a', year), /year/);
  assert.deepEqual(settlementFacts({ food_reserves: 0, food_support: 0, crops: { cereals: 2, roots: 0 } }).filter(fact => fact[0] === 'Food reserves'), [['Food reserves', '0 person-years of food']]);
  const annual = settlementFacts({ food_population: 40, population: 43, standing_crop_food: 2 });
  assert.deepEqual(annual, [['Annual food need at year start', '40 person-years of food'], ['Food in growing crops', '2 person-years of food']]);
});
