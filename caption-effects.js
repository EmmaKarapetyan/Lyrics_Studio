// Shared, deterministic transforms for the editor and the export renderer.
export const CAPTION_EFFECTS = Object.freeze({
  none: "None",
  fade: "Fade in & out",
  rise: "Slide up",
  pop: "Soft pop",
});

export function isCaptionEffect(value) {
  return typeof value === "string" && Object.hasOwn(CAPTION_EFFECTS, value);
}

export function captionEffectFrame(cue, inherited, time, height) {
  const mode = isCaptionEffect(cue.effect) ? cue.effect : inherited;
  const duration = cue.end - cue.start;
  if (!isCaptionEffect(mode) || mode === "none" || !Number.isFinite(time) || !(duration > 0)) {
    return { opacity: 1, offsetY: 0, scale: 1 };
  }
  const clamp = x => Math.max(0, Math.min(1, x));
  // Keep a fully readable hold, even for short cues.
  const edge = Math.min(0.28, duration * 0.22);
  const incoming = clamp((time - cue.start) / edge);
  if (mode === "fade") {
    return { opacity: Math.min(incoming, clamp((cue.end - time) / edge)), offsetY: 0, scale: 1 };
  }
  const remaining = (1 - incoming) ** 3;
  return {
    opacity: 0.65 + 0.35 * (1 - remaining),
    offsetY: mode === "rise" ? height * 0.032 * remaining : 0,
    scale: mode === "pop" ? 1 - 0.14 * remaining : 1,
  };
}
