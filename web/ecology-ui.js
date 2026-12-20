import { WorldMap, ECOLOGY_LAYERS, availableLayer, decodeGeography, layerAt, legendFor, speciesFor, speciesLayers } from './world-map.js';
import { settlementName } from './place-names.js';

const node = (tag, text, className) => { const item = document.createElement(tag); if (text !== undefined) item.textContent = text; if (className) item.className = className; return item; };
const number = value => new Intl.NumberFormat(undefined, value !== 0 && Math.abs(value) < .01 ? { maximumSignificantDigits: 3 } : { maximumFractionDigits: 2 }).format(value);

export class LatestRequest {
  constructor() { this.revision = 0; }
  begin() { this.controller?.abort(); this.controller = new AbortController(); return { revision: ++this.revision, signal: this.controller.signal }; }
  current(token) { return token.revision === this.revision && !token.signal.aborted; }
  cancel() { this.controller?.abort(); ++this.revision; }
}

export function ecologyURL(job, year) {
  if (!job) throw new Error('Choose a saved run.');
  if (year !== undefined && (!Number.isInteger(year) || year < 0)) throw new Error('Choose a recorded whole year.');
  return `/api/workshop/jobs/${encodeURIComponent(job)}/ecology${year === undefined ? '' : `?year=${year}`}`;
}

export function ecologyLabel(ecology, recorded = ecology?.source === 'recorded') {
  if (!ecology?.enabled) return 'No living landscape recorded';
  return `${recorded ? 'Recorded landscape' : 'Starting landscape'} · year ${number(ecology.year ?? 0)}`;
}

export function formatEcology(value, unit = 'index') {
  if (!Number.isFinite(value)) return 'Not recorded';
  if (['cover_fraction', 'fraction', 'land_cover_fraction'].includes(unit) || /cover fraction/.test(unit)) return `${number(value * 100)}% cover`;
  if (['person_years', 'person-years', 'food_person_years'].includes(unit)) return `${number(value)} person-years of food`;
  if (['abundance_index', 'abundance index'].includes(unit)) return `${number(value)} abundance index`;
  if (['world_square_units', 'world_area', 'world square units'].includes(unit)) return `${number(value)} world square units`;
  if (unit === 'livestock_biomass') return `${number(value)} livestock biomass units`;
  if (unit === 'share') return `${number(value * 100)}%`;
  if (unit === 'ratio') return `${number(value)}×`;
  return `${number(value)} ${String(unit).replaceAll('_', ' ')}`;
}

const SETTLEMENT_METRICS = [
  ['food_reserves', 'Food reserves', 'person_years'], ['food_support', 'Food support / annual need', 'ratio'],
  ['food_population', 'Annual food need at year start', 'person_years'], ['standing_crop_food', 'Food in growing crops', 'person_years'],
  ['harvest', 'Crop harvest', 'person_years'], ['harvest_adequacy', 'Harvest / normal potential', 'ratio'],
  ['food_produced', 'Total food produced', 'person_years'], ['food_consumed', 'Food consumed', 'person_years'],
  ['food_unmet', 'Unmet food need', 'person_years'], ['food_spoiled', 'Spoiled food', 'person_years'],
  ['crop_area', 'Cultivated area', 'world_square_units'], ['pasture_area', 'Pasture area', 'world_square_units'],
  ['livestock', 'Livestock', 'livestock_biomass'], ['livestock_food', 'Livestock food yield', 'person_years'],
  ['foraging', 'Foraging', 'person_years'], ['hunting', 'Hunting', 'person_years'], ['fishing', 'Fishing', 'person_years'],
  ['woodland', 'Local woodland', 'cover_fraction'], ['wildlife', 'Local wildlife', 'abundance_index'],
  ['pollinators', 'Local pollinators', 'abundance_index'], ['soil_fertility', 'Soil fertility', 'index'],
  ['orchard_maturity', 'Orchard maturity', 'index'], ['wood_harvest', 'Wood harvested', 'world_square_units'],
];

export function settlementFacts(settlement = {}) {
  const facts = SETTLEMENT_METRICS.filter(([key]) => Number.isFinite(settlement[key])).map(([key, label, unit]) => [label, formatEcology(settlement[key], unit)]);
  for (const [key, label] of [['cereals', 'Cereals'], ['roots', 'Root crops'], ['legumes', 'Legumes'], ['orchards', 'Orchards']]) {
    if (Number.isFinite(settlement.crops?.[key])) facts.push([label, formatEcology(settlement.crops[key], 'world_square_units')]);
  }
  for (const season of settlement.seasonal_harvest || []) if (Number.isFinite(season.food)) facts.push([`${season.name} harvest`, formatEcology(season.food, 'person_years')]);
  return facts;
}

const FOOD_EXCHANGE_METRICS = [
  ['food_imports', 'Food imported', 'person_years'], ['food_exports', 'Food exported', 'person_years'],
  ['transport_loss', 'Food lost in transport', 'person_years'], ['trade_spent', 'Wealth spent on food', 'wealth units'],
  ['trade_earned', 'Wealth earned from food', 'wealth units'], ['food_requirement', 'Planned consumption after rationing', 'person_years'],
  ['rationed_food', 'Food conserved by rationing', 'person_years'], ['policy_cost', 'Response cost', 'wealth units'],
  ['irrigation_water', 'Irrigation water', 'freshwater availability × world square units'],
  ['crop_conversion_loss', 'Food lost changing crops', 'person_years'],
];

export function foodExchangeFacts(place = {}, ecology = {}) {
  if (!ecology.society?.enabled) return [];
  return FOOD_EXCHANGE_METRICS.filter(([key]) => Number.isFinite(place[key])).map(([key, label, unit]) => [label, formatEcology(place[key], unit)]);
}

export function recordedResponse(place = {}, ecology = {}) {
  return ecology.society?.enabled && place.policy && typeof place.policy === 'object' ? place.policy : null;
}

export function recordedTrades(place = {}, ecology = {}) {
  if (!ecology.society?.enabled) return [];
  return (place.trade || []).filter(trade => ['import', 'export'].includes(trade.direction) && trade.other !== undefined && Number.isFinite(trade.food));
}

export function tradePayment(trade = {}) {
  if (!['import', 'export'].includes(trade.direction) || !Number.isFinite(trade.food) || !Number.isFinite(trade.price)) return undefined;
  if (trade.direction === 'import' && !Number.isFinite(trade.transport_loss)) return undefined;
  const dispatched = trade.food + (trade.direction === 'import' ? trade.transport_loss : 0);
  const payment = dispatched * trade.price;
  return Number.isFinite(payment) ? payment : undefined;
}

export function recordedTradeStatus(place = {}, ecology = {}) {
  return ecology.society?.enabled && typeof place.trade_status === 'string' ? place.trade_status : '';
}

export function settlementHabitatNote(place = {}, ecology = {}) {
  return place.population === 0 && !ecology.society?.enabled && !ecology.biodiversity?.enabled
    ? 'Habitat readings were retained from its last occupied year; their measurement year was not recorded.' : '';
}

export function policyFacts(policy = {}) {
  const facts = [['irrigation', 'Irrigation'], ['rationing', 'Rationing'], ['protection', 'Habitat protection'], ['labor_penalty', 'Labor penalty']]
    .filter(([key]) => Number.isFinite(policy[key])).map(([key, label]) => [label, formatEcology(policy[key], 'share')]);
  for (const [index, label] of ['Cereals', 'Root crops', 'Legumes', 'Orchards'].entries()) if (Number.isFinite(policy.crop_mix?.[index])) facts.push([`${label} allocation`, formatEcology(policy.crop_mix[index], 'share')]);
  return facts;
}

export function biodiversityFacts(place = {}, ecology = {}) {
  if (!ecology.biodiversity?.enabled) return [];
  const facts = [['pests', 'Crop pest burden'], ['crop_disease', 'Crop disease burden']]
    .filter(([key]) => Number.isFinite(place.biodiversity?.[key])).map(([key, label]) => [label, formatEcology(place.biodiversity[key], 'share')]);
  for (const [key, label] of [['pest_loss', 'Food lost to pests'], ['disease_loss', 'Food lost to crop disease'], ['crop_loss', 'Total crop food lost']]) if (Number.isFinite(place[key])) facts.push([label, formatEcology(place[key], 'person_years')]);
  return facts;
}

export function appendFacts(target, facts) {
  for (const [label, value] of facts) { const item = node('div'); item.append(node('dt', label), node('dd', value)); target.append(item); }
}

export function regionalEcologyFacts(map, index, selectedLayer) {
  if (!map.ecology?.enabled) return [];
  const species = speciesFor(map, selectedLayer);
  return [...Object.entries(ECOLOGY_LAYERS), ...(species ? [[selectedLayer, species.label]] : [])].flatMap(([layer, label]) => {
    const value = layerAt(map, layer, index);
    return Number.isFinite(value) ? [[label, formatEcology(value, speciesFor(map, layer)?.unit || map.ecology.units?.[layer])]] : [];
  });
}

// Dialog maps own their state; inspecting history must never rewrite a draft.
const geographyCache = new Map();
export async function readMap(map, signal) {
  if (!map.geography_url) return map;
  const url = new URL(map.geography_url, location.href);
  if (url.origin !== location.origin || !['http:', 'https:'].includes(url.protocol) || url.username || url.password) throw new Error('Map geography must stay within the local application.');
  const sha = map.geography_sha256 || map.source?.sha256;
  const key = sha ? `${sha}:${map.width}:${map.height}` : null;
  if (key && geographyCache.has(key)) return { ...map, layers: geographyCache.get(key) };
  const response = await fetch(url, { signal });
  if (!response.ok) throw new Error(`Geography could not be opened (${response.status}).`);
  const buffer = await response.arrayBuffer();
  if (map.geography_byte_length !== undefined && buffer.byteLength !== map.geography_byte_length) throw new Error('The geography download was incomplete.');
  const layers = decodeGeography(map, buffer);
  if (key) { geographyCache.set(key, layers); while (geographyCache.size > 2) geographyCache.delete(geographyCache.keys().next().value); }
  return { ...map, layers };
}

export function rememberDialogFocus(dialog, opener) {
  const target = opener || document.activeElement;
  const ancestors = []; for (let parent = target?.parentElement; parent; parent = parent.parentElement) ancestors.push([parent, parent.scrollTop, parent.scrollLeft]);
  return () => { if (!target?.isConnected) return; target.focus({ preventScroll: true }); for (const [parent, top, left] of ancestors) { parent.scrollTop = top; parent.scrollLeft = left; } };
}

export class EcologyUI {
  constructor(api) {
    this.api = api; this.requests = new LatestRequest(); this.$ = id => document.getElementById(id);
    this.$('ecology-dialog').addEventListener('close', () => { this.requests.cancel(); this.restoreFocus?.(); });
    this.$('ecology-year').addEventListener('change', () => this.load(Number(this.$('ecology-year').value)));
    this.$('ecology-layer').addEventListener('change', () => this.layer());
    this.$('ecology-settlement').addEventListener('change', () => this.settlement());
    this.$('ecology-fit').addEventListener('click', () => this.atlas?.reset());
    this.$('ecology-retry').addEventListener('click', () => this.load(this.requestedYear));
  }
  configure(capabilities) { this.capabilities = capabilities; }
  async open(job, opener, year) {
    if (!this.capabilities?.ecology || !job) return;
    this.job = job; const dialog = this.$('ecology-dialog');
    if (!dialog.open) { this.restoreFocus = rememberDialogFocus(dialog, opener); dialog.showModal(); }
    return this.load(year);
  }
  async load(year) {
    const token = this.requests.begin(); this.requestedYear = year;
    this.$('ecology-message').textContent = 'Opening the recorded landscape…'; this.$('ecology-retry').hidden = true;
    this.$('ecology-content').hidden = true; this.$('ecology-year').disabled = true;
    try {
      const data = await this.api(ecologyURL(this.job, year), { signal: token.signal }); if (!this.requests.current(token)) return;
      this.$('ecology-year').replaceChildren();
      for (const value of data.years || []) { const option = node('option', `Year ${number(value)}`); option.value = value; this.$('ecology-year').append(option); }
      this.$('ecology-year').disabled = !(data.years || []).length;
      if (data.recorded_year !== null && data.recorded_year !== undefined) this.$('ecology-year').value = data.recorded_year;
      if (!data.available || !data.map?.ecology?.enabled) { this.$('ecology-message').textContent = data.message || 'This run has no recorded living landscape. Earlier worlds keep their original behavior.'; return; }
      const map = await readMap(data.map, token.signal); if (!this.requests.current(token)) return;
      this.map = map; this.$('ecology-content').hidden = false;
      this.$('ecology-caption').textContent = `${ecologyLabel(map.ecology, true)} · ${map.ecology.width} × ${map.ecology.height} ecological samples · ${map.width} × ${map.height} geography cells`;
      this.$('ecology-message').textContent = [data.message, year !== undefined && year !== data.recorded_year ? `Requested year ${number(year)}; showing recorded year ${number(data.recorded_year)}.` : 'Only saved years are available. This view preserves your working draft.'].filter(Boolean).join(' ');
      const select = this.$('ecology-layer'), previous = select.value || 'trees'; select.replaceChildren();
      for (const [key, label] of [['terrain', 'Terrain'], ...Object.entries(ECOLOGY_LAYERS)]) if (availableLayer(map, key) === key) { const option = node('option', label); option.value = key; select.append(option); }
      const species = speciesLayers(map);
      if (species.length) { const group = node('optgroup'); group.label = 'Regional species'; for (const item of species) { const option = node('option', item.label); option.value = item.value; group.append(option); } select.append(group); }
      select.value = availableLayer(map, previous);
      this.atlas ||= new WorldMap(this.$('ecology-map'), { onSelect: index => this.region(index) });
      this.atlas.setData(map, true); this.atlas.resize(); this.layer();
      this.settlements = (map.ecology.settlements || []).map(item => ({ ...(map.settlements || []).find(place => place.id === item.id), ...item }));
      const places = this.$('ecology-settlement'); places.replaceChildren();
      for (const item of this.settlements) { const option = node('option', `${settlementName(item, map.names)} · ${number(item.population ?? 0)} people`); option.value = item.id; places.append(option); }
      places.disabled = !this.settlements.length; this.settlement(); this.region(null);
    } catch (error) { if (!this.requests.current(token)) return; this.$('ecology-message').textContent = error.message; this.$('ecology-retry').hidden = false; }
  }
  layer() {
    if (!this.map) return;
    const layer = this.$('ecology-layer').value; this.atlas.setLayer(layer); const legend = legendFor(this.map, layer);
    this.$('ecology-legend').textContent = `${legend.title} · ${legend.low} — ${legend.high}`;
    this.$('ecology-scale').style.background = `linear-gradient(to right, ${legend.colors.join(',')})`;
    const species = speciesFor(this.map, layer); this.$('ecology-species-description').hidden = !species;
    this.$('ecology-species-description').textContent = species ? [species.label, species.description, `Recorded unit: ${species.unit}.`].filter(Boolean).join(' · ') : '';
    this.region(this.inspectedCell ?? null);
  }
  region(index) {
    this.inspectedCell = index;
    const facts = this.$('ecology-region-facts'); facts.replaceChildren();
    this.$('ecology-region-title').textContent = index === null ? 'Inspect the landscape' : `Cell ${index % this.map.width + 1}, ${Math.floor(index / this.map.width) + 1}`;
    if (index !== null) appendFacts(facts, regionalEcologyFacts(this.map, index, this.$('ecology-layer').value));
  }
  settlement() {
    const place = this.settlements?.find(item => String(item.id) === this.$('ecology-settlement').value);
    this.$('ecology-settlement-facts').replaceChildren(); appendFacts(this.$('ecology-settlement-facts'), settlementFacts(place));
    this.$('ecology-settlement-note').textContent = place ? `Year ${number(place.year ?? this.map.ecology.year)} · Annual food need uses the year-start population; the census may differ. Food quantities are person-years, livestock is aggregated biomass, and crop areas are world square units. Season names use a shared northern calendar; southern harvests have a half-year offset.` : 'No settlement ecology was recorded for this year.';
    const habitatNote = settlementHabitatNote(place, this.map.ecology); if (habitatNote) this.$('ecology-settlement-note').textContent += ` ${habitatNote}`;
    this.response(place); this.exchange(place); this.biodiversity(place);
  }
  response(place) {
    const policy = recordedResponse(place, this.map.ecology); this.$('ecology-response').hidden = !this.map.ecology.society?.enabled;
    this.$('ecology-response-label').textContent = policy?.label || 'No response decision was recorded.';
    this.$('ecology-response-reason').textContent = policy?.reason || '';
    this.$('ecology-response-year').textContent = policy ? [Number.isFinite(policy.since) ? `Recorded since year ${number(policy.since)}` : '', Number.isFinite(policy.shortage_years) ? `${number(policy.shortage_years)} recorded shortage years` : ''].filter(Boolean).join(' · ') : '';
    this.$('ecology-policy-facts').replaceChildren(); if (policy) appendFacts(this.$('ecology-policy-facts'), policyFacts(policy));
  }
  exchange(place) {
    this.$('ecology-exchange').hidden = !this.map.ecology.society?.enabled;
    this.$('ecology-exchange-facts').replaceChildren(); appendFacts(this.$('ecology-exchange-facts'), foodExchangeFacts(place, this.map.ecology));
    const list = this.$('ecology-trade-rows'); list.replaceChildren(); const trades = recordedTrades(place, this.map.ecology);
    this.$('ecology-trade-note').textContent = [recordedTradeStatus(place, this.map.ecology), trades.length ? `${number(trades.length)} recorded food transfers in this year. Imports show food received; exports show food sent. Transport losses are listed separately. Payments calculated from recorded price and food dispatched.` : 'No food transfers were recorded for this settlement in this year.'].filter(Boolean).join(' ');
    this.$('ecology-trade-table').hidden = !trades.length;
    for (const trade of trades) {
      const partner = this.settlements.find(item => item.id === trade.other); const row = node('tr');
      row.append(node('td', settlementName({ id: trade.other, name: trade.other_name || partner?.name }, this.map.names)), node('td', trade.direction === 'import' ? 'Received' : 'Sent'), node('td', formatEcology(trade.food, 'person_years')), node('td', formatEcology(trade.transport_loss, 'person_years')), node('td', formatEcology(tradePayment(trade), 'wealth units'))); list.append(row);
    }
  }
  biodiversity(place) {
    this.$('ecology-biodiversity').hidden = !this.map.ecology.biodiversity?.enabled;
    this.$('ecology-biodiversity-facts').replaceChildren(); appendFacts(this.$('ecology-biodiversity-facts'), biodiversityFacts(place, this.map.ecology));
    const list = this.$('ecology-local-species'); list.replaceChildren();
    for (const species of place?.biodiversity?.species || []) if (Number.isFinite(species.value)) appendFacts(list, [[species.label, formatEcology(species.value, species.unit)]]);
    this.$('ecology-local-species-note').textContent = list.children.length ? 'Recorded habitat stocks around this settlement. Values partition the plant and animal groups; they are not additional individual organisms.' : 'No local species measurements were recorded for this settlement.';
  }
}
