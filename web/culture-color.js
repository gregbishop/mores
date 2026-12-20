// turning a culture into a colour.
//
// this file is CLIENT-SIDE ON PURPOSE. the simulation emits trait indices and
// nothing else; deciding what a culture looks like is a rendering decision, and
// a different client is free to decide differently.
//
// the requirement is that colour distance track CULTURAL distance: two
// settlements sharing six of seven customs must look related, and where two
// cultures meet the blend between them must read as a blend. so:
//
//   * every (dimension, value) pair gets a fixed random unit vector in 3d,
//     seeded from the trait schema's fingerprint. a culture is the normalised
//     sum of its values' vectors — share more values, point more alike.
//   * that direction maps into OKLab, which is perceptually uniform, so equal
//     steps in culture look like equal steps in colour, and mixing two opposed
//     cultures lands on the desaturated midpoint rather than on mud.
//   * lightness is held in a narrow band so no culture is illegibly dark or
//     blown out, and territory/dot variants of the same culture share a hue.
//
// colour is never the only channel: identity is always readable as named trait
// values in the detail panel.

const TERRITORY_L = 0.33;
// blending in OKLab desaturates toward borders, which is the point — so the
// territory's own chroma starts high enough that a region's interior still
// reads as a colour rather than as grey.
const TERRITORY_CHROMA = 0.8;
const DOT_L = 0.78;

function hashString(text) {
  let h = 0x811c9dc5;
  for (let i = 0; i < text.length; i++) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return h >>> 0;
}

function mulberry32(seed) {
  let a = seed >>> 0;
  return function () {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// uniform point on the unit sphere
function unitVector(rand) {
  const z = 2 * rand() - 1;
  const theta = 2 * Math.PI * rand();
  const r = Math.sqrt(Math.max(0, 1 - z * z));
  return [r * Math.cos(theta), r * Math.sin(theta), z];
}

function gammaEncode(x) {
  const v = x <= 0.0031308 ? 12.92 * x : 1.055 * Math.pow(Math.max(x, 0), 1 / 2.4) - 0.055;
  return Math.max(0, Math.min(255, Math.round(v * 255)));
}

// björn ottosson's oklab -> linear srgb
function oklabToLinear(L, a, b) {
  const l_ = L + 0.3963377774 * a + 0.2158037573 * b;
  const m_ = L - 0.1055613458 * a - 0.0638541728 * b;
  const s_ = L - 0.0894841775 * a - 1.291485548 * b;
  const l = l_ * l_ * l_;
  const m = m_ * m_ * m_;
  const s = s_ * s_ * s_;
  return [
    4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
    -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s,
  ];
}

export function oklabToRgb(L, a, b) {
  return oklabToLinear(L, a, b).map(gammaEncode);
}

function inGamut(L, a, b) {
  const c = oklabToLinear(L, a, b);
  return c[0] >= -1e-4 && c[0] <= 1.0001
    && c[1] >= -1e-4 && c[1] <= 1.0001
    && c[2] >= -1e-4 && c[2] <= 1.0001;
}

// scale chroma down until the colour fits in sRGB, keeping HUE exactly.
// letting the conversion clamp instead would bend the hue, and hue is the
// channel carrying cultural identity — a clamped culture would look like a
// different culture.
export function fitChroma(L, a, b) {
  if (inGamut(L, a, b)) return [a, b];
  let lo = 0;
  let hi = 1;
  for (let i = 0; i < 14; i++) {
    const mid = (lo + hi) / 2;
    if (inGamut(L, a * mid, b * mid)) lo = mid;
    else hi = mid;
  }
  return [a * lo, b * lo];
}

export function rgbCss([r, g, b], alpha) {
  return alpha === undefined ? `rgb(${r},${g},${b})` : `rgba(${r},${g},${b},${alpha})`;
}

// derived variants of a base culture colour. exported so that a colour
// interpolated between two frames can be turned into the same variants a
// cached one would produce.
export function territoryFromLab(lab) {
  const L = TERRITORY_L + 0.09 * (lab.L - 0.66);
  const [a, b] = fitChroma(L, lab.a * TERRITORY_CHROMA, lab.b * TERRITORY_CHROMA);
  return { L, a, b };
}

export function dotCssFromLab(lab) {
  const [a, b] = fitChroma(DOT_L, lab.a, lab.b);
  return rgbCss(oklabToRgb(DOT_L, a, b));
}

export function mixLab(a, b, t) {
  return {
    L: a.L + (b.L - a.L) * t,
    a: a.a + (b.a - a.a) * t,
    b: a.b + (b.b - a.b) * t,
  };
}

// how far a minted variant's hue drifts from the practice it descended from.
// small on purpose: descent should be legible as a family resemblance on the
// map, not as an unrelated colour.
const VARIANT_DRIFT = 0.28;

export function makeColorizer(schema) {
  const rand = mulberry32(hashString(schema.fingerprint));
  // dimension -> value -> unit vector. seed values get an independent random
  // direction; variants minted during the run get their PARENT's direction
  // nudged, so a lineage of customs reads as a family of related hues and you
  // can watch a practice descend across the map.
  const vectors = schema.dimensions.map((dim) => dim.values.map(() => unitVector(rand)));
  const dimensionCount = schema.dimensions.length;
  const dimensionIndex = new Map(schema.dimensions.map((d, i) => [d.name, i]));
  const cache = new Map();

  /** teach the colourer about a variant minted mid-run. */
  function learn(definition) {
    const d = dimensionIndex.get(definition.dimension);
    if (d === undefined) return;
    const slot = vectors[d];
    if (slot[definition.id] !== undefined) return;
    const parent = definition.parent >= 0 ? slot[definition.parent] : undefined;
    // deterministic per variant, so every client and every replay agrees
    const jitter = mulberry32(hashString(`${definition.dimension}:${definition.id}`));
    const offset = unitVector(jitter);
    if (parent === undefined) {
      slot[definition.id] = offset;
      return;
    }
    const x = parent[0] + VARIANT_DRIFT * offset[0];
    const y = parent[1] + VARIANT_DRIFT * offset[1];
    const z = parent[2] + VARIANT_DRIFT * offset[2];
    const n = Math.hypot(x, y, z) || 1;
    slot[definition.id] = [x / n, y / n, z / n];
    // a culture rendered before this variant was known got a colour computed
    // without it; drop the memo so it is recomputed correctly
    cache.clear();
  }

  function direction(traits) {
    let x = 0;
    let y = 0;
    let z = 0;
    for (let d = 0; d < dimensionCount; d++) {
      const v = vectors[d][traits[d]];
      if (v === undefined) continue;   // not yet learned; see learn()
      x += v[0];
      y += v[1];
      z += v[2];
    }
    const n = Math.hypot(x, y, z) || 1;
    return [x / n, y / n, z / n];
  }

  // base OKLab for a culture. all other variants are derived from this, so a
  // settlement's dot and its territory always share a hue.
  function base(traits) {
    const [x, y, z] = direction(traits);
    return { L: 0.66 + 0.1 * z, a: 0.155 * x, b: 0.155 * y };
  }

  function cached(traits) {
    const key = traits.join(",");
    let value = cache.get(key);
    if (value === undefined) {
      const lab = base(traits);
      value = { lab, territory: territoryFromLab(lab), dot: dotCssFromLab(lab) };
      if (cache.size > 4096) cache.clear();
      cache.set(key, value);
    }
    return value;
  }

  return {
    learn,
    /** perceptual base colour of a culture, as OKLab. */
    lab: (traits) => cached(traits).lab,
    /** dark, muted variant used for the territory field. */
    territory: (traits) => cached(traits).territory,
    /** bright variant used for the settlement dot. */
    dotCss: (traits) => cached(traits).dot,
    /** how far apart two cultures look, in OKLab units. */
    distance(a, b) {
      const x = cached(a).lab;
      const y = cached(b).lab;
      return Math.hypot(x.L - y.L, x.a - y.a, x.b - y.b);
    },
  };
}
