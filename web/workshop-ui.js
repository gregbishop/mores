// Pure workflow rules shared by the page and focused tests. No browser globals.
import { settlementName } from './place-names.js';

export function draftPayload(draft, capabilities = {}) {
  const name = (draft.name || '').trim();
  return { world: draft.world, settings: { ...draft.settings }, ...(name ? { name } : {}), ...(capabilities.library && draft.configId ? { config_id: draft.configId } : {}) };
}

export function jobPhase(job) {
  if (['queued', 'running', 'stopping'].includes(job.status)) return 'active';
  if (['paused', 'interrupted'].includes(job.status)) return 'paused';
  if (['complete', 'completed', 'done', 'succeeded'].includes(job.status)) return 'complete';
  return 'failed';
}

export function allowedJobAction(job, action, capabilities = {}) {
  return Boolean(capabilities.job_controls && job?.capabilities?.[action] === true);
}

export function continuationPayload(years, name = '') {
  const duration = Number(years);
  if (!Number.isInteger(duration) || duration < 1 || duration > 5000) throw new Error('Use a whole number from 1 to 5,000 additional years.');
  const label = name.trim(); return { years: duration, ...(label ? { name: label } : {}) };
}

export function filterLibrary(entries, query = '') {
  const terms = query.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
  return entries.filter(entry => { const text = [entry.id, entry.label, entry.name, entry.world, entry.status].filter(Boolean).join(' ').toLocaleLowerCase(); return terms.every(term => text.includes(term)); });
}

export function generationPayload(values) {
  const seed = Number(values.seed), size = Number(values.size), plates = Number(values.plates), scale = Number(values.km_per_cell), name = (values.name || '').trim();
  if (!Number.isInteger(seed) || seed < 0 || seed > 4294967295) throw new Error('Use a geography seed from 0 to 4,294,967,295.');
  if (![128, 256, 512, 1024].includes(size)) throw new Error('Choose one of the available geography resolutions.');
  if (!Number.isInteger(plates) || plates < 2 || plates > 50) throw new Error('Use 2 to 50 tectonic plates.');
  if (!Number.isFinite(scale) || scale <= 0 || scale > 1000) throw new Error('Use a map scale greater than zero and at most 1,000 km per cell.');
  return { ...(name ? { name } : {}), seed, size, plates, km_per_cell: scale };
}

export function mergeHistoryPage(current, earlier) {
  const records = new Map([...(earlier.events || []), ...(current.events || [])].map(event => [event.id, event]));
  return { ...earlier, events: [...records.values()].sort((a, b) => a.year - b.year) };
}

const node = (tag, text, className) => { const result = document.createElement(tag); if (text !== undefined) result.textContent = text; if (className) result.className = className; return result; };
const count = value => new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(value);
const date = value => { const parsed = new Date(value); return Number.isNaN(parsed.valueOf()) ? '' : parsed.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' }); };
const generationActive = value => ['queued', 'running'].includes(value?.status);

export class WorkshopUI {
  constructor(api, hooks) {
    this.api = api; this.hooks = hooks; this.capabilities = {}; this.library = { jobs: [], configs: [], worlds: [] };
    this.libraryTab = 'jobs'; this.libraryLimit = 30; this.libraryRequest = 0; this.generationRequest = 0; this.keepRequest = 0;
    this.$ = id => document.getElementById(id);
    for (const button of document.querySelectorAll('[data-close]')) button.addEventListener('click', () => this.$(button.dataset.close).close());
    this.$('open-library').addEventListener('click', () => this.openLibrary());
    this.$('refresh-library').addEventListener('click', () => this.refreshLibrary());
    this.$('library-search').addEventListener('input', () => { this.libraryLimit = 30; this.renderLibrary(); });
    this.$('library-more').addEventListener('click', () => { this.libraryLimit += 30; this.renderLibrary(); });
    for (const button of document.querySelectorAll('[data-library-tab]')) button.addEventListener('click', () => { this.libraryTab = button.dataset.libraryTab; this.libraryLimit = 30; this.renderLibrary(); });
    this.$('open-generation').addEventListener('click', () => this.openGeneration());
    this.$('view-generation').addEventListener('click', () => this.openGeneration());
    this.$('generation-form').addEventListener('submit', event => this.generate(event));
    this.$('generation-use').addEventListener('click', () => this.useGeneratedWorld());
    for (const id of ['generation-size', 'generation-scale']) this.$(id).addEventListener('input', () => this.generationSpan());
    this.$('keep-history').addEventListener('click', () => this.keep());
    this.$('open-history').addEventListener('click', () => this.openHistory());
    this.$('history-search').addEventListener('input', () => { this.historyLimit = 100; this.renderHistory(); });
    this.$('history-type').addEventListener('change', () => { this.historyLimit = 100; this.renderHistory(); });
    this.$('history-more').addEventListener('click', () => this.moreHistory());
    this.generationSpan();
  }

  configure(catalog) {
    this.capabilities = catalog.capabilities || {};
    this.library.worlds = catalog.worlds || []; this.library.jobs = catalog.jobs || [];
    this.$('open-library').hidden = !this.capabilities.library;
    this.$('open-generation').hidden = !this.capabilities.generations;
    if (this.capabilities.generations) this.loadGenerations();
  }

  message(id, text, error = false) { const target = this.$(id); target.textContent = text; target.classList.toggle('error', error); }
  openDialog(id) { const dialog = this.$(id); if (!dialog.open) dialog.showModal(); }

  async openLibrary() { this.openDialog('library-dialog'); await this.refreshLibrary(); }
  async refreshLibrary() {
    if (!this.capabilities.library) return;
    const revision = ++this.libraryRequest;
    this.$('refresh-library').disabled = true; this.message('library-message', 'Opening saved work…');
    try {
      const result = await this.api('/api/workshop/library'); if (revision !== this.libraryRequest) return;
      this.library = { jobs: result.jobs || [], configs: result.configs || [], worlds: result.worlds || [] };
      this.hooks.catalog?.(this.library); this.renderLibrary();
    } catch (error) { if (revision === this.libraryRequest) this.message('library-message', `${error.message} Use Refresh to retry.`, true); }
    finally { if (revision === this.libraryRequest) this.$('refresh-library').disabled = false; }
  }

  renderLibrary() {
    for (const button of document.querySelectorAll('[data-library-tab]')) button.setAttribute('aria-pressed', String(button.dataset.libraryTab === this.libraryTab));
    const entries = filterLibrary(this.library[this.libraryTab] || [], this.$('library-search').value), list = this.$('library-items'); list.replaceChildren();
    const labels = { jobs: 'runs', configs: 'saved settings', worlds: 'geographies' };
    this.message('library-message', entries.length ? `${count(entries.length)} ${labels[this.libraryTab]}` : 'No saved work matches this view.');
    for (const entry of entries.slice(0, this.libraryLimit)) {
      const row = node('article', undefined, 'library-card'), content = node('div', undefined, 'library-card-copy');
      content.append(node('h3', entry.label || entry.name || 'Untitled world'));
      const world = this.library.worlds.find(item => item.id === entry.world);
      let detail = [world?.label, date(entry.created_at)].filter(Boolean).join(' · ');
      if (this.libraryTab === 'jobs') detail = `Year ${count(entry.year || 0)} · ${entry.status}${entry.parent_job_id ? ' · Continued history' : ''}${detail ? ` · ${detail}` : ''}`;
      if (this.libraryTab === 'worlds') detail = `Seed ${entry.seed} · ${count(entry.width)} × ${count(entry.height)} cells`;
      content.append(node('p', detail, 'help')); row.append(content);
      const actions = node('div', undefined, 'library-card-actions');
      const open = node('button', this.libraryTab === 'jobs' ? 'View run' : this.libraryTab === 'configs' ? 'Load settings' : 'Use geography', 'secondary'); open.type = 'button';
      open.addEventListener('click', async () => {
        open.disabled = true;
        try {
          if (this.libraryTab === 'jobs') await this.hooks.openJob(entry);
          else if (this.libraryTab === 'configs') { const draft = await this.api(`/api/workshop/configs/${encodeURIComponent(entry.id)}/settings`); await this.hooks.loadDraft(draft); }
          else await this.hooks.useWorld(entry.id);
          this.$('library-dialog').close();
        } catch (error) { this.message('library-message', error.message, true); }
        finally { open.disabled = false; }
      });
      actions.append(open);
      if (this.libraryTab === 'jobs' && this.capabilities.ecology && this.hooks.ecology) { const ecology = node('button', 'Living landscape', 'secondary'); ecology.type = 'button'; ecology.addEventListener('click', () => this.hooks.ecology(entry.id, ecology)); actions.append(ecology); }
      if (this.libraryTab === 'jobs' && this.capabilities.community && this.hooks.community) { const community = node('button', 'Community & traditions', 'secondary'); community.type = 'button'; community.addEventListener('click', () => this.hooks.community(entry.id, community)); actions.append(community); }
      if (this.libraryTab === 'jobs' && this.capabilities.life && this.hooks.life) { const life = node('button', 'People & obligations', 'secondary'); life.type = 'button'; life.addEventListener('click', () => this.hooks.life(entry.id, life)); actions.append(life); }
      row.append(actions); list.append(row);
    }
    this.$('library-more').hidden = entries.length <= this.libraryLimit;
  }

  generationSpan() {
    const span = Number(this.$('generation-size').value) * Number(this.$('generation-scale').value);
    this.$('generation-span').textContent = Number.isFinite(span) && span > 0 ? `Declared map span: ${count(span)} km across. Creating geography does not start a society.` : '';
  }
  async openGeneration() { this.openDialog('generation-dialog'); await this.loadGenerations(); }
  async loadGenerations() {
    try {
      const result = await this.api('/api/workshop/generations');
      const jobs = result.generations || [], list = this.$('generation-history'); list.replaceChildren();
      for (const job of jobs) {
        const button = node('button', `${job.label || 'Geography'} · ${job.status}`, 'secondary'); button.type = 'button';
        button.addEventListener('click', () => { this.fillGeneration(job.parameters); this.watchGeneration(job); }); list.append(button);
      }
      const active = jobs.find(generationActive);
      if (active && this.generation?.id !== active.id) { this.fillGeneration(active.parameters); this.watchGeneration(active); }
      else if (!this.generation && jobs.length) this.watchGeneration(jobs[0]);
    } catch (error) { this.message('generation-message', error.message, true); }
  }
  fillGeneration(parameters) {
    if (!parameters) return;
    for (const [key, id] of Object.entries({ name: 'generation-name', seed: 'generation-seed', size: 'generation-size', plates: 'generation-plates', km_per_cell: 'generation-scale' })) if (parameters[key] !== undefined) this.$(id).value = parameters[key];
    this.generationSpan();
  }
  async generate(event) {
    event.preventDefault(); if (!this.$('generation-form').reportValidity()) return;
    this.$('generate-world').disabled = true; this.message('generation-message', 'Starting geography generation…');
    this.$('generation-status').textContent = 'Starting'; this.$('generation-use').hidden = true;
    try {
      const body = generationPayload({ name: this.$('generation-name').value, seed: this.$('generation-seed').value, size: this.$('generation-size').value, plates: this.$('generation-plates').value, km_per_cell: this.$('generation-scale').value });
      const job = await this.api('/api/workshop/generate', { body }); this.watchGeneration(job);
    } catch (error) { this.$('generation-status').textContent = 'Could not start'; this.message('generation-message', error.message, true); }
    finally { this.$('generate-world').disabled = generationActive(this.generation); }
  }
  showGeneration(job) {
    this.generation = job; const active = generationActive(job), done = job.status === 'complete';
    this.$('generation-status').textContent = done ? 'Ready to use' : job.status === 'interrupted' ? 'Interrupted' : job.status === 'failed' ? 'Failed' : job.status === 'queued' ? 'Queued' : 'Generating';
    this.message('generation-message', done ? `${job.label || 'Your geography'} is ready. Use it when you want to set up its history.` : active ? `${job.stage || 'Generating terrain and climate'}. You can close this window; the background worker will continue.` : job.error || 'Generation stopped. You can retry with these settings.', !active && !done);
    this.$('generation-progress').hidden = !active; this.$('generate-world').disabled = active;
    this.$('generate-world').textContent = !active && !done ? 'Retry geography' : 'Create geography';
    this.$('generation-use').hidden = !done || !job.world;
    this.$('generation-banner').hidden = false; this.$('generation-banner-text').textContent = `${job.label || 'Geography'} · ${done ? 'Ready to use' : active ? job.stage || 'Generating' : job.status}`;
  }
  watchGeneration(job) {
    const revision = ++this.generationRequest; clearTimeout(this.generationTimer); this.showGeneration(job);
    if (!generationActive(job)) return;
    const poll = async () => {
      try {
        const next = await this.api(`/api/workshop/generations/${encodeURIComponent(job.id)}`); if (revision !== this.generationRequest) return;
        this.showGeneration(next); if (!generationActive(next)) { if (next.status === 'complete') await this.hooks.refreshWorlds?.(); return; }
      } catch (error) { if (revision !== this.generationRequest) return; this.message('generation-message', `${error.message} Checking again shortly.`, true); }
      this.generationTimer = setTimeout(poll, 2000);
    };
    this.generationTimer = setTimeout(poll, 1000);
  }
  async useGeneratedWorld() {
    if (!this.generation?.world) return;
    const button = this.$('generation-use'); button.disabled = true;
    try { await this.hooks.refreshWorlds(); await this.hooks.useWorld(this.generation.world); this.$('generation-dialog').close(); }
    catch (error) { this.message('generation-message', error.message, true); }
    finally { button.disabled = false; }
  }

  setJob(job) {
    const changed = this.job?.id !== job?.id || jobPhase(this.job || {}) !== jobPhase(job || {});
    this.job = job;
    const enabled = this.capabilities.history && job && jobPhase(job) === 'complete'; this.$('story-tools').hidden = !enabled;
    if (changed) {
      ++this.keepRequest; clearTimeout(this.keepTimer); this.keepStatus = null;
      if (enabled) {
        this.$('keep-badge').textContent = 'Checking'; this.$('keep-history').disabled = true; this.$('keep-history').textContent = 'Keep for stories';
        this.$('open-history').hidden = true; this.$('keep-progress').hidden = true; this.message('keep-message', 'Checking whether this history is already kept…');
        this.checkKeep();
      }
    }
  }
  async checkKeep() {
    if (!this.job || !this.capabilities.history) return;
    const revision = ++this.keepRequest, id = this.job.id;
    try { const value = await this.api(`/api/workshop/jobs/${encodeURIComponent(id)}/history-status`); if (revision === this.keepRequest) this.watchKeep(value, revision); }
    catch (error) { if (revision === this.keepRequest) this.showKeep({ status: 'failed', error: error.message }); }
  }
  showKeep(value) {
    this.keepStatus = value; const active = ['queued', 'replaying'].includes(value.status), verified = value.status === 'verified';
    this.$('keep-badge').textContent = verified ? 'Kept' : active ? 'Keeping' : value.status === 'not_kept' ? 'Not kept' : value.status === 'interrupted' ? 'Interrupted' : 'Needs retry';
    this.message('keep-message', verified ? `History verified through year ${count(value.year)} and ready for story work.` : active ? `Saving and verifying year ${count(value.year || 0)} of ${count(value.target_year || this.job.year)}. This continues in the background.` : value.error || 'Keep this completed history for story and film work.', !active && !verified && value.status !== 'not_kept');
    this.$('keep-history').disabled = active || verified; this.$('keep-history').textContent = verified ? 'Kept for stories' : active ? 'Keeping history…' : ['failed', 'interrupted'].includes(value.status) ? 'Retry keeping history' : 'Keep for stories';
    this.$('open-history').hidden = !verified; this.$('keep-progress').hidden = !active;
    this.$('keep-progress').max = value.target_year || this.job.year || 1; this.$('keep-progress').value = value.year || 0;
  }
  watchKeep(value, revision) {
    clearTimeout(this.keepTimer); this.showKeep(value); if (!['queued', 'replaying'].includes(value.status)) return;
    const id = this.job.id;
    const poll = async () => {
      try { const next = await this.api(`/api/workshop/jobs/${encodeURIComponent(id)}/history-status`); if (revision !== this.keepRequest) return; this.watchKeep(next, revision); }
      catch (error) { if (revision !== this.keepRequest) return; this.message('keep-message', `${error.message} Checking again shortly.`, true); this.keepTimer = setTimeout(poll, 2000); }
    };
    this.keepTimer = setTimeout(poll, 1500);
  }
  async keep() {
    if (!this.job) return;
    const id = this.job.id, revision = ++this.keepRequest; clearTimeout(this.keepTimer); this.$('keep-history').disabled = true;
    this.message('keep-message', 'Starting a verified history record…');
    try { const value = await this.api(`/api/workshop/jobs/${encodeURIComponent(id)}/keep`, { body: {} }); if (revision === this.keepRequest) this.watchKeep(value, revision); }
    catch (error) { if (revision === this.keepRequest) this.showKeep({ status: 'failed', error: error.message }); }
  }
  async openHistory() {
    if (!this.job || this.keepStatus?.status !== 'verified') return;
    this.openDialog('history-dialog'); this.history = null; this.message('history-message', 'Opening verified history…'); this.$('history-events').replaceChildren(); this.$('history-more').hidden = true;
    const id = this.job.id; this.historyRequest = (this.historyRequest || 0) + 1; const revision = this.historyRequest;
    try {
      const data = await this.api(this.keepStatus.history_url || `/api/workshop/jobs/${encodeURIComponent(id)}/history`); if (revision !== this.historyRequest) return;
      this.history = data; this.historyJob = id; this.historyLimit = 100; this.$('history-title').textContent = data.label || 'History';
      this.$('history-summary').textContent = typeof data.summary === 'string' ? data.summary : `Through year ${count(data.year)} · ${count(data.population)} people · ${count(data.settlements)} settlements.`;
      this.historyTypes();
      this.$('history-search').value = ''; this.renderHistory();
    } catch (error) { if (revision === this.historyRequest) this.message('history-message', `${error.message} Close and reopen history to retry.`, true); }
  }
  historyTypes() {
    const select = this.$('history-type'), selected = select.value; select.replaceChildren(node('option', 'All events')); select.options[0].value = '';
    for (const type of [...new Set((this.history.events || []).map(event => event.type).filter(Boolean))].sort()) { const option = node('option', String(type).replaceAll('_', ' ')); option.value = type; select.append(option); }
    if ([...select.options].some(option => option.value === selected)) select.value = selected;
  }
  filteredHistory() {
    const query = this.$('history-search').value.trim().toLocaleLowerCase(), type = this.$('history-type').value;
    return (this.history?.events || []).filter(event => (!type || event.type === type) && [event.text, event.year, event.type, event.settlement_name, event.other_name, event.settlement, event.other, event.trigger].join(' ').toLocaleLowerCase().includes(query));
  }
  async moreHistory() {
    if (!this.history) return;
    if (this.filteredHistory().length > this.historyLimit) { this.historyLimit += 100; this.renderHistory(); return; }
    if (this.history.next_offset === null || this.history.next_offset === undefined) return;
    const revision = this.historyRequest; this.$('history-more').disabled = true; this.message('history-message', 'Loading earlier recorded events…');
    try {
      const data = await this.api(`/api/workshop/jobs/${encodeURIComponent(this.historyJob)}/history?offset=${this.history.next_offset}&limit=200`);
      if (revision !== this.historyRequest) return;
      this.history = mergeHistoryPage(this.history, data);
      this.historyLimit += (data.events || []).length; this.historyTypes(); this.renderHistory(); this.$('history-events').scrollTop = 0;
    } catch (error) { if (revision === this.historyRequest) this.message('history-message', `${error.message} Use Load earlier events to retry.`, true); }
    finally { if (revision === this.historyRequest) this.$('history-more').disabled = false; }
  }
  renderHistory() {
    if (!this.history) return;
    const entries = this.filteredHistory(), loaded = (this.history.events || []).length;
    const list = this.$('history-events'); list.replaceChildren(); this.message('history-message', `${count(entries.length)} matching events · ${count(loaded)} of ${count(this.history.total_events ?? loaded)} history events loaded.`);
    for (const event of entries.slice(0, this.historyLimit)) {
      const row = node('li', undefined, 'history-event'); row.append(node('span', `Year ${count(event.year)}`, 'history-year'));
      const copy = node('div'); copy.append(node('h3', String(event.type || 'Event').replaceAll('_', ' ')), node('p', event.text || event.trigger || 'Recorded event'));
      const location = event.settlement !== null && event.settlement !== undefined ? settlementName({ id: event.settlement, name: event.settlement_name }) : '';
      copy.append(node('span', [location, event.id !== undefined ? `Event ${event.id}` : ''].filter(Boolean).join(' · '), 'history-citation')); row.append(copy); list.append(row);
      const why = this.capabilities.explanations && this.hooks.whyButton?.(this.historyJob, event); if (why) copy.append(why);
    }
    const earlier = this.history.next_offset !== null && this.history.next_offset !== undefined;
    this.$('history-more').hidden = entries.length <= this.historyLimit && !earlier;
    this.$('history-more').textContent = entries.length > this.historyLimit ? 'Show more matching events' : 'Load earlier events';
  }
}
