// Shared by the DOM preview and canvas recorder. All coordinates are picture pixels.
export const FONT_FAMILIES = {
  webstart: '"Studio Webstart", "Studio Sans", "Studio Armenian", sans-serif',
  kelvinch: '"Studio Kelvinch", "Studio Armenian Serif", serif',
  bainsley: '"Studio Bainsley", "Studio Armenian", sans-serif',
  openGost: '"Studio OpenGOST", "Studio Sans", "Studio Armenian", sans-serif',
  tiny5duo: '"Studio Tiny5 Duo", "Studio Sans", "Studio Armenian", sans-serif',
  armenianCondensed: '"Studio Armenian Condensed", "Studio Sans", sans-serif',
  sans: '"Studio Sans", "Studio Armenian", sans-serif',
  serif: '"Studio Serif", "Studio Armenian Serif", serif',
  mardoto: '"Studio Mardoto", "Studio Armenian", sans-serif',
  armenianMono: '"Studio Armenian Mono", "Studio Armenian", monospace',
  handjet: '"Studio Handjet", "Studio Armenian", sans-serif',
  typewriter: '"Studio Typewriter", "Studio Armenian", monospace',
  montserrat: '"Studio Montserrat", "Studio Armenian", sans-serif',
  oswald: '"Studio Oswald", "Studio Armenian", sans-serif',
  mono: '"Studio Mono", "Studio Armenian", monospace',
  comfortaa: '"Studio Comfortaa", "Studio Armenian", sans-serif',
  playfair: '"Studio Playfair", "Studio Armenian Serif", serif',
  script: '"Studio Script", "Studio Armenian Serif", cursive'
};
export const FONT_NAMES = { mardoto: "Mardoto — modern", sans: "Noto Sans", serif: "Noto Serif", armenianMono: "DejaVu Mono — monospaced", typewriter: "TT2020 — vintage typewriter", handjet: "Handjet — dotted display", montserrat: "Montserrat", oswald: "Oswald", mono: "Roboto Mono", comfortaa: "Comfortaa", playfair: "Playfair Display", script: "Dancing Script" };
Object.assign(FONT_NAMES, { webstart: "Webstart Armenian — everyday", kelvinch: "Kelvinch — classic serif", bainsley: "Bainsley — soft & rounded", openGost: "OpenGOST Armenian — industrial", tiny5duo: "Tiny5 Duo — retro pixel", armenianCondensed: "Noto Sans Armenian Condensed — fast lines" });
export const ARMENIAN_FONT_IDS = ["webstart", "kelvinch", "bainsley", "openGost", "tiny5duo", "armenianCondensed", "typewriter"];
export const LATIN_FONT_IDS = ["montserrat", "oswald", "mono", "comfortaa", "playfair", "script"];
export const FONT_SAMPLE = "«Բարև, ո՞նց ես։ Ե՛կ երգենք» · Verse 1";
export const FONT_NOTES = { webstart: "Light, regular, bold and black faces; italic uses browser synthesis.", kelvinch: "Real regular, bold, italic and bold italic faces; intermediate weights use the closest face.", bainsley: "Real regular, bold, italic and bold italic faces; intermediate weights use the closest face.", openGost: "Type B v0.7 ships Regular only. Bold and italic use browser synthesis.", tiny5duo: "Variable weight with separate regular and italic faces.", armenianCondensed: "Real regular, semibold, bold and extra bold faces. Italic uses browser synthesis; English uses Noto Sans.", typewriter: "Original regular typewriter face; bold and italic use browser synthesis.", mardoto: "Saved-project font: regular, bold, black and italic faces.", armenianMono: "Saved-project font: regular and bold faces.", handjet: "Saved-project font with variable weight." };
export const positionOf = (cue, style) => ({ x: cue.x ?? style.x, y: cue.y ?? style.y });
export const fontOf = (cue, style) => FONT_FAMILIES[cue.font ?? style.font] || FONT_FAMILIES.sans;
export const fontSpec = (cue, style, size) => `${(cue.italic ?? style.italic) ? "italic " : ""}${cue.weight ?? style.weight ?? 800} ${size}px ${fontOf(cue, style)}`;
export const overlaps = (a, b) => a.start < b.end - 1e-7 && b.start < a.end - 1e-7;
export function laneConflicts(cues) {
  return cues.some((cue, index) => cues.slice(index + 1).some(other => cue.lane === other.lane && overlaps(cue, other)));
}
// Reserve untouched cues first. Only cues changed by this action may take a new lane.
export function resolveLanes(cues, changedIds = new Set(cues.map(cue => cue.id))) {
  const resolved = cues.map(cue => ({ ...cue }));
  const placed = resolved.filter(cue => !changedIds.has(cue.id));
  for (const cue of resolved.filter(cue => changedIds.has(cue.id))) {
    if (placed.some(other => cue.lane === other.lane && overlaps(cue, other))) {
      cue.lane = 0;
      while (placed.some(other => cue.lane === other.lane && overlaps(cue, other))) cue.lane++;
    }
    placed.push(cue);
  }
  return resolved;
}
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
const graphemeSegmenter = new Intl.Segmenter(undefined, { granularity: "grapheme" });
export const graphemes = text => [...graphemeSegmenter.segment(text)].map(part => part.segment);

function placeCaptions(ctx, cues, style, width, height, scale) {
  const ordered = [...cues].sort((a, b) => a.start - b.start || String(a.id).localeCompare(String(b.id)));
  const result = [];
  for (const cue of ordered) {
    const family = fontOf(cue, style), position = positionOf(cue, style);
    // Width is the physical outer box, including padding. Text never resizes to fit.
    const boxWidth = width * Math.min(100, Math.max(1, cue.width ?? style.width ?? 80)) / 100;
    // Painting a background must not change the text's usable horizontal width.
    const padX = 0, padY = style.box ? 6 * scale : 0;
    const maxWidth = Math.max(.01, boxWidth - padX * 2);
    const size = (cue.size ?? style.size) * scale;
    let lines, textWidth, boxHeight;
    const measure = () => {
      ctx.font = fontSpec(cue, style, size);
      lines = [];
      for (const paragraph of String(cue.text).split('\n')) {
        let line = '';
        for (const word of paragraph.split(/\s+/)) {
          const candidate = line ? `${line} ${word}` : word;
          if (ctx.measureText(candidate).width <= maxWidth) { line = candidate; continue; }
          if (line) lines.push(line);
          line = '';
          for (const letter of graphemes(word)) {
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
    const x = position.x / 100 * width, y = position.y / 100 * height;
    let widestGlyph = 0;
    for (const glyph of new Set(graphemes(String(cue.text)))) widestGlyph = Math.max(widestGlyph, ctx.measureText(glyph).width);
    const glyphOverflow = widestGlyph > maxWidth + .01;
    const tooTall = boxHeight > height + .01;
    const offFrame = x - boxWidth / 2 < -.01 || x + boxWidth / 2 > width + .01 || y - boxHeight / 2 < -.01 || y + boxHeight / 2 > height + .01;
    const overflow = glyphOverflow || offFrame;
    const requiredWidth = Math.max(1, Math.ceil(widestGlyph / width * 100));
    // Exact anchors allow intentional overlap. Later cues paint above earlier cues.
    // Content outside its box or the picture is clipped by both renderers.
    result.push({ cue, family, size, lines, x, y, boxWidth, boxHeight, padX, padY, overflow, glyphOverflow, tooTall, offFrame, requiredWidth });
  }
  return result;
}

export function captionLayouts(ctx, cues, style, width, height, scale = 1) {
  // Lay out in the same design space, then scale geometry. Re-measuring at larger
  // fullscreen/export font sizes can otherwise change wrapping at word boundaries.
  if (Math.abs(scale - 1) > 1e-9) {
    const layouts = captionLayouts(ctx, cues, style, width / scale, height / scale);
    return layouts.map(layout => {
      const result = { ...layout };
      for (const key of ["x", "y", "size", "boxWidth", "boxHeight", "padX", "padY"]) result[key] *= scale;
      return result;
    });
  }
  return placeCaptions(ctx, cues, style, width, height, scale);
}
