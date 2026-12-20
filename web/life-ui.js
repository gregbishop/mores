import { WorldMap } from './world-map.js';
import { LatestRequest, appendFacts, formatEcology, readMap, rememberDialogFocus } from './ecology-ui.js';
import { selectSettlement } from './community-ui.js';
import { settlementName } from './place-names.js';
import { eventReference } from './why-ui.js';
export { LatestRequest } from './ecology-ui.js';

const node = (tag, text, className) => { const item = document.createElement(tag); if (text !== undefined) item.textContent = text; if (className) item.className = className; return item; };
const number = value => new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(value);
const yearText = value => Number.isInteger(value) ? `Year ${number(value)}` : 'Year not recorded';

export function lifeURL(job, year) {
  if (!job) throw new Error('Choose a saved run.');
  if (year !== undefined && (!Number.isInteger(year) || year < 0)) throw new Error('Choose a recorded whole year.');
  return `/api/workshop/jobs/${encodeURIComponent(job)}/life${year === undefined ? '' : `?year=${year}`}`;
}

export function lifeLabel(life, recorded = false) {
  if (!life?.enabled) return 'No people & obligations recorded';
  return `${recorded ? 'Recorded' : 'Starting'} people & obligations · year ${number(life.year ?? 0)}`;
}

export function lifeSection(life, place, feature, key = feature) {
  const enabled = life?.enabled === true && life.features?.[feature] === true;
  const recorded = enabled && Boolean(place) && Object.hasOwn(place, key);
  return { enabled, recorded, value: recorded ? place[key] : undefined };
}

export function lifeFacts(facts = []) {
  return facts.filter(fact => fact && typeof fact.label === 'string' && typeof fact.unit === 'string' && fact.unit && Number.isFinite(fact.value)).map(fact => [fact.label,
    fact.unit === 'year' ? yearText(fact.value) : ['people', 'persons'].includes(fact.unit) ? `${number(fact.value)} ${fact.value === 1 ? 'person' : 'people'}` : formatEcology(fact.value, fact.unit === 'fraction' ? 'share' : fact.unit),
  ]);
}

export function lifeRecords(value, year) {
  return (Array.isArray(value) ? value : value ? [value] : []).filter(record => record && Number.isInteger(record.year) && record.year >= 0 && record.year <= year);
}

export function lifeSources(record, year) {
  const seen = new Set();
  return [record.event, ...(record.related_events || [])].filter(event => {
    try {
      if (!event || !Number.isInteger(event.year) || event.year < 0 || event.year > year || !Number.isSafeInteger(event.citation?.run_id)) return false;
      const id = eventReference(event), key = `${event.citation.run_id}:${id}`;
      if (id === null || seen.has(key)) return false;
      seen.add(key); return true;
    } catch { return false; }
  });
}

export function claimFacts(claim) {
  return [['support', 'Recorded votes'], ['eligible', 'Eligible voters']].filter(([key]) => Number.isSafeInteger(claim[key]) && claim[key] >= 0).map(([key, label]) => [label, number(claim[key])]);
}

export function projectProgress(record) {
  return Number.isFinite(record.progress) && record.progress >= 0 && record.progress <= 1 ? record.progress : null;
}

const SECTIONS = [
  ['homecoming', 'homecoming', 'Trying to get home'],
  ['households', 'households', 'Households & homecomings'],
  ['obligations', 'obligations', 'Aid & obligations'],
  ['leadership', 'leader', 'Leadership & succession'],
  ['construction', 'projects', 'Shared construction'],
  ['occupation', 'occupation', 'Occupation & loyalties'],
  ['relationships', 'relationships', 'Relationships & memories'],
  ['knowledge', 'knowledge', 'Knowledge, secrets & rumors'],
];

export class LifeUI {
  constructor(api, hooks = {}) {
    this.api = api; this.hooks = hooks; this.requests = new LatestRequest(); this.$ = id => document.getElementById(id);
    this.$('life-dialog').addEventListener('close', () => { this.requests.cancel(); this.restoreFocus?.(); });
    this.$('life-year').addEventListener('change', () => this.load(Number(this.$('life-year').value)));
    this.$('life-settlement').addEventListener('change', () => this.settlement());
    this.$('life-retry').addEventListener('click', () => this.load(this.requestedYear));
    this.$('life-fit').addEventListener('click', () => this.atlas?.reset());
    this.$('life-map-panel').addEventListener('toggle', () => { if (this.$('life-map-panel').open) this.atlas?.resize(); });
  }
  configure(capabilities) { this.capabilities = capabilities; }
  async open(job, opener, year) {
    if (!this.capabilities?.life || !job) return;
    if (this.job !== job) this.selectedSettlement = '';
    this.job = job; const dialog = this.$('life-dialog');
    if (!dialog.open) { this.restoreFocus = rememberDialogFocus(dialog, opener); dialog.showModal(); }
    return this.load(year);
  }
  async load(year) {
    const token = this.requests.begin(); this.requestedYear = year;
    this.$('life-message').textContent = 'Opening the recorded people and obligations…';
    this.$('life-retry').hidden = true; this.$('life-content').hidden = true; this.$('life-year').disabled = true;
    this.$('life-settlement').replaceChildren(); this.$('life-settlement').disabled = true;
    this.places = []; this.map = null; this.life = null; this.$('life-map-panel').hidden = true;
    try {
      const data = await this.api(lifeURL(this.job, year), { signal: token.signal }); if (!this.requests.current(token)) return;
      const years = this.$('life-year'); years.replaceChildren();
      for (const value of data.years || []) { const option = node('option', yearText(value)); option.value = value; years.append(option); }
      years.disabled = !(data.years || []).length;
      if (Number.isInteger(data.recorded_year)) years.value = data.recorded_year;
      if (!data.available || !data.map?.life?.enabled) { this.$('life-message').textContent = data.message || 'No people and obligations were recorded for this world. Its original history remains available.'; return; }
      this.map = data.map; this.life = data.map.life; this.year = data.recorded_year;
      this.places = (this.life.settlements || []).map(place => ({ ...(this.map.settlements || []).find(item => item.id === place.id), ...place }));
      const places = this.$('life-settlement'); places.replaceChildren();
      for (const place of this.places) { const option = node('option', settlementName(place, this.map.names)); option.value = place.id; places.append(option); }
      places.value = selectSettlement(this.places, this.selectedSettlement); places.disabled = !this.places.length;
      this.$('life-content').hidden = false; this.$('life-caption').textContent = lifeLabel(this.life, true);
      this.$('life-message').textContent = [data.message, year !== undefined && year !== data.recorded_year ? `Requested year ${number(year)}; showing recorded year ${number(data.recorded_year)}.` : 'Only saved years are available. Your working draft is preserved.'].filter(Boolean).join(' ');
      this.settlement(); this.$('life-map-panel').hidden = true;
      try {
        const map = await readMap(this.map, token.signal); if (!this.requests.current(token)) return;
        this.map = map; this.$('life-map-panel').hidden = false;
        this.atlas ||= new WorldMap(this.$('life-map'));
        this.atlas.setData(map, true); this.atlas.resize(); this.atlas.setLayer('terrain'); this.locate();
      } catch (error) { if (this.requests.current(token)) this.$('life-message').textContent += ` The location map could not open. The recorded people and obligations remain available. ${error.message}`; }
    } catch (error) { if (!this.requests.current(token)) return; this.$('life-message').textContent = error.message; this.$('life-retry').hidden = false; }
  }
  settlement() {
    this.selectedSettlement = this.$('life-settlement').value;
    const place = this.places.find(item => String(item.id) === this.selectedSettlement);
    this.$('life-place-name').textContent = place ? settlementName(place, this.map.names) : 'No settlement census was recorded';
    this.$('life-place-note').textContent = place ? `${yearText(this.year)}${Number.isFinite(place.population) ? ` · ${number(place.population)} ${place.population === 1 ? 'person' : 'people'}` : ''}` : '';
    for (const [feature, key, label] of SECTIONS) {
      const section = lifeSection(this.life, place, feature, key), target = this.$(`life-${feature}-records`);
      this.$(`life-${feature}`).hidden = !section.enabled; target.replaceChildren();
      if (!section.enabled) continue;
      if (!section.recorded) { target.append(node('p', `No ${label.toLowerCase()} records were saved for this census.`, 'help')); continue; }
      const records = lifeRecords(section.value, this.year);
      if (!records.length) {
        if (feature === 'homecoming') { target.append(node('p', 'No homecoming goals have been recorded here yet.', 'help')); continue; }
        if (feature === 'knowledge') { target.append(node('p', 'No private knowledge or reports have been recorded here yet.', 'help')); continue; }
        if (feature === 'relationships') { target.append(node('p', 'No personal ties have been recorded here yet.', 'help')); continue; }
        const empty = { households: 'No households are listed in this census.', obligations: 'No aid or obligations are listed in this census.', leadership: 'No leader is recorded in this census.', construction: 'No shared projects are listed in this census.', occupation: 'No occupation is recorded in this census.' };
        target.append(node('p', empty[feature], 'help')); continue;
      }
      if (feature === 'relationships' || feature === 'knowledge') {
        const noun = feature === 'knowledge' ? 'knowledge' : 'relationships';
        const selection = feature === 'knowledge' ? 'selectedKnowledgePerson' : 'selectedPerson';
        const label = node('label', `Whose ${noun}? `), select = node('select'), content = node('div');
        select.setAttribute('aria-label', `Person whose ${noun} to show`);
        for (const record of records) { const option = node('option', record.label); option.value = record.id; select.append(option); }
        if (records.some(record => record.id === this[selection])) select.value = this[selection];
        const show = () => { this[selection] = select.value; const record = records.find(item => item.id === select.value); content.replaceChildren(); if (record) content.append(this.record(record, feature, true)); };
        select.addEventListener('change', show); label.append(select); target.append(label, content); show(); continue;
      }
      if (Array.isArray(section.value)) target.append(node('p', `${number(records.length)} ${records.length === 1 ? 'record' : 'records'} in this census`, 'help life-record-count'));
      records.forEach((record, index) => target.append(this.record(record, feature, index === 0)));
    }
    this.locate();
  }
  record(record, feature, open) {
    const item = node('details', undefined, 'life-record'); item.open = open;
    const summary = node('summary'); summary.append(node('strong', record.label || 'Recorded entry'), node('span', [record.status, yearText(record.year)].filter(Boolean).join(' · '), 'help'));
    item.append(summary); const body = node('div', undefined, 'life-record-body'); item.append(body);
    const facts = node('dl', undefined, 'region-facts'); appendFacts(facts, lifeFacts(record.facts)); if (facts.children.length) body.append(facts);
    if (feature === 'construction' && projectProgress(record) !== null) {
      const progress = node('progress'); progress.max = 1; progress.value = record.progress; progress.setAttribute('aria-label', `${record.label || 'Project'} recorded progress`);
      body.append(node('p', `${number(record.progress * 100)}% recorded progress`, 'help'), progress);
    }
    if (record.people?.length) body.append(node('p', record.people.map(person => person.name || 'Unnamed person').join(' · '), 'life-people'));
    if (record.places?.length) {
      const places = node('ul', undefined, 'life-places');
      for (const place of record.places) places.append(node('li', [place.role, settlementName(place)].filter(Boolean).join(' · ')));
      body.append(places);
    }
    if (record.notes?.length) {
      const notes = node('ul', undefined, 'life-notes'); for (const note of record.notes) notes.append(node('li', note)); body.append(notes);
    }
    if (record.claims?.length) {
      const claims = node('div', undefined, 'life-claims'); claims.append(node('h4', 'Recorded claims'));
      for (const claim of record.claims) {
        const entry = node('article', undefined, 'life-claim'); entry.append(node('strong', claim.person?.name || 'Unnamed claimant'));
        if (claim.basis) entry.append(node('p', claim.basis, 'help'));
        const support = node('dl', undefined, 'region-facts'); appendFacts(support, claimFacts(claim)); if (support.children.length) entry.append(support);
        this.sources(entry, claim, false); claims.append(entry);
      }
      body.append(claims);
    }
    if (record.connections) {
      for (const connection of lifeRecords(record.connections, this.year)) body.append(this.record(connection, 'relationship', false));
      if (feature === 'homecoming') this.sources(body, record);
    } else this.sources(body, record);
    if (record.memories?.length) {
      body.append(node('h4', 'Remembered events'));
      for (const memory of lifeRecords(record.memories, this.year)) body.append(this.record(memory, 'memory', false));
    }
    return item;
  }
  sources(target, record, showMissing = true) {
    const events = lifeSources(record, this.year), sources = node('div', undefined, 'life-sources');
    for (const event of events) {
      const button = this.hooks.whyButton?.(this.job, event); if (!button) continue;
      button.textContent = `Inspect ${event.type ? String(event.type).replaceAll('_', ' ') : 'recorded event'} · year ${number(event.year)}`;
      sources.append(button);
    }
    if (sources.children.length) target.append(sources);
    else if (showMissing && !events.length) target.append(node('p', 'No exact event reference is available for this record.', 'help life-source-note'));
  }
  locate() {
    const place = this.places.find(item => String(item.id) === this.selectedSettlement);
    const located = place && Number.isFinite(place.x) && Number.isFinite(place.y);
    this.$('life-location-note').textContent = located ? 'Places in the recorded year. The selected place is marked on the map.' : 'No coordinates were saved for this settlement. The map shows other recorded places.';
    if (!this.atlas || this.atlas.map !== this.map) return;
    this.atlas.selected = located
      ? Math.min(this.map.height - 1, Math.max(0, Math.floor(place.y / this.map.world_height * this.map.height))) * this.map.width + Math.min(this.map.width - 1, Math.max(0, Math.floor(place.x / this.map.world_width * this.map.width))) : null;
    this.atlas.draw();
  }
}
