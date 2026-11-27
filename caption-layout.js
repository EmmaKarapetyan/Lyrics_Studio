// Shared by the DOM preview and canvas recorder. All coordinates are picture pixels.
export const FONT_FAMILIES = {
  sans: '"Studio Sans", "Studio Armenian", sans-serif',
  serif: '"Studio Serif", "Studio Armenian Serif", serif'
};
export const positionOf = (cue, style) => ({ x: cue.x ?? style.x, y: cue.y ?? style.y });
export const fontOf = (cue, style) => FONT_FAMILIES[cue.font ?? style.font] || FONT_FAMILIES.sans;
export const overlaps = (a, b) => a.start < b.end - 1e-7 && b.start < a.end - 1e-7;
export function assignLanes(cues) {
  const ids = new Set();
  for (const cue of cues) {
    if (!cue.id || ids.has(cue.id)) cue.id = crypto.randomUUID();
    ids.add(cue.id);
  }
  for (const cue of [...cues].sort((a, b) => a.start - b.start)) {
    if (Number.isInteger(cue.lane) && cue.lane >= 0) continue;
    cue.lane = 0;
    while (cues.some(other => other !== cue && other.lane === cue.lane && overlaps(cue, other))) cue.lane++;
  }
  return cues;
}
export function keepInside(middle, size, start, length, margin) {
  const low = start + margin + size / 2, high = start + length - margin - size / 2;
  return low > high ? start + length / 2 : Math.min(high, Math.max(low, middle));
}
export function captionLayouts(ctx, cues, style, width, height, scale = 1) {
  const margin = height * .02;
  const ordered = [...cues].sort((a, b) => a.start - b.start || String(a.id).localeCompare(String(b.id)));
  const result = [];
  for (const cue of ordered) {
    const family = fontOf(cue, style), position = positionOf(cue, style);
    const padX = style.box ? 12 * scale : 0, padY = style.box ? 6 * scale : 0;
    const maxWidth = Math.max(1, Math.min(width * ((cue.width ?? 80) / 100), width - margin * 2 - padX * 2));
    let size = (cue.size ?? style.size) * scale, lines, textWidth, boxHeight;
    const measure = () => {
      ctx.font = `800 ${size}px ${family}`;
      lines = [];
      for (const paragraph of String(cue.text).split('\n')) {
        let line = '';
        for (const word of paragraph.split(/\s+/)) {
          const candidate = line ? `${line} ${word}` : word;
          if (ctx.measureText(candidate).width <= maxWidth) { line = candidate; continue; }
          if (line) lines.push(line);
          line = '';
          for (const letter of word) {
            if (line && ctx.measureText(line + letter).width > maxWidth) { lines.push(line); line = ''; }
            line += letter;
          }
        }
        lines.push(line);
      }
      textWidth = Math.max(0, ...lines.map(line => ctx.measureText(line).width));
      boxHeight = lines.length * size * 1.2 + padY * 2;
    };
    measure();
    while (boxHeight > height - margin * 2 && size > scale) { size *= .9; measure(); }
    const boxWidth = textWidth + padX * 2;
    const x = keepInside(position.x / 100 * width, boxWidth, 0, width, margin);
    let y = keepInside(position.y / 100 * height, boxHeight, 0, height, margin);
    // Earlier cues retain their position. Later intersecting cues stack upward; use space
    // below if necessary. Saved coordinates and timeline lanes are never changed.
    const collides = center => result.some(r => Math.abs(x - r.x) < (boxWidth + r.boxWidth) / 2 + 4 * scale - 1e-6 && Math.abs(center - r.y) < (boxHeight + r.boxHeight) / 2 + 4 * scale - 1e-6);
    if (collides(y)) {
      const candidates = result.flatMap(r => [r.y - (r.boxHeight + boxHeight) / 2 - 4 * scale, r.y + (r.boxHeight + boxHeight) / 2 + 4 * scale]);
      const valid = candidates.filter(v => v - boxHeight / 2 >= margin && v + boxHeight / 2 <= height - margin && !collides(v));
      valid.sort((a, b) => (a <= y ? 0 : 1) - (b <= y ? 0 : 1) || Math.abs(a - y) - Math.abs(b - y));
      if (valid.length) y = valid[0];
    }
    result.push({ cue, family, size, lines, x, y, boxWidth, boxHeight, padX, padY });
  }
  return result;
}
