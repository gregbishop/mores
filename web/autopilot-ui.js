import { generationPayload } from './workshop-ui.js';

const count = value => new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(value);
const stages = [['generation', 'Geography'], ['simulation', 'Simulate'], ['history', 'Keep history'], ['stories', 'Find stories']];
const node = (tag, text, className) => { const result = document.createElement(tag); if (text !== undefined) result.textContent = text; if (className) result.className = className; return result; };

export function limitPayload(hours, gib) {
  const max_minutes = Number(hours) * 60, max_storage_mb = Number(gib) * 1024;
  if (!Number.isFinite(max_minutes) || max_minutes < 1 || max_minutes > 10080) throw new Error('Use a time limit from one minute to 168 hours.');
  if (!Number.isFinite(max_storage_mb) || max_storage_mb < 1 || max_storage_mb > 1048576) throw new Error('Use a saved-data limit from 1 MiB to 1,024 GiB.');
  return { limits: { max_minutes, max_storage_mb } };
}

export function autopilotPayload(draft, fields) {
  let geography;
  if (fields.mode === 'saved') {
    if (!draft.world) throw new Error('Choose a saved geography or generate a new world.');
    geography = { mode: 'saved', world: draft.world };
  } else if (fields.mode === 'generate') {
    geography = { mode: 'generate', ...generationPayload({ seed: fields.seed, size: fields.size, plates: fields.plates, km_per_cell: fields.km_per_cell }) };
  } else throw new Error('Choose how to create the geography.');
  const max_candidates = Number(fields.max_candidates), window_years = Number(fields.window_years);
  if (!Number.isInteger(max_candidates) || max_candidates < 1 || max_candidates > 20) throw new Error('Choose 1 to 20 story candidates.');
  if (!Number.isInteger(window_years) || window_years < 1 || window_years > 200) throw new Error('Choose a story window of 1 to 200 whole years.');
  const name = String(fields.name || draft.name || '').trim();
  return { ...(name ? { name } : {}), draft: structuredClone(draft), geography, ...limitPayload(fields.hours, fields.gib), stories: { max_candidates, window_years } };
}

export function activeAutopilot(value) { return ['queued', 'running', 'waiting', 'pausing'].includes(value?.status); }
export function allowedAutopilotAction(value, action, capabilities) { return Boolean(capabilities?.autopilot && value?.capabilities?.[action]); }
export function shouldPollAutopilot(value, entries, capabilities) { return activeAutopilot(value) || allowedAutopilotAction(value, 'resume', capabilities) || entries.some(activeAutopilot); }
function reasonText(reason) {
  return ({ user_pause: 'You paused this Autopilot. Its progress is saved.', time_limit: 'The time limit was reached. Increase the total time limit to continue.', storage_limit: 'The saved-data limit was reached. Increase the total saved-data limit to continue.', disk_space: 'Available disk space is low. Free space before resuming.', measurement_failed: 'Saved-data usage could not be measured. Resume retries the check.', worker_interrupted: 'The worker was interrupted. Resume to continue from saved progress.', stage_busy: 'Waiting for another local worker to finish using this stage.' })[reason] || reason;
}
export function progressText(value) {
  if (value.status === 'complete') return 'The history is kept and the story report is ready.';
  if (value.status === 'pausing') return 'Saving progress before pausing. This may take until the current safe checkpoint.';
  if (['paused', 'interrupted', 'failed'].includes(value.status)) return value.error || reasonText(value.reason) || 'Progress is saved. Resume when you are ready.';
  if (value.status === 'waiting') return reasonText(value.reason) || 'Waiting for the local worker to become available.';
  if (value.stage === 'generation') return 'Generating terrain, rivers and climate. The geography stage has no percentage estimate.';
  if (value.stage === 'simulation') return `Simulating year ${count(value.year || 0)} of ${count(value.target_year || 0)}.`;
  if (value.stage === 'history') return `Recording and verifying year ${count(value.year || 0)} of ${count(value.target_year || 0)}.`;
  if (value.stage === 'stories') return 'Reading the kept history and connecting recorded events into story candidates.';
  return 'Preparing the saved Autopilot plan.';
}
export function safeReportURL(path, base = location.href) {
  const url = new URL(path, base), origin = new URL(base).origin;
  if (url.origin !== origin || !['http:', 'https:'].includes(url.protocol) || url.username || url.password) throw new Error('The report address must stay within the local application.');
  return url.href;
}

export class AutopilotUI {
  constructor(api, hooks) {
    this.api = api; this.hooks = hooks; this.capabilities = {}; this.entries = new Map(); this.$ = id => document.getElementById(id); this.revision = 0; this.listRevision = 0;
    this.$('open-autopilot').addEventListener('click', () => this.open());
    this.$('setup-autopilot').addEventListener('click', () => this.open(true));
    this.$('view-autopilot').addEventListener('click', () => this.open());
    this.$('autopilot-new').addEventListener('click', () => this.setup());
    this.$('autopilot-refresh').addEventListener('click', () => this.load());
    this.$('autopilot-saved').addEventListener('change', () => { const id = this.$('autopilot-saved').value; if (id) this.select(id).catch(error => this.message(error.message, true)); });
    this.$('autopilot-form').addEventListener('submit', event => this.start(event));
    this.$('autopilot-mode').addEventListener('change', () => this.geographyMode());
    this.$('autopilot-pause').addEventListener('click', () => this.control('pause'));
    this.$('autopilot-resume-form').addEventListener('submit', event => { event.preventDefault(); if (!this.$('autopilot-resume-form').reportValidity()) return; try { this.control('resume', limitPayload(this.$('autopilot-resume-hours').value, this.$('autopilot-resume-storage').value)); } catch (error) { this.message(error.message, true); } });
    this.$('autopilot-open-report').addEventListener('click', () => this.loadReport());
    this.$('autopilot-open-run').addEventListener('click', async () => { if (!this.current?.job_id) return; try { await this.hooks.openJob({ id: this.current.job_id }, { restore: true, scroll: true }); this.$('autopilot-dialog').close(); } catch (error) { this.message(error.message, true); } });
  }

  async configure(catalog, linkedId) {
    this.capabilities = catalog.capabilities || {};
    for (const id of ['open-autopilot', 'setup-autopilot']) this.$(id).hidden = !this.capabilities.autopilot;
    if (!this.capabilities.autopilot) return;
    await this.load(linkedId);
    if (linkedId) { this.openDialog(); if (this.current?.status === 'complete') await this.loadReport(); }
  }
  message(text, error = false) { this.$('autopilot-message').textContent = text; this.$('autopilot-message').classList.toggle('error', error); }
  openDialog() { if (!this.$('autopilot-dialog').open) this.$('autopilot-dialog').showModal(); }
  async open(fresh = false) { this.openDialog(); if (fresh || !this.current) this.setup(); else { this.settingUp = false; this.show(this.current); } await this.load(undefined, fresh); }
  geographyMode() { const saved = this.$('autopilot-mode').value === 'saved'; this.$('autopilot-geography').hidden = saved; this.$('autopilot-geography').disabled = saved; }
  setup() {
    this.settingUp = true; this.$('autopilot-form').hidden = false; this.$('autopilot-progress-panel').hidden = true; this.$('autopilot-report').hidden = true;
    const draft = this.hooks.draft(), world = this.hooks.world?.();
    this.$('autopilot-name').value = draft.name || ''; this.$('autopilot-years').value = draft.settings?.['run.years'] || 1000;
    this.$('autopilot-seed').value = world?.seed ?? 42;
    this.$('autopilot-draft').textContent = `Uses the current people, culture and climate rules${draft.config_id ? ', including the complete loaded settings' : ''}. ${world ? `Selected saved geography: ${world.label}.` : 'New geography can be generated without a saved world.'}`;
    this.$('autopilot-mode').querySelector('[value="saved"]').disabled = !draft.world;
    this.geographyMode(); this.refreshActions(); this.message('Adjust world rules in the sidebar before starting; this action saves its own complete plan.');
  }
  async load(linkedId, keepSetup = false) {
    const revision = ++this.listRevision; this.$('autopilot-refresh').disabled = true;
    try {
      const result = await this.api('/api/workshop/autopilot'); if (revision !== this.listRevision) return;
      this.entries = new Map((result.autopilots || []).map(item => [item.id, item])); this.renderSaved(); this.refreshActions();
      const chosen = linkedId || this.current?.id || [...this.entries.values()].find(activeAutopilot)?.id || [...this.entries.keys()][0];
      if (chosen && !keepSetup) await this.select(chosen, { link: Boolean(linkedId), preserveSetup: this.settingUp && !linkedId });
      if (!chosen && !this.settingUp) this.setup();
    } catch (error) { this.message(`${linkedId ? 'The linked Autopilot could not be opened. ' : ''}${error.message} Use Refresh to retry.`, true); }
    finally { if (revision === this.listRevision) this.$('autopilot-refresh').disabled = false; }
  }
  renderSaved() {
    const select = this.$('autopilot-saved'), selected = this.current?.id || select.value; select.replaceChildren(node('option', 'Choose a saved Autopilot')); select.options[0].value = '';
    for (const entry of this.entries.values()) { const option = node('option', `${entry.label || 'Autopilot'} · ${entry.status}`); option.value = entry.id; select.append(option); }
    if (this.entries.has(selected)) select.value = selected;
  }
  refreshActions() {
    const busy = [...this.entries.values()].some(activeAutopilot);
    this.$('autopilot-start').disabled = Boolean(this.busy || busy);
    this.hooks.lock?.(busy);
    if (this.settingUp && busy) this.message('Another Autopilot is active. Its progress is available in Saved Autopilot runs.');
  }
  async select(id, { link = true, preserveSetup = false } = {}) {
    const revision = ++this.revision; clearTimeout(this.timer);
    const value = await this.api(`/api/workshop/autopilot/${encodeURIComponent(id)}`); if (revision !== this.revision) return;
    this.settingUp = preserveSetup; this.watch(value, revision);
    if (link) { const address = new URL(location.href); address.searchParams.set('autopilot', id); address.searchParams.delete('job'); window.history.replaceState(window.history.state, '', address); }
  }
  show(value) {
    const changed = this.current?.id !== value.id, previous = this.current;
    this.current = value; this.entries.set(value.id, value); this.renderSaved(); this.refreshActions();
    this.$('autopilot-form').hidden = !this.settingUp; this.$('autopilot-progress-panel').hidden = Boolean(this.settingUp);
    if (changed) { this.$('autopilot-report').hidden = true; this.report = null; }
    this.$('autopilot-run-title').textContent = value.label || 'Your world is unfolding.';
    this.$('autopilot-status').textContent = ({ complete: 'Complete', paused: 'Paused', interrupted: 'Interrupted', failed: 'Needs attention', waiting: 'Waiting', pausing: 'Pausing', queued: 'Queued', running: 'Running' })[value.status] || value.status;
    this.$('autopilot-progress-text').textContent = progressText(value);
    const list = this.$('autopilot-stages'); list.replaceChildren(); const position = value.status === 'complete' ? stages.length : stages.findIndex(([id]) => id === value.stage);
    stages.forEach(([id, label], index) => { const item = node('li', label, index < position ? 'done' : index === position ? 'current' : ''); if (index === position) item.setAttribute('aria-current', 'step'); item.prepend(node('span', index < position ? '✓' : String(index + 1))); list.append(item); });
    const progress = this.$('autopilot-year-progress'); progress.hidden = !['simulation', 'history'].includes(value.stage) || !activeAutopilot(value) || !value.target_year; progress.max = value.target_year || 1; progress.value = value.year || 0;
    const usage = this.$('autopilot-usage'); usage.replaceChildren();
    for (const [label, text] of [['Time used', `${count((value.elapsed_seconds || 0) / 60)} / ${count(value.limits?.max_minutes || 0)} min`], ['Saved data', `${count((value.storage_bytes || 0) / 2 ** 20)} / ${count(value.limits?.max_storage_mb || 0)} MiB`]]) { const item = node('div'); item.append(node('dt', label), node('dd', text)); usage.append(item); }
    this.$('autopilot-pause').hidden = !allowedAutopilotAction(value, 'pause', this.capabilities); this.$('autopilot-pause').disabled = Boolean(this.busy);
    const resume = allowedAutopilotAction(value, 'resume', this.capabilities); this.$('autopilot-resume-form').hidden = !resume; this.$('autopilot-resume').disabled = Boolean(this.busy);
    if (changed || previous?.status !== value.status) { for (const [id, limit] of [['autopilot-resume-hours', (value.limits?.max_minutes || 480) / 60], ['autopilot-resume-storage', (value.limits?.max_storage_mb || 4096) / 1024]]) { this.$(id).value = limit; this.$(id).min = limit; } }
    this.$('autopilot-open-run').hidden = !value.job_id; this.$('autopilot-open-report').hidden = value.status !== 'complete' || !value.report_url;
    this.$('autopilot-banner').hidden = false; this.$('autopilot-banner-text').textContent = `${value.label || 'Autopilot'} · ${this.$('autopilot-status').textContent}${value.stage && value.stage !== 'complete' ? ` · ${stages.find(([id]) => id === value.stage)?.[1] || value.stage}` : ''}`;
    if (!this.settingUp) this.message(value.error || reasonText(value.reason) || (activeAutopilot(value) ? 'You can close the browser. Progress is saved by the local background worker.' : value.status === 'complete' ? 'Ready to read. The report identifies story candidates for film preparation.' : 'The saved plan and completed stages are retained.'), value.status === 'failed');
  }
  watch(value, revision = ++this.revision) {
    clearTimeout(this.timer); this.show(value);
    const anyActive = [...this.entries.values()].some(activeAutopilot);
    if (!shouldPollAutopilot(value, [...this.entries.values()], this.capabilities)) return;
    this.timer = setTimeout(async () => {
      try {
        const next = await this.api(`/api/workshop/autopilot/${encodeURIComponent(value.id)}`); if (revision !== this.revision) return;
        if (!activeAutopilot(value) && anyActive) { const result = await this.api('/api/workshop/autopilot'); if (revision !== this.revision) return; this.entries = new Map((result.autopilots || []).map(item => [item.id, item])); }
        this.watch(next, revision);
        if (value.status !== next.status && !activeAutopilot(next)) await this.hooks.refresh?.();
      } catch (error) { if (revision !== this.revision) return; this.message(`${error.message} Checking again shortly.`, true); this.timer = setTimeout(() => this.watch(value, revision), 2000); }
    }, activeAutopilot(value) ? 1500 : 4000);
  }
  async start(event) {
    event.preventDefault(); if (!this.$('autopilot-form').reportValidity()) return;
    if (!this.hooks.valid()) { this.message('Some world settings are invalid. Close Autopilot and correct the highlighted sidebar settings before starting.', true); return; }
    this.busy = true; this.refreshActions(); this.message('Saving the plan and starting Autopilot…'); let started = false;
    try {
      const draft = this.hooks.draft(); draft.settings = { ...draft.settings, 'run.years': Number(this.$('autopilot-years').value) };
      const fields = { name: this.$('autopilot-name').value, mode: this.$('autopilot-mode').value, seed: this.$('autopilot-seed').value, size: this.$('autopilot-size').value, plates: this.$('autopilot-plates').value, km_per_cell: this.$('autopilot-scale').value, hours: this.$('autopilot-hours').value, gib: this.$('autopilot-storage').value, max_candidates: this.$('autopilot-candidates').value, window_years: this.$('autopilot-window').value };
      const value = await this.api('/api/workshop/autopilot', { body: autopilotPayload(draft, fields) }); started = true; this.settingUp = false; this.watch(value);
      const address = new URL(location.href); address.searchParams.set('autopilot', value.id); address.searchParams.delete('job'); window.history.replaceState(window.history.state, '', address);
    } catch (error) { this.message(error.message, true); }
    finally { this.busy = false; this.refreshActions(); if (started) this.show(this.current); }
  }
  async control(action, body = {}) {
    if (!allowedAutopilotAction(this.current, action, this.capabilities)) return;
    const id = this.current.id, revision = ++this.revision; clearTimeout(this.timer); this.busy = true; this.show(this.current);
    try { const value = await this.api(`/api/workshop/autopilot/${encodeURIComponent(id)}/${action}`, { body }); if (revision === this.revision) this.watch(value, revision); }
    catch (error) { if (revision === this.revision) { this.watch(this.current, revision); this.message(error.message, true); } }
    finally { this.busy = false; this.$('autopilot-pause').disabled = false; this.$('autopilot-resume').disabled = false; this.refreshActions(); }
  }
  async loadReport() {
    const value = this.current; if (!value?.report_url) return;
    this.$('autopilot-open-report').disabled = true; this.message('Opening the saved story report…');
    try { const report = await this.api(safeReportURL(value.report_url)); if (this.current?.id !== value.id) return; this.report = report; this.renderReport(report); this.$('autopilot-report').scrollIntoView({ block: 'start', behavior: 'auto' }); this.message('Story candidates are grounded in the recorded history. Film preparation is a later step.'); }
    catch (error) { this.message(`${error.message} Use Read story report to retry.`, true); }
    finally { this.$('autopilot-open-report').disabled = false; }
  }
  renderReport(report) {
    this.$('autopilot-report').hidden = false;
    this.$('autopilot-report-title').textContent = report.label || report.title || this.current.label || 'The world you made';
    this.$('autopilot-report-summary').textContent = typeof report.summary === 'string' ? report.summary : 'A factual record of the world and its connected story candidates.';
    const download = this.$('autopilot-report-download'); download.href = safeReportURL(this.current.report_download_url || `${this.current.report_url}.md`);
    let reader = this.$('autopilot-story-reader');
    if (!reader) { reader = node('a', 'Open the Stories reader ↗'); reader.id = 'autopilot-story-reader'; reader.target = '_blank'; reader.rel = 'noopener'; download.parentElement.after(reader); }
    reader.href = `/stories.html?${new URLSearchParams({ world: this.current.id })}`;
    const changes = this.$('autopilot-world-changes'); changes.replaceChildren();
    if (report.changes?.initial && report.changes?.final) {
      const table = node('table', undefined, 'autopilot-change-table'), head = node('thead'), header = node('tr');
      for (const label of ['World change', `Year ${count(report.changes.initial.year)}`, `Year ${count(report.changes.final.year)}`]) header.append(node('th', label)); head.append(header); table.append(head);
      const body = node('tbody'); for (const [key, label] of [['population', 'People'], ['settlements', 'Settlements'], ['weighted_cohesion', 'Cultural cohesion']]) { const row = node('tr'); row.append(node('th', label)); for (const end of ['initial', 'final']) row.append(node('td', Number.isFinite(report.changes[end][key]) ? count(report.changes[end][key]) : 'Unavailable')); body.append(row); } table.append(body); changes.append(table);
      changes.append(node('p', `${count(report.changes.founded || 0)} settlements founded · ${count(report.changes.abandoned || 0)} abandoned.`, 'help'));
    }
    const notes = report.limitations || [], scope = report.evidence_scope;
    const scopeText = scope ? `${count(scope.scanned_events)} of ${count(scope.total_events)} recorded events examined. ` : '';
    this.$('autopilot-report-notes').textContent = scopeText + (Array.isArray(notes) ? notes.join(' ') : String(notes));
    const list = this.$('autopilot-story-candidates'); list.replaceChildren();
    for (const candidate of report.candidates || []) {
      const item = node('li', undefined, 'autopilot-story'); item.append(node('span', `STORY CANDIDATE ${candidate.rank || list.children.length + 1}`, 'eyebrow'), node('h4', candidate.title || 'Connected story candidate'), node('p', candidate.summary || ''));
      const facts = node('p', `Years ${count(candidate.year_from)}–${count(candidate.year_to)} · ${count(candidate.events?.length || 0)} recorded events${candidate.score !== undefined ? ` · Story score ${count(candidate.score)}` : ''}`, 'help'); item.append(facts);
      if (candidate.reasons?.length) { const reasons = node('ul', undefined, 'autopilot-story-reasons'); for (const reason of candidate.reasons) reasons.append(node('li', reason)); item.append(reasons); }
      item.append(node('p', candidate.readiness === 'ready_for_preparation' ? 'Ready for film preparation' : 'Needs more story evidence', 'autopilot-film-status'));
      if (candidate.film_handoff?.requires?.length) item.append(node('p', `Next: ${candidate.film_handoff.requires.map(value => String(value).replaceAll('_', ' ')).join('; ')}.`, 'help'));
      const evidence = node('details', undefined, 'autopilot-evidence'); evidence.append(node('summary', 'Read the source events'));
      const events = node('ol'); for (const event of candidate.events || []) { const entry = node('li'); entry.append(node('span', `Year ${count(event.year)} · ${String(event.type).replaceAll('_', ' ')}`, 'history-year'), node('p', event.text || 'Recorded event'), node('span', `Run ${event.citation?.run_id ?? report.run_id} · Event ${event.citation?.event_id ?? event.event_id}`, 'history-citation')); const why = this.capabilities.explanations && this.hooks.whyButton?.(this.current.job_id, event); if (why) entry.append(why); events.append(entry); } evidence.append(events); item.append(evidence);
      list.append(item);
    }
    if (!list.children.length) list.append(node('li', report.empty_reason || 'This history did not produce enough connected events for a story candidate. The kept history remains available to read.', 'autopilot-quiet'));
  }
}
