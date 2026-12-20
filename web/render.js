// canvas drawing. everything here is a rendering decision; none of it is
// knowledge the simulation has.
//
// layers, back to front:
//   1. territory field — every point on the map shaded by the population-
//      weighted blend of nearby cultures. blending happens in OKLab, so where
//      two cultures meet the field genuinely fades between them and loses
//      chroma. that gradient IS the cultural border.
//   2. subjugation ties — a faint line from a subject settlement to its overlord.
//   3. settlement dots — area proportional to population, coloured by culture.
//   4. event pulses — expanding rings for conquest, founding, and a change of
//      dominant culture. change is the thing being watched, so it gets its own
//      channel rather than relying on a slow colour drift.

import { oklabToRgb, rgbCss } from "./culture-color.js";

const FIELD = 128;          // territory field resolution (square)
// shepard weighting at power 4: w = population / (d² + softness)².
// power 2 was the first attempt and it averaged nearly every settlement into
// every pixel, so the whole map washed to one mean colour. territory has to be
// dominated by its NEAREST few settlements for regions to be visible at all;
// softness then controls how wide the blend at a border is.
const FIELD_SOFTNESS = 2.2; // world units
const FIELD_INTERVAL = 55;  // ms between field recomputes
const MIN_DOT = 3.2;
const DOT_SCALE = 0.62;

export function createRenderer(canvas, world) {
  const ctx = canvas.getContext("2d", { alpha: false });
  const field = document.createElement("canvas");
  field.width = FIELD;
  field.height = FIELD;
  const fieldCtx = field.getContext("2d");
  const fieldImage = fieldCtx.createImageData(FIELD, FIELD);

  let view = { scale: 1, ox: 0, oy: 0, w: 0, h: 0 };
  let lastField = 0;
  const pulses = [];

  function resize() {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = canvas.clientWidth;
    const h = canvas.clientHeight;
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    // asymmetric: the control bar floats over the bottom of the viewport, so
    // the map is inset far enough to clear it rather than sliding underneath.
    const padX = 26;
    const padTop = 26;
    const padBottom = 104;
    const scale = Math.min(
      (w - padX * 2) / world.width,
      (h - padTop - padBottom) / world.height,
    );
    view = {
      scale,
      ox: (w - world.width * scale) / 2,
      oy: padTop + (h - padTop - padBottom - world.height * scale) / 2,
      w,
      h,
    };
    lastField = 0;
  }

  const project = (x, y) => [view.ox + x * view.scale, view.oy + y * view.scale];
  const unproject = (px, py) => [(px - view.ox) / view.scale, (py - view.oy) / view.scale];

  function radiusOf(population) {
    return MIN_DOT + DOT_SCALE * Math.sqrt(Math.max(population, 0));
  }

  function addPulse(x, y, kind) {
    pulses.push({ x, y, kind, born: performance.now() });
    if (pulses.length > 220) pulses.splice(0, pulses.length - 220);
  }

  // ---- territory field ---------------------------------------------

  function drawField(settlements, now) {
    if (now - lastField > FIELD_INTERVAL) {
      computeField(settlements);
      lastField = now;
    }
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";
    const [x0, y0] = project(0, 0);
    ctx.drawImage(field, x0, y0, world.width * view.scale, world.height * view.scale);
  }

  function computeField(settlements) {
    const n = settlements.length;
    const data = fieldImage.data;
    if (n === 0) {
      data.fill(0);
      for (let i = 3; i < data.length; i += 4) data[i] = 255;
      fieldCtx.putImageData(fieldImage, 0, 0);
      return;
    }
    const xs = new Float32Array(n);
    const ys = new Float32Array(n);
    const ls = new Float32Array(n);
    const as = new Float32Array(n);
    const bs = new Float32Array(n);
    const ws = new Float32Array(n);
    for (let i = 0; i < n; i++) {
      const s = settlements[i];
      xs[i] = s.x;
      ys[i] = s.y;
      ls[i] = s.territory.L;
      as[i] = s.territory.a;
      bs[i] = s.territory.b;
      // weight by population: a big settlement's customs colour more ground
      ws[i] = Math.max(s.population, 1) * s.alpha;
    }
    const soft = FIELD_SOFTNESS * FIELD_SOFTNESS;
    const stepX = world.width / FIELD;
    const stepY = world.height / FIELD;
    let p = 0;
    for (let gy = 0; gy < FIELD; gy++) {
      const wy = (gy + 0.5) * stepY;
      for (let gx = 0; gx < FIELD; gx++) {
        const wx = (gx + 0.5) * stepX;
        let sw = 0;
        let sl = 0;
        let sa = 0;
        let sb = 0;
        for (let i = 0; i < n; i++) {
          const dx = wx - xs[i];
          const dy = wy - ys[i];
          const falloff = dx * dx + dy * dy + soft;
          const w = ws[i] / (falloff * falloff);
          sw += w;
          sl += w * ls[i];
          sa += w * as[i];
          sb += w * bs[i];
        }
        if (sw <= 0) {
          data[p] = 0;
          data[p + 1] = 0;
          data[p + 2] = 0;
        } else {
          const rgb = oklabToRgb(sl / sw, sa / sw, sb / sw);
          data[p] = rgb[0];
          data[p + 1] = rgb[1];
          data[p + 2] = rgb[2];
        }
        data[p + 3] = 255;
        p += 4;
      }
    }
    fieldCtx.putImageData(fieldImage, 0, 0);
  }

  // ---- main draw ----------------------------------------------------

  function draw(scene) {
    const now = performance.now();
    const { settlements, selected, hovered } = scene;

    ctx.fillStyle = "#07070a";
    ctx.fillRect(0, 0, view.w, view.h);
    drawField(settlements, now);

    // vignette keeps the eye in the middle of the map
    const g = ctx.createRadialGradient(
      view.w / 2, view.h / 2, Math.min(view.w, view.h) * 0.34,
      view.w / 2, view.h / 2, Math.max(view.w, view.h) * 0.72,
    );
    g.addColorStop(0, "rgba(0,0,0,0)");
    g.addColorStop(1, "rgba(0,0,0,0.35)");
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, view.w, view.h);

    const byId = new Map(settlements.map((s) => [s.id, s]));

    // Routes follow terrain in world coordinates, underneath the settlements.
    ctx.strokeStyle = "rgba(217,198,140,0.28)";
    ctx.lineWidth = 1;
    ctx.setLineDash([3, 4]);
    for (const route of scene.routes || []) {
      if (!byId.has(route.a) || !byId.has(route.b)) continue;
      ctx.beginPath();
      route.points.forEach(([x, y], i) => {
        const p = project(x, y);
        if (i === 0) ctx.moveTo(...p); else ctx.lineTo(...p);
      });
      ctx.stroke();
    }
    ctx.setLineDash([]);

    // subjugation ties
    ctx.lineWidth = 1;
    for (const s of settlements) {
      if (s.conqueror < 0) continue;
      const lord = byId.get(s.conqueror);
      if (!lord) continue;
      const [ax, ay] = project(s.x, s.y);
      const [bx, by] = project(lord.x, lord.y);
      ctx.strokeStyle = `rgba(255,236,214,${0.13 * s.alpha})`;
      ctx.beginPath();
      ctx.moveTo(ax, ay);
      ctx.lineTo(bx, by);
      ctx.stroke();
    }

    // settlements
    for (const s of settlements) {
      const [px, py] = project(s.x, s.y);
      const r = radiusOf(s.population) * s.alpha;
      ctx.beginPath();
      ctx.arc(px, py, r + 1.6, 0, Math.PI * 2);
      ctx.fillStyle = `rgba(6,6,9,${0.75 * s.alpha})`;
      ctx.fill();
      ctx.beginPath();
      ctx.arc(px, py, r, 0, Math.PI * 2);
      ctx.fillStyle = s.dotCss;
      ctx.globalAlpha = s.alpha;
      ctx.fill();
      ctx.globalAlpha = 1;
    }

    // pulses
    for (let i = pulses.length - 1; i >= 0; i--) {
      const pulse = pulses[i];
      const age = (now - pulse.born) / (pulse.kind === "conquest" ? 1500 : 2400);
      if (age >= 1) {
        pulses.splice(i, 1);
        continue;
      }
      const [px, py] = project(pulse.x, pulse.y);
      const eased = 1 - Math.pow(1 - age, 3);
      const fade = (1 - age) * (1 - age);
      if (pulse.kind === "conquest") {
        // fast, hard, doubled ring — reads as a shock
        ctx.strokeStyle = `rgba(255,214,196,${0.85 * fade})`;
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.arc(px, py, 6 + eased * 46, 0, Math.PI * 2);
        ctx.stroke();
        ctx.strokeStyle = `rgba(255,170,140,${0.5 * fade})`;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.arc(px, py, 6 + eased * 30, 0, Math.PI * 2);
        ctx.stroke();
      } else if (pulse.kind === "founding") {
        // slow bloom
        ctx.strokeStyle = `rgba(196,236,255,${0.6 * fade})`;
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.arc(px, py, 3 + eased * 30, 0, Math.PI * 2);
        ctx.stroke();
      } else {
        // dominant culture changed here
        ctx.strokeStyle = `rgba(255,255,255,${0.42 * fade})`;
        ctx.lineWidth = 1.2;
        ctx.beginPath();
        ctx.arc(px, py, 3 + eased * 17, 0, Math.PI * 2);
        ctx.stroke();
      }
    }

    // hover + selection
    for (const [target, style] of [
      [hovered, { r: 5, alpha: 0.45, width: 1 }],
      [selected, { r: 8, alpha: 0.95, width: 1.6 }],
    ]) {
      if (target === null || target === undefined) continue;
      const s = byId.get(target);
      if (!s) continue;
      const [px, py] = project(s.x, s.y);
      ctx.strokeStyle = `rgba(255,255,255,${style.alpha})`;
      ctx.lineWidth = style.width;
      ctx.beginPath();
      ctx.arc(px, py, radiusOf(s.population) + style.r, 0, Math.PI * 2);
      ctx.stroke();
      if (s.name) {
        ctx.font = '12px -apple-system, sans-serif'; ctx.textAlign = 'center';
        const labelY = py - radiusOf(s.population) - 15;
        ctx.strokeStyle = '#080b12'; ctx.lineWidth = 4; ctx.strokeText(s.name, px, labelY);
        ctx.fillStyle = '#e5e9ef'; ctx.fillText(s.name, px, labelY);
      }
    }
  }

  function pick(clientX, clientY, settlements) {
    const rect = canvas.getBoundingClientRect();
    const [wx, wy] = unproject(clientX - rect.left, clientY - rect.top);
    let best = null;
    let bestDistance = Infinity;
    for (const s of settlements) {
      const d = Math.hypot(s.x - wx, s.y - wy);
      const reach = (radiusOf(s.population) + 9) / view.scale;
      if (d < reach && d < bestDistance) {
        best = s.id;
        bestDistance = d;
      }
    }
    return best;
  }

  resize();
  return { draw, resize, pick, addPulse, radiusOf };
}
