import { WorldMap, layerAt, legendFor, availableLayer, decodeGeography, ECOLOGY_LAYERS, speciesFor, speciesLayers } from './world-map.js';
import { WorkshopUI, draftPayload, jobPhase, allowedJobAction, continuationPayload } from './workshop-ui.js';
import { AutopilotUI } from './autopilot-ui.js';
import { EcologyUI, ecologyLabel, appendFacts, regionalEcologyFacts, settlementFacts } from './ecology-ui.js';
import { WhyUI } from './why-ui.js';
import { settlementName } from './place-names.js';
import { CommunityUI, communityControlDisabled } from './community-ui.js';
import { LifeUI, lifeLabel } from './life-ui.js';

const $ = id => document.getElementById(id);
const state = { worlds: [], fields: [], settings: {}, defaults: {}, capabilities: {}, configId: null, jobs: new Map(), inputs: new Map(), map: null, version: 0, saveVersion: 0, previewVersion: -1, previewRequest: 0, jobRequest: 0, openJobRequest: 0, activeJob: null, jobContexts: new Map(), geographies: new Map(), geographyCacheSupported: false };
const number = value => new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(value);
const complete = job => jobPhase(job) === 'complete';
const failed = job => jobPhase(job) === 'failed';
const element = (tag, text, className) => { const node = document.createElement(tag); if (text !== undefined) node.textContent = text; if (className) node.className = className; return node; };

function status(message, error = false) { $('status').textContent = message; $('status').classList.toggle('error', error); }
function localURL(path) {
  const url = new URL(path, location.href);
  if (url.origin !== location.origin || !['http:', 'https:'].includes(url.protocol)) throw new Error('The server returned an unexpected download address.');
  return url.href;
}
async function request(path, { body, signal } = {}) {
  const response = await fetch(localURL(path), { method: body === undefined ? 'GET' : 'POST', signal, headers: body === undefined ? {} : { 'Content-Type': 'application/json' }, ...(body === undefined ? {} : { body: JSON.stringify(body) }) });
  const message = response.ok ? 'The server returned an unreadable response. Please try again.' : `Request failed (${response.status}). Please try again.`;
  let data;
  try { data = JSON.parse(await response.text()); }
  catch (error) { if (error.name === 'AbortError') throw error; throw new Error(message); }
  if (!response.ok) throw new Error(typeof data?.error === 'string' ? data.error : typeof data?.detail === 'string' ? data.detail : message);
  return data;
}
async function geography(map, signal) {
  // Older running servers expose source.sha256 without supporting a cache hint
  // in requests. Only the explicit protocol field advertises that capability.
  state.geographyCacheSupported = typeof map.geography_sha256 === 'string' && /^[a-f0-9]{64}$/.test(map.geography_sha256);
  const sha = map.geography_sha256 || map.source?.sha256;
  let layers = state.geographies.get(sha);
  if (layers?.sea?.length !== map.width * map.height) layers = undefined;
  if (!layers) {
    if (!map.layers) throw new Error('The geography cache expired. Update the preview again.');
    if (map.geography_url) {
      $('map-loading-text').textContent = `Opening ${number(map.width)} × ${number(map.height)} geography cells…`;
      const response = await fetch(localURL(map.geography_url), { signal });
      if (!response.ok) throw new Error(`Geography download failed (${response.status}).`);
      const buffer = await response.arrayBuffer();
      if (map.geography_byte_length !== undefined && buffer.byteLength !== map.geography_byte_length) throw new Error('The geography download was incomplete.');
      layers = decodeGeography(map, buffer);
    } else layers = map.layers;
    if (sha) { state.geographies.set(sha, layers); while (state.geographies.size > 2) state.geographies.delete(state.geographies.keys().next().value); }
  }
  map.layers = layers; return map;
}
function payload() { return draftPayload({ world: $('world-select').value, settings: state.settings, name: $('run-name').value, configId: state.configId }, state.capabilities); }
function valid(includeYear = false) { return $('settings-form').reportValidity() && (!includeYear || $('preview-year').reportValidity()); }
function available() {
  const ready = state.worlds.length > 0;
  $('save-settings').disabled = !ready || state.saving;
  $('preview-button').disabled = !ready || state.previewing;
  $('run-simulation').disabled = !ready || state.submitting || state.jobActionBusy || state.autopilotBusy || [...state.jobs.values()].some(job => jobPhase(job) === 'active');
  if (state.capabilities.autopilot) {
    $('open-generation').disabled = Boolean(state.autopilotBusy);
    $('generate-world').disabled = Boolean(state.autopilotBusy || ['queued', 'running'].includes(workflow.generation?.status));
  }
}
function dirty({ world = false } = {}) {
  state.version++; state.saveVersion++;
  state.previewAbort?.abort(); state.previewRequest++; state.previewing = false;
  $('draft-status').textContent = 'Working draft · changes not saved'; $('draft-dot').classList.remove('saved');
  $('save-result').hidden = true; $('map-state').textContent = 'Preview needs update'; $('map-state').classList.add('stale');
  $('map-loading').hidden = Boolean(state.map);
  atlas.setSettlements([]);
  if (world) { state.map = null; $('map-loading').hidden = false; $('map-loading-text').textContent = 'Opening this world…'; }
  available();
}

const layout = [
  { title: 'Geography', main: ['run.seed'], extra: ['world.width', 'world.height'] },
  { title: 'History & people', main: ['run.years', 'population.initial_settlements', 'population.initial_agents_per_settlement'], extra: ['settlements.carrying_capacity'] },
  { title: 'Culture & contact', main: ['culture.mutation_rate', 'culture.homophily', 'trade.enabled'], extra: ['war.rate', 'migration.rate', 'disease.enabled'] },
  { title: 'Regional climate', main: ['weather.enabled', 'weather.regional', 'weather.regional_variability', 'weather.seasonal_amplitude'], extra: [] },
];
function fieldNode(field) {
  const checkbox = ['bool', 'boolean'].includes(field.type) || typeof state.settings[field.key] === 'boolean';
  const wrapper = element('div', undefined, `field${checkbox ? ' check-field' : ''}`);
  const label = element('label', field.label || field.key); const id = `setting-${field.key.replaceAll('.', '-')}`;
  label.htmlFor = id; if (field.help) label.title = field.help;
  const input = document.createElement('input'); input.id = id; input.name = field.key;
  input.type = checkbox ? 'checkbox' : 'number';
  if (checkbox) input.checked = Boolean(state.settings[field.key]);
  else {
    input.value = state.settings[field.key] ?? field.default ?? ''; input.required = true;
    for (const property of ['min', 'max', 'step']) if (field[property] !== undefined && field[property] !== null) input[property] = field[property];
    if (field.step === undefined) input.step = ['int', 'integer'].includes(field.type) ? '1' : 'any';
  }
  input.addEventListener('input', () => {
    state.settings[field.key] = checkbox ? input.checked : input.value === '' ? null : Number(input.value);
    cohereWeather(); dirty();
  });
  wrapper.append(label, input); state.inputs.set(field.key, input);
  if (field.help && (!checkbox || ['ecology.enabled', 'ecology.society_enabled', 'community.enabled', 'life.enabled'].includes(field.key))) { const help = element('p', field.help, 'help'); help.id = `${id}-help`; input.setAttribute('aria-describedby', help.id); wrapper.append(help); }
  return wrapper;
}
function cohereWeather() {
  const enabled = state.settings['weather.enabled'] !== false;
  if (!enabled && state.inputs.has('weather.regional')) { state.settings['weather.regional'] = false; state.inputs.get('weather.regional').checked = false; }
  for (const [key, input] of state.inputs) {
    if (key.startsWith('community.')) input.disabled = communityControlDisabled(key, state.settings);
    if (key.startsWith('life.') && key !== 'life.enabled') input.disabled = !state.settings['life.enabled'];
    if (key.startsWith('ecology.') && key !== 'ecology.enabled') input.disabled = !state.settings['ecology.enabled'];
    if (['ecology.food_trade_capacity', 'ecology.food_trade_price', 'ecology.irrigation_cost', 'ecology.food_conflict_pressure'].includes(key)) input.disabled ||= !state.settings['ecology.society_enabled'];
    if (['ecology.pest_pressure', 'ecology.crop_disease_pressure'].includes(key)) input.disabled ||= !state.settings['ecology.biodiversity_enabled'];
    if (key.startsWith('weather.') && key !== 'weather.enabled') input.disabled = !enabled || (key !== 'weather.regional' && !state.settings['weather.regional'] && ['weather.regional_variability', 'weather.seasonal_amplitude', 'weather.spatial_scale'].includes(key));
  }
}
function renderSettings() {
  const container = $('settings-groups'); container.replaceChildren(); state.inputs.clear();
  const fields = new Map(state.fields.filter(field => (!field.key.startsWith('ecology.') || state.capabilities.ecology) && (!field.key.startsWith('community.') || state.capabilities.community) && (!field.key.startsWith('life.') || state.capabilities.life)).map(field => [field.key, field])); const used = new Set();
  layout.forEach((group, index) => {
    const section = element('section', undefined, 'settings-group');
    const heading = element('h2', undefined, 'group-heading'); heading.append(element('span', String(index + 1).padStart(2, '0'), 'group-number'), document.createTextNode(group.title)); section.append(heading);
    for (const key of group.main) if (fields.has(key)) { section.append(fieldNode(fields.get(key))); used.add(key); }
    const extras = group.extra.concat(index === layout.length - 1 ? [...fields.keys()].filter(key => !used.has(key) && key.startsWith('weather.')) : []);
    if (extras.some(key => fields.has(key))) {
      const details = element('details', undefined, 'advanced'); details.append(element('summary', index === 0 ? 'World dimensions' : 'More controls'));
      for (const key of extras) if (fields.has(key) && !used.has(key)) { details.append(fieldNode(fields.get(key))); used.add(key); }
      section.append(details);
    }
    container.append(section);
  });
  const living = [...fields.values()].filter(field => !used.has(field.key) && (field.group === 'Living landscape' || field.key.startsWith('ecology.')));
  if (living.length) {
    const section = element('section', undefined, 'settings-group'); const heading = element('h2', undefined, 'group-heading');
    heading.append(element('span', '05', 'group-number'), document.createTextNode('Living landscape')); section.append(heading);
    const switches = ['ecology.enabled', 'ecology.society_enabled', 'ecology.biodiversity_enabled'];
    for (const field of living.filter(field => switches.includes(field.key))) { section.append(fieldNode(field)); used.add(field.key); }
    const response = ['ecology.food_trade_capacity', 'ecology.food_trade_price', 'ecology.irrigation_cost', 'ecology.food_conflict_pressure'];
    const threats = ['ecology.pest_pressure', 'ecology.crop_disease_pressure'];
    for (const [label, include] of [['Farms and food stores', key => !response.includes(key) && !threats.includes(key)], ['Food trade and responses', key => response.includes(key)], ['Species and crop threats', key => threats.includes(key)]]) {
      const fields = living.filter(field => !used.has(field.key) && include(field.key)); if (!fields.length) continue;
      const details = element('details', undefined, 'advanced'); details.append(element('summary', label));
      for (const field of fields) { details.append(fieldNode(field)); used.add(field.key); } section.append(details);
    }
    container.append(section);
  }
  const communityFields = [...fields.values()].filter(field => !used.has(field.key) && field.key.startsWith('community.'));
  if (communityFields.length) {
    const section = element('section', undefined, 'settings-group'), heading = element('h2', undefined, 'group-heading');
    heading.append(element('span', String(container.querySelectorAll(':scope > section.settings-group').length + 1).padStart(2, '0'), 'group-number'), document.createTextNode('Community & traditions')); section.append(heading);
    const more = element('details', undefined, 'advanced'); more.append(element('summary', 'Features and frequency'));
    for (const field of communityFields) { (field.key === 'community.enabled' ? section : more).append(fieldNode(field)); used.add(field.key); }
    if (more.children.length > 1) section.append(more); container.append(section);
  }
  const lifeFields = [...fields.values()].filter(field => !used.has(field.key) && field.key.startsWith('life.'));
  if (lifeFields.length) {
    const section = element('section', undefined, 'settings-group'), heading = element('h2', undefined, 'group-heading');
    heading.append(element('span', String(container.querySelectorAll(':scope > section.settings-group').length + 1).padStart(2, '0'), 'group-number'), document.createTextNode('People & obligations')); section.append(heading);
    const more = element('details', undefined, 'advanced'); more.append(element('summary', 'Features and responses'));
    for (const field of lifeFields) { (field.key === 'life.enabled' ? section : more).append(fieldNode(field)); used.add(field.key); }
    if (more.children.length > 1) section.append(more); container.append(section);
  }
  const remaining = [...fields.keys()].filter(key => !used.has(key));
  if (remaining.length) { const details = element('details', undefined, 'advanced settings-group'); details.append(element('summary', 'Additional settings')); for (const key of remaining) details.append(fieldNode(fields.get(key))); container.append(details); }
  cohereWeather();
}
function worldDetail() {
  const world = state.worlds.find(item => item.id === $('world-select').value);
  if (!world) return;
  $('map-title').textContent = world.label || 'Global atlas';
  $('world-detail').textContent = `Seed ${world.seed} · ${world.width} × ${world.height} geography cells${world.km_per_cell ? ` · ${number(world.km_per_cell)} km per cell` : ''}`;
}

function updateWorlds(worlds) {
  if (!worlds) return;
  const selected = $('world-select').value; state.worlds = worlds;
  const select = $('world-select'); select.replaceChildren();
  for (const world of worlds) { const option = element('option', world.label); option.value = world.id; select.append(option); }
  if (worlds.some(world => world.id === selected)) select.value = selected;
  if (!worlds.length) select.append(element('option', 'No saved worlds found'));
  select.disabled = !worlds.length; available(); worldDetail();
}
async function refreshWorlds() { const catalog = await request('/api/workshop'); updateWorlds(catalog.worlds || []); return catalog; }
async function useWorld(id) {
  if (!state.worlds.some(world => world.id === id)) await refreshWorlds();
  if (!state.worlds.some(world => world.id === id)) throw new Error('That saved geography is unavailable.');
  $('world-select').value = id; dirty({ world: true }); worldDetail(); return preview({ reset: true });
}
async function loadDraft(draft, { updatePreview = true } = {}) {
  if (!state.worlds.some(world => world.id === draft.world)) await refreshWorlds();
  if (!state.worlds.some(world => world.id === draft.world)) throw new Error('The geography for these settings is unavailable.');
  state.configId = draft.config_id || null; state.settings = { ...state.defaults, ...draft.settings };
  $('world-select').value = draft.world; $('run-name').value = draft.name || draft.label || '';
  renderSettings(); dirty({ world: true }); worldDetail();
  $('draft-source').hidden = !state.configId; $('draft-source').textContent = `Based on saved settings: ${draft.name || draft.label || 'Loaded settings'}`;
  $('draft-status').textContent = 'Saved settings loaded · working draft';
  if (updatePreview) { $('preview-year').value = '0'; await preview({ reset: true }); }
}
function recordJob(job) {
  state.jobs.set(job.id, job); available();
  workflow.library.jobs = [...state.jobs.values()].sort((a, b) => String(b.created_at || '').localeCompare(String(a.created_at || '')));
  if ($('library-dialog').open) workflow.renderLibrary();
}
function recentJobs() {
  const list = $('recent-runs'); list.replaceChildren();
  for (const job of [...state.jobs.values()].sort((a, b) => String(b.created_at || '').localeCompare(String(a.created_at || ''))).slice(0, 4)) {
    const button = element('button', `${job.label || 'Run'} · ${job.status}`); button.type = 'button'; button.addEventListener('click', () => openJob(job).catch(error => status(error.message, true))); list.append(button);
  }
  if (state.capabilities.library) { const all = element('button', 'All saved work'); all.type = 'button'; all.addEventListener('click', () => workflow.openLibrary()); list.append(all); }
}
function monitorOtherJobs() {
  clearTimeout(state.backgroundJobTimer);
  if (jobPhase(state.activeJob || {}) === 'active' || ![...state.jobs.values()].some(job => jobPhase(job) === 'active')) return;
  state.backgroundJobTimer = setTimeout(async () => {
    try {
      const catalog = await request('/api/workshop');
      for (const job of catalog.jobs || []) state.jobs.set(job.id, job);
      recentJobs(); available();
    } catch (error) { status(`Background progress: ${error.message} Checking again shortly.`, true); }
    monitorOtherJobs();
  }, 3000);
}
async function openJob(entry, { restore = false, scroll = true } = {}) {
  const revision = ++state.openJobRequest;
  try {
    const job = await request(`/api/workshop/jobs/${encodeURIComponent(entry.id)}`); if (revision !== state.openJobRequest) return;
    if (scroll) { const address = new URL(location.href); address.searchParams.delete('autopilot'); window.history.replaceState(window.history.state, '', address); }
    watchJob(job);
    if (restore) {
      if (job.snapshot_url) {
        const snapshot = await request(job.snapshot_url); if (revision !== state.openJobRequest) return;
        await openRunOnMap(job, snapshot, true);
      } else if (state.capabilities.library && job.config_id) {
        const draft = await request(`/api/workshop/configs/${encodeURIComponent(job.config_id)}/settings`); if (revision !== state.openJobRequest) return;
        await loadDraft(draft);
      } else if (job.settings) await loadDraft({ world: job.world, settings: job.settings, name: job.label });
      if (revision === state.openJobRequest) state.jobContexts.set(job.id, { ...payload(), version: state.version });
    }
    if (scroll && revision === state.openJobRequest) $('run-heading').scrollIntoView({ block: 'center', behavior: 'auto' });
  }
  catch (error) { status(error.message, true); throw error; }
}
const living = new EcologyUI(request), explanations = new WhyUI(request);
const communities = new CommunityUI(request, { whyButton: (job, event) => explanations.button(job, event) });
const lives = new LifeUI(request, { whyButton: (job, event) => explanations.button(job, event) });
const workflow = new WorkshopUI((path, options) => {
  if (state.autopilotBusy && options?.body !== undefined) return Promise.reject(new Error('Autopilot is managing a world. Pause it before starting a manual operation.'));
  return request(path, options);
}, {
  loadDraft, openJob, useWorld, refreshWorlds,
  ecology: (job, opener) => living.open(job, opener), whyButton: (job, event) => explanations.button(job, event),
  community: (job, opener) => communities.open(job, opener),
  life: (job, opener) => lives.open(job, opener),
  catalog: data => { updateWorlds(data.worlds); if (data.jobs) state.jobs = new Map(data.jobs.map(job => [job.id, job])); recentJobs(); available(); },
});
const autopilot = new AutopilotUI(request, {
  whyButton: (job, event) => explanations.button(job, event),
  draft: () => { const draft = payload(); if (!state.worlds.some(world => world.id === draft.world)) delete draft.world; return draft; }, valid, openJob,
  world: () => state.worlds.find(world => world.id === $('world-select').value),
  lock: busy => { state.autopilotBusy = busy; available(); updateJobControls(); if (busy) { $('keep-history').disabled = true; $('run-action-help').textContent = 'Autopilot is managing a world. Manual launches are available once it pauses or finishes.'; } else { if (workflow.keepStatus) workflow.showKeep(workflow.keepStatus); $('run-action-help').textContent = 'New runs start at year 0. To extend a saved history, open its run and choose Continue history.'; } },
  refresh: async () => { const catalog = await refreshWorlds(); for (const job of catalog.jobs || []) state.jobs.set(job.id, job); recentJobs(); available(); updateJobControls(); if (state.activeJob) await openJob(state.activeJob, { scroll: false }); },
});

const atlas = new WorldMap($('world-map'), { onSelect: inspect, onView: view => {
  const limited = view.width < 512 || view.height < 512;
  $('map-resolution').textContent = `${number(view.width)} × ${number(view.height)} geography · ${view.zoom.toFixed(1)}×${limited ? ' · Coarse source' : view.pixelsPerCell > 3 ? ' · Source detail limit' : ''}`;
}, onMove: index => {
  if (!state.map || index === null) { $('map-coordinates').textContent = 'Select a region to explore'; return; }
  $('map-coordinates').textContent = `CELL ${index % state.map.width + 1} / ${Math.floor(index / state.map.width) + 1}`;
} });

async function preview({ reset = false } = {}) {
  if (!state.worlds.length || !valid(true)) return;
  const year = Number($('preview-year').value), version = state.version, requestId = ++state.previewRequest;
  state.previewAbort?.abort(); const controller = new AbortController(); state.previewAbort = controller;
  state.previewing = true; available(); $('map-loading').hidden = false; $('map-loading-text').textContent = 'Calculating regional conditions…';
  try {
    const draft = payload();
    const sha = state.worlds.find(world => world.id === draft.world)?.sha256;
    const cached = state.geographyCacheSupported && sha && state.geographies.has(sha) ? { geography_sha256: sha } : {};
    const map = await geography(await request('/api/workshop/preview', { body: { world: draft.world, settings: draft.settings, ...(draft.config_id ? { config_id: draft.config_id } : {}), year, ...cached }, signal: controller.signal }), controller.signal);
    if (requestId !== state.previewRequest || version !== state.version) return;
    state.map = map; state.recordedEcology = false; state.recordedCommunity = false; state.recordedLife = false; state.previewVersion = version; atlas.setData(map, reset);
    $('map-state').textContent = `Draft preview · year ${number(year)}`; $('map-state').classList.remove('stale');
    $('map-loading').hidden = true; updateLegend(); atlas.setLayer($('map-layer').value); inspect(atlas.selected); worldDetail();
    const scale = map.source?.km_per_cell || state.worlds.find(world => world.id === $('world-select').value)?.km_per_cell;
    $('map-scale').textContent = scale ? `${number((map.source?.width || state.worlds.find(world => world.id === $('world-select').value)?.width || map.width) * scale)} KM ACROSS` : `${map.width} × ${map.height} CELLS`;
    $('map-description').textContent = `Climate at year ${number(year)} (${map.weather?.width || map.width} × ${map.weather?.height || map.height} samples) · Founding settlements at year ${map.settlement_year ?? 0}. Drag to pan · Scroll to zoom · Click to inspect. Climate uses relative indices.`;
    status(year ? `Climate preview for year ${number(year)}. This does not advance the population simulation.` : 'Atlas ready. Adjust the starting conditions, then run your history.');
    return true;
  } catch (error) {
    if (error.name === 'AbortError' || requestId !== state.previewRequest) return;
    status(error.message, true); $('map-loading-text').textContent = state.map ? 'Preview failed. Update again to retry.' : error.message;
    $('map-loading').hidden = Boolean(state.map);
  } finally { if (requestId === state.previewRequest) { state.previewing = false; available(); } }
}
function updateLegend() {
  if (!state.map) return;
  const selected = $('map-layer').value; $('map-species-layers')?.remove(); const species = speciesLayers(state.map);
  if (species.length) { const group = element('optgroup'); group.id = 'map-species-layers'; group.label = 'Regional species'; for (const item of species) { const option = element('option', item.label); option.value = item.value; group.append(option); } $('map-layer').append(group); }
  $('map-layer').value = availableLayer(state.map, selected);
  for (const option of $('map-layer').options) option.disabled = availableLayer(state.map, option.value) !== option.value;
  $('map-layer').value = availableLayer(state.map, $('map-layer').value);
  const layer = $('map-layer').value, legend = legendFor(state.map, layer);
  $('legend-title').textContent = legend.title; $('legend-low').textContent = legend.low; $('legend-high').textContent = legend.high;
  $('legend-scale').style.background = `linear-gradient(to right, ${legend.colors.join(',')})`;
  $('living-map-note').hidden = !state.map.ecology?.enabled;
  $('community-map-note').hidden = !state.map.community?.enabled;
  $('life-map-note').hidden = !state.map.life?.enabled;
  $('life-map-note').textContent = state.map.life?.enabled ? `${lifeLabel(state.map.life, Boolean(state.recordedLife))}. Climate previews do not advance households, obligations or leadership.` : '';
  $('community-map-note').textContent = state.map.community?.enabled ? `${state.recordedCommunity ? 'Recorded community' : 'Starting community'} · year ${number(state.map.community.year ?? 0)}. Community records belong to this year; future climate previews do not advance traditions or memories.` : '';
  $('living-map-note').textContent = state.map.ecology?.enabled ? `${ecologyLabel(state.map.ecology, Boolean(state.recordedEcology))} · ${state.map.ecology.width} × ${state.map.ecology.height} ecological samples. ${state.recordedEcology ? 'Saved plants, animals and cultivated land.' : 'Future climate previews leave plants, animals and cultivated land at their starting state.'} Cover fractions and aggregate abundance indices describe habitat stocks.` : '';
}
function inspect(index) {
  $('region-facts').replaceChildren(); $('settlement-details').replaceChildren();
  if (index === null || !state.map) { $('region-index').textContent = ''; $('region-heading').textContent = 'Every place shapes a story.'; $('region-description').textContent = 'Select a point on the map to see its biome, climate and capacity to support people.'; return; }
  const map = state.map, sea = map.layers.sea[index], biome = map.source?.biome_names?.[map.layers.biome?.[index]], regionId = map.layers.region?.[index];
  const region = (map.regions || []).find(item => item.id === regionId || item.region_id === regionId);
  $('region-index').textContent = `Cell ${index % map.width + 1}, ${Math.floor(index / map.width) + 1}`;
  $('region-heading').textContent = sea ? 'Open water' : biome ? String(biome).replaceAll('_', ' ') : region?.name || `Region ${regionId ?? '—'}`;
  $('region-description').textContent = sea ? 'Water shapes the coast and climate. Settlements begin on land.' : `Region ${regionId ?? '—'}${map.layers.river?.[index] > 0 ? ' · River basin' : ''} · ${map.weather?.enabled && map.weather?.regional ? `Local conditions at year ${number(map.weather.year ?? $('preview-year').value)}` : 'Baseline geography and climate'}.`;
  const facts = [['Elevation', map.layers.elevation?.[index]], ['Temperature', layerAt(map, 'temperature', index)], ['Rainfall', layerAt(map, 'precipitation', index)], ['Moisture', layerAt(map, 'moisture', index)], ['Food capacity', layerAt(map, 'capacity', index), '×'], ['Water balance', layerAt(map, 'water_balance', index)]];
  for (const [label, value, suffix = ''] of facts) if (Number.isFinite(value) && !(sea && ['Food capacity', 'Water balance'].includes(label))) {
    const item = element('div'); item.append(element('dt', label), element('dd', `${number(value)}${suffix}`)); $('region-facts').append(item);
  }
  appendFacts($('region-facts'), regionalEcologyFacts(map, index, $('map-layer').value).filter(([label]) => ['Trees & woodland', 'Small wildlife', 'Cultivated crops', 'Fish', ECOLOGY_LAYERS[$('map-layer').value], speciesFor(map, $('map-layer').value)?.label].includes(label)));
  const nearby = atlas.settlements.filter(settlement => Math.floor(settlement.x / map.world_width * map.width) === index % map.width && Math.floor(settlement.y / map.world_height * map.height) === Math.floor(index / map.width));
  for (const settlement of nearby) {
    const note = element('div', undefined, 'settlement-note'); note.append(element('strong', settlementName(settlement, map.names)), document.createTextNode(` · ${number(settlement.population)} people`));
    if (settlement.weather) { const conditions = Object.entries(settlement.weather).filter(([key, value]) => ['drought', 'flood', 'snow'].includes(key) && value); if (conditions.length) note.append(element('p', conditions.map(([key]) => key).join(' · '))); }
    const ecological = settlement.ecology || map.ecology?.settlements?.find(item => item.id === settlement.id);
    if (map.ecology?.enabled && ecological) { const facts = element('dl', undefined, 'region-facts settlement-ecology'); appendFacts(facts, settlementFacts(ecological).slice(0, 4)); note.append(facts); }
    $('settlement-details').append(note);
  }
}

function addDownload(container, path, label) {
  if (!path) return;
  const link = element('a', label); link.href = localURL(path); link.download = ''; container.append(link);
}
async function save() {
  if (!valid()) return;
  const version = state.saveVersion; state.saving = true; available(); status('Saving a new settings file…');
  try {
    const result = await request('/api/workshop/save', { body: payload() });
    const box = $('save-result'); box.replaceChildren(element('p', `Saved ${result.label || 'world settings'}.`)); addDownload(box, result.download_url, 'Download settings (.toml)'); box.hidden = false;
    if (version === state.saveVersion) { if (state.capabilities.library) state.configId = result.id; $('draft-status').textContent = 'Settings saved'; $('draft-dot').classList.add('saved'); }
    status(version === state.saveVersion ? 'Settings saved. You can run them here or download the TOML file.' : 'The submitted settings were saved. Your newer changes are still a draft.');
  } catch (error) { status(error.message, true); }
  finally { state.saving = false; available(); }
}
async function run(event) {
  event.preventDefault(); if (!valid() || state.autopilotBusy) return;
  state.submitting = true; available(); const body = payload(); const version = state.version;
  ++state.jobRequest; clearTimeout(state.jobTimer); state.activeJob = null;
  workflow.setJob(null); $('run-controls').hidden = true; $('continue-form').hidden = true; $('job-action-message').textContent = '';
  $('run-status').textContent = 'Starting'; $('run-heading').textContent = body.name || 'Starting a new history';
  $('run-description').textContent = `Preparing ${number(body.settings['run.years'])} years of history…`;
  $('run-results').replaceChildren(); $('run-progress').hidden = true;
  status(`Starting ${number(body.settings['run.years'])} years of history in the background…`);
  try {
    const job = await request('/api/workshop/run', { body }); state.jobContexts.set(job.id, { ...body, version });
    watchJob(job); status('Your simulation is running in the background. Results will appear below.');
  } catch (error) {
    $('run-status').textContent = 'Could not start'; $('run-description').textContent = error.message;
    status(error.message, true);
  }
  finally { state.submitting = false; available(); }
}
function showJob(job) {
  recordJob(job); workflow.setJob(job);
  if (jobPhase(job) !== 'active') $('job-action-message').textContent = '';
  $('run-status').textContent = complete(job) ? 'Complete' : job.status === 'interrupted' ? 'Interrupted' : job.status === 'paused' ? 'Paused' : job.status === 'stopping' ? 'Stopping' : failed(job) ? 'Failed' : job.status === 'queued' ? 'Queued' : 'Running';
  $('run-heading').textContent = job.label || job.name || (complete(job) ? 'A new history is ready.' : 'History is taking shape.');
  const year = job.year || 0, target = job.target_year ?? job.years ?? state.jobContexts.get(job.id)?.settings?.['run.years'];
  $('run-description').textContent = failed(job) ? job.error || 'The run failed. Its saved progress is retained.' : job.status === 'stopping' ? 'Stopping at a saved checkpoint. Your completed years will be retained.' : jobPhase(job) === 'paused' ? `${job.status === 'interrupted' ? 'Interrupted' : 'Paused'} at year ${number(year)}${target !== undefined ? ` of ${number(target)}` : ''}. Saved progress is ready to resume.` : complete(job) ? `Finished at year ${number(year)}${job.start_year ? `, continuing from year ${number(job.start_year)}` : ''}. Your run and its settings are saved.` : `Year ${number(year)}${target !== undefined ? ` of ${number(target)}` : ''}. You can leave this page; the local worker will continue.`;
  $('run-progress').hidden = jobPhase(job) !== 'active'; $('run-progress').max = Math.max(1, (target || 100) - (job.start_year || 0)); $('run-progress').value = Math.max(0, year - (job.start_year || 0));
  updateJobControls(); available();
}
function watchJob(job) {
  const address = new URL(location.href);
  if (address.searchParams.get('job') !== job.id) { address.searchParams.set('job', job.id); window.history.replaceState(window.history.state, '', address); }
  if (state.activeJob?.id !== job.id) { $('continue-form').hidden = true; $('job-action-message').textContent = ''; }
  const requestId = ++state.jobRequest; clearTimeout(state.jobTimer); state.activeJob = job; showJob(job); $('run-results').replaceChildren();
  monitorOtherJobs();
  if (jobPhase(job) !== 'active') { if (job.snapshot_url) showResult(job, requestId); recentJobs(); return; }
  const poll = async () => {
    try {
      const next = await request(`/api/workshop/jobs/${encodeURIComponent(job.id)}`);
      if (requestId !== state.jobRequest) return;
      state.activeJob = next; showJob(next);
      if (jobPhase(next) !== 'active') { if (next.snapshot_url) await showResult(next, requestId); recentJobs(); return; }
    } catch (error) { if (requestId !== state.jobRequest) return; status(`Progress check: ${error.message} Retrying shortly.`, true); }
    state.jobTimer = setTimeout(poll, 1500);
  };
  state.jobTimer = setTimeout(poll, 900);
}
function updateJobControls() {
  const job = state.activeJob;
  const stop = allowedJobAction(job, 'stop', state.capabilities), resume = allowedJobAction(job, 'resume', state.capabilities), extend = allowedJobAction(job, 'continue', state.capabilities);
  $('run-controls').hidden = !stop && !resume && !extend;
  for (const [id, allowed] of [['stop-run', stop], ['resume-run', resume], ['open-continue', extend]]) { $(id).hidden = !allowed; $(id).disabled = Boolean(state.jobActionBusy || state.autopilotBusy); }
  $('continue-run').disabled = Boolean(state.jobActionBusy || state.autopilotBusy); if (!extend) $('continue-form').hidden = true;
  if (job) {
    const remaining = Math.max(1, Math.min(5000, 100000 - (job.year || 0))); $('continue-years').max = remaining;
    if (state.continueParent !== job.id) { state.continueParent = job.id; $('continue-years').value = Math.min(100, remaining); $('continue-name').value = ''; }
    $('continue-context').textContent = `Continue “${job.label || 'this history'}” from year ${number(job.year || 0)} using its saved conditions. This creates a new chapter and preserves the earlier run.`;
  }
}
async function controlJob(action, body = {}) {
  const parent = state.activeJob; if (!parent || state.autopilotBusy || !allowedJobAction(parent, action, state.capabilities)) return;
  state.jobActionBusy = true; updateJobControls(); available();
  $('job-action-message').textContent = action === 'stop' ? 'Requesting a stop at the next saved checkpoint…' : action === 'resume' ? 'Resuming saved progress…' : 'Starting the next chapter from this checkpoint…';
  $('job-action-message').classList.remove('error');
  try {
    const job = await request(`/api/workshop/jobs/${encodeURIComponent(parent.id)}/${action}`, { body }); recordJob(job);
    if (state.activeJob?.id === parent.id) { watchJob(job); $('continue-form').hidden = true; $('job-action-message').textContent = action === 'stop' ? 'Stop requested. Waiting for the checkpoint.' : action === 'resume' ? 'The saved history is running again.' : 'The next chapter is running with the original history preserved.'; }
    else status(`${parent.label || 'Run'}: ${action === 'stop' ? 'stop requested' : 'saved history started'}.`);
    recentJobs();
  } catch (error) { if (state.activeJob?.id === parent.id) { $('job-action-message').textContent = error.message; $('job-action-message').classList.add('error'); } status(error.message, true); }
  finally { state.jobActionBusy = false; updateJobControls(); available(); }
}
async function showResult(job, requestId) {
  try {
    if (!job.snapshot_url) return;
    const snapshot = await request(job.snapshot_url);
    if (requestId !== state.jobRequest) return;
    const settlements = snapshot.settlements || [], population = settlements.reduce((sum, settlement) => sum + (settlement.population || 0), 0);
    const results = $('run-results'); results.replaceChildren(); const numbers = element('div', undefined, 'run-numbers');
    for (const [value, label] of [[snapshot.year, 'years'], [population, 'people'], [settlements.length, 'settlements']]) { const item = element('div'); item.append(element('strong', number(value)), element('span', label)); numbers.append(item); }
    results.append(numbers); const links = element('div', undefined, 'run-links'); addDownload(links, job.snapshot_url, 'Download world snapshot'); addDownload(links, job.config_url || job.settings_url, 'Run settings'); addDownload(links, job.narrative_url, 'Story events'); addDownload(links, job.events_url, 'Yearly events'); addDownload(links, job.checkpoint_url, 'Checkpoint'); results.append(links);
    if (state.capabilities.ecology) { const ecology = element('button', 'Inspect living landscape', 'secondary open-ecology'); ecology.type = 'button'; ecology.addEventListener('click', () => living.open(job.id, ecology)); results.append(ecology); }
    if (state.capabilities.community) { const community = element('button', 'Community & traditions', 'secondary open-community'); community.type = 'button'; community.addEventListener('click', () => communities.open(job.id, community)); results.append(community); }
    if (state.capabilities.life) { const life = element('button', 'People & obligations', 'secondary open-life'); life.type = 'button'; life.addEventListener('click', () => lives.open(job.id, life)); results.append(life); }
    if (job.settings && state.worlds.some(world => world.id === job.world)) {
      const open = element('button', 'Open this run’s settings & map', 'secondary open-run'); open.type = 'button';
      open.addEventListener('click', () => openRunOnMap(job, snapshot, true).catch(error => status(error.message, true))); results.append(open);
    } else if (job.world && !state.worlds.some(world => world.id === job.world)) results.append(element('p', 'The original map source is unavailable. Use the saved checkpoint controls to resume or continue this history.', 'help'));
    const context = state.jobContexts.get(job.id);
    if (context && context.version === state.version && context.world === $('world-select').value && state.map) {
      await openRunOnMap(job, snapshot);
    } else status(`${complete(job) ? 'Run complete' : 'Saved run opened'}. Its snapshot and settings are available below.`);
  } catch (error) { if (requestId === state.jobRequest) status(`The run finished, but its results could not be opened: ${error.message}`, true); }
}
async function openRunOnMap(job, snapshot, restore = false) {
  if (restore) {
    if (state.capabilities.library && job.config_id) await loadDraft(await request(`/api/workshop/configs/${encodeURIComponent(job.config_id)}/settings`), { updatePreview: false });
    else await loadDraft({ world: job.world, settings: job.settings, name: job.label }, { updatePreview: false });
  }
  $('preview-year').value = snapshot.year;
  const version = state.version;
  if (!await preview({ reset: restore }) || version !== state.version) return;
  // A climate preview always contains initial land use. Only the snapshot can
  // supply evolved ecology for a run-result map; absent records stay absent.
  state.map.ecology = snapshot.ecology?.enabled ? { ...snapshot.ecology, source: 'recorded' } : undefined; state.recordedEcology = Boolean(state.map.ecology);
  state.map.community = snapshot.community?.enabled ? snapshot.community : undefined; state.recordedCommunity = Boolean(state.map.community);
  state.map.life = snapshot.life?.enabled ? snapshot.life : undefined; state.recordedLife = Boolean(state.map.life);
  state.map.names = snapshot.names;
  state.map.settlements = snapshot.settlements; atlas.setData(state.map); updateLegend(); inspect(atlas.selected);
  $('map-state').textContent = `Run result · year ${number(snapshot.year)}`; $('map-state').classList.remove('stale');
  $('map-description').textContent = `Settlements and climate at year ${number(snapshot.year)} · Drag to pan · Scroll to zoom · Click to inspect. Climate uses relative indices.`;
  status(restore ? 'This run’s settings are now your working draft. Its final people and climate are shown on the map.' : `Run complete. The map shows the people and regional climate at year ${number(snapshot.year)}.`);
}

$('settings-form').addEventListener('submit', run); $('save-settings').addEventListener('click', save);
$('stop-run').addEventListener('click', () => controlJob('stop'));
$('resume-run').addEventListener('click', () => controlJob('resume'));
$('open-continue').addEventListener('click', () => { $('continue-form').hidden = !$('continue-form').hidden; if (!$('continue-form').hidden) $('continue-years').focus(); });
$('cancel-continue').addEventListener('click', () => { $('continue-form').hidden = true; });
$('continue-form').addEventListener('submit', event => { event.preventDefault(); if (!$('continue-form').reportValidity()) return; try { controlJob('continue', continuationPayload($('continue-years').value, $('continue-name').value)); } catch (error) { $('job-action-message').textContent = error.message; } });
$('preview-button').addEventListener('click', () => preview());
$('preview-year').addEventListener('input', () => { state.previewAbort?.abort(); state.previewRequest++; state.previewing = false; $('map-loading').hidden = Boolean(state.map); $('map-state').textContent = 'Preview needs update'; $('map-state').classList.add('stale'); available(); });
$('world-select').addEventListener('change', () => { dirty({ world: true }); worldDetail(); preview({ reset: true }); });
$('map-layer').addEventListener('change', () => { atlas.setLayer($('map-layer').value); updateLegend(); inspect(atlas.selected); });
$('run-name').addEventListener('input', () => { state.saveVersion++; $('draft-status').textContent = 'Working draft · changes not saved'; $('draft-dot').classList.remove('saved'); $('save-result').hidden = true; });
$('zoom-in').addEventListener('click', () => atlas.zoomBy(1.3)); $('zoom-out').addEventListener('click', () => atlas.zoomBy(1 / 1.3)); $('zoom-reset').addEventListener('click', () => atlas.reset());
$('settings-toggle').addEventListener('click', () => { const expanded = $('settings-toggle').getAttribute('aria-expanded') === 'true'; $('settings-toggle').setAttribute('aria-expanded', String(!expanded)); $('settings-toggle').setAttribute('aria-label', expanded ? 'Expand settings' : 'Collapse settings'); $('settings-toggle').textContent = expanded ? '+' : '−'; $('settings-content').hidden = expanded; });
window.matchMedia('(min-width: 761px)').addEventListener('change', event => { if (event.matches) { $('settings-content').hidden = false; $('settings-toggle').setAttribute('aria-expanded', 'true'); $('settings-toggle').textContent = '−'; } });

async function boot() {
  try {
    const data = await request('/api/workshop'); state.worlds = data.worlds || []; state.settings = { ...data.settings }; state.defaults = { ...data.settings }; state.fields = data.fields || []; state.capabilities = data.capabilities || {}; state.jobs = new Map((data.jobs || []).map(job => [job.id, job]));
    workflow.configure(data); living.configure(state.capabilities); explanations.configure(state.capabilities); communities.configure(state.capabilities); lives.configure(state.capabilities);
    if (state.capabilities.ecology) {
      const group = element('optgroup'); group.label = 'Living landscape';
      for (const [value, label] of Object.entries(ECOLOGY_LAYERS)) { const option = element('option', label); option.value = value; group.append(option); } $('map-layer').append(group);
    }
    if (state.capabilities.job_controls) $('run-action-help').textContent = 'New runs start at year 0. To extend a saved history, open its run and choose Continue history.';
    const select = $('world-select'); select.replaceChildren();
    for (const world of state.worlds) { const option = element('option', world.label); option.value = world.id; select.append(option); }
    if (!state.worlds.length) { select.append(element('option', 'No saved worlds found')); $('map-loading-text').textContent = 'Generate a WorldEngine world first to open the atlas.'; status('No saved WorldEngine geography is available yet.', true); }
    else { select.value = data.default_world || state.worlds[0].id; select.disabled = false; }
    renderSettings(); available(); worldDetail();
    const jobs = data.jobs || [], address = new URL(location.href), linkedJob = address.searchParams.get('job'), linkedAutopilot = address.searchParams.get('autopilot');
    recentJobs();
    await preview({ reset: true });
    if (linkedJob && !linkedAutopilot) {
      try { await openJob({ id: linkedJob }, { restore: true, scroll: false }); }
      catch (error) { status(`The linked run could not be opened: ${error.message} Choose another run from Saved work.`, true); }
    } else if (!linkedAutopilot) {
      const active = jobs.find(job => jobPhase(job) === 'active'); if (active) watchJob(active); else if (jobs.length) watchJob(jobs[0]);
    }
    await autopilot.configure(data, linkedAutopilot);
  } catch (error) { status(error.message, true); $('map-loading-text').textContent = 'The workshop could not load. Reload the page to retry.'; }
}
boot();
