// A retained record from the future cannot describe an earlier playhead.
export function settlementAt(frames, id, index) {
  for (let i = Math.min(Math.floor(index), frames.length - 1); i >= 0; i--) {
    const found = frames[i].settlements.find((settlement) => settlement.id === id);
    if (found) return found;
  }
  return null;
}
