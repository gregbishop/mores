import { WorldMap } from './world-map.js';
import { settlementName } from './place-names.js';
import { memoryEvidence } from './community-ui.js';
import { LatestRequest, formatEcology, readMap, rememberDialogFocus } from './ecology-ui.js';
export { LatestRequest } from './ecology-ui.js';

const node = (tag, text, className) => { const item = document.createElement(tag); if (text !== undefined) item.textContent = text; if (className) item.className = className; return item; };

export function eventReference(event = {}) {
  const refs = [event.event_id, event.citation?.event_id];
  if (typeof event.id === 'string' && /^event:\d+$/.test(event.id)) refs.push(Number(event.id.slice(6)));
  const supplied = refs.filter(value => value !== undefined && value !== null);
  if (!supplied.length || supplied.some(value => !Number.isSafeInteger(value) || value < 0)) return null;
  if (supplied.some(value => value !== supplied[0])) throw new Error('Recorded event references conflict.');
  return supplied[0];
}

export function whyURL(job, event) {
  const id = eventReference(event);
  if (!job || id === null) throw new Error('This entry has no exact recorded event reference.');
  return `/api/workshop/jobs/${encodeURIComponent(job)}/events/${id}/why`;
}

export function contributionText(value) {
  const kind = String(value.kind || '');
  if (/provenance|cultural/.test(kind)) return `Cultural provenance${Number.isFinite(value.weight) ? ` · recorded weight ${value.weight}` : ''}. This describes transmission history, not a measured causal effect.`;
  if (/measured|ecological|mechanism|recorded_driver/.test(kind)) return `Recorded driver${Number.isFinite(value.value) ? ` · ${formatEcology(value.value, value.unit)}` : ''}.`;
  return 'Recorded trigger category; not a measured causal effect or percentage.';
}

export function recordedLinks(data) {
  return (data.links || []).filter(link => {
    try { return Boolean(link.relationship && link.event?.citation && eventReference(link.event) !== null); }
    catch { return false; }
  });
}

export function recordedReferences(data) {
  const allowed = new Set(['interprets', 'transmitted_from', 'commemorates', 'site_history']);
  return (data.references || []).filter(reference => {
    try { return allowed.has(reference.relationship) && reference.event?.citation && eventReference(reference.event) !== null; }
    catch { return false; }
  });
}

export function placeText(place, year) {
  const number = value => new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(value);
  return [settlementName(place),
    Number.isFinite(place.x) && Number.isFinite(place.y) ? `World coordinates ${number(place.x)}, ${number(place.y)}` : '',
    Number.isFinite(place.population) ? `${number(place.population)} people at year ${place.year ?? year}` : 'No population census'].filter(Boolean).join(' · ');
}

export function explanationSummary(data) {
  const summary = typeof data.summary === 'string' ? data.summary.trim() : '';
  return summary === String(data.event?.text || '').trim() ? '' : summary;
}

export class WhyUI {
  constructor(api) {
    this.api = api; this.requests = new LatestRequest(); this.$ = id => document.getElementById(id);
    this.$('why-dialog').addEventListener('close', () => { this.requests.cancel(); this.restoreFocus?.(); });
    this.$('why-retry').addEventListener('click', () => this.open(this.job, this.event));
    this.$('why-fit').addEventListener('click', () => this.atlas?.reset());
  }
  configure(capabilities) { this.capabilities = capabilities; }
  button(job, event) {
    if (!this.capabilities?.explanations || !job || eventReference(event) === null) return null;
    const button = node('button', 'Why it happened', 'text-button why-event'); button.type = 'button'; button.dataset.eventId = eventReference(event); button.dataset.jobId = job;
    button.addEventListener('click', () => this.open(job, event, button)); return button;
  }
  async open(job, event, opener) {
    if (!this.capabilities?.explanations) return;
    const dialog = this.$('why-dialog');
    if (!dialog.open) { this.restoreFocus = rememberDialogFocus(dialog, opener); dialog.showModal(); }
    const token = this.requests.begin(); this.job = job; this.event = event;
    this.$('why-message').textContent = 'Opening the recorded evidence…'; this.$('why-content').hidden = true; this.$('why-retry').hidden = true; this.$('why-map-panel').hidden = true;
    try {
      const data = await this.api(whyURL(job, event), { signal: token.signal }); if (!this.requests.current(token)) return;
      if (eventReference(data.event) !== eventReference(event)) throw new Error('The explanation returned a different event reference.');
      if (event.citation?.run_id !== undefined && data.event.citation?.run_id !== event.citation.run_id) throw new Error('The explanation returned a different history reference.');
      this.render(data); this.$('why-content').hidden = false; this.$('why-content').scrollTop = 0; this.$('why-message').textContent = '';
      if (data.map && data.places?.length) {
        try {
          const map = await readMap(data.map, token.signal); if (!this.requests.current(token)) return;
          this.$('why-map-panel').hidden = false;
          this.atlas ||= new WorldMap(this.$('why-map'));
          const places = data.places.filter(place => Number.isFinite(place.x) && Number.isFinite(place.y));
          this.atlas.setData({ ...map, settlements: places.map(place => ({ ...place, name: settlementName(place), population: place.population ?? 1 })) }, true);
          this.atlas.resize();
          this.$('why-map-caption').textContent = `Places named in the recorded event · year ${data.event.year}. Terrain provides location; the evidence above describes the mechanism.`;
        } catch (error) { if (this.requests.current(token)) this.$('why-message').textContent = `The location map could not be opened. Recorded places remain listed. ${error.message}`; }
      }
    } catch (error) { if (!this.requests.current(token)) return; this.$('why-message').textContent = error.message; this.$('why-retry').hidden = false; }
  }
  render(data) {
    const event = data.event;
    this.$('why-event').textContent = event.text || 'Recorded event';
    this.$('why-citation').textContent = `Year ${event.year} · ${String(event.type).replaceAll('_', ' ')} · Run ${event.citation?.run_id ?? 'unavailable'} · Event ${eventReference(event)}`;
    this.$('why-summary').textContent = explanationSummary(data); this.$('why-summary').hidden = !explanationSummary(data);
    this.$('why-circumstance').textContent = data.circumstance?.label ? `Recorded circumstance: ${data.circumstance.label}` : '';
    const contributions = this.$('why-contributions'); contributions.replaceChildren();
    for (const value of data.contributions || []) {
      const item = node('li'); item.append(node('strong', value.label || 'Recorded contribution'), node('p', contributionText(value), 'help'));
      if (value.explanation) item.append(node('p', value.explanation)); contributions.append(item);
    }
    if (!contributions.children.length) contributions.append(node('li', 'No contribution weights or measured drivers were recorded for this event.', 'help'));
    const mechanisms = this.$('why-mechanisms'); mechanisms.replaceChildren();
    for (const value of data.mechanisms || []) {
      const item = node('li'); item.append(node('strong', value.label || 'Recorded mechanism'), node('p', value.description || ''));
      const facts = []; if (Number.isFinite(value.before)) facts.push(`Before: ${formatEcology(value.before, value.unit)}`); if (Number.isFinite(value.after)) facts.push(`After: ${formatEcology(value.after, value.unit)}`);
      if (facts.length) item.append(node('p', facts.join(' · '), 'help')); mechanisms.append(item);
    }
    if (!mechanisms.children.length) mechanisms.append(node('li', 'No before-and-after mechanism measurements were recorded.', 'help'));
    const links = this.$('why-links'); links.replaceChildren();
    for (const link of recordedLinks(data)) {
      const item = node('li'); item.append(node('strong', link.label || String(link.relationship).replaceAll('_', ' ')), node('p', link.event.text || 'Recorded source event'));
      item.append(node('span', `${String(link.relationship).replaceAll('_', ' ')} · Year ${link.event.year} · Run ${link.event.citation.run_id} · Event ${eventReference(link.event)}`, 'history-citation'));
      const button = this.button(this.job, link.event); if (button) item.append(button); links.append(item);
    }
    if (!links.children.length) links.append(node('li', 'No explicit event links were recorded. Events close in time are not evidence of causation.', 'help'));
    const references = this.$('why-references'); references.replaceChildren();
    for (const reference of recordedReferences(data)) {
      const item = node('li'); item.append(node('strong', reference.label || reference.relationship.replaceAll('_', ' ')), node('p', reference.event.text || 'Recorded source'));
      item.append(node('span', `${reference.relationship.replaceAll('_', ' ')} · Year ${reference.event.year} · Run ${reference.event.citation.run_id} · Event ${eventReference(reference.event)}`, 'history-citation'));
      const button = this.button(this.job, reference.event); if (button) item.append(button); references.append(item);
    }
    this.$('why-references-section').hidden = !references.children.length;
    const accounts = this.$('why-accounts'); accounts.replaceChildren();
    for (const account of data.accounts || []) {
      const evidence = memoryEvidence(account, event.year); if (!evidence) continue;
      const item = node('article', undefined, 'memory-account'); item.append(node('p', evidence.attribution, 'eyebrow'), node('p', 'Attributed belief', 'memory-kind'), node('blockquote', evidence.claim));
      const fact = node('div', undefined, 'memory-fact'); fact.append(node('strong', 'Factual source'), node('p', evidence.fact?.text || 'The exact factual source is unavailable in this saved history.'));
      if (evidence.fact) { const button = this.button(this.job, evidence.fact); if (button) { button.textContent = 'Inspect factual source'; fact.append(button); } }
      item.append(fact); accounts.append(item);
    }
    this.$('why-accounts-section').hidden = !accounts.children.length;
    const people = this.$('why-people'); people.replaceChildren();
    for (const person of data.people || []) people.append(node('li', [person.label || `Person ${person.id}`, person.role, person.settlement !== undefined && person.settlement !== null ? settlementName({ id: person.settlement, name: person.settlement_name }) : ''].filter(Boolean).join(' · ')));
    if (!people.children.length) people.append(node('li', 'No individual people were recorded for this event.', 'help'));
    const places = this.$('why-places'); places.replaceChildren();
    for (const place of data.places || []) places.append(node('li', placeText(place, event.year)));
    if (!places.children.length) places.append(node('li', 'No mapped places were recorded for this event.', 'help'));
    const notes = this.$('why-notes'); notes.replaceChildren(); for (const note of data.evidence_notes || []) notes.append(node('li', note));
  }
}
