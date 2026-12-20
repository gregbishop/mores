// Era facts arrive with each settlement, so replay uses that year's knowledge.
const escape = (value) => String(value).replace(/[&<>"']/g, (character) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
})[character]);
const dimensionName = (name) => escape(name.replace(/_/g, " "));

export function eraPanel(settlement, history, year) {
  const era = settlement.era;
  if (!era) return "";

  const crafts = era.crafts.map((craft) =>
    `<div class="row"><span>${dimensionName(craft.dimension)}</span>` +
    `<b>tier ${craft.tier}</b></div>`,
  ).join("");
  const changes = history.filter((event) => event.year <= year).slice(-6);
  const timeline = changes.length
    ? changes.map((event) => {
      const loss = event.to < event.from;
      return `<div class="era-change ${loss ? "loss" : "advance"}">` +
        `year ${event.year} — ${loss ? "fell back to" : "entered"} ${escape(event.to_name)}` +
        `<span class="muted"> · ${dimensionName(event.dimension)}</span></div>`;
    }).join("")
    : '<p class="muted">no age changes in the available history.</p>';

  return `<section class="era-section" aria-label="earned era">` +
    `<h3>earned age</h3><p class="era-name">${escape(era.name)}</p>` +
    crafts + '<p class="muted">The least advanced dominant craft sets the age.</p>' +
    `<h3>recent age changes</h3>${timeline}</section>`;
}
