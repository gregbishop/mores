import { WorldMap } from './world-map.js';
import { LatestRequest, appendFacts, formatEcology, readMap, rememberDialogFocus } from './ecology-ui.js';
import { settlementName } from './place-names.js';
export { LatestRequest } from './ecology-ui.js';

const node = (tag, text, className) => { const item = document.createElement(tag); if (text !== undefined) item.textContent = text; if (className) item.className = className; return item; };
const number = value => new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(value);
const peopleCount = value => `${number(value)} ${value === 1 ? 'person' : 'people'}`;
const yearText = year => Number.isInteger(year) ? `Year ${number(year)}` : 'Year not recorded';

export function communityURL(job, year) {
  if (!job) throw new Error('Choose a saved run.');
  if (year !== undefined && (!Number.isInteger(year) || year < 0)) throw new Error('Choose a recorded whole year.');
  return `/api/workshop/jobs/${encodeURIComponent(job)}/community${year === undefined ? '' : `?year=${year}`}`;
}

export function communityControlDisabled(key, settings) {
  if (key === 'community.enabled') return false;
  if (!settings['community.enabled']) return true;
  if (['community.breeding_enabled', 'community.breeding_rate'].includes(key) && !settings['ecology.enabled']) return true;
  const tuning = {
    'community.memory_war_pressure': 'memories', 'community.memory_half_life': 'memories',
    'community.festival_interval': 'rituals', 'community.breeding_rate': 'breeding',
    'community.return_distance': 'resettlement', 'community.return_min_years': 'resettlement',
  };
  return tuning[key] ? settings[`community.${tuning[key]}_enabled`] === false : false;
}

export function featureRecords(community, place, feature) {
  if (!community?.enabled || community.features?.[feature] !== true || !Array.isArray(place?.[feature])) return null;
  return place[feature];
}

export function factionFacts(faction) {
  const facts = [];
  if (Number.isInteger(faction.members) && faction.members >= 0) facts.push(['Affiliated adults', peopleCount(faction.members)]);
  if (faction.speaker_name) facts.push(['Speaker', faction.speaker_name]);
  return facts;
}

export function breedingFacts(breeding) {
  const facts = [];
  if (Number.isFinite(breeding.selection_cost)) facts.push(['Selection cost', formatEcology(breeding.selection_cost, 'wealth units')]);
  if (Number.isFinite(breeding.selection_labor)) facts.push(['Selection labor', formatEcology(breeding.selection_labor, 'share')]);
  if (Number.isInteger(breeding.last_selection_year)) facts.push(['Last selection', yearText(breeding.last_selection_year)]);
  return facts;
}

export function selectSettlement(places, previous) {
  return places.some(place => String(place.id) === previous) ? previous : places.length ? String(places[0].id) : '';
}

// Beliefs are attributed accounts. These references explain what was remembered;
// they are deliberately not converted into causal links.
export function memoryEvidence(memory, year) {
  if (!memory || memory.claim?.epistemic_status !== 'belief' || !Number.isInteger(memory.recorded_year) || memory.recorded_year > year) return null;
  return {
    attribution: `${settlementName({ id: memory.holder, name: memory.holder_name })} · recorded in year ${number(memory.recorded_year)}`,
    claim: typeof memory.claim.text === 'string' ? memory.claim.text : 'No account text was recorded.',
    fact: memory.source_event || null,
    account: memory.account_event || null,
  };
}

export function accountsFor(community, memory, year) {
  const accounts = [memory];
  if (memory.source_key && community?.enabled && community.features?.memories === true) {
    for (const place of community.settlements || []) for (const other of place.memories || []) {
      if (other.source_key === memory.source_key && !accounts.some(item => item.id === other.id)) accounts.push(other);
    }
  }
  return accounts.filter(account => memoryEvidence(account, year));
}

export function settlementSite(community, place) {
  if (!community?.enabled || community.features?.resettlement !== true || !place) return null;
  return community.sites?.find(site => site.current_settlement === place.id || site.occupants?.includes(place.id)) || null;
}

export class CommunityUI {
  constructor(api, hooks = {}) {
    this.api = api; this.hooks = hooks; this.requests = new LatestRequest(); this.$ = id => document.getElementById(id);
    this.$('community-dialog').addEventListener('close', () => { this.requests.cancel(); this.restoreFocus?.(); });
    this.$('community-year').addEventListener('change', () => this.load(Number(this.$('community-year').value)));
    this.$('community-settlement').addEventListener('change', () => this.settlement());
    this.$('community-retry').addEventListener('click', () => this.load(this.requestedYear));
    this.$('community-fit').addEventListener('click', () => this.atlas?.reset());
    this.$('community-map-panel').addEventListener('toggle', () => { if (this.$('community-map-panel').open) this.atlas?.resize(); });
  }
  configure(capabilities) { this.capabilities = capabilities; }
  async open(job, opener, year) {
    if (!this.capabilities?.community || !job) return;
    if (this.job !== job) this.selectedSettlement = '';
    this.job = job; const dialog = this.$('community-dialog');
    if (!dialog.open) { this.restoreFocus = rememberDialogFocus(dialog, opener); dialog.showModal(); }
    return this.load(year);
  }
  async load(year) {
    const token = this.requests.begin(); this.requestedYear = year;
    this.$('community-message').textContent = 'Opening the recorded community…'; this.$('community-retry').hidden = true;
    this.$('community-content').hidden = true; this.$('community-year').disabled = true;
    try {
      const data = await this.api(communityURL(this.job, year), { signal: token.signal }); if (!this.requests.current(token)) return;
      const years = this.$('community-year'); years.replaceChildren();
      for (const value of data.years || []) { const option = node('option', yearText(value)); option.value = value; years.append(option); }
      years.disabled = !(data.years || []).length;
      if (Number.isInteger(data.recorded_year)) years.value = data.recorded_year;
      if (!data.available || !data.map?.community?.enabled) { this.$('community-message').textContent = data.message || 'No community records were saved for this world. Its original history remains available.'; return; }
      this.map = data.map; this.community = data.map.community; this.year = data.recorded_year;
      this.places = (this.community.settlements || []).map(place => ({ ...(this.map.settlements || []).find(item => item.id === place.id), ...place }));
      const places = this.$('community-settlement'); places.replaceChildren();
      for (const place of this.places) { const option = node('option', settlementName(place, this.map.names)); option.value = place.id; places.append(option); }
      places.value = selectSettlement(this.places, this.selectedSettlement); places.disabled = !this.places.length;
      this.$('community-content').hidden = false;
      this.$('community-caption').textContent = `Recorded community · year ${number(this.year)}. Beliefs describe what people remembered; source events retain the factual record.`;
      this.$('community-message').textContent = [data.message, year !== undefined && year !== data.recorded_year ? `Requested year ${number(year)}; showing recorded year ${number(data.recorded_year)}.` : 'Only saved years are available. Your working draft is preserved.'].filter(Boolean).join(' ');
      this.settlement(); this.$('community-map-panel').hidden = true;
      try {
        const map = await readMap(this.map, token.signal); if (!this.requests.current(token)) return;
        this.map = map; this.$('community-map-panel').hidden = false;
        this.atlas ||= new WorldMap(this.$('community-map'));
        this.atlas.setData(map, true); this.atlas.resize(); this.atlas.setLayer('terrain'); this.locate();
      } catch (error) { if (this.requests.current(token)) this.$('community-message').textContent += ` The location map could not open. Community records remain available. ${error.message}`; }
    } catch (error) { if (!this.requests.current(token)) return; this.$('community-message').textContent = error.message; this.$('community-retry').hidden = false; }
  }
  source(target, event, label) {
    if (!event) return;
    const button = this.hooks.whyButton?.(this.job, event); if (!button) return;
    button.textContent = label; target.append(button);
  }
  settlement() {
    this.selectedSettlement = this.$('community-settlement').value;
    const place = this.places.find(item => String(item.id) === this.selectedSettlement);
    this.$('community-place-name').textContent = place ? settlementName(place, this.map.names) : 'No community census was recorded';
    this.$('community-place-note').textContent = place ? `${yearText(this.year)}${Number.isFinite(place.population) ? ` · ${peopleCount(place.population)}` : ''}` : '';
    this.factions(place); this.memories(place); this.rituals(place); this.breeding(place); this.site(place); this.locate();
  }
  locate() {
    if (!this.atlas || this.atlas.map !== this.map) return;
    const place = this.places.find(item => String(item.id) === this.selectedSettlement);
    this.atlas.selected = place && Number.isFinite(place.x) && Number.isFinite(place.y)
      ? Math.min(this.map.height - 1, Math.max(0, Math.floor(place.y / this.map.world_height * this.map.height))) * this.map.width + Math.min(this.map.width - 1, Math.max(0, Math.floor(place.x / this.map.world_width * this.map.width))) : null;
    this.atlas.draw();
  }
  factions(place) {
    const factions = featureRecords(this.community, place?.economy, 'factions');
    this.$('community-factions').hidden = this.community.features?.factions !== true;
    const list = this.$('community-faction-list'); list.replaceChildren();
    for (const faction of factions || []) { const item = node('li'); item.append(node('h4', faction.label || 'Recorded affiliation')); const facts = node('dl', undefined, 'region-facts'); appendFacts(facts, factionFacts(faction)); item.append(facts); list.append(item); }
    const decision = place?.economy?.faction_decision;
    this.$('community-faction-note').textContent = !factions ? 'No faction census was recorded.' : !factions.length ? 'No adult affiliations were recorded.' : 'Affiliations describe civic interests among living adults, not occupations.';
    const target = this.$('community-faction-decision'); target.replaceChildren();
    if (decision && decision.year <= this.year) {
      target.append(node('p', `${yearText(decision.year)} · ${decision.winner_label || String(decision.winner || 'No winning response recorded').replaceAll('_', ' ')}${Number.isInteger(decision.eligible) ? ` · ${number(decision.eligible)} eligible adults` : ''}`, 'help'));
      const details = node('details', undefined, 'community-disclosure'); details.append(node('summary', 'Recorded proposals'));
      for (const proposal of decision.proposals || []) details.append(node('p', `${proposal.label || String(proposal.id).replaceAll('_', ' ')} · ${proposal.feasible ? 'feasible' : 'not feasible'}${Number.isFinite(proposal.support) ? ` · ${number(proposal.support)} adult ballots` : ''}${Number.isFinite(proposal.weighted_score) ? ` · recorded score ${number(proposal.weighted_score)}` : ''}`, 'help'));
      target.append(details); this.source(target, decision.event, 'Inspect this decision');
    }
  }
  memories(place) {
    const records = featureRecords(this.community, place, 'memories'); this.$('community-memories').hidden = this.community.features?.memories !== true;
    const list = this.$('community-memory-list'); list.replaceChildren();
    const accounts = new Map();
    for (const memory of records || []) for (const account of accountsFor(this.community, memory, this.year)) accounts.set(account.id, account);
    for (const memory of accounts.values()) {
      const evidence = memoryEvidence(memory, this.year); if (!evidence) continue;
      const item = node('article', undefined, 'memory-account'); item.dataset.accountId = memory.id;
      item.append(node('p', evidence.attribution, 'eyebrow'), node('p', memory.holder === place.id ? 'This community’s attributed belief' : 'Another community’s account of the same event', 'memory-kind'), node('blockquote', evidence.claim));
      const fact = node('div', undefined, 'memory-fact'); fact.append(node('strong', 'Factual source'), node('p', evidence.fact?.text || 'The exact source event is unavailable in this saved history.'));
      this.source(fact, evidence.fact, 'Inspect factual source'); item.append(fact);
      this.source(item, evidence.account, 'Inspect account record'); list.append(item);
    }
    this.$('community-memory-note').textContent = list.children.length ? 'Accounts of the same recorded source are shown together, including other communities’ versions. Their attribution does not establish a claim as fact.' : records === null ? 'No memory records were saved.' : 'No remembered accounts were recorded by this year.';
  }
  rituals(place) {
    const rituals = featureRecords(this.community, place, 'rituals'); this.$('community-rituals').hidden = this.community.features?.rituals !== true;
    const list = this.$('community-ritual-list'); list.replaceChildren();
    for (const ritual of rituals || []) {
      if (ritual.since > this.year) continue;
      const item = node('li'); item.append(node('strong', ritual.label || 'Recorded observance'), node('p', [`Established ${yearText(ritual.since).toLowerCase()}`, Number.isInteger(ritual.interval) ? `every ${number(ritual.interval)} years` : '', Number.isInteger(ritual.last_held) && ritual.last_held <= this.year ? `last held in year ${number(ritual.last_held)}` : 'No occurrence recorded'].filter(Boolean).join(' · '), 'help')); list.append(item);
    }
    const festival = place?.last_festival, last = this.$('community-last-festival'); last.replaceChildren();
    if (festival && festival.year <= this.year) {
      last.append(node('h4', festival.label || 'Last recorded festival'), node('p', yearText(festival.year), 'help'));
      const facts = node('dl', undefined, 'region-facts');
      appendFacts(facts, [['food_spent', 'Food spent', 'person_years'], ['wealth_spent', 'Wealth spent', 'wealth units']].filter(([key]) => Number.isFinite(festival[key])).map(([key, label, unit]) => [label, formatEcology(festival[key], unit)]));
      if (Array.isArray(festival.attendees)) appendFacts(facts, [['Recorded participants', peopleCount(festival.attendees.length)]]);
      last.append(facts); this.source(last, festival.event, 'Inspect festival record');
    }
    this.$('community-ritual-note').textContent = rituals === null ? 'No ritual records were saved.' : 'A recurrence rule is a tradition; only a recorded occurrence shows that a festival took place.';
  }
  breeding(place) {
    const breeding = this.community.features?.breeding === true ? place?.economy?.breeding : null;
    this.$('community-breeding').hidden = this.community.features?.breeding !== true;
    const list = this.$('community-breeding-list'); list.replaceChildren();
    this.$('community-breeding-note').textContent = breeding ? 'Selection changes inherited crop and herd characteristics. Values are bounded indices and selection generations, not animal counts.' : 'No breeding traditions were recorded for this community.';
    if (!breeding) return;
    const costs = node('dl', undefined, 'region-facts'); appendFacts(costs, breedingFacts(breeding)); list.append(costs);
    this.source(list, breeding.selection_event, 'Inspect selection record');
    for (const line of [...(breeding.crops || []), ...(breeding.herd ? [{ ...breeding.herd, label: breeding.herd.label || 'Herd tradition' }] : [])]) {
      const item = node('div', undefined, 'community-lineage'); item.append(node('strong', line.label || 'Recorded crop tradition'));
      item.append(node('p', `Origin: ${settlementName({ id: line.origin, name: line.origin_name }, this.map.names)}`, 'help'));
      const facts = node('dl', undefined, 'region-facts');
      appendFacts(facts, [['thermal_shift', 'Thermal shift'], ['dry_tolerance', 'Dry tolerance'], ['hardiness', 'Hardiness'], ['generation', 'Selection generations']].filter(([key]) => Number.isFinite(line[key])).map(([key, label]) => [label, key === 'generation' ? number(line[key]) : formatEcology(line[key], 'index')])); item.append(facts); list.append(item);
    }
  }
  site(place) {
    const site = settlementSite(this.community, place); this.$('community-site').hidden = this.community.features?.resettlement !== true;
    const target = this.$('community-site-record'); target.replaceChildren();
    if (!site) { target.append(node('p', 'No site history was recorded for this community.', 'help')); return; }
    target.append(node('p', site.current_settlement === place.id ? 'This community occupies the site in this recorded year.' : 'This community is a former occupant of the site.', 'help'));
    const names = this.map.names || {};
    if (site.current_settlement !== null && site.current_settlement !== undefined) target.append(node('p', `Current community: ${settlementName({ id: site.current_settlement, name: site.current_settlement_name }, names)}`));
    if (site.former_settlement !== null && site.former_settlement !== undefined) target.append(node('p', `Former community: ${settlementName({ id: site.former_settlement, name: site.former_settlement_name }, names)}`));
    if (Number.isInteger(site.abandoned_year)) target.append(node('p', `Abandoned in year ${number(site.abandoned_year)}.`, 'help'));
    else if (Number.isInteger(site.observed_abandoned_at)) target.append(node('p', `Observed abandoned in year ${number(site.observed_abandoned_at)}; the departure year was not recorded.`, 'help'));
    if ((site.occupants || []).length > 1) target.append(node('p', 'A return creates a new community at the same site. The former community keeps its own history.', 'help'));
    this.source(target, site.abandonment_event, 'Inspect abandonment record');
    this.source(target, site.return_event, 'Inspect return record');
  }
}
