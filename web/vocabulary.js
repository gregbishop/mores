// The wire vocabulary includes customs invented after the seed schema.
const escape = (value) => String(value).replace(/[&<>"']/g, (character) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
})[character]);

export function learnVocabulary(vocabulary, definitions) {
  for (const definition of definitions || []) {
    vocabulary.set(`${definition.dimension}:${definition.id}`, definition.label);
  }
}

export function customsPanel(schema, traits, vocabulary) {
  return schema.dimensions.map((dimension, index) => {
    const id = traits[index];
    const label = vocabulary.get(`${dimension.name}:${id}`)
      ?? dimension.values[id] ?? `${dimension.name}#${id}`;
    return `<div class="custom"><span>${escape(dimension.name.replace(/_/g, " "))}</span>`
      + `<b>${escape(label)}</b></div>`;
  }).join("");
}
