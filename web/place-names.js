// Names are server-owned projections. Numeric keys remain identity metadata.
const recordedName = value => typeof value === 'string' && value.trim() && !/^settlement\s+\d+$/i.test(value.trim()) ? value.trim() : null;

export function settlementName(place, names = {}) {
  const record = place && typeof place === 'object' ? place : { id: place };
  return recordedName(record.name) || recordedName(record.label) || recordedName(names[record.id]) || 'Unnamed settlement';
}

export function settlementNameAt(frames, id, index, legacySeed) {
  const end = Math.min(Math.floor(index), frames.length - 1);
  const name = recordedName(frames[end]?.names?.[id]);
  if (name) return name;
  for (let i = end; i >= 0; i--) {
    const place = frames[i].settlements?.find(item => item.id === id);
    if (place) {
      const name = settlementName(place, frames[i].names);
      return name === 'Unnamed settlement' && legacySeed !== undefined ? legacySettlementName(legacySeed, id) : name;
    }
  }
  return 'Unnamed settlement';
}

export function settlementNameAtYear(frames, id, year, legacySeed) {
  return settlementNameAt(frames, id, frames.findLastIndex(frame => frame.year <= year), legacySeed);
}

// Compatibility with the unchanged original viewer process. Modern readers use
// server projections; this consumes no simulation randomness or future frames.
export function legacySettlementName(seed, id) {
  if (!Number.isSafeInteger(seed) || !Number.isSafeInteger(id) || id < 0) return 'Unnamed settlement';
  const syllables = ['ba','bel','cor','dar','el','fen','gal','hal','is','jor','ka','lor','mar','nel','or','pel','qua','ren','sar','tor','ul','val','wen','xel','yor','zan','bir','dor','fal','mir','nal','rin'];
  let value = ((BigInt(seed) % 32768n) + 32768n) % 32768n + BigInt(id) * 4051n;
  const parts = [];
  while (value > 0n) { parts.push(syllables[Number(value % 32n)]); value /= 32n; }
  while (parts.length < 3) parts.push(syllables[0]);
  const name = parts.reverse().join(''); return name[0].toUpperCase() + name.slice(1);
}

export const escapeHTML = value => String(value).replace(/[&<>"']/g, character => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[character]);
