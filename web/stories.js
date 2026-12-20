import { WhyUI, eventReference, LatestRequest } from './why-ui.js';

const node = (tag, text, className) => {
  const item = document.createElement(tag);
  if (text !== undefined) item.textContent = text;
  if (className) item.className = className;
  return item;
};
const count = value => new Intl.NumberFormat().format(value);

export function readableWorlds(entries = []) {
  return entries.filter(item => item.status === 'complete' && item.report_url && typeof item.id === 'string')
    .sort((a, b) => String(b.created_at || '').localeCompare(String(a.created_at || '')) || a.id.localeCompare(b.id));
}

export function storyURL(world, story) {
  const params = new URLSearchParams({ world });
  if (story) params.set('story', story);
  return `/stories.html?${params}`;
}

export function selectedStory(candidates, id) {
  if (!id) return candidates[0] || null;
  const story = candidates.find(item => item.id === id);
  if (!story) throw new Error('This bookmarked story is no longer available in the saved report. Choose another story below.');
  return story;
}

export function homecomingOutcome(story) {
  const goal = story.homecoming;
  if (!goal) return null;
  const end = [...(story.events || [])].reverse().find(event => event.type === 'homecoming_ended' && event.detail?.goal_id === goal.id);
  if (!end) return { label: goal.status === 'active' ? 'Still unresolved' : 'Outcome not recorded here', status: goal.status === 'active' ? 'active' : 'unknown', facts: [] };
  const labels = { returned: 'Return recorded', settled: 'Settled elsewhere', ended: 'Goal ended' };
  const status = end.detail.status;
  const facts = [];
  for (const [key, label] of [['returned', 'Returned home'], ['settled', 'Settled elsewhere'], ['lost', 'Died before resolving the goal']]) {
    const people = end.detail[key];
    if (Array.isArray(people) && people.every(id => Number.isSafeInteger(id) && id >= 0) && new Set(people).size === people.length) facts.push([label, people.length]);
  }
  return { label: labels[status] || 'Outcome not recorded here', status: labels[status] ? status : 'unknown', year: end.year, facts };
}

export function validateReport(report, world) {
  if (!world.job_id || report.workshop_job_id !== world.job_id) throw new Error('The report belongs to a different saved world.');
  if (!Number.isSafeInteger(report.run_id) || !Array.isArray(report.candidates)) throw new Error('The saved story report is incomplete.');
  const ids = new Set();
  for (const story of report.candidates) {
    if (typeof story.id !== 'string' || !story.id || ids.has(story.id) || !Array.isArray(story.events)) throw new Error('The saved story identities are incomplete.');
    ids.add(story.id);
    for (const event of story.events) {
      if (eventReference(event) === null || event.citation?.run_id !== report.run_id) throw new Error('A story event has a different or missing history reference.');
      if (!Number.isSafeInteger(event.year) || event.year < 0) throw new Error('A story event has no recorded year.');
    }
  }
  return report;
}

export function matchingStories(candidates, query = '', outcome = '') {
  const needle = query.trim().toLocaleLowerCase();
  return candidates.filter(story => (!outcome || homecomingOutcome(story)?.status === outcome) &&
    [story.title, story.summary, story.homecoming?.home_name, ...(story.events || []).map(event => event.text)]
      .join(' ').toLocaleLowerCase().includes(needle));
}

export function householdTradeoff(event) {
  const data = event.detail?.tradeoff;
  if (data?.model !== 'competing-goals-v1') return null;
  if (!Array.isArray(data.options) || data.options.length !== 2 || !Array.isArray(data.costs)) throw new Error('This household comparison is incomplete.');
  const selected = data.chosen === 'return' ? 'return' : 'stay';
  return {
    unresolved: data.chosen === 'wait' && !data.options.find(option => option.action === 'stay')?.feasible
      ? 'Neither place offers a safe choice in this comparison. Further refuge may follow.' : null,
    options: data.options.map(option => {
      if (!['return', 'stay'].includes(option.action) || !Number.isFinite(option.food?.adequacy) || !Number.isSafeInteger(option.nearby_contacts)) throw new Error('This household comparison has missing measurements.');
      return { label: option.action === 'return' ? 'Return home' : 'Remain here', chosen: option.action === selected && option.feasible,
        available: option.feasible, food: option.food.observed ? `${Math.round(option.food.adequacy * 100)}% of annual need` : 'Food unknown',
        connections: `${count(option.nearby_contacts)} recorded outside connection${option.nearby_contacts === 1 ? '' : 's'} nearby` };
    }),
    costs: data.costs, children: data.children,
    contacts: (data.contacts || []).slice(0, 8).map(row => `${row.person_name || 'A household member'} → ${row.other_person_name || 'a recorded person'}: ${row.basis}, in ${row.settlement_name || 'a recorded settlement'}.`),
    basis: data.food_basis,
  };
}

function tradeoffPanel(event) {
  const data = householdTradeoff(event);
  if (!data) return null;
  const panel = node('section', undefined, 'household-tradeoff');
  panel.setAttribute('aria-label', 'Household alternatives');
  panel.append(node('h4', 'What they weighed'));
  const options = node('div', undefined, 'household-options');
  for (const option of data.options) {
    const card = node('div', undefined, 'household-option');
    if (option.chosen) card.classList.add('chosen');
    const status = option.chosen ? 'Recorded choice' : option.available ? 'Alternative' : 'Currently unavailable';
    card.append(node('span', status, 'eyebrow'), node('strong', option.label), node('p', option.food), node('p', option.connections));
    options.append(card);
  }
  panel.append(options, node('p', data.costs.join(' '), 'household-cost'));
  if (data.unresolved) panel.append(node('p', data.unresolved, 'help'));
  if (data.children > 0) panel.append(node('p', `${count(data.children)} ${data.children === 1 ? 'child was' : 'children were'} considered in the food priority.`, 'help'));
  if (data.contacts.length) {
    const details = node('details'); details.append(node('summary', 'Connections considered'));
    for (const contact of data.contacts) details.append(node('p', contact, 'help'));
    panel.append(details);
  }
  panel.append(node('p', data.basis, 'help'));
  return panel;
}

function storyTitle(story) {
  return story.homecoming?.home_name ? `Trying to get home to ${story.homecoming.home_name}` : story.title || 'A recorded story';
}

async function request(path, options = {}) {
  const response = await fetch(path, { signal: options.signal });
  if (!response.ok) throw new Error(`The saved history could not be opened (${response.status}). Try again.`);
  return response.json();
}

export class StoriesReader {
  constructor(api = request) {
    this.api = api; this.$ = id => document.getElementById(id); this.requests = new LatestRequest(); this.worlds = [];
    this.why = new WhyUI(api); this.why.configure({ explanations: true });
    this.$('story-world').addEventListener('change', () => this.load(this.$('story-world').value, null, true));
    for (const id of ['story-search', 'story-outcome-filter']) this.$(id).addEventListener('input', () => this.renderList());
    this.$('stories-retry').addEventListener('click', () => this.start());
    this.$('story-clear-filter').addEventListener('click', () => { this.clearFilters(); this.renderList(); this.$('story-search').focus(); });
    for (const button of document.querySelectorAll('[data-close="why-dialog"]')) button.addEventListener('click', () => this.$('why-dialog').close());
    window.addEventListener('popstate', () => {
      const params = new URL(location.href).searchParams;
      this.load(params.get('world') || this.worlds?.[0]?.id, params.get('story'));
    });
  }
  message(text, error = false) {
    this.$('stories-message').textContent = text;
    this.$('stories-message').classList.toggle('error', error);
    this.$('stories-retry').hidden = !error;
  }
  clearFilters() { this.$('story-search').value = ''; this.$('story-outcome-filter').value = ''; }
  async start() {
    const token = this.requests.begin();
    this.message('Opening your saved worlds…'); this.$('story-world').disabled = true;
    try {
      const data = await this.api('/api/workshop/autopilot', { signal: token.signal });
      if (!this.requests.current(token)) return;
      this.worlds = readableWorlds(data.autopilots);
      const select = this.$('story-world'); select.replaceChildren();
      for (const world of this.worlds) { const option = node('option', world.label || world.id); option.value = world.id; select.append(option); }
      const params = new URL(location.href).searchParams;
      select.disabled = !this.worlds.length;
      if (!this.worlds.length) {
        this.$('stories-layout').hidden = true; this.$('stories-empty').hidden = false;
        this.message(params.get('world') ? 'The bookmarked world has no completed report available.' : ''); return;
      }
      this.$('stories-empty').hidden = true; this.$('stories-layout').hidden = false;
      await this.load(params.get('world') || this.worlds[0].id, params.get('story'));
    } catch (error) { if (this.requests.current(token)) this.message(error.message, true); }
  }
  async load(id, storyId, push = false) {
    const token = this.requests.begin();
    this.report = null; this.story = null;
    document.title = 'Stories · Mores';
    this.$('story-reader').hidden = true; this.$('story-list').replaceChildren(); this.$('story-list-count').textContent = '';
    this.$('story-empty').hidden = true; this.$('story-search').disabled = true; this.$('story-outcome-filter').disabled = true;
    this.$('world-summary').textContent = ''; this.$('world-facts').replaceChildren(); this.$('world-title').textContent = 'Saved stories';
    if (this.$('why-dialog').open) this.$('why-dialog').close();
    this.clearFilters(); this.message('Opening the recorded stories…');
    try {
      const world = this.worlds.find(item => item.id === id);
      if (!world) { this.$('story-world').value = ''; throw new Error('This bookmarked world has no completed report available. Choose a saved world above.'); }
      this.$('story-world').value = world.id;
      const report = await this.api(`/api/workshop/autopilot/${encodeURIComponent(world.id)}/report`, { signal: token.signal });
      if (!this.requests.current(token)) return;
      this.report = validateReport(report, world); this.world = world;
      this.$('world-title').textContent = report.label || world.label || 'A saved world';
      document.title = `${this.$('world-title').textContent} · Stories · Mores`;
      this.$('world-summary').textContent = 'Recorded lives, choices and consequences. Choose a story to follow its turning points.';
      for (const [label, value] of [['Recorded through year', report.year], ['Living people', report.changes?.final?.population], ['Occupied settlements', report.changes?.final?.settlements]]) {
        if (Number.isFinite(value)) { const fact = node('div'); fact.append(node('dt', label), node('dd', count(value))); this.$('world-facts').append(fact); }
      }
      this.$('story-search').disabled = false; this.$('story-outcome-filter').disabled = false;
      this.renderList();
      const story = selectedStory(report.candidates, storyId);
      if (story) this.openStory(story, push, false); else {
        this.setAddress(null, push); this.message(''); this.$('story-empty').hidden = false;
        this.$('story-empty').textContent = report.empty_reason || 'No connected story was selected from this history. The saved world is still available in the Workshop.';
      }
    } catch (error) { if (this.requests.current(token)) this.message(error.message, true); }
  }
  renderList() {
    if (!this.report) return;
    const stories = matchingStories(this.report.candidates, this.$('story-search').value, this.$('story-outcome-filter').value);
    const list = this.$('story-list'); list.replaceChildren();
    this.$('story-list-count').textContent = `${stories.length} of ${this.report.candidates.length} stories`;
    this.$('story-clear-filter').hidden = Boolean(stories.length) || !this.report.candidates.length;
    for (const story of stories) {
      const item = node('li'), button = node('button', undefined, 'story-card'); button.type = 'button'; button.dataset.storyId = story.id;
      button.setAttribute('aria-current', String(this.story?.id === story.id));
      const outcome = homecomingOutcome(story);
      button.append(node('span', `Years ${count(story.year_from)}–${count(story.year_to)}`, 'eyebrow'), node('strong', storyTitle(story)), node('span', outcome?.label || 'Recorded history', 'story-status'), node('span', story.summary || '', 'story-excerpt'));
      button.addEventListener('click', () => this.openStory(story, true)); item.append(button); list.append(item);
    }
    if (!stories.length && this.report.candidates.length) list.append(node('li', 'No stories match this search.', 'help'));
  }
  setAddress(story, push) {
    const path = storyURL(this.world.id, story?.id);
    if (location.pathname + location.search !== path) window.history[push ? 'pushState' : 'replaceState'](null, '', path);
  }
  openStory(story, push = true, focus = true) {
    this.story = story; this.message(''); this.setAddress(story, push); this.renderList();
    const reader = this.$('story-reader'); reader.hidden = false;
    this.$('story-title').textContent = storyTitle(story); document.title = `${storyTitle(story)} · Mores`;
    this.$('story-years').textContent = `Years ${count(story.year_from)}–${count(story.year_to)} · ${story.events.length} recorded events`;
    this.$('story-summary').textContent = story.summary || '';
    const outcome = homecomingOutcome(story), facts = this.$('story-outcome-facts'); facts.replaceChildren();
    this.$('story-outcome').hidden = !outcome;
    if (outcome) {
      this.$('story-outcome-label').textContent = outcome.label;
      this.$('story-outcome-year').textContent = outcome.year === undefined ? 'At the end of this recorded story' : `Recorded in year ${count(outcome.year)}`;
      for (const [label, value] of outcome.facts) { const fact = node('div'); fact.append(node('dt', label), node('dd', count(value))); facts.append(fact); }
    }
    const timeline = this.$('story-timeline'); timeline.replaceChildren();
    for (const event of [...story.events].sort((a, b) => a.year - b.year)) {
      const item = node('li'); item.dataset.eventId = eventReference(event);
      const title = String(event.type || 'Recorded event').replaceAll('_', ' ');
      item.append(node('span', `Year ${count(event.year)}`, 'story-event-year'), node('h3', title[0].toUpperCase() + title.slice(1)), node('p', event.text || 'Recorded event'));
      const tradeoff = tradeoffPanel(event); if (tradeoff) item.append(tradeoff);
      const why = this.why.button(this.world.job_id, event); if (why) item.append(why);
      timeline.append(item);
    }
    this.$('story-permalink').href = storyURL(this.world.id, story.id);
    this.$('story-workshop').href = `/world.html?job=${encodeURIComponent(this.world.job_id)}`;
    this.$('story-download').href = `/api/workshop/autopilot/${encodeURIComponent(this.world.id)}/report.md`;
    const notes = this.$('story-evidence-notes'); notes.replaceChildren();
    const scope = this.report.evidence_scope;
    if (Number.isFinite(scope?.scanned_events) && Number.isFinite(scope?.total_events)) notes.append(node('li', `${count(scope.scanned_events)} of ${count(scope.total_events)} recorded events examined when selecting these stories.`));
    for (const note of new Set([...(story.evidence_notes || []), ...(this.report.limitations || [])])) notes.append(node('li', note));
    if (focus) { this.$('story-title').focus({ preventScroll: true }); reader.scrollIntoView({ block: 'start' }); }
  }
}

if (typeof document !== 'undefined' && document.getElementById('stories-page')) new StoriesReader().start();
