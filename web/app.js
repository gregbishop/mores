// the client: websocket in, buffered history, animated playback out.
//
// history is mirrored locally, so scrubbing is instant and never asks the
// server for anything. playback runs on its own clock and interpolates between
// frames, so the view moves continuously even though the world only changes
// once a year.

import { makeColorizer, mixLab, territoryFromLab, dotCssFromLab } from "./culture-color.js";
import { createRenderer } from "./render.js";
import { eraPanel } from "./eras.js";
import { settlementAt } from "./history.js";
import { customsPanel, learnVocabulary } from "./vocabulary.js";
import { settlementNameAt, settlementNameAtYear, escapeHTML } from "./place-names.js";

const el = (id) => document.getElementById(id);

const ui = {
  canvas: el("map"),
  year: el("year"),
  agents: el("agents"),
  settlements: el("settlements"),
  cultures: el("cultures"),
  play: el("play"),
  rate: el("rate"),
  rateLabel: el("rate-label"),
  scrub: el("scrub"),
  live: el("live"),
  status: el("status"),
  panel: el("panel"),
};
// note: the panel's close button lives inside markup that renderPanel injects,
// so it is wired up there — never at module load, where it does not yet exist.

const RATES = [0.5, 1, 2, 4, 8, 16, 32];

const app = {
  frames: [],
  schema: null,
  world: null,
  run: null,
  colorizer: null,
  vocabulary: new Map(),
  renderer: null,
  known: new Map(),      // settlement id -> most recent record ever seen
  conquests: new Map(),  // settlement id -> [{year, winner, loser, killed}]
  eraChanges: new Map(), // settlement id -> dated advancement and loss events
  playhead: 0,
  pulsedTo: -1,
  paused: false,
  rate: 4,
  selected: null,
  hovered: null,
  socket: null,
  lastPanelYear: null,
};

// ---------------------------------------------------------------- ingest

function ingest(frame) {
  learnVocabulary(app.vocabulary, frame.variants);
  // the trait vocabulary grows during a run: teach the colourer about anything
  // minted since the last frame BEFORE any of it needs drawing
  if (frame.variants && frame.variants.length && app.colorizer) {
    for (const definition of frame.variants) app.colorizer.learn(definition);
  }
  app.frames.push(frame);
  for (const s of frame.settlements) app.known.set(s.id, { ...s, lastSeen: frame.year });
  const events = frame.events;
  if (events) {
    for (const change of events.eras || []) {
      if (!app.eraChanges.has(change.settlement)) app.eraChanges.set(change.settlement, []);
      app.eraChanges.get(change.settlement).push(change);
    }
    for (const c of events.conquests || []) {
      for (const id of [c.loser, c.winner]) {
        if (!app.conquests.has(id)) app.conquests.set(id, []);
        app.conquests.get(id).push(c);
      }
    }
  }
  ui.scrub.max = String(Math.max(app.frames.length - 1, 0));
}

function connect() {
  const url = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`;
  const socket = new WebSocket(url);
  app.socket = socket;

  socket.onopen = () => setStatus("");
  socket.onclose = () => {
    setStatus("disconnected — retrying");
    setTimeout(connect, 1500);
  };
  socket.onerror = () => setStatus("connection error");

  socket.onmessage = (event) => {
    const message = JSON.parse(event.data);
    if (message.type === "hello") {
      const fresh = app.schema === null;
      app.schema = message.schema;
      app.world = message.world;
      app.run = message.run;
      app.paused = message.paused;
      app.rate = message.rate;
      app.colorizer = makeColorizer(app.schema);
      if (fresh) {
        app.renderer = createRenderer(ui.canvas, app.world);
        window.addEventListener("resize", () => app.renderer.resize());
      }
      app.frames = [];
      app.known.clear();
      app.conquests.clear();
      app.eraChanges.clear();
      app.vocabulary.clear();
      app.lastPanelYear = null;
      app.pulsedTo = -1;
      syncControls();
      document.title = `mores — ${app.run.label}`;
    } else if (message.type === "vocabulary") {
      learnVocabulary(app.vocabulary, message.variants);
      for (const definition of message.variants) app.colorizer.learn(definition);
    } else if (message.type === "backlog") {
      for (const frame of message.frames) ingest(frame);
      app.playhead = app.frames.length - 1;
      app.pulsedTo = app.frames.length - 1;
    } else if (message.type === "frame") {
      ingest(message.frame);
    } else if (message.type === "control") {
      app.paused = message.paused;
      app.rate = message.rate;
      syncControls();
    }
  };
}

function send(message) {
  if (app.socket && app.socket.readyState === WebSocket.OPEN) {
    app.socket.send(JSON.stringify(message));
  }
}

function setStatus(text) {
  ui.status.textContent = text;
  ui.status.classList.toggle("visible", text !== "");
}

// ------------------------------------------------------------ the scene

/** build the interpolated set of settlements at fractional frame index `p`. */
function sceneAt(p) {
  if (app.frames.length === 0) return { settlements: [], year: 0 };
  const i = Math.max(0, Math.min(Math.floor(p), app.frames.length - 1));
  const j = Math.min(i + 1, app.frames.length - 1);
  const t = Math.max(0, Math.min(p - i, 1));
  const a = app.frames[i];
  const b = app.frames[j];
  const mapA = new Map(a.settlements.map((s) => [s.id, s]));
  const mapB = new Map(b.settlements.map((s) => [s.id, s]));

  const settlements = [];
  for (const id of new Set([...mapA.keys(), ...mapB.keys()])) {
    const from = mapA.get(id);
    const to = mapB.get(id);
    let lab;
    let population;
    let alpha;
    let source;
    if (from && to) {
      lab = mixLab(app.colorizer.lab(from.traits), app.colorizer.lab(to.traits), t);
      population = from.population + (to.population - from.population) * t;
      alpha = 1;
      source = t < 0.5 ? from : to;
    } else if (to) {
      lab = app.colorizer.lab(to.traits);      // founded during this step
      population = to.population * t;
      alpha = t;
      source = to;
    } else {
      lab = app.colorizer.lab(from.traits);    // died out during this step
      population = from.population * (1 - t);
      alpha = 1 - t;
      source = from;
    }
    settlements.push({
      id,
      name: settlementNameAt(app.frames, id, i, app.run?.seed),
      x: source.x,
      y: source.y,
      population,
      alpha,
      conqueror: source.conqueror,
      territory: territoryFromLab(lab),
      dotCss: dotCssFromLab(lab),
    });
  }
  settlements.sort((s, r) => s.population - r.population);
  return { settlements, routes: a.routes || [], year: a.year + (b.year - a.year) * t, frameIndex: i };
}

/** rings for things that happened, so change is visible and not just implied. */
function firePulses(upTo) {
  const start = Math.max(app.pulsedTo + 1, 0);
  for (let i = start; i <= upTo && i < app.frames.length; i++) {
    const frame = app.frames[i];
    const positions = new Map(frame.settlements.map((s) => [s.id, s]));
    const events = frame.events || {};
    for (const c of events.conquests || []) {
      const at = positions.get(c.loser);
      if (at) app.renderer.addPulse(at.x, at.y, "conquest");
    }
    for (const f of events.foundings || []) {
      const at = positions.get(f.settlement);
      if (at) app.renderer.addPulse(at.x, at.y, "founding");
    }
    if (i > 0) {
      const before = new Map(app.frames[i - 1].settlements.map((s) => [s.id, s.traits.join(",")]));
      let shown = 0;
      for (const s of frame.settlements) {
        if (shown >= 10) break;
        const was = before.get(s.id);
        if (was !== undefined && was !== s.traits.join(",")) {
          app.renderer.addPulse(s.x, s.y, "shift");
          shown++;
        }
      }
    }
  }
  app.pulsedTo = Math.max(app.pulsedTo, upTo);
}

// ------------------------------------------------------------- controls

function isLive() {
  return app.playhead >= app.frames.length - 1.0001;
}

function syncControls() {
  ui.play.textContent = app.paused ? "▶" : "❚❚";
  ui.play.setAttribute("aria-label", app.paused ? "play" : "pause");
  const index = RATES.indexOf(app.rate);
  ui.rate.value = String(index >= 0 ? index : 3);
  ui.rateLabel.textContent = `${app.rate}×`;
}

ui.play.addEventListener("click", () => {
  app.paused = !app.paused;
  syncControls();
  send({ type: "control", paused: app.paused });
});

ui.rate.addEventListener("input", () => {
  app.rate = RATES[Number(ui.rate.value)];
  ui.rateLabel.textContent = `${app.rate}×`;
  send({ type: "control", rate: app.rate });
});

ui.scrub.addEventListener("input", () => {
  app.playhead = Number(ui.scrub.value);
  app.pulsedTo = Math.floor(app.playhead);
});

ui.live.addEventListener("click", () => {
  app.playhead = Math.max(app.frames.length - 1, 0);
  app.pulsedTo = Math.floor(app.playhead);
});

ui.canvas.addEventListener("click", (event) => {
  const scene = sceneAt(app.playhead);
  const hit = app.renderer.pick(event.clientX, event.clientY, scene.settlements);
  app.selected = hit;
  app.lastPanelYear = null;
  if (hit === null) ui.panel.classList.remove("open");
});

ui.canvas.addEventListener("mousemove", (event) => {
  const scene = sceneAt(app.playhead);
  app.hovered = app.renderer.pick(event.clientX, event.clientY, scene.settlements);
  ui.canvas.style.cursor = app.hovered === null ? "default" : "pointer";
});

window.addEventListener("keydown", (event) => {
  if (event.code === "Space") {
    event.preventDefault();
    ui.play.click();
  } else if (event.code === "ArrowLeft") {
    app.playhead = Math.max(0, app.playhead - (event.shiftKey ? 25 : 1));
  } else if (event.code === "ArrowRight") {
    app.playhead = Math.min(app.frames.length - 1, app.playhead + (event.shiftKey ? 25 : 1));
  } else if (event.key === "l" || event.key === "L") {
    ui.live.click();
  }
});

// ----------------------------------------------------------- the panel

function lineageOf(id) {
  const chain = [];
  let cursor = id;
  const guard = new Set();
  while (cursor !== undefined && cursor >= 0 && !guard.has(cursor)) {
    guard.add(cursor);
    const record = app.known.get(cursor);
    if (!record) break;
    chain.push(record);
    cursor = record.parent;
  }
  return chain;
}

function row(label, value) {
  return `<div class="row"><span>${label}</span><b>${value}</b></div>`;
}

function openPanel(html) {
  ui.panel.innerHTML = '<button id="panel-close" aria-label="close">×</button>' + html;
  ui.panel.classList.add("open");
  ui.panel.querySelector("#panel-close").addEventListener("click", () => {
    app.selected = null;
    ui.panel.classList.remove("open");
  });
}

function renderPanel(scene) {
  if (app.selected === null) return;
  const live = scene.settlements.find((s) => s.id === app.selected);
  const record = app.known.get(app.selected);
  if (!record) return;

  // Discrete facts belong to the displayed frame, not the interpolated next year.
  const frameIndex = Math.min(Math.floor(app.playhead), app.frames.length - 1);
  const year = app.frames[frameIndex].year;
  const named = id => escapeHTML(settlementNameAt(app.frames, id, frameIndex, app.run?.seed));
  if (app.lastPanelYear === year) return;
  app.lastPanelYear = year;

  // the record at, or most recently before, the playhead
  const current = settlementAt(app.frames, app.selected, frameIndex);
  if (!current) {
    openPanel(`<h2>${named(app.selected)}</h2><p class="muted">${
      year < record.founded ? `not yet founded — founded in year ${record.founded}.`
        : "no settlement record in the available history at this year."
    }</p>`);
    return;
  }

  const swatch = app.colorizer.dotCss(current.traits);
  const customs = customsPanel(app.schema, current.traits, app.vocabulary);

  const chain = lineageOf(app.selected);
  const lineage =
    chain.length <= 1
      ? '<p class="muted">founded at the world\'s start — no parent settlement.</p>'
      : chain
          .map(
            (s, i) =>
              `<div class="lineage-step">${i === 0 ? "" : "<span>↑ founded from</span>"}` +
              `<b>${named(s.id)}</b><span class="muted">year ${s.founded}</span></div>`,
          )
          .join("");

  const wars = (app.conquests.get(app.selected) || []).filter((c) => c.year <= year).slice(-6);
  const warLines = wars.length
    ? wars
        .map((c) =>
          c.winner === app.selected
            ? `<div class="war win">year ${c.year} — conquered ${escapeHTML(c.loser_name || settlementNameAtYear(app.frames, c.loser, c.year, app.run?.seed))}</div>`
            : `<div class="war loss">year ${c.year} — conquered by ${escapeHTML(c.winner_name || settlementNameAtYear(app.frames, c.winner, c.year, app.run?.seed))}` +
              `${c.killed ? `, ${c.killed} killed` : ""}</div>`,
        )
        .join("")
    : '<p class="muted">never at war.</p>';

  const structures = (current.structures || []).length
    ? current.structures
        .map(
          (s) =>
            `<div class="row"><span>${s.count} × ${escapeHTML(s.kind)}</span><b>${
              [s.type, s.orientation].filter(Boolean).map(escapeHTML).join(", ") || "—"
            }</b></div>`,
        )
        .join("")
    : '<p class="muted">no structures configured.</p>';

  const overlord =
    current.conqueror >= 0
      ? `<div class="banner">subject of ${named(current.conqueror)}</div>`
      : "";

  openPanel(`
    <h2><i style="background:${swatch}"></i>${named(current.id)}</h2>
    ${overlord}
    ${row("population", live ? Math.round(live.population).toLocaleString() : "extinct")}
    ${row("founded", `year ${current.founded}`)}
    ${row("cohesion", current.cohesion.toFixed(2))}
    ${row("prestige", current.prestige.toFixed(2))}
    ${row("wealth", Math.round(current.wealth).toLocaleString())}
    ${row("trades", current.trades ?? 0)}
    ${current.health ? row("ill / immune", `${current.health.infected} / ${current.health.immune}`) : ""}
    ${row("victories", current.victories)}
    ${year < current.founded ? "" : eraPanel(current, app.eraChanges.get(app.selected) || [], year)}
    <h3>customs</h3>${customs}
    <h3>built</h3>${structures}
    <h3>lineage</h3>${lineage}
    <h3>wars</h3>${warLines}
  `);
}

// ------------------------------------------------------------ the clock

let previous = performance.now();

function tick(now) {
  requestAnimationFrame(tick);
  const dt = Math.min((now - previous) / 1000, 0.25);
  previous = now;
  if (!app.renderer || app.frames.length === 0) return;

  const perFrame = app.run ? app.run.years_per_frame : 1;
  if (!app.paused || !isLive()) {
    if (!app.paused) {
      app.playhead = Math.min(app.frames.length - 1, app.playhead + dt * (app.rate / perFrame));
    }
  }

  const scene = sceneAt(app.playhead);
  firePulses(Math.floor(app.playhead));

  app.renderer.draw({
    settlements: scene.settlements,
    routes: scene.routes,
    selected: app.selected,
    hovered: app.hovered,
  });

  const agents = scene.settlements.reduce((sum, s) => sum + s.population, 0);
  const distinct = new Set(
    (app.frames[Math.min(Math.floor(app.playhead), app.frames.length - 1)] || { settlements: [] })
      .settlements.map((s) => s.traits.join(",")),
  ).size;
  ui.year.textContent = Math.round(scene.year).toLocaleString();
  ui.agents.textContent = Math.round(agents).toLocaleString();
  ui.settlements.textContent = scene.settlements.filter((s) => s.alpha > 0.5).length;
  ui.cultures.textContent = distinct;
  ui.live.classList.toggle("on", isLive());
  if (document.activeElement !== ui.scrub) ui.scrub.value = String(app.playhead);

  renderPanel(scene);
}

connect();
requestAnimationFrame(tick);
