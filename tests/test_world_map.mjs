import assert from 'node:assert/strict';
import test from 'node:test';
import { cellAt, worldPoint, rangeOf, layerValues, colorFor, availableLayer, decodeGeography, layerAt, layerRange, hillshadeAt, coastRings, riverSegments } from '../web/world-map.js';

test('map picking accounts for zoom and panning and excludes outside points', () => {
  const map = { width: 4, height: 2 };
  const view = { x: 30, y: 50, width: 400, height: 200 };
  assert.equal(cellAt(130, 150, map, view), 5);
  assert.equal(cellAt(29, 150, map, view), null);
  assert.equal(cellAt(430, 150, map, view), null);
  assert.equal(cellAt(40, 250, map, view), null);
});

test('settlement coordinates use world extent, independent of raster resolution', () => {
  const map = { width: 128, height: 64, world_width: 1000, world_height: 500 };
  assert.deepEqual(worldPoint({ x: 250, y: 375 }, map, { x: 10, y: 20, width: 400, height: 200 }), { x: 110, y: 170 });
});

test('regional weather layers supersede static climate only when enabled', () => {
  const map = { layers: { temperature: [0.2] }, weather: { enabled: true, layers: { temperature: [0.6] } } };
  assert.deepEqual(layerValues(map, 'temperature'), [0.6]);
  map.weather.enabled = false;
  assert.deepEqual(layerValues(map, 'temperature'), [0.2]);
});

test('finite color ranges omit sea and invalid cells without misreading zero', () => {
  assert.deepEqual(rangeOf([0, 1, 100, NaN], [false, false, true, false]), [0, 1]);
  assert.deepEqual(rangeOf([NaN]), [0, 1]);
  assert.equal(colorFor('temperature', 0, [0, 1], false).length, 3);
  assert.notDeepEqual(colorFor('temperature', 0, [0, 1], false), colorFor('temperature', 1, [0, 1], false));
});

test('turning regional weather off switches an unavailable capacity map back to terrain', () => {
  const map = { layers: { temperature: [0.2] }, weather: { enabled: true, layers: { capacity: [1.2] } } };
  assert.equal(availableLayer(map, 'capacity'), 'capacity');
  map.weather.enabled = false;
  assert.equal(availableLayer(map, 'capacity'), 'terrain');
  assert.equal(availableLayer(map, 'temperature'), 'temperature');
  assert.equal(availableLayer(map, 'biome'), 'biome');
});

test('native geography binary preserves cell detail and rejects malformed layer boundaries', () => {
  const buffer = new ArrayBuffer(24), view = new DataView(buffer);
  [0.1, 0.8, 0.3, 0.9].forEach((value, index) => view.setFloat32(index * 4, value, true));
  new Uint8Array(buffer, 16, 4).set([1, 0, 0, 1]);
  const map = { width: 2, height: 2, layers: { elevation: { encoding: 'binary', dtype: 'float32', offset: 0, length: 4 }, sea: { encoding: 'binary', dtype: 'uint8', offset: 16, length: 4 } } };
  const decoded = decodeGeography(map, buffer);
  assert.ok(Math.abs(decoded.elevation[1] - .8) < .000001);
  assert.deepEqual([...decoded.sea], [1, 0, 0, 1]);
  assert.throws(() => decodeGeography({ ...map, layers: { ...map.layers, sea: { ...map.layers.sea, length: 3 } } }, buffer), /length/);
  assert.throws(() => decodeGeography({ ...map, layers: { elevation: { ...map.layers.elevation, offset: 2 } } }, buffer), /boundary/);
});

test('coarse weather samples align with native geography and do not corrupt land-only ranges', () => {
  const map = { width: 4, height: 2, layers: { sea: [0, 0, 1, 1, 0, 0, 1, 1], temperature: [1, 2, 3, 4, 5, 6, 7, 8] }, weather: { enabled: true, width: 2, height: 1, layers: { temperature: [10, 100] } } };
  assert.equal(layerAt(map, 'temperature', 0), 10);
  assert.equal(layerAt(map, 'temperature', 1), 32.5);
  assert.equal(layerAt(map, 'temperature', 3), 100);
  assert.equal(layerAt(map, 'temperature', 7), 100);
  assert.deepEqual(layerRange(map, 'temperature'), [10, 10]);
  map.weather.enabled = false;
  assert.equal(layerAt(map, 'temperature', 6), 7);
});

test('hillshade gives opposing slopes different illumination and keeps a flat surface uniform', () => {
  const northwest = [.0, .1, .2, .1, .2, .3, .2, .3, .4];
  const southeast = [...northwest].reverse();
  assert.ok(hillshadeAt(northwest, 3, 3, 4, 4) > hillshadeAt(southeast, 3, 3, 4, 4));
  assert.equal(hillshadeAt(new Float32Array(9), 3, 3, 0), hillshadeAt(new Float32Array(9), 3, 3, 4));
});

test('coast contours preserve small islands and lake holes without interpolating away categories', () => {
  const island = coastRings([1, 1, 1, 1, 0, 1, 1, 1, 1], 3, 3);
  assert.equal(island.length, 1);
  assert.equal(island[0].length, 4);
  assert.deepEqual(island[0].map(point => point.join(',')).sort(), ['1,1.5', '1.5,1', '1.5,2', '2,1.5'].sort());
  assert.equal(coastRings([0, 0, 0, 0, 1, 0, 0, 0, 0], 3, 3).length, 2);
  assert.equal(coastRings(new Uint8Array(9).fill(1), 3, 3).length, 0);
});

test('river traces follow native flow cells and stop at sea', () => {
  const segments = riverSegments({ width: 3, height: 2, layers: { sea: [0, 0, 1, 0, 0, 1], river_strength: [0, .2, .9, 0, .4, .9] } });
  assert.equal(segments.length, 1);
  assert.deepEqual(segments[0].slice(0, 4), [1.5, .5, 1.5, 1.5]);
});
