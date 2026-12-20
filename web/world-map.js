import { settlementName } from './place-names.js';
// The atlas is a renderer: world positions and climate remain simulation data.
export const ECOLOGY_LAYERS = {
  trees: 'Trees & woodland', grass: 'Grass & ground cover', flowers: 'Flowering plants',
  wildlife: 'Small wildlife', herbivores: 'Wild herbivores', predators: 'Predators',
  pollinators: 'Pollinators', fish: 'Fish', crops: 'Cultivated crops', pasture: 'Pasture', soil_fertility: 'Soil fertility',
  pests: 'Crop pests', crop_disease: 'Crop disease',
};
const speciesId = layer => typeof layer === 'string' && layer.startsWith('species:') ? layer.slice(8) : null;
export const ecologyLayer = layer => Object.hasOwn(ECOLOGY_LAYERS, layer) || speciesId(layer) !== null;
export function speciesFor(map, layer) {
  if (!map.ecology?.enabled || !map.ecology.biodiversity?.enabled) return null;
  return map.ecology.biodiversity.species?.find(species => species.id === speciesId(layer)) || null;
}
export function speciesLayers(map) {
  if (!map.ecology?.enabled || !map.ecology.biodiversity?.enabled) return [];
  return (map.ecology.biodiversity.species || []).filter(species => typeof species.id === 'string' && typeof species.label === 'string'
    && ['land', 'water'].includes(species.habitat) && map.ecology.biodiversity.populations?.[species.id]?.length === map.ecology.width * map.ecology.height)
    .map(species => ({ ...species, value: `species:${species.id}` }));
}
const waterLayer = (map, layer) => layer === 'fish' || speciesFor(map, layer)?.habitat === 'water';
const paletteLayer = (map, layer) => waterLayer(map, layer) ? 'fish' : speciesFor(map, layer)?.guild || layer;
export function layerHabitat(map, layer, index) {
  if (!ecologyLayer(layer)) return true;
  return waterLayer(map, layer) ? Boolean(map.layers.sea?.[index] || map.layers.river?.[index] > 0 || map.layers.river_strength?.[index] > 0) : !map.layers.sea?.[index];
}
export function cellAt(x, y, map, view) {
  const column = Math.floor((x - view.x) / view.width * map.width);
  const row = Math.floor((y - view.y) / view.height * map.height);
  if (x < view.x || y < view.y || column < 0 || row < 0 || column >= map.width || row >= map.height) return null;
  return row * map.width + column;
}

export function worldPoint(point, map, view) {
  return { x: view.x + point.x / map.world_width * view.width, y: view.y + point.y / map.world_height * view.height };
}

export function layerValues(map, layer) {
  if (speciesId(layer) !== null) return speciesLayers(map).some(species => species.value === layer) ? map.ecology.biodiversity.populations[speciesId(layer)] : [];
  if (['pests', 'crop_disease'].includes(layer) && !map.ecology?.biodiversity?.enabled) return [];
  if (ecologyLayer(layer)) return map.ecology?.enabled ? map.ecology.layers?.[layer] || [] : [];
  if (map.weather?.enabled && map.weather.layers?.[layer]) return map.weather.layers[layer];
  return map.layers[layer] || [];
}

// Binary geography is immutable and shared by every preview of the same world.
export function decodeGeography(map, buffer) {
  const types = { float32: Float32Array, uint8: Uint8Array, uint16: Uint16Array, int32: Int32Array };
  const cells = map.width * map.height, layers = {};
  if (!Number.isSafeInteger(cells) || cells < 1 || cells > 4194304) throw new Error('Invalid geography dimensions.');
  const littleEndian = new Uint8Array(new Uint16Array([1]).buffer)[0] === 1;
  for (const [name, descriptor] of Object.entries(map.layers)) {
    const Type = types[descriptor.dtype], size = Type?.BYTES_PER_ELEMENT;
    if (descriptor.encoding !== 'binary' || !Type) throw new Error('Unsupported geography encoding.');
    if (descriptor.length !== cells) throw new Error('Invalid geography layer length.');
    if (!Number.isSafeInteger(descriptor.offset) || descriptor.offset < 0 || descriptor.offset % size || descriptor.offset + cells * size > buffer.byteLength) throw new Error('Invalid geography layer boundary.');
    if (littleEndian || size === 1) layers[name] = new Type(buffer, descriptor.offset, cells);
    else {
      const view = new DataView(buffer, descriptor.offset, cells * size), getter = { float32: 'getFloat32', uint16: 'getUint16', int32: 'getInt32' }[descriptor.dtype];
      const values = new Type(cells); for (let i = 0; i < cells; i++) values[i] = view[getter](i * size, true); layers[name] = values;
    }
  }
  return layers;
}

function layerGrid(map, layer) {
  if (ecologyLayer(layer)) return { values: layerValues(map, layer), width: map.ecology?.width || map.width, height: map.ecology?.height || map.height };
  const weather = map.weather?.enabled && map.weather.layers?.[layer];
  return { values: weather || map.layers[layer] || [], width: weather ? map.weather.width || map.width : map.width, height: weather ? map.weather.height || map.height : map.height };
}

function sampleGrid(values, width, height, u, v) {
  const x = clamp(u * width - .5, 0, width - 1), y = clamp(v * height - .5, 0, height - 1);
  const left = Math.floor(x), top = Math.floor(y), right = Math.min(width - 1, left + 1), bottom = Math.min(height - 1, top + 1);
  const a = values[top * width + left], b = values[top * width + right], c = values[bottom * width + left], d = values[bottom * width + right];
  return (a + (b - a) * (x - left)) * (1 - (y - top)) + (c + (d - c) * (x - left)) * (y - top);
}

export function layerAt(map, layer, index) {
  const grid = layerGrid(map, layer);
  if (!grid.values.length || !layerHabitat(map, layer, index)) return undefined;
  if (grid.width === map.width && grid.height === map.height) return grid.values[index];
  return sampleGrid(grid.values, grid.width, grid.height, (index % map.width + .5) / map.width, (Math.floor(index / map.width) + .5) / map.height);
}

export function layerRange(map, layer) {
  const grid = layerGrid(map, layer);
  const excluded = index => ecologyLayer(layer) ? !layerHabitat(map, layer, index) : map.layers.sea[index];
  if (grid.width === map.width && grid.height === map.height) return rangeOf(grid.values, waterLayer(map, layer) ? Array.from(map.layers.sea, (_, index) => excluded(index)) : map.layers.sea);
  const sea = new Uint8Array(grid.width * grid.height);
  for (let y = 0; y < grid.height; y++) for (let x = 0; x < grid.width; x++) {
    sea[y * grid.width + x] = excluded(Math.min(map.height - 1, Math.floor((y + .5) / grid.height * map.height)) * map.width + Math.min(map.width - 1, Math.floor((x + .5) / grid.width * map.width)));
  }
  return rangeOf(grid.values, sea);
}

// Horn's 3×3 surface normal, illuminated from the northwest. Elevation is a
// relative index; the vertical exaggeration is a cartographic rendering choice.
export function hillshadeAt(elevation, width, height, index, exaggeration = width * .035) {
  const x = index % width, y = Math.floor(index / width), west = Math.max(0, x - 1), east = Math.min(width - 1, x + 1);
  const north = Math.max(0, y - 1) * width, row = y * width, south = Math.min(height - 1, y + 1) * width;
  const dx = (elevation[north + east] + 2 * elevation[row + east] + elevation[south + east] - elevation[north + west] - 2 * elevation[row + west] - elevation[south + west]) * exaggeration / 8;
  const dy = (elevation[south + west] + 2 * elevation[south + x] + elevation[south + east] - elevation[north + west] - 2 * elevation[north + x] - elevation[north + east]) * exaggeration / 8;
  return clamp(.52 + .71 * (.55 * dx + .55 * dy + .62849) / Math.hypot(dx, dy, 1), .48, 1.23);
}

// Marching squares preserves the native categorical shore mask. The resulting
// closed rings include lake holes and are used as an even-odd vector clip.
export function coastRings(sea, width, height) {
  const pairs = [[], [[0, 3]], [[0, 1]], [[3, 1]], [[1, 2]], [[0, 3], [1, 2]], [[0, 2]], [[3, 2]], [[2, 3]], [[0, 2]], [[0, 1], [2, 3]], [[1, 2]], [[3, 1]], [[0, 1]], [[0, 3]], []];
  const land = (x, y) => x >= 0 && y >= 0 && x < width && y < height && !sea[y * width + x];
  const vertices = new Map(), segments = [];
  const connect = (a, b) => {
    const index = segments.length; segments.push([a, b]);
    for (const point of [a, b]) { const key = point.join(','); if (!vertices.has(key)) vertices.set(key, []); vertices.get(key).push(index); }
  };
  for (let y = -1; y < height; y++) for (let x = -1; x < width; x++) {
    const code = Number(land(x, y)) + 2 * Number(land(x + 1, y)) + 4 * Number(land(x + 1, y + 1)) + 8 * Number(land(x, y + 1));
    if (!code || code === 15) continue;
    const edge = [[x + 1, y + .5], [x + 1.5, y + 1], [x + 1, y + 1.5], [x + .5, y + 1]];
    for (const [a, b] of pairs[code]) connect(edge[a], edge[b]);
  }
  const used = new Uint8Array(segments.length), rings = [];
  for (let start = 0; start < segments.length; start++) {
    if (used[start]) continue;
    const ring = []; let segment = start, point = segments[start][0];
    while (!used[segment]) {
      used[segment] = 1; ring.push(point);
      const pair = segments[segment]; point = pair[0][0] === point[0] && pair[0][1] === point[1] ? pair[1] : pair[0];
      segment = vertices.get(point.join(',')).find(candidate => !used[candidate]);
      if (segment === undefined) break;
    }
    if (ring.length > 2) rings.push(ring);
  }
  return rings;
}

export function riverSegments(map) {
  const { width, height, layers } = map, flow = layers.river_strength || layers.river || [], segments = [];
  const river = (x, y) => x >= 0 && y >= 0 && x < width && y < height && !layers.sea[y * width + x] && flow[y * width + x] > 0;
  for (let y = 0; y < height; y++) for (let x = 0; x < width; x++) {
    if (!river(x, y)) continue;
    for (const [dx, dy] of [[1, 0], [0, 1], [1, 1], [-1, 1]]) {
      if (!river(x + dx, y + dy) || (dx && dy && (river(x + dx, y) || river(x, y + dy)))) continue;
      segments.push([x + .5, y + .5, x + dx + .5, y + dy + .5, Math.max(flow[y * width + x], flow[(y + dy) * width + x + dx])]);
    }
  }
  return segments;
}

export function availableLayer(map, layer) {
  return ['terrain', 'biome'].includes(layer) || layerValues(map, layer).length ? layer : 'terrain';
}

export function rangeOf(values, sea = []) {
  let low = Infinity, high = -Infinity;
  for (let i = 0; i < values.length; i++) {
    if (sea[i] || !Number.isFinite(values[i])) continue;
    low = Math.min(low, values[i]); high = Math.max(high, values[i]);
  }
  return low === Infinity ? [0, 1] : [low, high];
}

const palettes = {
  pests: [[144, 163, 121], [207, 163, 92], [170, 80, 61]],
  crop_disease: [[144, 163, 121], [170, 145, 118], [146, 90, 109]],
  trees: [[177, 179, 136], [107, 148, 103], [33, 91, 64]],
  grass: [[155, 143, 102], [166, 180, 113], [78, 133, 83]],
  flowers: [[129, 150, 109], [203, 177, 172], [174, 107, 153]],
  wildlife: [[153, 154, 118], [191, 168, 104], [159, 105, 57]],
  herbivores: [[153, 154, 118], [191, 168, 104], [159, 105, 57]],
  predators: [[157, 158, 140], [183, 141, 103], [153, 77, 71]],
  pollinators: [[151, 156, 118], [217, 195, 113], [198, 141, 59]],
  fish: [[32, 66, 88], [70, 144, 161], [172, 218, 189]],
  crops: [[154, 147, 108], [191, 183, 101], [232, 206, 110]],
  pasture: [[155, 143, 102], [166, 180, 113], [78, 133, 83]],
  temperature: [[79, 125, 157], [190, 200, 153], [199, 114, 74]],
  precipitation: [[172, 141, 88], [128, 165, 134], [62, 130, 156]],
  moisture: [[163, 132, 88], [151, 169, 122], [56, 121, 126]],
  capacity: [[143, 119, 85], [181, 187, 119], [71, 137, 106]],
};
const clamp = (n, low, high) => Math.max(low, Math.min(high, n));
const mix = (a, b, t) => a.map((value, i) => Math.round(value + (b[i] - value) * t));

export function biomeColor(name = '') {
  const biome = String(name).toLowerCase();
  if (/ocean|sea/.test(biome)) return [45, 80, 88];
  if (/ice|polar/.test(biome)) return [213, 222, 207];
  if (/tundra/.test(biome)) return [157, 164, 138];
  if (/desert/.test(biome)) return /scrub/.test(biome) ? [170, 163, 111] : [199, 177, 122];
  if (/rain forest|rainforest|wet forest/.test(biome)) return [71, 115, 84];
  if (/forest/.test(biome)) return [99, 131, 90];
  if (/woodland|taiga/.test(biome)) return [118, 141, 100];
  if (/steppe|grass|savanna/.test(biome)) return [163, 169, 108];
  if (/mountain/.test(biome)) return [170, 166, 144];
  return [149, 159, 112];
}

export function colorFor(layer, value, range, sea, biome = '', elevation = 0) {
  if (sea && layer !== 'fish') return [40, 75, 83];
  if (layer === 'fish' && !sea) return biomeColor(biome);
  if (layer === 'biome') return biomeColor(biome);
  if (layer === 'terrain') return mix(biomeColor(biome), [225, 219, 194], clamp((elevation - .63) * 1.6, 0, .8));
  if (!Number.isFinite(value)) return [112, 125, 107];
  const absentThreat = value === 0 && ['pests', 'crop_disease'].includes(layer);
  const t = range[0] === range[1] ? (absentThreat ? 0 : .5) : clamp((value - range[0]) / (range[1] - range[0]), 0, 1);
  const palette = palettes[layer] || palettes.moisture;
  return t <= .5 ? mix(palette[0], palette[1], t * 2) : mix(palette[1], palette[2], (t - .5) * 2);
}

export function legendFor(map, layer) {
  if (layer === 'terrain') return { title: 'ELEVATION & LAND COVER', low: 'Ocean', high: 'Highlands', colors: ['#284b53', '#63835a', '#b5b77c', '#e1dbc2'] };
  if (layer === 'biome') return { title: 'BIOME & VEGETATION', low: 'Forest', high: 'Desert / ice', colors: ['#477354', '#a3a96c', '#c7b17a', '#d5decf'] };
  const range = layerRange(map, layer);
  const species = speciesFor(map, layer), unit = String(species?.unit || map.ecology?.units?.[layer] || 'index').replaceAll('_', ' ');
  const name = ecologyLayer(layer) ? `${species?.label || ECOLOGY_LAYERS[layer]} · ${unit}` : { temperature: 'TEMPERATURE', precipitation: 'RAINFALL', moisture: 'MOISTURE', capacity: 'FOOD CAPACITY MULTIPLIER' }[layer] || layer;
  const number = n => new Intl.NumberFormat(undefined, ecologyLayer(layer) && n !== 0 && Math.abs(n) < .01 ? { maximumSignificantDigits: 3 } : { maximumFractionDigits: 2 }).format(n);
  return { title: name, low: number(range[0]), high: number(range[1]), colors: (palettes[paletteLayer(map, layer)] || palettes.moisture).map(color => `rgb(${color.join(',')})`) };
}

export class WorldMap {
  constructor(canvas, { onSelect, onMove, onView } = {}) {
    this.canvas = canvas; this.ctx = canvas.getContext('2d');
    this.onSelect = onSelect; this.onMove = onMove; this.onView = onView;
    this.map = null; this.layer = 'terrain'; this.zoom = 1; this.pan = { x: 0, y: 0 };
    this.selected = null; this.settlements = [];
    this.rasters = new Map(); this.water = document.createElement('canvas');
    this.resizeObserver = new ResizeObserver(() => this.resize());
    this.resizeObserver.observe(canvas);
    canvas.addEventListener('wheel', event => { event.preventDefault(); this.zoomBy(event.deltaY < 0 ? 1.15 : 1 / 1.15, this.position(event)); }, { passive: false });
    canvas.addEventListener('pointerdown', event => {
      if (event.button !== 0) return;
      canvas.setPointerCapture(event.pointerId);
      this.drag = { start: this.position(event), pan: { ...this.pan }, moved: false };
    });
    canvas.addEventListener('pointermove', event => {
      const point = this.position(event);
      if (this.drag) {
        const dx = point.x - this.drag.start.x, dy = point.y - this.drag.start.y;
        if (Math.hypot(dx, dy) > 4) this.drag.moved = true;
        if (this.drag.moved) { this.pan = { x: this.drag.pan.x + dx, y: this.drag.pan.y + dy }; canvas.classList.add('dragging'); this.draw(); }
      }
      if (this.map) this.onMove?.(cellAt(point.x, point.y, this.map, this.view()));
    });
    canvas.addEventListener('pointerup', event => {
      if (this.drag && !this.drag.moved) this.select(this.position(event));
      this.drag = null; canvas.classList.remove('dragging');
    });
    canvas.addEventListener('pointercancel', () => { this.drag = null; canvas.classList.remove('dragging'); });
    canvas.addEventListener('keydown', event => {
      const key = event.key;
      if (!['+', '=', '-', '_', 'Home', 'Enter', 'ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(key)) return;
      event.preventDefault();
      if (key === '+' || key === '=') this.zoomBy(1.3);
      else if (key === '-' || key === '_') this.zoomBy(1 / 1.3);
      else if (key === 'Home') this.reset();
      else if (key === 'Enter') this.select({ x: this.width / 2, y: this.height / 2 });
      else { this.pan.x += key === 'ArrowLeft' ? 30 : key === 'ArrowRight' ? -30 : 0; this.pan.y += key === 'ArrowUp' ? 30 : key === 'ArrowDown' ? -30 : 0; this.draw(); }
    });
  }

  position(event) { const rect = this.canvas.getBoundingClientRect(); return { x: event.clientX - rect.left, y: event.clientY - rect.top }; }
  view() {
    const map = this.map || { world_width: 1, world_height: 1 };
    const ratio = map.world_width / map.world_height;
    const base = Math.min((this.width - 64) / ratio, this.height - 57);
    const width = base * ratio * this.zoom, height = base * this.zoom;
    return { x: (this.width - width) / 2 + this.pan.x, y: (this.height - height) / 2 + this.pan.y - 4, width, height };
  }
  resize() {
    this.width = this.canvas.clientWidth; this.height = this.canvas.clientHeight;
    const dpr = window.devicePixelRatio || 1; this.dpr = dpr;
    this.canvas.width = Math.round(this.width * dpr); this.canvas.height = Math.round(this.height * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0); this.draw();
  }
  setData(map, reset = false) {
    const newGeography = this.map?.layers !== map.layers;
    this.map = map; this.settlements = map.settlements || [];
    if (reset) { this.zoom = 1; this.pan = { x: 0, y: 0 }; this.selected = null; }
    if (this.selected >= map.width * map.height) this.selected = null;
    this.layer = availableLayer(map, this.layer);
    if (newGeography) { this.rasters.clear(); this.prepareGeography(); }
    else for (const key of this.rasters.keys()) if (!['terrain', 'biome'].includes(key)) this.rasters.delete(key);
    this.makeRaster(); this.draw();
  }
  setLayer(layer) { this.layer = this.map ? availableLayer(this.map, layer) : layer; if (this.map) this.makeRaster(); this.draw(); }
  setSettlements(settlements) { this.settlements = settlements || []; this.draw(); }
  reset() { this.zoom = 1; this.pan = { x: 0, y: 0 }; this.draw(); }
  zoomBy(factor, point = { x: this.width / 2, y: this.height / 2 }) {
    const before = this.view(), baseWidth = before.width / this.zoom;
    const maximum = this.map ? clamp(this.map.width / (baseWidth * (this.dpr || 1)) * 5, 2, 12) : 2;
    const next = clamp(this.zoom * factor, .7, maximum); const actual = next / this.zoom;
    this.zoom = next; const after = this.view();
    this.pan.x += point.x - (after.x + (point.x - before.x) * actual);
    this.pan.y += point.y - (after.y + (point.y - before.y) * actual); this.draw();
  }
  select(point) {
    if (!this.map) return;
    this.selected = cellAt(point.x, point.y, this.map, this.view()); this.draw(); this.onSelect?.(this.selected);
  }
  prepareGeography() {
    const { width, height, layers } = this.map, count = width * height;
    const range = rangeOf(layers.elevation, layers.sea), span = range[1] - range[0] || 1;
    this.elevation = new Float32Array(count); this.shade = new Float32Array(count); this.landIndex = new Int32Array(count);
    for (let i = 0; i < count; i++) this.elevation[i] = ((layers.elevation[i] || 0) - range[0]) / span;
    this.water.width = width; this.water.height = height;
    const ctx = this.water.getContext('2d'), water = ctx.createImageData(width, height);
    for (let i = 0; i < count; i++) {
      this.shade[i] = hillshadeAt(this.elevation, width, height, i);
      this.landIndex[i] = i;
      if (layers.sea[i]) {
        // Extend land colour one cell under its vector clip. Filtering can then
        // smooth relief without blending blue water into the shoreline.
        const x = i % width, y = Math.floor(i / width); let found = false;
        for (let dy = -1; dy <= 1 && !found; dy++) for (let dx = -1; dx <= 1; dx++) {
          const nx = x + dx, ny = y + dy;
          if (nx >= 0 && nx < width && ny >= 0 && ny < height && !layers.sea[ny * width + nx]) { this.landIndex[i] = ny * width + nx; found = true; break; }
        }
      }
      const depth = Math.pow(clamp(layers.sea_depth?.[i] ?? .5, 0, 1), .65), offset = i * 4;
      water.data[offset] = 51 - depth * 31; water.data[offset + 1] = 100 - depth * 50; water.data[offset + 2] = 107 - depth * 41; water.data[offset + 3] = 255;
    }
    ctx.putImageData(water, 0, 0);
    this.coast = new Path2D();
    for (const ring of coastRings(layers.sea, width, height)) { this.coast.moveTo(...ring[0]); for (let i = 1; i < ring.length; i++) this.coast.lineTo(...ring[i]); this.coast.closePath(); }
    this.rivers = [new Path2D(), new Path2D(), new Path2D()];
    for (const [x1, y1, x2, y2, strength] of riverSegments(this.map)) {
      const path = this.rivers[strength > .3 ? 2 : strength > .06 ? 1 : 0]; path.moveTo(x1, y1); path.lineTo(x2, y2);
    }
  }
  makeRaster() {
    if (this.rasters.has(this.layer)) return;
    const map = this.map, { width, height, layers } = map, layer = this.layer;
    const raster = document.createElement('canvas'); raster.width = width; raster.height = height;
    const ctx = raster.getContext('2d'), pixels = ctx.createImageData(width, height);
    const grid = layerGrid(map, layer), range = layerRange(map, layer), biomeColors = {};
    for (const [id, name] of Object.entries(map.source?.biome_names || {})) biomeColors[id] = biomeColor(name);
    const aquatic = waterLayer(map, layer), colors = paletteLayer(map, layer);
    const palette = Array.from({ length: 512 }, (_, index) => colorFor(colors, range[0] + (range[1] - range[0]) * index / 511, range, aquatic));
    const rangeSpan = range[1] - range[0] || 1, nativeGrid = grid.width === width && grid.height === height;
    for (let i = 0; i < width * height; i++) {
      const land = aquatic ? i : this.landIndex[i], offset = i * 4; let color, shade;
      if (layer === 'terrain' || layer === 'biome' || (aquatic && !layerHabitat(map, layer, i))) {
        color = biomeColors[layers.biome?.[land]] || [149, 159, 112];
        if (layer === 'terrain') {
          const elevation = clamp(this.elevation[land], 0, 1);
          const highland = clamp((elevation - .38) * 1.2, 0, .65);
          color = mix(color, [210, 205, 177], highland);
          if (elevation > .85) color = mix(color, [231, 232, 215], (elevation - .85) * 2.6);
        }
        shade = layer === 'terrain' ? this.shade[land] : .77 + this.shade[land] * .23;
      } else {
        const value = nativeGrid ? grid.values[land] : sampleGrid(grid.values, grid.width, grid.height, (land % width + .5) / width, (Math.floor(land / width) + .5) / height);
        color = palette[Number.isFinite(value) ? clamp(Math.round((value - range[0]) / rangeSpan * 511), 0, 511) : 256];
        shade = .77 + this.shade[land] * .23;
      }
      pixels.data[offset] = color[0] * shade; pixels.data[offset + 1] = color[1] * shade; pixels.data[offset + 2] = color[2] * shade; pixels.data[offset + 3] = 255;
    }
    ctx.putImageData(pixels, 0, 0); this.rasters.set(layer, raster);
  }
  draw() {
    const ctx = this.ctx; if (!this.width) return;
    ctx.clearRect(0, 0, this.width, this.height);
    ctx.fillStyle = '#152627'; ctx.fillRect(0, 0, this.width, this.height);
    ctx.strokeStyle = '#74877412'; ctx.lineWidth = 1;
    for (let x = 24; x < this.width; x += 44) { ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, this.height); ctx.stroke(); }
    for (let y = 20; y < this.height; y += 44) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(this.width, y); ctx.stroke(); }
    if (!this.map) return;
    const map = this.map, view = this.view();
    const scale = Math.sqrt(view.width / map.width * view.height / map.height);
    ctx.save(); ctx.beginPath(); ctx.rect(view.x, view.y, view.width, view.height); ctx.clip();
    ctx.imageSmoothingEnabled = true; ctx.imageSmoothingQuality = 'high';
    ctx.drawImage(this.water, view.x, view.y, view.width, view.height);
    if (waterLayer(map, this.layer)) ctx.drawImage(this.rasters.get(this.layer), view.x, view.y, view.width, view.height);
    ctx.save(); ctx.translate(view.x, view.y); ctx.scale(view.width / map.width, view.height / map.height);
    ctx.strokeStyle = '#97c5bc35'; ctx.lineWidth = 2 / scale; ctx.stroke(this.coast);
    ctx.save(); ctx.clip(this.coast, 'evenodd');
    // Continuous colour and relief are filtered inside the native categorical
    // coastline; the boundary itself and all annotation remain vector-sharp.
    ctx.imageSmoothingEnabled = this.layer !== 'biome';
    ctx.drawImage(this.rasters.get(this.layer), 0, 0);
    ctx.strokeStyle = this.layer === 'terrain' ? '#326b83dd' : '#285f7aaa'; ctx.lineCap = 'round'; ctx.lineJoin = 'round';
    if (!waterLayer(map, this.layer)) for (let i = 0; i < this.rivers.length; i++) { ctx.lineWidth = (.42 + i * .25) * Math.sqrt(this.zoom) / scale; ctx.stroke(this.rivers[i]); }
    ctx.restore(); ctx.strokeStyle = '#193e3ccc'; ctx.lineWidth = .65 / scale; ctx.stroke(this.coast); ctx.restore();
    ctx.strokeStyle = '#a4b09a45'; ctx.strokeRect(view.x, view.y, view.width, view.height);
    if (this.selected !== null) {
      const column = this.selected % map.width, row = Math.floor(this.selected / map.width);
      const x = view.x + (column + .5) / map.width * view.width, y = view.y + (row + .5) / map.height * view.height;
      ctx.strokeStyle = '#f5e4b0'; ctx.lineWidth = 1.5; ctx.beginPath(); ctx.arc(x, y, 7, 0, Math.PI * 2); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(x - 12, y); ctx.lineTo(x - 4, y); ctx.moveTo(x + 4, y); ctx.lineTo(x + 12, y); ctx.moveTo(x, y - 12); ctx.lineTo(x, y - 4); ctx.moveTo(x, y + 4); ctx.lineTo(x, y + 12); ctx.stroke();
    }
    const labels = [], ordered = [...this.settlements].sort((a, b) => (b.population || 0) - (a.population || 0));
    for (const [rank, settlement] of ordered.entries()) {
      if (!Number.isFinite(settlement.x) || !Number.isFinite(settlement.y)) continue;
      const point = worldPoint(settlement, map, view);
      ctx.beginPath(); ctx.arc(point.x, point.y, 3 + Math.min(2, (settlement.population || 0) / 200), 0, Math.PI * 2);
      ctx.fillStyle = '#f1dec0'; ctx.fill(); ctx.strokeStyle = '#293625'; ctx.lineWidth = 1.4; ctx.stroke();
      if (this.zoom > 1.25 || rank < 3) {
        const label = settlementName(settlement, map.names); ctx.font = '500 11px -apple-system, sans-serif';
        const width = ctx.measureText(label).width, box = { x: point.x + 9, y: point.y - 14, width: width + 5, height: 17 };
        if (box.x + box.width < Math.min(view.x + view.width, this.width - 8) && box.y > Math.max(0, view.y) && !labels.some(other => box.x < other.x + other.width && box.x + box.width > other.x && box.y < other.y + other.height && box.y + box.height > other.y)) {
          labels.push(box); ctx.textAlign = 'left'; ctx.lineJoin = 'round'; ctx.lineWidth = 3.5; ctx.strokeStyle = '#18312be8'; ctx.strokeText(label, box.x, box.y + 11); ctx.fillStyle = '#f5efd9'; ctx.fillText(label, box.x, box.y + 11);
        }
      }
    }
    ctx.restore();
    this.onView?.({ zoom: this.zoom, width: map.width, height: map.height, pixelsPerCell: view.width / map.width * (this.dpr || 1) });
  }
}
