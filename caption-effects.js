// Shared, deterministic transforms for the editor and the export renderer.
export const CAPTION_EFFECTS = Object.freeze({
  none: "None",
  fade: "Fade",
  rise: "Slide up",
  fall: "Slide down",
  bounce: "Bounce",
  zoom: "Zoom",
  pop: "Soft pop",
});

export const START_ONLY_EFFECTS = Object.freeze({
  typewriter: "Typewriter",
  wordReveal: "Word Reveal",
  blurIn: "Blur In",
  wipeIn: "Wipe In",
  softGlow: "Soft Glow",
  tiltIn: "Tilt In",
  underlineDraw: "Underline Draw",
});

export const END_ONLY_EFFECTS = Object.freeze({
  blurOut: "Blur Out",
  wipeOut: "Wipe Out",
  letterErase: "Letter Erase",
});

export function isCaptionEffect(value, key) {
  if (typeof value !== "string") return false;
  if (key === "startEffect" && Object.hasOwn(START_ONLY_EFFECTS, value)) return true;
  if (key === "endEffect" && Object.hasOwn(END_ONLY_EFFECTS, value)) return true;
  return Object.hasOwn(CAPTION_EFFECTS, value);
}

export function effectDurations(cue, inherited) {
  const length = Math.max(0, cue.end - cue.start);
  const automatic = Math.min(0.28, length * 0.22);
  const start = (cue.startEffect ?? inherited.startEffect) === "none" ? 0 : cue.startDuration ?? automatic;
  const end = (cue.endEffect ?? inherited.endEffect) === "none" ? 0 : cue.endDuration ?? automatic;
  // A handle moved while the effects were compressed sets the split until both fit.
  if (start + end > length && start && end) {
    if (cue.durationPriority === "startDuration" && start < length) {
      return { start, end: length - start, limited: true };
    }
    if (cue.durationPriority === "endDuration" && end < length) {
      return { start: length - end, end, limited: true };
    }
  }
  const factor = start + end > length ? length / (start + end) : 1;
  return { start: start * factor, end: end * factor, limited: factor < 1 };
}

export function captionEffectFrame(cue, inherited, time, height) {
  const duration = cue.end - cue.start;
  const idle = { opacity: 1, offsetY: 0, scale: 1 };
  if (!(duration > 0) || !Number.isFinite(time)) return idle;
  const timing = effectDurations(cue, inherited);
  const entering = time < cue.start + timing.start;
  const edge = entering ? timing.start : timing.end;
  if (!edge) return idle;
  const distance = entering ? time - cue.start : cue.end - time;
  if (distance >= edge) return idle;
  const key = entering ? "startEffect" : "endEffect";
  const mode = cue[key] ?? inherited[key];
  const progress = Math.max(0, distance / edge);
  if (entering && mode === "blurIn") return { ...idle, blur: (1 - progress) ** 2 };
  if (entering && (mode === "typewriter" || mode === "wordReveal")) {
    return { ...idle, reveal: mode, progress };
  }
  if (mode === "blurOut") return { ...idle, blur: 1 - progress, textOpacity: progress };
  if (mode === "wipeIn") return { ...idle, wipeRight: progress };
  if (mode === "wipeOut") return { ...idle, wipeLeft: 1 - progress };
  if (mode === "softGlow") return { ...idle, glow: (1 - progress) ** 2 };
  if (mode === "tiltIn") return { ...idle, tilt: -0.075 * (1 - progress) ** 2 };
  if (mode === "letterErase") return { ...idle, reveal: "typewriter", progress };
  if (mode === "underlineDraw") return { ...idle, underline: progress };
  if (mode === "fade") return { ...idle, opacity: progress };
  if (!isCaptionEffect(mode) || mode === "none") return idle;
  const remaining = (1 - progress) ** 3;
  const frame = { ...idle, opacity: 1 - 0.35 * remaining };
  if (mode === "rise" || mode === "fall") {
    const direction = (mode === "rise") === entering ? 1 : -1;
    frame.offsetY = direction * height * 0.032 * remaining;
  } else if (mode === "bounce") {
    frame.offsetY = -height * 0.045 * Math.abs(Math.cos(progress * Math.PI * 1.5)) * (1 - progress) ** 2;
  } else {
    frame.scale = mode === "zoom" ? 1 + 0.22 * remaining : 1 - 0.14 * remaining;
  }
  return frame;
}

// Older projects stored one preset. Only Fade animated both ends.
export function readCaptionEffects(source) {
  const result = {};
  if (["none", "fade", "rise", "pop"].includes(source.effect)) {
    result.startEffect = source.effect;
    result.endEffect = source.effect === "fade" ? "fade" : "none";
  }
  for (const key of ["startEffect", "endEffect"]) {
    if (isCaptionEffect(source[key], key)) result[key] = source[key];
  }
  return result;
}
