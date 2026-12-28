import { SessionStore, sessionKey } from "./session-store.js";
import { encodeFrames } from "./frame-encoder.js";
// Lyrics Studio: a browser-only editor for timed lyrics.
//
// Everything runs on the user's device:
// - AI timing: forced alignment of the known lyrics with Meta's MMS model (transformers.js,
//   WebAssembly) in a background thread, see aligner-worker.js and align.js
// - the timeline editor
// - video export: frames and captions share explicit timestamps through WebCodecs;
//   FFmpeg compiled to WebAssembly adds the original audio and writes the MP4

import { graphemes, captionLayouts, assignLanes, overlaps, laneConflicts, resolveLanes, positionOf, fontOf, fontSpec, FONT_FAMILIES, FONT_NAMES, ARMENIAN_FONT_IDS, LATIN_FONT_IDS, FONT_SAMPLE, FONT_NOTES } from "./caption-layout.js";
import { CAPTION_EFFECTS, START_ONLY_EFFECTS, END_ONLY_EFFECTS, isCaptionEffect, readCaptionEffects, effectDurations, captionEffectFrame } from "./caption-effects.js";
import { tokenizeLines, ctcAlign, lineConfidence } from "./align.js";

const STORAGE_KEY = sessionKey(location.pathname);
const sessionStore = new SessionStore(STORAGE_KEY, location.pathname.includes("/preview/") ? "lyricsStudio.session.v1.qa-preview" : null);
const STEPS_HIDDEN_KEY = "lyricsStudio.stepsHidden";
// Size of the exported video when the source is an audio file (lyrics on a black background)
const AUDIO_EXPORT_WIDTH = 1920, AUDIO_EXPORT_HEIGHT = 1080;

// ---------------------------------------------------------------------------
// State
// ---------------------------------------------------------------------------

// Each block is one subtitle line: { text, start, end, x, y, size?, width? }.
// start and end are in seconds; x and y are the centre of the text in % of the video frame.
let blocks = [];
const renderedCaptionSizes = new Map();
const overflowingCaptions = new Set();
let selected = -1;
// While the video seeks to a line the user picked, keep that line selected instead of
// the one that happens to be under the playhead during the seek.
let selectionOverride = -1, selectionToken = 0;
let drag = null;
let timelineScale = 60; // pixels per second
let mediaFile = null, mediaUrl = null;
let inlineCaptionHeight = 0, fullscreenTransition = false, lastAudibleVolume = 1;
let projectRevision = 0, aiBusy = false, exportController = null, linePlaybackEnd = null;
let refreshSongMode = () => {};
let savedMediaName = ""; // file name from a restored session or project, shown as a reminder
let manualDraft = [], manualSelected = -1;
const style = { x: 50, y: 86, font: "webstart", weight: 800, italic: false, size: 36, width: 80, color: "#ffffff", outline: "#000000", outlineWidth: 0, box: false, boxColor: "#000000", boxOpacity: 0.35, startEffect: "none", endEffect: "none" };
const DEFAULT_STYLE = Object.freeze({ ...style });

const $ = id => document.getElementById(id);
const media = $("media"), lyrics = $("lyrics"), video = $("video"), overlay = $("overlay"), tracks = $("tracks");
const timelineBox = document.querySelector(".timeline");

// ---------------------------------------------------------------------------
// Small helpers
// ---------------------------------------------------------------------------

const fmt = t => {
  const ticks = Math.round(Math.max(0, Number(t) || 0) * 100);
  return `${String(Math.floor(ticks / 6000)).padStart(2, "0")}:${String(Math.floor(ticks / 100) % 60).padStart(2, "0")}.${String(ticks % 100).padStart(2, "0")}`;
};

// The lyric lines from the Lyrics box. Section tags such as "[Chorus]" (common in lyrics from AI
// song tools) are not sung, so they are skipped.
const lyricLines = () => lyrics.value.split(/\r?\n/).map(line => line.trim()).filter(line => line && !/^\[[^\]]*\]$/.test(line));
const shorten = (s, n = 40) => { s = String(s).replace(/\s+/g, " ").trim(); return s.length > n ? s.slice(0, n - 1) + "…" : s; };
const baseName = name => String(name || "").replace(/\.[^.]+$/, "").trim() || "lyrics";

function storageGet(key) {
  try { return localStorage.getItem(key); } catch { return null; }
}

function storageSet(key, value) {
  try { localStorage.setItem(key, value); return true; } catch { return false; } // storage full or disabled
}

function status(text, percent = null) {
  $("status").textContent = text;
  if (percent !== null) $("progress").style.width = Math.max(0, Math.min(100, percent)) + "%";
}

// Length of the song: the media duration, or the end of the last line if no media is loaded yet.
function duration() {
  const ends = blocks.map(b => b.end).filter(Number.isFinite);
  return Math.max(Number.isFinite(video.duration) ? video.duration : 0, ...ends, 0) || 60;
}

function clampBlock(b) {
  b.start = Math.max(0, Number.isFinite(b.start) ? b.start : 0);
  b.end = Number.isFinite(b.end) && b.end > b.start ? b.end : b.start + .05;
  for (const key of ["x", "y"]) {
    if (Number.isFinite(b[key])) b[key] = Math.min(95, Math.max(5, b[key]));
    else delete b[key];
  }
}

// Validation preserves overlaps, saved order and canonical times, even with shorter media.
function normalizeBlocks() { blocks.forEach(clampBlock); assignLanes(blocks); }

function sanitizeBlocks(list) {
  if (!Array.isArray(list)) return [];
  return resolveLanes(assignLanes(list.filter(b => b && typeof b === "object").map(source => {
    const b = { text: String(source.text ?? ""), start: Number(source.start), end: Number(source.end) };
    for (const key of ["x", "y", "size", "width"]) {
      if (typeof source[key] === "number" && Number.isFinite(source[key])) b[key] = source[key];
    }
    clampBlock(b);
    if (b.size !== undefined) b.size = Math.min(160, Math.max(12, b.size));
    if (b.width !== undefined) b.width = Math.min(100, Math.max(1, b.width));
    if (source.font in FONT_FAMILIES) b.font = source.font;
    if ([400, 600, 800].includes(source.weight)) b.weight = source.weight;
    if (typeof source.italic === "boolean") b.italic = source.italic;
    if (typeof source.id === "string") b.id = source.id;
    if (Number.isInteger(source.lane) && source.lane >= 0) b.lane = Math.min(source.lane, 1000);
    Object.assign(b, readCaptionEffects(source));
    for (const key of ["startDuration", "endDuration"]) {
      if (Number.isFinite(source[key]) && source[key] > 0) b[key] = source[key];
    }
    if (["startDuration", "endDuration"].includes(source.durationPriority) && b[source.durationPriority]) {
      b.durationPriority = source.durationPriority;
    }
    if (source.unsure === true) b.unsure = true;
    return b;
  })));
}

function mismatchWarning() {
  return Number.isFinite(video.duration) && blocks.some(b => b.end > video.duration + .01)
    ? " Some cue times exceed this media's length. Saved times were preserved; attach the intended source." : "";
}

function escapeHtml(s) { return String(s).replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;").replaceAll("'", "&#39;"); }

function hexToRgb(hex) {
  const clean = hex.replace('#', '');
  const full = clean.length === 3 ? clean.split('').map(c => c + c).join('') : clean;
  const num = parseInt(full, 16);
  return `${(num >> 16) & 255}, ${(num >> 8) & 255}, ${num & 255}`;
}

// ---------------------------------------------------------------------------
// Undo and redo
// ---------------------------------------------------------------------------

// Every change to the lines or to the Global style first saves the previous state here, so it can be undone.
const undoStack = [], redoStack = [];
const snapshot = () => JSON.stringify({ blocks, style, lyrics: lyrics.value, savedMediaName, manualDraft, manualSelected, selected });

function pushUndo(state = snapshot()) {
  projectRevision++;
  if (undoStack.at(-1) === state) return;
  undoStack.push(state);
  if (undoStack.length > 100) undoStack.shift();
  redoStack.length = 0;
  updateUndoButtons();
}

function restoreBlocks(state) {
  const saved = JSON.parse(state);
  projectRevision++;
  blocks = saved.blocks;
  if (typeof saved.lyrics === "string") lyrics.value = saved.lyrics;
  if (typeof saved.savedMediaName === "string") savedMediaName = saved.savedMediaName;
  manualDraft = saved.manualDraft || [];
  manualSelected = saved.manualSelected ?? -1;
  selected = saved.selected ?? -1;
  renderManualDraft();
  applyStyle(saved.style);
  if (saved.page) restorePage(saved.page); // a step saved by Clear (see pageSnapshot)
  if (selected >= blocks.length) selected = blocks.length - 1;
  renderAll();
  // A numeric field can retain focus across history navigation. Its next edit
  // must start from the restored project, not from an earlier focus session.
  styleEditTarget = null;
  fieldSnapshot = null;
  numberFieldEdits.get(document.activeElement)?.();
}

// Going back to a step saved by Clear must save the whole page too, so Redo can clear it again.
const sameKindOfSnapshot = state => JSON.parse(state).page ? pageSnapshot() : snapshot();

function undo() {
  const current = snapshot();
  // A saved state can equal the current one, for example when a field got focus but was not changed.
  while (undoStack.length && undoStack.at(-1) === current) undoStack.pop();
  if (!undoStack.length) { updateUndoButtons(); return status("Nothing to undo."); }
  const state = undoStack.pop();
  redoStack.push(sameKindOfSnapshot(state));
  restoreBlocks(state);
  updateUndoButtons();
  status("Undone. Press Redo to go forward again.");
}

function redo() {
  if (!redoStack.length) return status("Nothing to redo.");
  const state = redoStack.pop();
  undoStack.push(sameKindOfSnapshot(state));
  restoreBlocks(state);
  updateUndoButtons();
  status("Redone.");
}

function updateUndoButtons() {
  $("undo").disabled = $("floatUndoButton").disabled = !undoStack.length;
  $("redo").disabled = $("floatRedoButton").disabled = !redoStack.length;
}

$("undo").onclick = $("floatUndoButton").onclick = undo;
$("redo").onclick = $("floatRedoButton").onclick = redo;
// When the page is scrolled down and the Undo button at the top is out of view, a copy of Undo and
// Redo floats in the corner of the screen.
new IntersectionObserver(([entry]) => $("floatUndo").classList.toggle("hidden", entry.isIntersecting)).observe($("undo"));

// Text and number fields: remember the lines when a field gets focus and save them as an undo
// step on the first change, so one Undo reverts the whole edit of that field.
let fieldSnapshot = null;
document.addEventListener("focusin", e => {
  fieldSnapshot = e.target.matches?.("input, textarea") && e.target.closest("#inspector, #editBlockList, #manualEditor, #lyrics") ? snapshot() : null;
});
document.addEventListener("input", e => {
  if (e.target.closest?.("#inspector, #editBlockList, #manualEditor, #lyrics, #stylePanel")) projectRevision++;
  if (fieldSnapshot && e.target.closest?.("#inspector, #editBlockList, #manualEditor, #lyrics")) {
    pushUndo(fieldSnapshot);
    fieldSnapshot = null;
  }
}, true);

// Asks before AI timing or Split evenly replaces lines the user may have corrected by hand.
function confirmReplace() {
  return !blocks.length || confirm(`This replaces your ${blocks.length} timed lines. You can undo it afterwards. Continue?`);
}

// ---------------------------------------------------------------------------
// Loading the video or song
// ---------------------------------------------------------------------------

media.onchange = () => {
  const file = media.files?.[0];
  if (file) loadMedia(file);
};

// Optional vocals-only file (for example a stem from Suno). AI timing listens to it instead of the
// full song, because music under the voice is the main reason timing goes wrong.
let vocalsFile = null;
$("vocals").onchange = () => {
  vocalsFile = $("vocals").files?.[0] || null;
  if (vocalsFile) status(`AI timing will listen to "${vocalsFile.name}". The video keeps the full song.`);
};

let mediaLoadToken = 0;
async function loadMedia(file) {
  if (exportController) return status("Cancel the export before changing the source.");
  const token = ++mediaLoadToken;
  const candidateUrl = URL.createObjectURL(file), candidate = document.createElement("video");
  candidate.preload = "auto";
  candidate.muted = true;
  let valid = false;
  try {
    valid = await new Promise(resolve => {
      const finish = value => { clearTimeout(timer); candidate.onloadeddata = candidate.onerror = null; resolve(value); };
      const timer = setTimeout(() => finish(false), 20000);
      candidate.onloadeddata = () => finish(Number.isFinite(candidate.duration) && candidate.duration > 0);
      candidate.onerror = () => finish(false);
      candidate.src = candidateUrl;
    });
  } finally {
    candidate.removeAttribute("src"); candidate.load();
  }
  if (!valid || token !== mediaLoadToken || exportController) {
    URL.revokeObjectURL(candidateUrl);
    if (!valid && token === mediaLoadToken) {
      media.value = "";
      status(`This browser cannot play ${file.name}. Try an MP4 video or an MP3 song.${mediaFile ? " Your previous source is still attached." : ""}`, 0);
    }
    return false;
  }
  projectRevision++;
  linePlaybackEnd = null;
  if (tap) finishTapAlong(false);
  const expectedName = savedMediaName;
  // A vocals file from the previous song would time the wrong song.
  const clearedVocals = Boolean(vocalsFile);
  if (clearedVocals) {
    vocalsFile = null;
    $("vocals").value = "";
  }
  sourceFrameRate = null;
  mediaFile = file;
  savedMediaName = file.name;
  if (mediaUrl) URL.revokeObjectURL(mediaUrl);
  mediaUrl = candidateUrl;
  const isAudio = file.type.startsWith("audio/") || /\.(mp3|wav|m4a|aac|ogg|oga|opus|flac)$/i.test(file.name);
  // A <video> element plays audio files too. For a song without video, the preview shows the
  // lyrics on black, the same way the exported video will look.
  video.src = mediaUrl;
  video.classList.remove("hidden");
  $("emptyStage").classList.add("hidden");
  $("videoWrap").classList.toggle("audio-only", isAudio);
  status(`Loading ${file.name}...`);
  video.onloadedmetadata = () => {
    $("videoWrap").style.aspectRatio = video.videoWidth ? "auto" : "16 / 9";
    updateManualControls();
    renderAll();
    status((blocks.length
      ? `${file.name} is ready. Your ${blocks.length} lines are on the timeline.`
      : `${file.name} is ready (${fmt(video.duration)}). Paste lyrics or use Time with AI to transcribe Armenian vocals.`)
      + (clearedVocals ? " The vocals-only file was cleared because the song changed." : "")
      + (expectedName && expectedName !== file.name ? ` Previously expected "${expectedName}".` : "") + mismatchWarning());
  };
  video.onerror = () => status(`This browser cannot play ${file.name}. Try an MP4 video or an MP3 song.`, 0);
  return true;
}

video.ontimeupdate = () => {
  checkLinePlayback();
  renderPreview();
  updatePlayhead();
};

// timeupdate fires only about four times a second. While playing, redraw on every frame so the
// subtitle changes exactly on time, which matters when checking the timing.
function playbackLoop() {
  if (video.paused || video.ended) return;
  checkLinePlayback();
  // While a line is held in Tap along, it stays on screen until the button is released.
  if (tap?.holding) blocks[tap.order[tap.position]].end = video.currentTime + 0.05;
  renderPreview();
  updatePlayhead();
  requestAnimationFrame(playbackLoop);
}
video.addEventListener("play", () => { updatePlayhead(); requestAnimationFrame(playbackLoop); });
video.addEventListener("pause", updatePlayhead);

function playVideo() {
  if (!video.src) return status("Choose a video or audio file first.");
  video.play().catch(err => status(`Playback could not start: ${err.message}`));
}

function checkLinePlayback() {
  if (linePlaybackEnd !== null && video.currentTime >= linePlaybackEnd) {
    const end = linePlaybackEnd; linePlaybackEnd = null; video.pause(); video.currentTime = end;
  }
}

function togglePlay() {
  linePlaybackEnd = null;
  if (!video.src) return status("Choose a video or audio file first.");
  if (video.paused) playVideo(); else video.pause();
}

function seekBy(seconds) {
  if (!video.src) return;
  video.currentTime = Math.max(0, Math.min(duration(), video.currentTime + seconds));
  updatePlayhead();
}

// On a phone the preview is far below the Source panel, so bring it into view after timing.
function revealPreview() {
  const r = $("videoWrap").getBoundingClientRect();
  if (r.bottom < 0 || r.top > window.innerHeight) $("videoWrap").scrollIntoView({ behavior: "smooth", block: "center" });
}

function setTimingButtonsDisabled(disabled) {
  $("generate").disabled = disabled;
  $("manualTiming").disabled = disabled;
  refreshSongMode();
}

// ---------------------------------------------------------------------------
// Split evenly: a draft that can be edited before it becomes the timeline
// ---------------------------------------------------------------------------

function createEvenlyTimedBlocks(lineTexts) {
  const total = Number.isFinite(video.duration) && video.duration > 0 ? video.duration : duration();
  if (!Number.isFinite(total) || total <= 0) throw Error("Load a video and wait until its duration is available.");
  const slice = total / lineTexts.length;
  return lineTexts.map((text, index) => ({
    text,
    start: index * slice,
    end: index === lineTexts.length - 1 ? total : (index + 1) * slice,
    id: crypto.randomUUID(), lane: 0
  }));
}

// Validate without changing timings. Generated short cues are valid at the same
// full precision as imported cues; committing must not stretch them to 50 ms.
function manualDraftError(draft, total) {
  for (let i = 0; i < draft.length; i++) {
    const b = draft[i], label = `Line ${i + 1}: `;
    if (!b.text.trim()) return label + "enter caption text.";
    if (!Number.isFinite(b.start) || !Number.isFinite(b.end)) return label + "enter numeric start and end times.";
    if (b.start < 0 || b.end < 0) return label + "times must be zero or greater.";
    if (b.end <= b.start) return label + "End must be after Start.";
    if (b.end > total + 1e-9) return label + `End exceeds the media length (${fmt(total)}).`;
  }
  return "";
}

function verifiedMediaDuration() {
  return mediaFile && !video.error && video.readyState >= 1 && Number.isFinite(video.duration) && video.duration > 0 ? video.duration : null;
}

function updateManualControls() {
  if ($("refreshManualTiming")) $("refreshManualTiming").disabled = verifiedMediaDuration() === null || manualSelected < 0 || manualSelected >= manualDraft.length - 1;
  if ($("manualNext")) $("manualNext").disabled = verifiedMediaDuration() === null;
}

function renderManualDraft() {
  const editor = $("manualEditor");
  if (!manualDraft.length) {
    editor.innerHTML = "";
    return;
  }
  editor.innerHTML = `<div class="manual-editor"><div class="list-head"><span>#</span><span>Text</span><span>Start (s)</span><span>End (s)</span></div>${manualDraft.map((b, i) => `<div class="manual-row${i === manualSelected ? " selected" : ""}" data-manual-row="${i}"><strong>${i + 1}</strong><textarea data-manual-text="${i}" aria-label="Text of line ${i + 1}">${escapeHtml(b.text)}</textarea><input data-manual-start="${i}" type="text" inputmode="decimal" autocomplete="off" value="${b.start}" aria-label="Start time of line ${i + 1}"><input data-manual-end="${i}" type="text" inputmode="decimal" autocomplete="off" value="${b.end}" aria-label="End time of line ${i + 1}"></div>`).join("")}</div><div class="row" style="margin-top:9px"><button type="button" class="ghost grow" id="refreshManualTiming" ${manualSelected >= 0 && manualSelected < manualDraft.length - 1 ? "" : "disabled"}>Re-split the lines after the selected one</button><button type="button" class="primary grow" id="manualNext">Next: put the lines on the timeline</button></div>`;
  const selectRow = row => {
    manualSelected = Number(row.dataset.manualRow);
    editor.querySelectorAll("[data-manual-row]").forEach(item => item.classList.toggle("selected", item === row));
    updateManualControls();
  };
  editor.querySelectorAll("[data-manual-row]").forEach(row => {
    row.onclick = () => selectRow(row);
  });
  editor.querySelectorAll("input, textarea").forEach(input => {
    input.onclick = e => {
      e.stopPropagation();
      const row = e.target.closest("[data-manual-row]");
      if (row) selectRow(row);
    };
  });
  editor.querySelectorAll("[data-manual-text]").forEach(input => {
    input.oninput = e => { manualDraft[Number(e.target.dataset.manualText)].text = e.target.value; };
  });
  editor.querySelectorAll("[data-manual-start], [data-manual-end]").forEach(input => {
    input.oninput = () => {
      const number = Number(input.value), error = !input.value.trim() || !Number.isFinite(number) ? "enter numeric start and end times."
        : number < 0 ? "times must be zero or greater." : "";
      input.setCustomValidity(error); input.setAttribute("aria-invalid", String(Boolean(error)));
      if (!error) {
        const start = input.hasAttribute("data-manual-start"), index = Number(start ? input.dataset.manualStart : input.dataset.manualEnd);
        manualDraft[index][start ? "start" : "end"] = number;
      }
    };
  });
  const inputError = () => { const input = editor.querySelector('input[aria-invalid="true"]'); return input ? `Line ${Number(input.dataset.manualStart ?? input.dataset.manualEnd) + 1}: ${input.validationMessage}` : ""; };
  // Keeps the lines up to the selected one and splits the remaining time evenly among the rest.
  $("refreshManualTiming").onclick = () => {
    if (manualSelected < 0 || manualSelected >= manualDraft.length - 1) return;
    const total = verifiedMediaDuration();
    if (total === null) return status("Attach the source media before re-splitting. Your draft times were kept.");
    if (inputError()) return status(inputError() + " Your draft times were kept.");
    if (manualDraft[manualSelected].end >= total) return status("There is no time after this line to re-split. Your draft was kept.");
    const start = manualDraft[manualSelected].end;
    const remaining = manualDraft.length - manualSelected - 1;
    const slice = Math.max(0, total - start) / remaining;
    const proposed = manualDraft.map((b, i) => i <= manualSelected ? { ...b } : { ...b,
      start: start + (i - manualSelected - 1) * slice,
      end: i === manualDraft.length - 1 ? total : start + (i - manualSelected) * slice });
    const error = manualDraftError(proposed, total);
    if (error) return status(error + " Your draft times were kept.");
    pushUndo();
    manualDraft = proposed;
    renderManualDraft();
    status(`Re-split the lines after line ${manualSelected + 1}. Earlier lines were kept.`, 100);
  };
  $("manualNext").onclick = () => {
    const total = verifiedMediaDuration();
    if (total === null) return status("Attach the source media before committing this draft. Your draft times were kept.");
    if (inputError()) return status(inputError() + " Your draft times were kept.");
    const error = manualDraftError(manualDraft, total);
    if (error) return status(error + " Your draft times were kept.");
    pushUndo();
    blocks = sanitizeBlocks(manualDraft.map(b => ({ ...b, text: b.text.trim() })));
    manualDraft = [];
    manualSelected = -1;
    normalizeBlocks();
    selected = blocks.length ? 0 : -1;
    renderManualDraft();
    renderAll();
    revealPreview();
    status(`Put ${blocks.length} lines on the timeline. Play the video and drag any line that is off.`, 100);
  };
  updateManualControls();
}

$("manualTiming").onclick = () => {
  const lineTexts = lyricLines();
  if (!mediaFile) return status("Choose a video or audio file first.");
  if (!lineTexts.length) return status("Paste the lyrics first.");
  if (!Number.isFinite(video.duration) || video.duration <= 0) return status("Wait a moment until the file has loaded, then try again.");
  if (!confirmReplace()) return;
  try {
    const proposed = createEvenlyTimedBlocks(lineTexts);
    const error = manualDraftError(proposed, video.duration);
    if (error) return status(error + " No new split was created; your current draft was kept.");
    pushUndo();
    manualDraft = proposed;
    manualSelected = -1;
    renderManualDraft();
    status(`Split the song into ${manualDraft.length} equal lines. Check the text and times below, then click Next.`, 100);
  } catch (err) {
    console.error(err);
    status(`Could not split the lines: ${err.message}`, 0);
  }
};

// ---------------------------------------------------------------------------
// Tap along: hold a button (or Space) while each line is sung
// ---------------------------------------------------------------------------

// People press and let go a little after they hear the change, so both times move back this much.
const TAP_REACTION_SECONDS = 0.15;
// While tapping: the lines in time order, the one being timed, and the lines not timed yet
// (hidden from the preview so old times do not flash up).
let tap = null; // { order, position, holding, pending: Set of block indices }

function startTapAlong() {
  if (!mediaFile) return status("Choose a video or audio file first.");
  if (!Number.isFinite(video.duration) || video.duration <= 0) return status("Wait a moment until the file has loaded, then try again.");
  const lineTexts = lyricLines();
  const sameLines = blocks.length && lineTexts.join("\n") === sortedBlockIndices().map(i => blocks[i].text).join("\n");
  if (!sameLines) {
    // Start from the Lyrics box, like the other timing buttons.
    if (!lineTexts.length) return status("Paste the lyrics first.");
    if (!confirmReplace()) return;
    pushUndo();
    blocks = createEvenlyTimedBlocks(lineTexts);
    selected = 0;
  } else {
    pushUndo();
  }
  manualDraft = [];
  renderManualDraft();
  const order = sortedBlockIndices();
  // With existing lines, tapping can start at the selected line, so one part of the song can be
  // redone. The selected line also changes by itself while the video plays, so ask first.
  let position = sameLines ? Math.max(0, order.indexOf(selected)) : 0;
  if (position > 0 && !confirm(`Start tapping from line ${position + 1}, "${shorten(blocks[order[position]].text)}"?\n\nOK: start from this line. The lines before it keep their times.\nCancel: start from the first line.`)) {
    position = 0;
  }
  tap = { order, position, holding: false, pending: new Set(order.slice(position)), touched: new Set() };
  video.playbackRate = Number($("tapSpeed").value) || 1;
  video.currentTime = position === 0 ? 0 : Math.max(0, blocks[order[position]].start - 3);
  document.activeElement?.blur?.();
  document.body.classList.add("tapping");
  $("tapBar").classList.remove("hidden");
  renderAll();
  updateTapBar();
  // On a phone the preview is below the buttons; show it, so the subtitles can be seen while tapping.
  $("videoWrap").scrollIntoView({ behavior: "smooth", block: "start" });
  playVideo();
  status(`Tapping from line ${position + 1}. Hold the button (or Space) while each line is sung, and let go when it ends. Stop or Esc ends tapping.`);
}

function updateTapBar() {
  if (!tap) return;
  const b = blocks[tap.order[tap.position]];
  $("tapProgress").textContent = `Line ${tap.position + 1} of ${tap.order.length}${tap.holding ? " · singing" : " · next"}`;
  $("tapNext").textContent = b ? b.text : "";
  $("tapButton").classList.toggle("holding", tap.holding);
  $("tapButton").textContent = tap.holding ? "Let go when the line ends" : "Hold while the line is sung";
}

const tapTime = () => Math.max(0, video.currentTime - TAP_REACTION_SECONDS * video.playbackRate);

function tapDown() {
  if (!tap || tap.holding || tap.position >= tap.order.length) return;
  if (video.paused) playVideo();
  const index = tap.order[tap.position];
  tap.holding = true;
  tap.pending.delete(index);
  tap.touched.add(blocks[index].id);
  delete blocks[index].unsure;
  blocks[index].start = tapTime();
  blocks[index].end = video.currentTime + 0.05; // grows while the button is held (see playbackLoop)
  updateTapBar();
}

function tapUp() {
  if (!tap || !tap.holding) return;
  const b = blocks[tap.order[tap.position]];
  b.end = Math.max(b.start + 0.2, tapTime());
  tap.holding = false;
  tap.position++;
  renderTimeline();
  if (tap.position >= tap.order.length) finishTapAlong(true);
  else updateTapBar();
}

function finishTapAlong(completed) {
  if (!tap) return;
  if (tap.holding) tapUp();
  if (!tap) return; // tapUp finished the last line
  const { position: timed, touched } = tap;
  tap = null;
  // Untapped cues retain their exact times, including any resulting overlaps.

  video.pause();
  video.playbackRate = 1;
  document.body.classList.remove("tapping");
  $("tapBar").classList.add("hidden");
  normalizeBlocks();
  blocks = resolveLanes(blocks, touched);
  renderAll();
  status(completed
    ? `All ${blocks.length} lines are timed. Play the video to check them, and drag any line that is a little off.`
    : `Stopped after ${timed} lines. The lines you timed were kept; the others keep their earlier times.`);
}

$("tapAlong").onclick = startTapAlong;
$("tapStop").onclick = () => finishTapAlong(false);
$("tapSpeed").onchange = e => { if (tap) video.playbackRate = Number(e.target.value) || 1; };
$("tapButton").onpointerdown = e => {
  e.preventDefault(); // keeps focus and text selection away from the button
  try { $("tapButton").setPointerCapture(e.pointerId); } catch { /* the pointer is already gone */ }
  tapDown();
};
$("tapButton").onpointerup = $("tapButton").onpointercancel = () => tapUp();
$("tapButton").oncontextmenu = e => e.preventDefault(); // a long press must not open a menu on phones
video.addEventListener("ended", () => { if (tap) finishTapAlong(tap.position >= tap.order.length); });

// ---------------------------------------------------------------------------
// Preview: the subtitle drawn over the video
// ---------------------------------------------------------------------------

// Lines that are shown in the preview: all of them, except lines still waiting to be tapped.
const isShown = index => !tap || !tap.pending.has(index);

function activeBlock() {
  return blocks.findIndex((b, index) => isShown(index) && video.currentTime >= b.start && video.currentTime < b.end);
}

const cueStyleKeys = [...Object.keys(style), "startDuration", "endDuration", "durationPriority"];
function resetCueStyle(cue, keys) {
  pushUndo(); for (const key of keys) delete cue[key];
  renderAll(); if (keys.some(key => ["font", "weight", "italic"].includes(key))) refreshFonts();
}

function updateStyleFeedback() {
  const b = blocks[selected];
  $("applyAllStyle").disabled = Boolean(exportController) || ![...blocks,...manualDraft].some(cue => cueStyleKeys.some(key => Object.hasOwn(cue,key)));
  const customPosition = b && (b.x !== undefined || b.y !== undefined);
  $("positionScopeNotice").classList.toggle("hidden", !customPosition);
  if ($("positionScope")) $("positionScope").textContent = customPosition ? "Custom" : "Inherited";
  if ($("fontScope")) $("fontScope").textContent = b && ["font", "weight", "italic"].some(key => b[key] !== undefined) ? "Custom" : "Inherited";
  if ($("widthScope")) $("widthScope").textContent = b?.width !== undefined ? "Custom" : "Inherited";
  if ($("sizeScope")) $("sizeScope").textContent = b?.size !== undefined ? "Custom" : "Inherited";
  if ($("cuePositionReadout") && b) { const pos = positionOf(b, style); $("cuePositionReadout").textContent = `X ${pos.x.toFixed(1)}% · Y ${pos.y.toFixed(1)}%`; }
  if ($("resetCuePosition")) $("resetCuePosition").disabled = Boolean(exportController) || !customPosition;
  if ($("resetCueSize")) $("resetCueSize").disabled = Boolean(exportController) || b?.size === undefined;
  if ($("resetCueWidth")) $("resetCueWidth").disabled = Boolean(exportController) || b?.width === undefined;
  if ($("resetCueFont")) $("resetCueFont").disabled = Boolean(exportController) || !b || !["font", "weight", "italic"].some(key => b[key] !== undefined);
  if ($("selectedFitInfo") && b) {
    const rendered = renderedCaptionSizes.get(b.id), saved = b.size ?? style.size;
    $("selectedFitInfo").textContent = `Saved size ${saved} px${rendered === undefined ? " · no active caption at this time" : ""}.`;
    const layout = editingLayouts([b])[0];
    $("captionOverflowInfo").textContent = layout.overflow ? `Line ${selected + 1}: ${clippingReason(layout)}` : "";
    $("selectedClipNotice").classList.toggle("hidden", !layout.overflow);
    $("fitCaption").disabled = Boolean(exportController) || !layout.offFrame || layout.glyphOverflow || layout.tooTall;
    $("widenCaption").classList.toggle("hidden", !layout.glyphOverflow || layout.requiredWidth > 100);
    $("widenCaption").textContent = `Widen to ${layout.requiredWidth}%`;
    $("widenCaption").title = "Fits the widest character only. Text height or position may still need adjustment.";
    $("widenCaption").disabled = Boolean(exportController);

  }
  document.querySelectorAll("[data-reset-property]").forEach(button => {
    const key = button.dataset.resetProperty;
    button.classList.remove("hidden");
    button.disabled = Boolean(exportController) || !b || (b[key] ?? style[key]) === style[key];
  });
  if(b) for(const [id,key] of [["cueFont","font"],["cueWeight","weight"],["cueItalic","italic"]]) if($(id)) $(id).value = String(b[key] ?? style[key]);
  for (const [id, keys] of [["applyFontAll",["font"]],["applyWeightAll",["weight"]],["applySizeAll",["size"]],["applyWidthAll",["width"]]]) {
    $(id).classList.remove("hidden");
    $(id).disabled = Boolean(exportController) || ![...blocks,...manualDraft].some(cue => keys.some(key => cue[key] !== undefined));
  }
  $("fontAvailabilityHint").textContent = FONT_NOTES[style.font] || "";
  const overrides = blocks.filter(cue => cue.font !== undefined).length;
  $("fontOverrideNotice").textContent = `${overrides} line${overrides === 1 ? " has its" : "s have their"} own font. Changing the global font replaces those choices.`;
  $("fontOverrideNotice").classList.toggle("hidden", overrides === 0);
  $("armenianFontSampleList").querySelectorAll("[data-font]").forEach(button => button.setAttribute("aria-pressed", String(button.dataset.font === style.font)));
  const swatch = $("styleSwatch");
  Object.assign(swatch.style, { font: fontSpec({}, style, Math.min(32, style.size)), color: style.color, webkitTextStroke: `${Math.min(2, style.outlineWidth)}px ${style.outline}`, paintOrder: "stroke fill" });
}

function editingLayouts(cues = blocks) {
  const bounds = getMediaBounds();
  return captionLayouts(measureContext, cues, style, bounds.width, bounds.height, bounds.height / captionReferenceHeight(bounds));
}

function clippingReason(layout) {
  const reasons = [];
  if (layout.glyphOverflow) reasons.push(layout.requiredWidth <= 100
    ? `Box is too narrow for a whole character at this font size. Widen to at least ${layout.requiredWidth}%.`
    : "A whole character is wider than the picture. Reduce font size.");
  if (layout.tooTall) reasons.push("Text is taller than the frame. Increase width, reduce font size or shorten the text; moving alone cannot fit it.");
  else if (layout.offFrame) reasons.push(layout.glyphOverflow
    ? "The caption also extends beyond the picture. Widen the box before fitting its position."
    : "Text extends beyond the picture. Fit inside frame moves only this caption, without resizing.");
  return reasons.join(" ");
}

function fitCaption(cue) {
  if (exportController || !cue) return;
  const layout = editingLayouts([cue])[0];
  if (layout.glyphOverflow || layout.tooTall) return status(clippingReason(layout));
  if (!layout.offFrame) return;
  const bounds = getMediaBounds(), position = positionOf(cue, style);
  const x = Math.max(5, Math.min(95, Math.max(layout.boxWidth / 2, Math.min(bounds.width - layout.boxWidth / 2, layout.x)) / bounds.width * 100));
  const y = Math.max(5, Math.min(95, Math.max(layout.boxHeight / 2, Math.min(bounds.height - layout.boxHeight / 2, layout.y)) / bounds.height * 100));
  pushUndo();
  if (Math.abs(x - position.x) > 1e-7) cue.x = x;
  if (Math.abs(y - position.y) > 1e-7) cue.y = y;
  renderAll();
  status(`Line ${blocks.indexOf(cue) + 1} fitted inside the frame. Font size and other captions are unchanged. Undo restores its position.`);
}

function widenCaption(cue) {
  if (exportController || !cue) return;
  const layout = editingLayouts([cue])[0];
  if (!layout.glyphOverflow || layout.requiredWidth > 100) return;
  pushUndo(); cue.width = layout.requiredWidth;
  renderAll();
}

function updateGlobalHandle() {
  const handle = $("globalPositionHandle");
  handle.classList.toggle("hidden", activeTab !== "style" || Boolean(exportController) || !mediaFile);
  const bounds = getMediaBounds(), wrap = $("videoWrap").getBoundingClientRect();
  handle.style.left = `${bounds.left - wrap.left + style.x / 100 * bounds.width}px`;
  handle.style.top = `${bounds.top - wrap.top + style.y / 100 * bounds.height}px`;
  handle.setAttribute("aria-label", `Global position X ${style.x.toFixed(1)}%, Y ${style.y.toFixed(1)}%. Drag or use arrow keys; Shift moves faster.`);
}

// Freeze the inline picture as the typography reference while fullscreen is open.
// Picture, wrapping, padding and outline then scale together; exports use the same reference.
function captionReferenceHeight(bounds = getMediaBounds()) {
  const shell = $("previewShell");
  const expanded = fullscreenTransition || document.fullscreenElement === shell || shell.classList.contains("fullscreen-fallback");
  if (!expanded && bounds.height > 0) inlineCaptionHeight = bounds.height;
  return inlineCaptionHeight || bounds.height || 1080;
}

const measureContext = document.createElement("canvas").getContext("2d");
const previewEffectCues = new WeakMap();
function boundedMotion(layout, time, width, height) {
  const frame = captionEffectFrame(layout.cue, style, time, height);
  let offsetX = 0;
  let offsetY = frame.offsetY;
  if (frame.scale > 1 && !layout.offFrame) {
    // Keep the full zoom where possible, moving only as far as the nearest edge requires.
    frame.scale = Math.min(frame.scale, width / layout.boxWidth, height / layout.boxHeight);
    const halfWidth = layout.boxWidth * frame.scale / 2;
    const halfHeight = layout.boxHeight * frame.scale / 2;
    offsetX = Math.max(halfWidth, Math.min(layout.x, width - halfWidth)) - layout.x;
    offsetY = Math.max(halfHeight, Math.min(layout.y, height - halfHeight)) - layout.y;
  } else if (offsetY) {
    const halfHeight = layout.boxHeight / 2;
    offsetY = Math.max(Math.min(0, halfHeight - layout.y), Math.min(offsetY, Math.max(0, height - layout.y - halfHeight)));
  }
  return { ...frame, offsetX, offsetY };
}

function updatePreviewMotion(time, { width, height }) {
  for (const node of overlay.children) {
    const layout = previewEffectCues.get(node);
    if (!layout) continue;
    const frame = boundedMotion(layout, time, width, height);
    const canvas = node.firstElementChild;
    if (canvas) {
      const ctx = canvas.getContext("2d");
      ctx.save();
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      ctx.scale(canvas.width / layout.boxWidth, canvas.height / layout.boxHeight);
      ctx.translate(layout.boxWidth / 2 - layout.x, layout.boxHeight / 2 - layout.y);
      paintCaption(ctx, layout, layout.size / (layout.cue.size ?? style.size), frame);
      ctx.restore();
    }
    node.style.opacity = frame.opacity === 1 ? "" : String(frame.opacity);
    node.style.transform = frame.offsetX || frame.offsetY || frame.scale !== 1
      ? `translate(calc(-50% + ${frame.offsetX}px), calc(-50% + ${frame.offsetY}px)) scale(${frame.scale})` : "";
  }
}

function renderPreview() {
  const i = activeBlock();
  if (!exportController && selectionOverride >= 0 && blocks[selectionOverride]) selected = selectionOverride;
  else if (!exportController && i >= 0 && !(blocks[selected] && isShown(selected) && video.currentTime >= blocks[selected].start && video.currentTime < blocks[selected].end)) {
    selected = i; renderInspector(); renderBlocks(); markSelectedClip();
  }
  const active = mediaFile && video.readyState >= 2 ? blocks.filter((b, index) => isShown(index) && video.currentTime >= b.start && video.currentTime < b.end) : [];
  const bounds = getMediaBounds(), wrap = $("videoWrap").getBoundingClientRect();
  const captionScale = bounds.height / captionReferenceHeight(bounds);
  $("gapNotice").classList.toggle("hidden", !mediaFile || video.readyState < 2 || !video.paused || Boolean(exportController) || active.length > 0 || !blocks.length);
  $("previewSelected").disabled = !blocks[selected] || !mediaFile || Boolean(exportController);
  updateGlobalHandle();
  const key = JSON.stringify([active, style, bounds.width, bounds.height, bounds.left - wrap.left, bounds.top - wrap.top, selected, activeTab, Boolean(exportController), captionScale]);
  if (key === shownKey) { updatePreviewMotion(video.currentTime, bounds); return; }
  shownKey = key;
  overlay.replaceChildren();
  overlay.style.clipPath = `inset(${bounds.top - wrap.top}px ${Math.max(0, wrap.right - bounds.left - bounds.width)}px ${Math.max(0, wrap.bottom - bounds.top - bounds.height)}px ${bounds.left - wrap.left}px)`;
  const layouts = captionLayouts(measureContext, active, style, bounds.width, bounds.height, captionScale);
  renderedCaptionSizes.clear(); layouts.forEach(layout => renderedCaptionSizes.set(layout.cue.id, layout.size / captionScale));
  overflowingCaptions.clear(); layouts.filter(layout => layout.overflow).forEach(layout => overflowingCaptions.add(layout.cue.id));
  updateStyleFeedback();
  $("layoutNotice").classList.toggle("hidden", !overflowingCaptions.size);
  if (overflowingCaptions.size) {
    const indices = layouts.filter(layout => layout.overflow).map(layout => blocks.indexOf(layout.cue) + 1);
    $("layoutNotice").textContent = `Clipped lines: ${indices.slice(0, 6).join(", ")}${indices.length > 6 ? ` (+${indices.length - 6} more)` : ""}. Select a line to fit or widen it. Export includes a clipping review.`;
  }
  for (const layout of layouts) {
    const node = document.createElement("div"), b = layout.cue;
    node.className = "subtitle-overlay" + (blocks[selected] === b ? " selected" : "");
    node.dataset.cueId = b.id;
    node.textContent = layout.lines.join("\n");
    Object.assign(node.style, {
      left: `${bounds.left - wrap.left + layout.x}px`, top: `${bounds.top - wrap.top + layout.y}px`,
      font: `${fontSpec(b, style, layout.size)}` , lineHeight: "1.2", width: `${layout.boxWidth}px`, maxWidth: "none",
      padding: `${layout.padY}px ${layout.padX}px`, height: `${layout.boxHeight}px`, overflow: "hidden", color: style.color,
      whiteSpace: "pre", textShadow: "none", borderRadius: "0",
      webkitTextStroke: `${style.outlineWidth * 2 * captionScale}px ${style.outline}`, paintOrder: "stroke fill",
      background: style.box ? `rgba(${hexToRgb(style.boxColor)}, ${style.boxOpacity})` : "transparent"
    });
    if (Object.hasOwn(START_ONLY_EFFECTS, b.startEffect ?? style.startEffect) ||
        Object.hasOwn(END_ONLY_EFFECTS, b.endEffect ?? style.endEffect)) {
      // Use the export painter throughout the cue so the baseline never shifts at the end of the reveal.
      const canvas = document.createElement("canvas");
      canvas.width = Math.ceil(layout.boxWidth * devicePixelRatio);
      canvas.height = Math.ceil(layout.boxHeight * devicePixelRatio);
      canvas.style.cssText = "display:block;width:100%;height:100%;pointer-events:none";
      node.style.padding = "0";
      node.style.background = "transparent";
      node.setAttribute("aria-label", b.text);
      node.replaceChildren(canvas);
    }
    node.dataset.x = layout.x / bounds.width * 100;
    node.dataset.y = layout.y / bounds.height * 100;
    previewEffectCues.set(node, layout);
    overlay.appendChild(node);
  }
  updatePreviewMotion(video.currentTime, bounds);
}

// The area inside the preview that the video picture really covers (without black bars).
// The middle of a subtitle of the given size, moved as little as needed so that the whole subtitle
// stays inside the picture (from start to start + length, with a margin). A subtitle bigger than
// the picture is centred. The preview and the exported video both use this, so they match.
const SUBTITLE_MARGIN = 0.02; // of the picture height
function keepInside(middle, size, start, length, margin) {
  const low = start + margin + size / 2, high = start + length - margin - size / 2;
  return low > high ? start + length / 2 : Math.min(high, Math.max(low, middle));
}

function getMediaBounds() {
  const wrap = $("videoWrap").getBoundingClientRect();
  if (!video.classList.contains("hidden")) {
    const videoRatio = video.videoWidth && video.videoHeight ? video.videoWidth / video.videoHeight : AUDIO_EXPORT_WIDTH / AUDIO_EXPORT_HEIGHT;
    const wrapRatio = wrap.width / wrap.height;
    let w = wrap.width, h = wrap.height, l = wrap.left, t = wrap.top;
    if (wrapRatio > videoRatio) {
      w = wrap.height * videoRatio;
      l += (wrap.width - w) / 2;
    } else {
      h = wrap.width / videoRatio;
      t += (wrap.height - h) / 2;
    }
    return { left: l, top: t, width: w, height: h };
  }
  return wrap;
}

// Capture on the persistent layer so a preview redraw cannot interrupt the drag.
let shownKey = "";
overlay.onpointerdown = e => {
  if (exportController) return;
  const node = e.target.closest("[data-cue-id]");
  if (!node || !["selected", "style"].includes(activeTab)) return;
  const index = blocks.findIndex(b => b.id === node.dataset.cueId);
  if (index < 0) return;
  e.preventDefault();
  selected = index;
  if (activeTab === "style" && (blocks[index].x !== undefined || blocks[index].y !== undefined)) {
    renderInspector(); renderPreview();
    status("This line has a custom position. Move the blue Global position handle, or choose Use global position for this line. Its font is kept.");
    return;
  }
  const from = activeTab === "style" ? style : positionOf(blocks[index], style);
  drag = { type: "position", index, global: activeTab === "style", startX: e.clientX, startY: e.clientY, x: from.x, y: from.y, moved: false, undo: snapshot() };
  try { overlay.setPointerCapture(e.pointerId); } catch { /* pointer already released */ }
};
overlay.onpointermove = e => {
  if (!drag || drag.type !== "position") return;
  if (!drag.moved) {
    if (Math.hypot(e.clientX - drag.startX, e.clientY - drag.startY) < 3) return;
    drag.moved = true; pushUndo(drag.undo);
  }
  const r = getMediaBounds(), position = {
    x: Math.min(95, Math.max(5, drag.x + (e.clientX - drag.startX) / r.width * 100)),
    y: Math.min(95, Math.max(5, drag.y + (e.clientY - drag.startY) / r.height * 100)) };
  if (drag.global) {
    for (const key of ["x", "y"]) position[key] = Number(position[key].toFixed(1));
    applyGlobalStyle(Object.fromEntries(Object.entries(position).filter(([key, value]) => style[key] !== value))); syncStyleInputs();
  }
  else Object.assign(blocks[drag.index], position);
  renderPreview(); renderInspector();
};
overlay.onpointerup = overlay.onpointercancel = () => { if (drag?.type === "position") { drag = null; autosave(); } };
$("globalPositionHandle").onpointerdown = e => {
  if (exportController) return;
  e.preventDefault(); e.stopPropagation();
  drag = { type: "position", index: selected, global: true, startX: e.clientX, startY: e.clientY, x: style.x, y: style.y, moved: false, undo: snapshot() };
  try { $("globalPositionHandle").setPointerCapture(e.pointerId); } catch { /* pointer already released */ }
};
$("globalPositionHandle").onpointermove = overlay.onpointermove;
$("globalPositionHandle").onpointerup = $("globalPositionHandle").onpointercancel = overlay.onpointerup;
$("globalPositionHandle").onkeydown = e => {
  if (exportController || !["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(e.key)) return;
  e.preventDefault(); e.stopPropagation(); pushUndo();
  const amount = e.shiftKey ? 5 : 1;
  if (["ArrowLeft", "ArrowRight"].includes(e.key)) applyGlobalStyle({ x: Math.max(5, Math.min(95, style.x + (e.key === "ArrowRight" ? amount : -amount))) });
  else applyGlobalStyle({ y: Math.max(5, Math.min(95, style.y + (e.key === "ArrowDown" ? amount : -amount))) });
  syncStyleInputs(); renderPreview(); renderInspector();
};



// ---------------------------------------------------------------------------
// Time with AI: forced alignment of the known lyrics (see align.js)
// ---------------------------------------------------------------------------

// Subtitles are easier to read when they appear a moment before the line is sung and stay a
// little after it. Gaps shorter than GAP_CLOSE are closed so the text does not flicker.
const LEAD = 0.15, TAIL = 0.5, GAP_CLOSE = 0.6;
// Lines whose letters the model found less likely than this are reported as worth checking.
const DOUBTFUL_CONFIDENCE = 0.3;

// The model runs in aligner-worker.js. workerRequest sends one message and resolves with the
// worker's "done" answer, passing progress messages to onProgress on the way.
let alignerWorker = null;

function workerRequest(message, onProgress) {
  if (!alignerWorker) alignerWorker = new Worker(new URL("./aligner-worker.js", import.meta.url), { type: "module" });
  return new Promise((resolve, reject) => {
    const cleanup = () => {
      alignerWorker.removeEventListener("message", onMessage);
      alignerWorker.removeEventListener("error", onError);
    };
    const onMessage = ({ data }) => {
      if (data.type === "progress") onProgress?.(data);
      else if (data.type === "done") { cleanup(); resolve(data); }
      else if (data.type === "error") { cleanup(); reject(Error(data.message)); }
    };
    const onError = e => {
      cleanup();
      alignerWorker = null; // start a fresh worker next time
      reject(Error(e.message || "The timing model could not start."));
    };
    alignerWorker.addEventListener("message", onMessage);
    alignerWorker.addEventListener("error", onError);
    alignerWorker.postMessage(message);
  });
}

// Downloads (the first time) and starts the model, showing the download progress.
function loadAligner() {
  const files = new Map();
  status("Starting the timing model. The first time, it downloads about 300 MB...", 3);
  return workerRequest({ type: "load" }, p => {
    if (p.stage !== "download") return;
    files.set(p.key, { loaded: Math.max(files.get(p.key)?.loaded || 0, p.loaded), total: p.total });
    let loaded = 0, total = 0;
    for (const f of files.values()) { loaded += f.loaded; total += f.total; }
    status(`Downloading the timing model (first time only)... ${Math.round(loaded / 1048576)} of ${Math.round(total / 1048576)} MB`, 3 + 32 * loaded / total);
  });
}

const minutesText = seconds => seconds < 90 ? "about a minute" : `about ${Math.round(seconds / 60)} minutes`;

// Lets the model listen to the song and returns the letter probabilities for every 20 ms.
function letterProbabilities(pcm) {
  const started = performance.now();
  status("Listening to the song. The first progress appears after a minute or two; you can keep using the page.", 40);
  return workerRequest({ type: "run", pcm }, p => {
    if (p.stage !== "listen") return;
    const elapsed = (performance.now() - started) / 1000;
    const left = p.done < 1 ? `, ${minutesText(elapsed * (1 - p.done) / p.done)} left` : "";
    status(`Listening to the song... ${Math.round(p.done * 100)}%${left}`, 40 + 50 * p.done);
  });
}

// Decodes the media file to 16 kHz mono audio, the format the timing model expects.
async function extractMono16k(file) {
  status("Preparing the audio...", 36);
  try {
    const decoder = new AudioContext();
    try {
      const decoded = await decoder.decodeAudioData(await file.arrayBuffer());
      if (!decoded || !decoded.length) throw Error("No audio samples were decoded.");
      // Rendering into a one-channel 16 kHz context mixes the channels and resamples.
      const offline = new OfflineAudioContext(1, Math.ceil(decoded.duration * 16000), 16000);
      const source = offline.createBufferSource();
      source.buffer = decoded;
      source.connect(offline.destination);
      source.start();
      return (await offline.startRendering()).getChannelData(0);
    } finally {
      await decoder.close();
    }
  } catch (nativeError) {
    // Some formats cannot be decoded by the browser. FFmpeg can read almost anything.
    console.warn("Native audio decoding failed; using FFmpeg fallback.", nativeError);
    status("Preparing the audio with FFmpeg...", 36);
    const encoder = await loadFFmpeg();
    ffmpegJob = null;
    const inputName = "timing-source" + (file.name.match(/\.[a-z0-9]+$/i)?.[0] || ".mp4");
    await encoder.writeFile(inputName, new Uint8Array(await file.arrayBuffer()));
    const code = await encoder.exec(["-y", "-i", inputName, "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "timing-audio.pcm"]);
    if (code !== 0) throw Error("The audio could not be decoded.");
    const data = await encoder.readFile("timing-audio.pcm");
    if (typeof data === "string" || !data.length) throw Error("The selected file has no audio track that can be read.");
    return new Float32Array(data.buffer.slice(data.byteOffset, data.byteOffset + Math.floor(data.byteLength / 4) * 4));
  }
}

// Turns the time of the first and last letter of each line into a subtitle line.
function linesFromSpans(lines, ranges, spans, secondsPerFrame) {
  const sung = lines.map((text, i) => ranges[i]
    ? { text, start: spans[ranges[i][0]].start * secondsPerFrame, end: spans[ranges[i][1]].end * secondsPerFrame }
    : { text, start: null, end: null });
  // A line without letters (only numbers or symbols) goes right after the previous line.
  sung.forEach((b, i) => {
    if (b.start === null) { b.start = i ? sung[i - 1].end : 0; b.end = b.start + 1; }
  });
  const result = [];
  sung.forEach((b, i) => {
    const previousEnd = result.length ? result.at(-1).end : 0;
    const nextShown = i + 1 < sung.length ? sung[i + 1].start - LEAD : duration();
    const start = Math.max(previousEnd, b.start - LEAD);
    let end = Math.min(nextShown, b.end + TAIL);
    if (nextShown - end < GAP_CLOSE) end = nextShown;
    result.push({ id: crypto.randomUUID(), text: b.text, start, end: Math.max(end, start + 0.3) });
  });
  return result;
}

$("generate").onclick = async () => {
  if (!mediaFile) return status("Choose a video or audio file first.");
  const lines = lyricLines();
  const transcribe = !lyrics.value.trim();
  const { tokens, ranges, unsupported } = tokenizeLines(lines);
  if (!transcribe && !tokens.length) return status("AI timing supports Latin, Armenian and Cyrillic letters. Use Tap along or Split evenly for these lyrics.");
  if (!confirmReplace()) return;
  setTimingButtonsDisabled(true);
  aiBusy = true;
  const revision = projectRevision, inputLyrics = lyrics.value, inputFile = vocalsFile || mediaFile;
  const stale = () => revision !== projectRevision || inputLyrics !== lyrics.value || inputFile !== (vocalsFile || mediaFile);

  try {
    if (transcribe) {
      await waitForMedia(video, "loadedmetadata", () => video.readyState >= 1);
      const pcm = await extractMono16k(inputFile);
      if (stale()) return status("Transcription discarded because the project changed.");
      status("Starting Armenian recognition (about 366 MB on first use)…", 40);
      const { lines: transcript } = await workerRequest({ type: "transcribe", pcm }, p =>
        status(`Transcribing Armenian vocals… ${Math.round(100 * p.done)}%`, 40 + 58 * p.done));
      if (stale()) return status("Transcription discarded because the project changed.");
      const cues = transcript.filter(cue => cue.start < duration()).map(cue => ({
        ...cue, end: Math.min(cue.end, duration()), id: crypto.randomUUID()
      }));
      if (!cues.length) return status("No Armenian words recognized. Try a clearer vocal track or paste lyrics.");
      pushUndo();
      blocks = cues;
      lyrics.value = cues.map(cue => cue.text).join("\n");
      normalizeBlocks();
      selected = 0;
      renderAll();
      revealPreview();
      return status(`Generated ${blocks.length} Armenian caption lines. Play the song to review the words and timing.`, 100);
    }
    await loadAligner();
    if (stale()) return status("AI result discarded because the source or project changed.");
    await waitForMedia(video, "loadedmetadata", () => video.readyState >= 1);
    const pcm = await extractMono16k(inputFile);
    const { logProbs, frames, vocabSize, secondsPerFrame } = await letterProbabilities(pcm);

    status("Finding when each line is sung...", 92);
    await new Promise(resolve => setTimeout(resolve, 30)); // let the status message appear
    if (stale()) return status("AI result discarded because the source or lyrics changed.");
    const spans = ctcAlign(logProbs, frames, vocabSize, tokens);
    const newBlocks = linesFromSpans(lines, ranges, spans, secondsPerFrame);
    const doubtful = lines.map((_, i) => i)
      .filter(i => unsupported[i] || !ranges[i] || lineConfidence(logProbs, vocabSize, tokens, spans, ranges[i]) < DOUBTFUL_CONFIDENCE)
      .map(i => i + 1);

    doubtful.forEach(n => { newBlocks[n - 1].unsure = true; });
    pushUndo();
    blocks = newBlocks;
    normalizeBlocks();
    selected = blocks.length ? 0 : -1;
    renderAll();
    revealPreview();
    const list = doubtful.slice(0, 8).join(", ") + (doubtful.length > 8 ? " and more" : "");
    status(`Timed ${blocks.length} lines. ` + (doubtful.length
      ? `The AI was not sure about line${doubtful.length > 1 ? "s" : ""} ${list}, so check ${doubtful.length > 1 ? "those" : "it"} first. ${doubtful.length > 1 ? "They are" : "It is"} orange on the timeline.`
      : "Play the video to check them, and drag any line that is off."), 100);
  } catch (err) {
    console.error(err);
    status(`Error: ${err.message}`, 0);
  } finally {
    aiBusy = false;
    setTimingButtonsDisabled(false);
  }
};

// ---------------------------------------------------------------------------
// Editing panels
// ---------------------------------------------------------------------------

let pendingTimingEdit = null;
function clearTimingNotice() { pendingTimingEdit = null; $("timingNotice").replaceChildren(); $("timingNotice").classList.add("hidden"); }
function offerFreeLanes(apply) {
  const revision = projectRevision;
  pendingTimingEdit = apply;
  const notice = $("timingNotice");
  notice.classList.remove("hidden");
  notice.innerHTML = 'This timing would overlap a block in the same lane. The edit is pending; current timings are kept.<br><button type="button" class="primary" id="acceptFreeLane">Apply using free lanes</button><button type="button" class="ghost" id="cancelTimingEdit">Keep current timings</button>';
  $("acceptFreeLane").onclick = () => {
    const action = pendingTimingEdit;
    clearTimingNotice();
    if (revision !== projectRevision) return status("The project changed. Enter the timing again before choosing a lane.");
    action?.();
  };
  $("cancelTimingEdit").onclick = () => { clearTimingNotice(); renderInspector(); renderEditBlocks(); };
}

function fieldError(input, message = "") {
  let note = input.nextElementSibling;
  if (!note?.classList.contains("field-error")) {
    note = document.createElement("span"); note.className = "field-error"; note.id = `field-error-${crypto.randomUUID()}`;
    note.setAttribute("role", "status"); input.after(note);
    input.setAttribute("aria-describedby", note.id);
  }
  note.textContent = message; note.classList.toggle("hidden", !message);
  input.setAttribute("aria-invalid", String(Boolean(message))); input.setCustomValidity(message);
}

function bindTimeField(input, cue, key) {
  let beforeEdit = null, undoSaved = false;
  input.addEventListener("focus", () => { beforeEdit = snapshot(); undoSaved = false; });
  input.oninput = () => {
    const value = Number(input.value), candidate = { ...cue, [key]: value };
    if (!undoSaved && input.value.trim() && Number.isFinite(value) && candidate.start >= 0 && candidate.end > candidate.start && value !== cue[key]) {
      pushUndo(beforeEdit || snapshot()); undoSaved = true;
    }
    editCueTiming(cue, { [key]: value }, input);
  };
  input.onblur = () => {
    if (input.getAttribute("aria-invalid") !== "true" && !input.dataset.pendingTiming) input.value = cue[key].toFixed(2);
  };
}

// These controls edit the project live, so their Undo belongs to project history.
const numberFieldEdits = new WeakMap();
// Apply only valid numbers while typing; on blur show the exact committed value.
function bindBoundedNumber(input, { min, max, get, apply, digits = 0 }) {
  let beforeEdit = null, undoSaved = false;
  const restart = () => { beforeEdit = snapshot(); undoSaved = false; };
  numberFieldEdits.set(input, restart);
  input.addEventListener("focus", restart);
  const commit = value => {
    if (input.closest("#inspector") && !undoSaved) { pushUndo(beforeEdit || snapshot()); undoSaved = true; }
    apply(value);
  };
  input.oninput = () => {
    const number = Number(input.value);
    if (!input.value.trim() || !Number.isFinite(number) || number < min || number > max) {
      fieldError(input, `Use a number from ${min} to ${max}.`); return;
    }
    fieldError(input);
    const value = Number(number.toFixed(digits));
    if (value !== get()) commit(value);
  };
  const finish = () => {
    const number = Number(input.value);
    const value = input.value.trim() && Number.isFinite(number) ? Number(Math.max(min, Math.min(max, number)).toFixed(digits)) : get();
    if (value !== get()) commit(value);
    input.value = String(get()); fieldError(input); updateStyleFeedback();
    restart();
  };
  input.onchange = finish; input.onblur = finish;
}

function editCueTiming(cue, changes, input = null, refreshInspector = false) {
  const candidate = { ...cue, ...changes };
  const error = input && !input.value.trim() ? "Enter a time in seconds."
    : !Number.isFinite(candidate.start) || !Number.isFinite(candidate.end) ? "Enter a numeric time in seconds."
    : candidate.start < 0 || candidate.end < 0 ? "Times must be zero or greater."
    : candidate.start >= candidate.end ? "Start must be before End." : "";
  if (input) { fieldError(input, error); delete input.dataset.pendingTiming; }
  if (error) { clearTimingNotice(); if (!input) status(error + " The cue was kept."); return false; }
  const proposed = blocks.map(b => b.id === cue.id ? candidate : b);
  const apply = (target, withUndo = false) => {
    if (withUndo) pushUndo();
    Object.assign(cue, target); delete cue.unsure;
    clearTimingNotice();
    renderTimeline(); renderBlocks(); renderPreview();
    if (withUndo || refreshInspector) { renderInspector(); renderEditBlocks(); }
    else if (cue === blocks[selected] && $("cueStartDuration")) updateCueDurations(cue);
  };
  if (laneConflicts(proposed)) {
    if (input) input.dataset.pendingTiming = "true";
    offerFreeLanes(() => {
      const current = blocks.find(b => b.id === candidate.id);
      if (!current) return;
      const resolved = resolveLanes(blocks.map(b => b.id === candidate.id ? candidate : b), new Set([candidate.id]));
      apply(resolved.find(b => b.id === candidate.id), true);
      status("Timing applied in a free lane. Other cues were kept.");
    });
    return;
  }
  apply(candidate);
}

function updateCueDurations(cue) {
  const timing = effectDurations(cue, style);
  const length = cue.end - cue.start;
  for (const side of ["Start", "End"]) {
    const key = side.toLowerCase();
    const slider = $("cue" + side + "Duration");
    const requested = cue[key + "Duration"];
    const seconds = timing[key];
    slider.max = length;
    slider.disabled = !seconds || Boolean(exportController);
    slider.value = key === "start" ? seconds : length - seconds;
    const value = seconds ? seconds.toFixed(2) + " s" : "Off";
    const auto = $("cue" + side + "Auto");
    auto.disabled = slider.disabled;
    auto.setAttribute("aria-pressed", String(!requested));
    slider.setAttribute("aria-valuetext", value + (seconds && !requested ? " automatic" : ""));
    $("cue" + side + "Seconds").textContent = value;
    $("durationTrack").style.setProperty("--" + key, (100 * seconds / length) + "%");
  }
  $("durationTrack").classList.toggle("close-handles", timing.start + timing.end > length * 0.9);
  $("durationLimit").textContent = timing.limited ? `Effects shortened to fit ${length.toFixed(2)} s. Shown times are effective.` : "";
}

function renderInspector() {
  const box = $("inspector"), b = blocks[selected];
  const moreOpen = box.dataset.cueId === b?.id && Boolean(box.querySelector(".more-style")?.open);
  box.dataset.cueId = b?.id || "";
  if (!b) { box.innerHTML = '<div class="hint">Select a line on the timeline or in the list to edit it.</div>'; return; }
  const unsureNote = b.unsure
    ? '<div class="unsure-note">The AI was not sure about this line. Play it, and fix the times if they are off.<br><button type="button" class="ghost" id="markRight">The times are right</button></div>'
    : "";
  box.innerHTML = `${unsureNote}
    <section class="editor-section" aria-labelledby="cueTextHeading">
      <h3 id="cueTextHeading">Text</h3>
      <label for="editText">Caption<textarea id="editText" class="lyrics" style="height:76px">${escapeHtml(b.text)}</textarea></label>
    </section>
    <section class="editor-section" aria-labelledby="cueTimingHeading">
      <h3 id="cueTimingHeading">Timing</h3>
      <div class="editor-row"><label>Start (s)<input id="editStart" type="text" inputmode="decimal" value="${b.start.toFixed(2)}"></label><label>End (s)<input id="editEnd" type="text" inputmode="decimal" value="${b.end.toFixed(2)}"></label></div>
      <div class="section-actions"><button type="button" class="ghost compact" id="setStart" title="Set start to the current playhead">Start here</button><button type="button" class="ghost compact" id="setEnd" title="Set end to the current playhead">End here</button></div>
      <details class="editor-help"><summary>Timing help</summary><p>Here means the current playhead. Start must be before End. If a timing overlaps a line in the same lane, you can choose a free lane. Undo restores the previous timing.</p></details>
    </section>
    <section class="editor-section" aria-labelledby="cueStyleHeading">
      <h3 id="cueStyleHeading">Position &amp; style</h3>
      <div class="section-heading"><span>Position <span id="positionScope" class="scope-badge"></span></span><button type="button" class="ghost compact" id="resetCuePosition">Use global position</button></div>
      <div id="cuePositionReadout" class="hint">X ${Math.round(positionOf(b, style).x)}% · Y ${Math.round(positionOf(b, style).y)}%</div>
      <div class="editor-row"><label>X (%)<input id="posX" class="range" type="range" min="5" max="95" value="${positionOf(b, style).x}" aria-label="Horizontal position"></label><label>Y (%)<input id="posY" class="range" type="range" min="5" max="95" value="${positionOf(b, style).y}" aria-label="Vertical position"></label></div>
      <label style="margin-top:12px"><span>Font <span id="fontScope" class="scope-badge"></span></span><select id="cueFont"><option value="">Use global</option>${fontOptions()}</select></label>
      <div class="editor-row"><label>Weight<select id="cueWeight"><option value="">Use global</option><option value="400">Regular</option><option value="600">Semibold</option><option value="800">Extra bold</option></select></label><label>Slant<select id="cueItalic"><option value="">Use global</option><option value="false">Upright</option><option value="true">Italic</option></select></label></div>
      <div class="section-actions"><button type="button" class="ghost compact" id="resetCueFont">Use global font style</button></div>
      <div class="editor-row"><label><span>Size (12–160 px) <span id="sizeScope" class="scope-badge"></span></span><input id="editSize" type="number" min="12" max="160" value="${b.size ?? style.size}"></label><label><span>Box width (%) <span id="widthScope" class="scope-badge"></span></span><input id="editWidth" type="number" min="1" max="100" value="${b.width ?? style.width}"></label></div>
      <div class="cue-effects">
        <h3>Effects</h3>
        <div class="editor-row">
          ${["Start", "End"].map(side => `<label>${side} effect<select id="cue${side}Effect"><option value="">Use global</option>${effectOptions(side.toLowerCase() + "Effect")}</select></label>`).join("")}
        </div>
        <div class="duration-labels">
          <span>Start <output id="cueStartSeconds" for="cueStartDuration"></output></span>
          <span>End <output id="cueEndSeconds" for="cueEndDuration"></output></span>
        </div>
        <div id="durationTrack">
          <input type="range" id="cueStartDuration" aria-label="Start effect duration" min="0" step="any">
          <input type="range" id="cueEndDuration" aria-label="End effect duration" min="0" step="any">
        </div>
        <div class="duration-labels">
          ${["Start", "End"].map(side => `<button type="button" class="ghost compact" id="cue${side}Auto" aria-label="Automatic ${side.toLowerCase()} duration">Auto</button>`).join("")}
        </div>
        <div class="hint" id="durationLimit"></div>
      </div>
      <div id="selectedFitInfo" class="hint"></div>
      <div class="section-actions"><button type="button" class="ghost compact" id="resetCueSize">Use global size</button><button type="button" class="ghost compact" id="resetCueWidth">Use global width</button></div>
      <details class="editor-help"><summary>Style help</summary><p>Inherited values follow Global style. Dragging this caption or choosing local settings creates an override for this line. Reset position, font or size independently. Box width is 1–100% of the picture, with no horizontal padding. Global width changes every line; Selected line width overrides this line only. Wrapping increases height without changing font size. Content outside the box or picture is clipped; increase width, reduce size, move inward or shorten the text. Captions at the same point overlap, with later cues in front.</p></details>
    </section>
    <div id="selectedClipNotice" class="hidden">
      <div id="captionOverflowInfo" class="hint" role="status"></div>
      <div id="selectedOverflowActions" class="section-actions"><button type="button" class="ghost compact" id="fitCaption">Fit inside frame</button><button type="button" class="ghost compact" id="widenCaption">Widen box</button></div>
    </div>
    <div class="editor-footer"><button type="button" class="ghost compact" id="useGlobal">Reset position &amp; font</button><button type="button" class="danger compact" id="deleteSelected">Delete line</button></div>`;
  $("editText").oninput = e => { b.text = e.target.value; renderPreview(); updateStyleFeedback(); renderBlocks(); renderTimeline(); };
  bindBoundedNumber($("editSize"), { min: 12, max: 160, get: () => b.size ?? style.size, apply: value => { b.size = value; renderPreview(); updateStyleFeedback(); } });
  $("fitCaption").onclick = () => fitCaption(b);
  $("widenCaption").onclick = () => widenCaption(b);
  bindBoundedNumber($("editWidth"), { min: 1, max: 100, get: () => b.width ?? style.width, apply: value => { b.width = value; renderPreview(); updateStyleFeedback(); } });
  bindTimeField($("editStart"), b, "start");
  bindTimeField($("editEnd"), b, "end");
  $("setStart").onclick = () => { pushUndo(); editCueTiming(b, { start: video.currentTime }, null, true); };
  $("setEnd").onclick = () => { pushUndo(); editCueTiming(b, { end: video.currentTime }, null, true); };
  if (b.unsure) $("markRight").onclick = () => { pushUndo(); delete b.unsure; renderAll(); };
  $("posX").oninput = e => { b.x = +e.target.value; renderPreview(); updateStyleFeedback(); };
  $("posY").oninput = e => { b.y = +e.target.value; renderPreview(); updateStyleFeedback(); };
  $("cueWeight").value = b.weight ?? style.weight;
  $("cueItalic").value = String(b.italic ?? style.italic);
  $("cueWeight").onchange = e => { pushUndo(); if (e.target.value) b.weight = Number(e.target.value); else delete b.weight; updateStyleFeedback(); refreshFonts(); };
  $("cueItalic").onchange = e => { pushUndo(); if (e.target.value) b.italic = e.target.value === "true"; else delete b.italic; updateStyleFeedback(); refreshFonts(); };
  $("cueFont").value = b.font ?? style.font;
  $("cueFont").onchange = e => { pushUndo(); if (e.target.value) b.font = e.target.value; else delete b.font; updateStyleFeedback(); refreshFonts(); };
  for (const [id, key] of [["cueStartEffect", "startEffect"], ["cueEndEffect", "endEffect"]]) {
    const input = $(id);
    input.value = b[key] ?? "";
    input.onchange = () => {
      pushUndo();
      if (isCaptionEffect(input.value, key)) b[key] = input.value;
      else delete b[key];
      updateCueDurations(b);
      updateStyleFeedback();
      renderPreview();
    };
  }
  for (const side of ["Start", "End"]) {
    const slider = $("cue" + side + "Duration");
    const key = side.toLowerCase() + "Duration";
    const start = side === "Start";
    let editing = false;
    function moveHandle(position) {
      const length = b.end - b.start;
      const timing = effectDurations(b, style);
      const other = start ? timing.end : timing.start;
      const requested = start ? position : length - position;
      const minimum = Math.min(0.01, length / 2);
      const maximum = length - (timing.limited && other ? minimum : other);
      const duration = Math.max(minimum, Math.min(maximum, Math.round(requested * 100) / 100));
      if (!editing) pushUndo();
      editing = true;
      b[key] = duration;
      // Only the moved handle gets a new preference. The opposite duration may be automatic.
      if (timing.limited && effectDurations(b, style).limited) b.durationPriority = key;
      else delete b.durationPriority;
      updateCueDurations(b);
      updateStyleFeedback();
      renderPreview();
    }
    slider.oninput = () => moveHandle(slider.valueAsNumber);
    slider.onkeydown = event => {
      const step = event.shiftKey ? 0.1 : 0.01;
      const positions = {
        ArrowLeft: -step, ArrowDown: -step, ArrowRight: step, ArrowUp: step,
        PageDown: -0.1, PageUp: 0.1, Home: -Number(slider.max), End: Number(slider.max)
      };
      if (!Object.hasOwn(positions, event.key)) return;
      event.preventDefault();
      event.stopPropagation();
      moveHandle(slider.valueAsNumber + positions[event.key]);
    };
    slider.onchange = slider.onkeyup = slider.onblur = slider.onpointerup = () => { editing = false; };
    $("cue" + side + "Auto").onclick = () => resetCueStyle(b, [key, "durationPriority"]);
  }
  updateCueDurations(b);
  $("useGlobal").onclick = () => resetCueStyle(b, cueStyleKeys);
  $("resetCuePosition").onclick = () => resetCueStyle(b, ["x", "y"]);
  $("resetCueFont").onclick = () => resetCueStyle(b, ["font", "weight", "italic"]);
  $("resetCueSize").onclick = () => resetCueStyle(b, ["size"]);
  $("resetCueWidth").onclick = () => resetCueStyle(b, ["width"]);
  $("deleteSelected").onclick = () => deleteBlock(selected);
  compactSelected(b);
  box.querySelector(".more-style").open = moreOpen;
  updateStyleFeedback();
}

function deleteBlock(index) {
  const b = blocks[index];
  if (!b) return;
  pushUndo();
  blocks.splice(index, 1);
  selected = -1;
  renderAll();
  status(`Deleted "${shorten(b.text)}". Press Undo to bring it back.`);
}

// Splits the text of a line in two: by lines if it has several, otherwise by words.
function splitText(text) {
  const parts = text.split("\n");
  if (parts.length > 1) {
    const half = Math.ceil(parts.length / 2);
    return [parts.slice(0, half).join("\n"), parts.slice(half).join("\n")];
  }
  const words = text.trim().split(/\s+/);
  if (words.length < 2) return [text, text];
  const half = Math.ceil(words.length / 2);
  return [words.slice(0, half).join(" "), words.slice(half).join(" ")];
}

// Cuts a line in the middle of its time and gives each half part of the text.
function splitBlock(index) {
  const b = blocks[index];
  if (!b) return;
  pushUndo();
  const middle = (b.start + b.end) / 2;
  const [firstText, secondText] = splitText(b.text);
  blocks.splice(index, 1, { ...b, text: firstText, end: middle }, { ...b, id: crypto.randomUUID(), text: secondText, start: middle });
  selected = index;
  renderAll();
  status("Split the line in two. Drag the edges on the timeline to adjust.");
}

function selectBlock(i, seek = true) {
  if (!blocks[i]) return;
  selected = i;
  const token = ++selectionToken;
  selectionOverride = i;
  if (seek && video.src) {
    const releaseOverride = () => {
      if (token === selectionToken) selectionOverride = -1;
    };
    video.addEventListener("seeked", releaseOverride, { once: true });
    video.currentTime = blocks[i].start;
  } else {
    selectionOverride = -1;
  }
  renderAll();
  revealOnTimeline(blocks[i].start, blocks[i].end);
}

function sortedBlockIndices() {
  return blocks.map((block, index) => ({ block, index }))
    .sort((a, b) => a.block.start - b.block.start || a.index - b.index)
    .map(entry => entry.index);
}

// Selects the previous (-1) or next (+1) line in time order.
function stepBlock(direction) {
  const order = sortedBlockIndices();
  if (!order.length) return;
  const position = order.indexOf(selected);
  const next = position < 0 ? (direction > 0 ? 0 : order.length - 1) : position + direction;
  if (next >= 0 && next < order.length) selectBlock(order[next], true);
}

function renderBlocks() {
  const box = $("blockList");
  box.innerHTML = blocks.length ? "" : '<div class="hint" style="padding:13px">No lines yet.</div>';
  sortedBlockIndices().forEach((i, displayIndex) => {
    const b = blocks[i];
    const el = document.createElement("div");
    el.className = "block" + (i === selected ? " selected" : "") + (b.unsure ? " unsure" : "");
    el.innerHTML = `<div class="block-top"><span>#${displayIndex + 1}</span><span>${fmt(b.start)} → ${fmt(b.end)}</span></div><div class="block-text">${escapeHtml(b.text)}</div><div class="block-actions"><button type="button" class="ghost" data-play>Play line</button><button type="button" class="ghost" data-split>Split</button></div>`;
    el.onclick = e => { if (e.target.tagName === "BUTTON") return; selectBlock(i, true); };
    el.querySelector("[data-play]").onclick = () => { selectBlock(i, true); linePlaybackEnd = b.end; playVideo(); };
    el.querySelector("[data-split]").onclick = () => splitBlock(i);
    box.appendChild(el);
  });
}

function renderEditBlocks() {
  const box = $("editBlockList");
  box.innerHTML = blocks.length
    ? '<div class="hint list-hint">To change the order, drag a line by its number or use ▲ ▼. The times stay in place; the lines move.</div><div class="list-head"><span>#</span><span>Text</span><span>Start (s)</span><span>End (s)</span></div>'
    : '<div class="hint">No lines yet.</div>';
  const order = sortedBlockIndices();
  order.forEach((i, displayIndex) => {
    const b = blocks[i], row = document.createElement("div"), n = displayIndex + 1;
    row.className = "edit-block-row" + (i === selected ? " selected" : "");
    row.innerHTML = `<div class="move-cell"><button type="button" class="move-btn" data-move="-1" title="Move up" aria-label="Move line ${n} up"${displayIndex === 0 ? " disabled" : ""}>▲</button><strong class="move-grip" title="Drag to move this line">${n}</strong><button type="button" class="move-btn" data-move="1" title="Move down" aria-label="Move line ${n} down"${displayIndex === order.length - 1 ? " disabled" : ""}>▼</button></div><textarea aria-label="Text of line ${n}">${escapeHtml(b.text)}</textarea><input type="text" inputmode="decimal" autocomplete="off" aria-label="Start time of line ${n}" value="${b.start.toFixed(2)}"><input type="text" inputmode="decimal" autocomplete="off" aria-label="End time of line ${n}" value="${b.end.toFixed(2)}">`;
    const [textInput, startInput, endInput] = row.querySelectorAll("textarea, input");
    row.onclick = e => {
      if (e.target.closest("textarea, input, button") || performance.now() < suppressRowClickUntil) return;
      selectBlock(i, true);
    };
    row.querySelectorAll(".move-btn").forEach(btn => {
      btn.onclick = () => moveLine(displayIndex, displayIndex + Number(btn.dataset.move), btn.dataset.move);
    });
    row.querySelector(".move-grip").onpointerdown = e => startReorder(e, displayIndex);
    textInput.oninput = e => { b.text = e.target.value; renderPreview(); renderBlocks(); renderTimeline(); };
    for (const input of [startInput, endInput]) { const wrapper = document.createElement("div"); wrapper.className = "timing-field"; input.before(wrapper); wrapper.appendChild(input); }
    bindTimeField(startInput, b, "start");
    bindTimeField(endInput, b, "end");
    box.appendChild(row);
  });
}

// Changing the order of the lines. The lines are always listed in time order, so a moved line
// cannot keep its own times. Instead the times stay in their places and the lines move: the moved
// line takes the times of its new place, and the lines in between shift by one place.
function moveLine(from, to, focusButton = null) {
  const order = sortedBlockIndices();
  if (from === to || to < 0 || to >= order.length) return;
  const places = order.map(i => [blocks[i].start, blocks[i].end]);
  const oldTexts = order.map(i => blocks[i].text);
  const lines = order.map(i => ({ ...blocks[i] }));
  const [moving] = lines.splice(from, 1);
  lines.splice(to, 0, moving);
  lines.forEach((b, k) => { [b.start, b.end] = places[k]; });
  const changed = new Set(lines.filter(b => { const old = blocks.find(c => c.id === b.id); return b.start !== old.start || b.end !== old.end; }).map(b => b.id));
  const commit = candidate => {
    pushUndo(); clearTimingNotice(); blocks = candidate;
    const lyricsUpdated = reorderLyricsBox(oldTexts, candidate.map(b => b.text));
    selectBlock(to, true);
    const row = $("editBlockList").querySelectorAll(".edit-block-row")[to];
    row?.scrollIntoView({ block: "nearest" });
    if (focusButton) row?.querySelector(`.move-btn[data-move="${focusButton}"]:not(:disabled)`)?.focus();
    status(`Moved "${shorten(moving.text)}" to place ${to + 1}. Only changed cues may use free lanes.${lyricsUpdated ? " The Lyrics box has the new order too." : ""}`);
  };
  if (laneConflicts(lines)) offerFreeLanes(() => commit(resolveLanes(lines, changed)));
  else commit(lines);
}

// If the Lyrics box held exactly these lines, it gets the new order too, so it stays the same as the
// timeline (Tap along compares the two). Section tags and empty lines stay where they are.
function reorderLyricsBox(oldTexts, newTexts) {
  const current = lyricLines();
  if (current.length !== oldTexts.length || current.some((text, k) => text !== oldTexts[k])) return false;
  if (newTexts.some(text => text.includes("\n"))) return false;
  let k = 0;
  lyrics.value = lyrics.value.split(/\r?\n/).map(raw => {
    const text = raw.trim();
    return text && !/^\[[^\]]*\]$/.test(text) ? newTexts[k++] : raw;
  }).join("\n");
  return true;
}

// Dragging a line by its number. The row follows the pointer, the other rows slide apart to show
// where it will go; near the edges, the editor body scrolls while its header stays put.
let reorder = null, suppressRowClickUntil = 0;

function reorderScroller() {
  return $("editBlockList").closest(".tab-panel-body");
}

function startReorder(e, from) {
  if (e.button > 0 || reorder) return;
  e.preventDefault(); // no text selection, and no scrolling on a touch screen (see the CSS)
  const grip = e.currentTarget, list = $("editBlockList"), rows = [...list.querySelectorAll(".edit-block-row")];
  try { grip.setPointerCapture(e.pointerId); } catch { /* the pointer is already gone */ }
  const scroller = reorderScroller();
  // Heights are measured from the top of the scrolling content, so they stay right while it scrolls.
  const base = () => scroller ? scroller.scrollTop - scroller.getBoundingClientRect().top : window.scrollY;
  const startBase = base();
  const middles = rows.map(row => { const box = row.getBoundingClientRect(); return box.top + box.height / 2 + startBase; });
  const shift = rows[from].offsetHeight + (parseFloat(getComputedStyle(list).rowGap) || 0);
  reorder = { from, to: from, rows, list, scroller, base, startBase, middles, shift, startY: e.clientY, y: e.clientY, moved: false, frame: 0 };
  grip.onpointermove = ev => { if (reorder) reorder.y = ev.clientY; };
  grip.onpointerup = () => endReorder(true);
  grip.onpointercancel = () => endReorder(false);
  reorder.frame = requestAnimationFrame(reorderFrame);
}

function reorderFrame() {
  const r = reorder;
  if (!r) return;
  r.frame = requestAnimationFrame(reorderFrame);
  if (!r.moved) {
    if (Math.abs(r.y - r.startY) < 5) return; // a small wobble is still a click
    r.moved = true;
    r.rows[r.from].classList.add("moving");
    r.list.classList.add("reordering");
  }
  // Scroll by itself near the edges: the closer to the edge, the faster.
  const edge = r.scroller ? r.scroller.getBoundingClientRect() : { top: 0, bottom: window.innerHeight };
  const zone = 48, speed = 14;
  const step = r.y < edge.top + zone ? -speed * Math.min(1, (edge.top + zone - r.y) / zone)
    : r.y > edge.bottom - zone ? speed * Math.min(1, (r.y - edge.bottom + zone) / zone) : 0;
  if (step) { if (r.scroller) r.scroller.scrollTop += step; else window.scrollBy(0, step); }
  // The dragged row follows the pointer.
  const pointer = r.y + r.base();
  r.rows[r.from].style.transform = `translateY(${pointer - r.startY - r.startBase}px)`;
  // The new place: the first earlier row whose middle is below the pointer, or the last later row
  // whose middle is above it. The rows in between slide over by one row to make room.
  let to = r.from;
  r.middles.forEach((middle, k) => {
    if (k < r.from && pointer < middle && k < to) to = k;
    if (k > r.from && pointer > middle) to = Math.max(to, k);
  });
  r.to = to;
  r.rows.forEach((row, k) => {
    if (k === r.from) return;
    const offset = to < r.from && k >= to && k < r.from ? r.shift : to > r.from && k > r.from && k <= to ? -r.shift : 0;
    row.style.transform = offset ? `translateY(${offset}px)` : "";
  });
}

function endReorder(drop) {
  if (!reorder) return;
  const { from, to, rows, list, moved, frame } = reorder;
  reorder = null;
  cancelAnimationFrame(frame);
  list.classList.remove("reordering");
  rows.forEach(row => { row.classList.remove("moving"); row.style.transform = ""; });
  if (!moved) return; // a click on the number selects the line, through the row's click
  suppressRowClickUntil = performance.now() + 300;
  if (drop && to !== from) moveLine(from, to);
}

// ---------------------------------------------------------------------------
// Timeline
// ---------------------------------------------------------------------------

// Where things are on the timeline. An x position is counted in pixels from the left edge of the
// scrollable content, so it can be compared with timelineBox.scrollLeft.
function timelineGeometry() {
  const box = timelineBox.getBoundingClientRect(), area = tracks.getBoundingClientRect();
  const d = Math.max(duration(), 0.01);
  return { offset: area.left - box.left + timelineBox.scrollLeft, width: area.width, d };
}
const timeToX = (t, g) => g.offset + t / g.d * g.width;
const xToTime = (x, g) => (x - g.offset) / g.width * g.d;

// Scrolls the timeline sideways so the time from start to end is in view, unless it already is.
function revealOnTimeline(start, end = start) {
  const g = timelineGeometry(), view = timelineBox.clientWidth, margin = 30;
  const left = timeToX(start, g), right = timeToX(end, g), now = timelineBox.scrollLeft;
  if (left >= now + margin && right <= now + view - margin) return;
  const target = right - left > view - 2 * margin ? left - margin : (left + right - view) / 2;
  timelineBox.scrollTo({ left: Math.max(0, target), behavior: "smooth" });
}

// While playing, the timeline scrolls along so the playhead stays visible, except for a few
// seconds after the user scrolls it themselves.
let userScrolledTimelineAt = 0;
["wheel", "touchstart", "pointerdown"].forEach(type =>
  timelineBox.addEventListener(type, () => { userScrolledTimelineAt = performance.now(); }, { passive: true }));

function followPlayhead() {
  if (video.paused || drag || performance.now() - userScrolledTimelineAt < 3000) return;
  const box = timelineBox.getBoundingClientRect(), head = $("playhead").getBoundingClientRect();
  if (head.left < box.left + 30 || head.right > box.right - 30) {
    timelineBox.scrollLeft += head.left - box.left - box.width * 0.25;
  }
}

function updatePlayhead() {
  if (pendingAddLineOffer && video.currentTime !== pendingAddLineOffer.time) dismissAddLineOffer();
  const d = Math.max(duration(), 0.01);
  const cur = video.currentTime || 0;
  const playhead = $("playhead");
  if (playhead) {
    playhead.style.left = (cur / d * 100 || 0) + "%";
    playhead.innerHTML = `<span class="playhead-label">${fmt(cur)}</span>`;
  }
  $("clock").textContent = fmt(cur);
  $("timelineReadout").textContent = `${fmt(cur)} / ${fmt(d)}`;
  $("timelinePlay").textContent = video.paused ? "Play" : "Pause";
  $("previewPlay").dataset.playing = String(!video.paused);
  $("previewPlay").setAttribute("aria-label", video.paused ? "Play preview" : "Pause preview");
  $("previewPlay").title = video.paused ? "Play" : "Pause";
  const playable = Number.isFinite(video.duration) && video.duration > 0 ? video.duration : 0;
  $("previewSeek").max = playable || 60; $("previewSeek").value = cur;
  $("previewSeek").setAttribute("aria-valuetext", `${fmt(cur)} of ${fmt(playable)}`);
  const playerTime = seconds => { const whole = Math.floor(seconds); return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`; };
  $("previewTime").textContent = `${playerTime(cur)} / ${playerTime(playable)}`;
  $("previewSeek").style.setProperty("--seek-fill", `${playable ? Math.min(100, cur / playable * 100) : 0}%`);
  if (video.volume > 0) lastAudibleVolume = video.volume;
  const silent = video.muted || video.volume === 0;
  const volume = Math.round((silent ? 0 : video.volume) * 100);
  $("previewVolume").value = volume;
  $("previewVolumeValue").textContent = `${volume}%`;
  $("previewVolume").setAttribute("aria-valuetext", `${volume}%`);
  $("previewMute").setAttribute("aria-label", silent ? "Unmute preview" : "Mute preview");
  $("previewMute").title = silent ? "Unmute" : `Mute (${volume}%)`;
  $("previewMute").setAttribute("aria-pressed", String(silent));
  followPlayhead();
}

// The time scale has a labelled mark every few seconds and small marks between them. The spacing
// follows the zoom, so the labels never crowd together and are never far apart.
const RULER_STEPS = [[1, 0.25], [2, 0.5], [5, 1], [10, 2], [15, 5], [30, 10], [60, 15], [120, 30]];
const clockLabel = t => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, "0")}`;
let rulerKey = "";

function renderRuler(d, width) {
  const [major, minor] = RULER_STEPS.find(([step]) => step * width / d >= 70) || RULER_STEPS.at(-1);
  const key = `${d}|${major}`;
  if (key === rulerKey) return; // the marks are placed in %, so they only change with the spacing
  rulerKey = key;
  const perMajor = Math.round(major / minor);
  let marks = "", lines = "";
  for (let k = 0; k * minor <= d + 1e-6; k++) {
    const t = k * minor, left = `left:${(t / d * 100).toFixed(4)}%`, isMajor = k % perMajor === 0;
    marks += isMajor ? `<span class="tick major" style="${left}">${clockLabel(t)}</span>` : `<span class="tick" style="${left}"></span>`;
    lines += `<i class="grid-line${isMajor ? " major" : ""}" style="${left}"></i>`;
  }
  $("ruler").innerHTML = marks;
  $("grid").innerHTML = lines;
}

function updateZoomReadout(d, width) {
  const seconds = Math.min(d, timelineBox.clientWidth * d / width);
  $("zoomValue").textContent = `${seconds < 10 ? seconds.toFixed(1) : Math.round(seconds)} s visible`;
}

function renderTimeline() {
  const focusedCueId = document.activeElement?.classList?.contains("clip") ? document.activeElement.dataset.cueId : null;
  const inner = $("timelineInner");
  tracks.querySelectorAll(".track-row").forEach(x => x.remove());
  // A short song fills the visible width; a longer one gets timelineScale pixels per second.
  const padding = parseFloat(getComputedStyle(timelineBox).paddingLeft) || 0;
  const d = Math.max(duration(), 0.01), width = Math.max(timelineBox.clientWidth - 2 * padding, 300, d * timelineScale);
  inner.style.width = width + "px";
  renderRuler(d, width);

  assignLanes(blocks);
  const totalLanes = Math.max(2, ...blocks.map(b => b.lane + 2));

  tracks.style.minHeight = `${Math.max(90, totalLanes * 42 + 18)}px`;
  const rows = [];
  for (let i = 0; i < totalLanes; i++) {
    const row = document.createElement("div");
    row.className = "track-row";
    tracks.appendChild(row);
    rows.push(row);
  }
  // Each line shows its number, the same as in All lines and in the AI's messages.
  const number = new Map(sortedBlockIndices().map((index, k) => [index, k + 1]));
  blocks.forEach((b, i) => {
    const lane = b.lane || 0, row = rows[Math.min(lane, rows.length - 1)] || rows[0], el = document.createElement("div");
    el.className = "clip" + (drag?.index === i && drag.collision ? " collision" : "") + (i === selected ? " selected" : "") + (b.unsure ? " unsure" : "");
    el.dataset.index = i;
    el.dataset.cueId = b.id;
    el.dataset.n = number.get(i);
    el.tabIndex = 0; el.setAttribute("role", "button");
    el.setAttribute("aria-label", `Line ${number.get(i)}: ${b.text}. ${fmt(b.start)} to ${fmt(b.end)}. Lane ${lane + 1}.`);
    el.setAttribute("aria-pressed", String(i === selected));
    el.onkeydown = e => clipKeydown(e, b.id);
    el.title = `${number.get(i)}. ${b.text}\n${fmt(b.start)} → ${fmt(b.end)}`;
    el.style.left = (b.start / d * 100) + "%";
    el.style.width = Math.max((b.end - b.start) / d * 100, 0.2) + "%";
    el.append(b.text);
    el.onpointerdown = e => startClipDrag(e, i, "move");
    ["left", "right"].forEach(side => {
      const h = document.createElement("i");
      h.className = "handle " + side;
      h.onpointerdown = e => startClipDrag(e, i, side);
      el.appendChild(h);
    });
    row.appendChild(el);
  });
  updateZoomReadout(d, width);
  updatePlayhead();
  if (focusedCueId) [...tracks.querySelectorAll(".clip")].find(el => el.dataset.cueId === focusedCueId)?.focus({ preventScroll: true });
}

// While the video plays, the selected line changes often; mark it without drawing everything again.
function markSelectedClip() {
  tracks.querySelectorAll(".clip").forEach(el => {
    const current = Number(el.dataset.index) === selected;
    el.classList.toggle("selected", current); el.setAttribute("aria-pressed", String(current));
  });
}

function clipKeydown(event, id) {
  if (exportController || tap || event.ctrlKey || event.metaKey || event.altKey) return;
  const index = blocks.findIndex(b => b.id === id), cue = blocks[index];
  if (!cue) return;
  const key = event.key;
  if (!["Enter", " ", "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Delete", "Backspace"].includes(key)) return;
  event.preventDefault(); event.stopPropagation();
  if (key === "Enter" || key === " ") { selectBlock(index, true); return; }
  if (key === "Delete" || key === "Backspace") { deleteBlock(index); tracks.querySelector(".clip")?.focus(); return; }
  selected = index;
  if (key === "ArrowUp" || key === "ArrowDown") {
    const lane = Math.max(0, cue.lane + (key === "ArrowDown" ? 1 : -1));
    if (lane === cue.lane) return;
    if (blocks.some(other => other.id !== cue.id && other.lane === lane && overlaps(cue, other))) return status("That lane contains an overlapping cue. Choose an empty lane; timings were kept.");
    pushUndo(); cue.lane = lane; renderAll(); status(`Line moved to lane ${lane + 1}. Times were kept.`);
  } else {
    const amount = (event.shiftKey ? .5 : .05) * (key === "ArrowRight" ? 1 : -1), length = cue.end - cue.start;
    const start = Math.max(0, Math.min(duration() - length, cue.start + amount));
    if (Math.abs(start - cue.start) < 1e-7) return;
    pushUndo(); editCueTiming(cue, { start, end: start + length }, null, true);
  }
}

function renderAll() { assignLanes(blocks); renderBlocks(); renderEditBlocks(); renderInspector(); renderTimeline(); renderPreview(); refreshSongMode(); }

// Zoom. The time at anchorX (pixels from the left edge of the visible timeline) stays in the same
// place on screen: by default the playhead if it is in view, otherwise the middle.
const ZOOM_MIN = Number($("timelineZoom").min), ZOOM_MAX = Number($("timelineZoom").max);

function setZoom(scale, anchorX = null) {
  scale = Math.round(Math.max(ZOOM_MIN, Math.min(ZOOM_MAX, scale)));
  if (scale === timelineScale) return;
  const g = timelineGeometry(), view = timelineBox.clientWidth;
  if (anchorX === null) {
    const head = timeToX(video.currentTime || 0, g) - timelineBox.scrollLeft;
    anchorX = head >= 0 && head <= view ? head : view / 2;
  }
  const anchorTime = xToTime(timelineBox.scrollLeft + anchorX, g);
  timelineScale = scale;
  $("timelineZoom").value = scale;
  renderTimeline();
  timelineBox.scrollLeft = timeToX(anchorTime, timelineGeometry()) - anchorX;
}

$("timelineZoom").oninput = e => setZoom(Number(e.target.value));

// The mouse wheel scrolls the timeline sideways; at either end it scrolls the page again.
// Ctrl + wheel, or pinching on a touchpad, zooms in and out around the pointer.
timelineBox.addEventListener("wheel", e => {
  if (e.ctrlKey || e.metaKey) {
    e.preventDefault();
    setZoom(timelineScale * Math.exp(-e.deltaY * 0.002), e.clientX - timelineBox.getBoundingClientRect().left);
    return;
  }
  if (e.shiftKey || Math.abs(e.deltaX) >= Math.abs(e.deltaY)) return; // already sideways
  const step = e.deltaY * (e.deltaMode === 1 ? 40 : e.deltaMode === 2 ? timelineBox.clientWidth : 1);
  const max = timelineBox.scrollWidth - timelineBox.clientWidth;
  if (max <= 0 || (step < 0 && timelineBox.scrollLeft <= 0) || (step > 0 && timelineBox.scrollLeft >= max - 1)) return;
  e.preventDefault();
  timelineBox.scrollLeft += step;
}, { passive: false });

// A short song fills the timeline, so its width depends on the window.
new ResizeObserver(() => renderTimeline()).observe(timelineBox);

// A tap on a line selects it and jumps to its start. Dragging the line moves it; dragging an edge
// changes its start or end. On touch screens only the selected line can be dragged (see the CSS),
// so swiping over other lines still scrolls the timeline.
let suppressClickUntil = 0;

function startClipDrag(e, index, type) {
  if (exportController) return;
  if (e.button > 0) return; // only the main mouse button, a finger or a pen
  e.stopPropagation();
  const b = blocks[index];
  // A finger on a line that is not selected may be starting to scroll the timeline,
  // so it can only select the line with a tap, not move it.
  if (e.pointerType === "touch" && type === "move" && index !== selected) type = "tap";
  drag = { type, index, startX: e.clientX, startY: e.clientY, lane: b.lane, start: b.start, end: b.end, duration: duration(), moved: false, undo: snapshot() };
  // Capture on the track area, which is not re-created during the drag, so every move reaches
  // tracks.onpointermove, even when the pointer leaves the line.
  try { tracks.setPointerCapture(e.pointerId); } catch { /* the pointer is already gone */ }
}

// While a line or an edge is dragged, it snaps to the playhead and to the edges of the other lines
// when it comes within a few pixels of them. So lines can meet exactly, and an edge can be put
// exactly where the video is paused. Holding Alt turns snapping off.
const SNAP_PIXELS = 8;

function snapPoints() {
  const points = blocks.flatMap((other, j) => j === drag.index ? [] : [other.start, other.end]);
  // When a whole line is moved, its old start (where a tap left the playhead) is not a target.
  if (video.src && !(drag.type === "move" && Math.abs(video.currentTime - drag.start) < 0.01)) points.push(video.currentTime);
  return points;
}

function nearestSnap(t, points, tolerance) {
  let best = null, bestDistance = tolerance;
  for (const p of points) {
    const distance = Math.abs(p - t);
    if (distance <= bestDistance) { best = p; bestDistance = distance; }
  }
  return best;
}

tracks.onpointermove = e => {
  if (!drag || drag.type === "position" || drag.type === "tap") return;
  const b = blocks[drag.index];
  if (!b) return;
  if (!drag.moved) {
    if (Math.abs(e.clientX - drag.startX) < 4 && (drag.type !== "move" || Math.abs(e.clientY - drag.startY) < 4)) return; // a small wobble is still a tap
    drag.moved = true;
    pushUndo(drag.undo);
    selected = drag.index;
    delete b.unsure; // the user is fixing this line
  }
  const d = drag.duration, r = tracks.getBoundingClientRect(), secondsPerPixel = d / r.width;
  const points = e.altKey ? [] : snapPoints(), tolerance = SNAP_PIXELS * secondsPerPixel;
  if (drag.type === "move") {
    const length = drag.end - drag.start;
    const horizontal = Math.abs(e.clientX - drag.startX) >= 4;
    let start = drag.start + (horizontal ? (e.clientX - drag.startX) * secondsPerPixel : 0);
    b.lane = Math.max(0, drag.lane + Math.round((e.clientY - drag.startY) / 42));
    const toStart = horizontal ? nearestSnap(start, points, tolerance) : null, toEnd = horizontal ? nearestSnap(start + length, points, tolerance) : null;
    if (toStart !== null && (toEnd === null || Math.abs(toStart - start) <= Math.abs(toEnd - start - length))) start = toStart;
    else if (toEnd !== null) start = toEnd - length;
    b.start = Math.max(0, Math.min(d - length, start));
    b.end = b.start + length;
  } else {
    let t = Math.max(0, Math.min(d, (e.clientX - r.left) * secondsPerPixel));
    t = nearestSnap(t, points, tolerance) ?? t;
    if (drag.type === "left") b.start = Math.min(t, b.end - .05);
    else if (drag.type === "right") b.end = Math.max(t, b.start + .05);
  }
  drag.collision = blocks.some(other => other !== b && other.lane === b.lane && overlaps(b, other));
  renderInspector(); renderTimeline(); renderPreview();
};

tracks.onpointerup = () => {
  if (!drag || drag.type === "position") return;
  const { index, moved, collision, start, end, lane } = drag;
  if (collision) Object.assign(blocks[index], { start, end, lane });
  drag = null;
  if (collision) status("That lane contains an overlapping cue. Drop on an empty lane; other cues were kept.");
  suppressClickUntil = performance.now() + 400; // the click that follows belongs to this drag
  if (moved) renderAll(); else selectBlock(index, true);
};

// The browser took over the gesture, for example to scroll the timeline.
tracks.onpointercancel = () => {
  if (!drag || drag.type === "position") return;
  const moved = drag.moved;
  if (moved && blocks[drag.index]) Object.assign(blocks[drag.index], { start: drag.start, end: drag.end, lane: drag.lane });
  drag = null;
  if (moved) renderAll();
};

function seekTimeline(e, element) {
  if (exportController) return;
  if (!video.src) return;
  const r = element.getBoundingClientRect();
  video.currentTime = Math.max(0, Math.min(duration(), (e.clientX - r.left) / r.width * duration()));
  updatePlayhead();
}

// Clicking an empty part of the timeline moves the playhead there.
tracks.onclick = e => {
  if (performance.now() < suppressClickUntil) return;
  if (e.target === tracks || e.target.classList.contains("track-row")) seekTimeline(e, tracks);
};

// Clicking or dragging along the time scale moves the playhead, with a mouse or a finger.
let scrubbing = false;
const ruler = $("ruler");
ruler.onpointerdown = e => {
  if (e.button > 0 || !video.src) return;
  scrubbing = true;
  try { ruler.setPointerCapture(e.pointerId); } catch { /* the pointer is already gone */ }
  seekTimeline(e, ruler);
};
ruler.onpointermove = e => { if (scrubbing) seekTimeline(e, ruler); };
ruler.onpointerup = ruler.onpointercancel = () => { scrubbing = false; };

// After a jump while paused, for example with the video's own controls or Shift + arrow, the
// timeline scrolls to the playhead. (Selecting a line scrolls to the whole line; see selectBlock.)
video.addEventListener("seeked", () => {
  if (video.paused && !scrubbing && !drag && selectionOverride < 0) revealOnTimeline(video.currentTime);
});

$("previewPlay").onclick = togglePlay;
// Track the whole image gesture, including captured caption drags. The controls
// live outside videoWrap, and the position handle is explicitly excluded.
let previewImageGesture = null;
const previewImage = $("videoWrap");
previewImage.addEventListener("pointerdown", e => {
  previewImageGesture = e.isPrimary && e.button === 0 && !e.target.closest("button,input,select,textarea,a,summary,[role=button]")
    ? { id: e.pointerId, x: e.clientX, y: e.clientY, moved: false } : null;
}, true);
previewImage.addEventListener("pointermove", e => {
  const gesture = previewImageGesture;
  if (gesture?.id === e.pointerId && Math.hypot(e.clientX - gesture.x, e.clientY - gesture.y) >= 3) gesture.moved = true;
}, true);
previewImage.addEventListener("pointercancel", () => { previewImageGesture = null; }, true);
window.addEventListener("pointerup", () => { previewImageGesture = null; });
window.addEventListener("pointercancel", () => { previewImageGesture = null; });
previewImage.addEventListener("pointerup", e => {
  const gesture = previewImageGesture;
  previewImageGesture = null;
  if (!gesture || gesture.id !== e.pointerId || gesture.moved || Math.hypot(e.clientX - gesture.x, e.clientY - gesture.y) >= 3) return;
  if (exportController || tap || scrubbing || drag?.moved) return;
  const rect = previewImage.getBoundingClientRect();
  if (e.clientX >= rect.left && e.clientX <= rect.right && e.clientY >= rect.top && e.clientY <= rect.bottom) togglePlay();
}, true);
$("previewSeek").oninput = e => {
  if (!mediaFile || !Number.isFinite(video.duration)) return;
  linePlaybackEnd = null; video.currentTime = Math.max(0, Math.min(video.duration, Number(e.target.value)));
  updatePlayhead(); renderPreview();
};
$("previewVolume").oninput = e => {
  video.volume = Math.max(0, Math.min(1, Number(e.target.value) / 100));
  if (video.volume > 0) video.muted = false;
  updatePlayhead();
};
$("previewMute").onclick = () => {
  if (video.muted || video.volume === 0) {
    if (video.volume === 0) video.volume = lastAudibleVolume;
    video.muted = false;
  } else video.muted = true;
  updatePlayhead();
};
$("previewMore").onclick = () => {
  const open = $("previewMenu").hidden;
  $("previewMenu").hidden = !open;
  $("previewMore").setAttribute("aria-expanded", String(open));
  if (open) $("previewMenu").querySelector('[aria-checked="true"]')?.focus();
};
function closePreviewMenu() { $("previewMenu").hidden = true; $("previewMore").setAttribute("aria-expanded", "false"); }
document.addEventListener("pointerdown", e => { if (!e.target.closest(".preview-more, #previewMenu")) closePreviewMenu(); });
$("previewMenu").onkeydown = e => {
  if (e.key === "Escape") { e.stopPropagation(); closePreviewMenu(); $("previewMore").focus(); }
  if (["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End"].includes(e.key)) {
    e.preventDefault(); e.stopPropagation(); const items = [...$("previewMenu").querySelectorAll("button")], index = items.indexOf(document.activeElement);
    const next = e.key === "Home" ? 0 : e.key === "End" ? items.length - 1 : (index + (["ArrowRight", "ArrowDown"].includes(e.key) ? 1 : -1) + items.length) % items.length; items[next].focus();
  }
};
$("previewMenu").querySelectorAll("[data-rate]").forEach(button => { button.onclick = () => { video.playbackRate = Number(button.dataset.rate); updatePlaybackRate(); closePreviewMenu(); $("previewMore").focus(); }; });
function updatePlaybackRate() {
  $("previewMore").textContent = `${video.playbackRate}×`;
  $("previewMore").setAttribute("aria-label", `Playback speed ${video.playbackRate} times`);
  $("previewMenu").querySelectorAll("[data-rate]").forEach(button => button.setAttribute("aria-checked", String(Number(button.dataset.rate) === video.playbackRate)));
}
video.addEventListener("ratechange", updatePlaybackRate);
$("previewSelected").onclick = () => { if (blocks[selected] && mediaFile) { video.pause(); selectBlock(selected, true); } };
video.addEventListener("volumechange", updatePlayhead);
video.addEventListener("pause", renderPreview);
video.addEventListener("loadeddata", renderPreview);
video.addEventListener("emptied", renderPreview);
video.addEventListener("seeked", renderPreview);

$("timelineStart").onclick = () => { if (!video.src) return; video.currentTime = 0; updatePlayhead(); };
$("timelinePlay").onclick = togglePlay;
$("timelinePrev").onclick = () => stepBlock(-1);
$("timelineNext").onclick = () => stepBlock(1);
$("prevBlock").onclick = () => stepBlock(-1);
$("nextBlock").onclick = () => stepBlock(1);

let pendingAddLineOffer = null;
const ADD_LINE_STATUS = "Not enough time remains for a readable caption. Choose an option beside Add line.";
function dismissAddLineOffer() {
  if (pendingAddLineOffer && $("status").textContent === ADD_LINE_STATUS) status("Add line options closed. Click Add line at the current playhead.");
  pendingAddLineOffer = null;
  $("addLineNotice").classList.add("hidden");
  $("addLineNotice").replaceChildren();
}
for (const event of ["seeking", "play", "emptied"]) video.addEventListener(event, dismissAddLineOffer);

$("addBlock").onclick = () => {
  const end = Number.isFinite(video.duration) && video.duration > 0 ? video.duration : duration();
  const t = Math.max(0, Math.min(video.currentTime || 0, end));
  if (end - t < 1 - 1e-7) {
    const notice = $("addLineNotice"), start = Math.max(0, end - 2), revision = projectRevision;
    const offer = { time: video.currentTime, revision };
    pendingAddLineOffer = offer;
    const currentOffer = () => pendingAddLineOffer === offer && video.currentTime === offer.time && projectRevision === offer.revision;
    const [candidate] = assignLanes([{ text: "New lyric line", start, end }, ...blocks.map(cue => ({ ...cue }))]);
    notice.classList.remove("hidden");
    notice.innerHTML = `<p>${end - t < .01 ? "There is no room" : `Only ${(end - t).toFixed(2)} s remains`} after the playhead. No line was added. You can add a ${(end - start).toFixed(2)} s line ending at ${fmt(end)} in free lane ${candidate.lane + 1}, or move the playhead earlier.</p><button type="button" class="primary" id="addEndingLine">Add ${fmt(start)}–${fmt(end)} (${(end - start).toFixed(2)} s) in lane ${candidate.lane + 1}</button><button type="button" class="ghost" id="moveForNewLine">Move playhead to ${fmt(start)}</button><button type="button" class="ghost" id="cancelAddLine">Cancel</button>`;
    $("addEndingLine").onclick = () => {
      if (!currentOffer()) { dismissAddLineOffer(); return status("The playhead or project changed. Click Add line again to choose its timing."); }
      addNewLine(start, end);
    };
    $("moveForNewLine").onclick = () => {
      if (!currentOffer()) { dismissAddLineOffer(); return status("The playhead or project changed. Click Add line again to choose its timing."); }
      dismissAddLineOffer();
      if (!mediaFile) return status("Choose the media to move the playhead.");
      video.pause(); video.currentTime = start; updatePlayhead(); renderPreview();
      status(`Playhead moved to ${fmt(start)}. Click Add line when ready; no line was added.`);
    };
    $("cancelAddLine").onclick = () => { dismissAddLineOffer(); $("addBlock").focus(); };
    status(ADD_LINE_STATUS);
    return;
  }
  addNewLine(t, Math.min(end, t + 2));
};

function addNewLine(start, end) {
  dismissAddLineOffer();
  pushUndo();
  const block = { id: crypto.randomUUID(), text: "New lyric line", start, end };
  blocks.push(block);
  selected = blocks.length - 1;
  setActiveTab("selected");
  renderAll();
  status(`Added a ${(end - start).toFixed(2)} s line at ${fmt(start)}–${fmt(end)} in lane ${block.lane + 1}. Other lines were kept. Undo removes it.`);
  // Select the placeholder text so typing replaces it.
  const editor = $("editText");
  if (editor) { editor.focus(); editor.select(); }
}

$("loadText").onclick = () => $("textFile").click();
$("textFile").onchange = async e => {
  const f = e.target.files?.[0];
  e.target.value = ""; // lets the same file be chosen again later
  if (f) { lyrics.value = await f.text(); refreshSongMode(); }
};

let activeTab = "selected";
const tabScrollPositions = new Map();
function setActiveTab(tabName) {
  const scroller = document.querySelector(".tab-panel-body");
  tabScrollPositions.set(activeTab, scroller.scrollTop);
  activeTab = tabName;
  document.querySelectorAll(".tab-button").forEach(btn => {
    const current = btn.dataset.tab === tabName;
    btn.classList.toggle("active", current); btn.setAttribute("aria-selected", String(current)); btn.tabIndex = current ? 0 : -1;
  });
  document.querySelectorAll(".tab-content").forEach(panel => {
    const current = panel.dataset.panel === tabName;
    panel.classList.toggle("active", current); panel.hidden = !current;
  });
  renderPreview();
  scroller.scrollTop = tabScrollPositions.get(tabName) || 0;
}
document.querySelectorAll(".tab-button").forEach(btn => {
  btn.onclick = () => setActiveTab(btn.dataset.tab);
  btn.onkeydown = e => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
    e.preventDefault(); e.stopPropagation();
    const tabs = [...document.querySelectorAll(".tab-button")], index = tabs.indexOf(btn);
    const next = e.key === "Home" ? 0 : e.key === "End" ? tabs.length - 1 : (index + (e.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length;
    setActiveTab(tabs[next].dataset.tab); tabs[next].focus();
  };
});

$("fullscreen").onclick = async () => {
  const wrap = $("previewShell");
  if (!document.fullscreenElement && !wrap.classList.contains("fullscreen-fallback")) inlineCaptionHeight = getMediaBounds().height;
  fullscreenTransition = true;
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else if (wrap.classList.contains("fullscreen-fallback")) wrap.classList.remove("fullscreen-fallback");
    else if (wrap.requestFullscreen) await wrap.requestFullscreen();
    else wrap.classList.add("fullscreen-fallback");
  } catch { wrap.classList.toggle("fullscreen-fallback"); }
  finally { fullscreenTransition = false; }
  updateFullscreenControl(); shownKey = ""; renderPreview();
};
function updateFullscreenControl() {
  const expanded = document.fullscreenElement === $("previewShell") || $("previewShell").classList.contains("fullscreen-fallback");
  $("fullscreen").dataset.expanded = String(expanded);
  $("fullscreen").title = expanded ? "Exit fullscreen" : "Enter fullscreen";
  $("fullscreen").setAttribute("aria-label", $("fullscreen").title);
  $("fullscreen").setAttribute("aria-pressed", String(expanded));
}
document.addEventListener("fullscreenchange", () => { updateFullscreenControl(); shownKey = ""; renderPreview(); });
window.addEventListener("keydown", e => {
  if (exportController) return;
  if (e.key === "Escape") { $("previewShell").classList.remove("fullscreen-fallback"); updateFullscreenControl(); renderPreview(); }
});
new ResizeObserver(() => { shownKey = ""; renderPreview(); }).observe($("videoWrap"));

// Freeze every editing and transport control while recording/muxing. Cancel stays usable.
let exportControlStates = [];
function setExportLocked(locked) {
  if (locked) {
    exportControlStates = [...document.querySelectorAll("button, input, textarea, select")]
      .filter(el => el.id !== "cancelExport" && !el.closest("#exportReview")).map(el => [el, el.disabled]);
    exportControlStates.forEach(([el]) => { el.disabled = true; });
    video.controls = false;
    document.body.classList.add("exporting");
  } else {
    exportControlStates.forEach(([el, disabled]) => { el.disabled = disabled; });
    exportControlStates = [];
    video.controls = false;
    document.body.classList.remove("exporting");
    updateUndoButtons();
  }
  $("cancelExport").classList.toggle("hidden", !locked);
  renderPreview();
}
$("cancelExport").onclick = () => {
  exportController?.abort();
  if (ffmpeg) { ffmpeg.terminate(); ffmpeg = null; ffmpegLoaded = false; }
};

// ---------------------------------------------------------------------------
// Global style
// ---------------------------------------------------------------------------

// Global edits replace only the matching local property, including draft cues.
function fontOptions() {
  const option = id => `<option value="${id}">${FONT_NAMES[id]}</option>`;
  const legacy = Object.keys(FONT_NAMES).filter(id => !ARMENIAN_FONT_IDS.includes(id) && !LATIN_FONT_IDS.includes(id));
  return `<optgroup label="Armenian — native letterforms">${ARMENIAN_FONT_IDS.map(option).join("")}</optgroup><optgroup label="Latin fonts — shared Armenian fallback">${LATIN_FONT_IDS.map(option).join("")}</optgroup><optgroup label="Saved project fonts" hidden>${legacy.map(option).join("")}</optgroup>`;
}
$("armenianFontSamples").addEventListener("toggle", () => {
  if (!$("armenianFontSamples").open || $("armenianFontSampleList").childElementCount) return;
  for (const id of ARMENIAN_FONT_IDS) {
    const button = document.createElement("button"), title = document.createElement("strong"), sample = document.createElement("span");
    button.type = "button"; button.className = "font-choice"; button.dataset.font = id;
    button.setAttribute("aria-pressed", String(style.font === id));
    title.textContent = FONT_NAMES[id]; sample.textContent = FONT_SAMPLE;
    sample.style.font = fontSpec({ font: id, weight: 400, italic: false }, style, 28);
    button.append(title, sample); $("armenianFontSampleList").appendChild(button);
    button.onclick = () => { $("styleFont").value = id; setStyle({ font: id }, button); styleEditTarget = null; };
  }
});
function effectOptions(key) {
  const extra = key === "startEffect" ? START_ONLY_EFFECTS : END_ONLY_EFFECTS;
  const options = { ...CAPTION_EFFECTS, ...extra };
  return Object.entries(options).map(([value, label]) => `<option value="${value}">${label}</option>`).join("");
}
for (const [id, key] of [["styleStartEffect", "startEffect"], ["styleEndEffect", "endEffect"]]) {
  const input = $(id);
  input.innerHTML = effectOptions(key);
  input.onchange = () => {
    if (isCaptionEffect(input.value, key)) setStyle({ [key]: input.value }, input);
  };
}
$("styleFont").innerHTML = fontOptions();
const STYLE_LIMITS = { width: [1, 100], weight: [400, 800], x: [5, 95], y: [5, 95], size: [12, 120], outlineWidth: [0, 12], boxOpacity: [0, 1] };

// Every field change is one Undo step: the state before the first change of a field is saved, and
// the step ends when the field is left or its change is complete (for example a color is chosen).
let styleEditTarget = null;
function beginStyleEdit(target) {
  if (styleEditTarget === target) return;
  pushUndo();
  styleEditTarget = target;
}
$("stylePanel").addEventListener("change", () => { styleEditTarget = null; });
$("stylePanel").addEventListener("focusout", () => { styleEditTarget = null; });

function setStyle(changes, target) {
  beginStyleEdit(target);
  applyGlobalStyle(changes);
  updateStyleControls();
  if ("font" in changes || "weight" in changes || "italic" in changes) refreshFonts();
  renderPreview();
  renderInspector();
}

function applyGlobalStyle(changes) {
  Object.assign(style, changes);
  for (const cue of [...blocks, ...manualDraft]) for (const key of Object.keys(changes)) delete cue[key];
}

[["styleWidth", "width"], ["styleSize", "size"], ["styleOutlineWidth", "outlineWidth"], ["styleXNumber", "x"], ["styleYNumber", "y"]].forEach(([id, key]) => {
  const input = $(id), [min, max] = STYLE_LIMITS[key];
  bindBoundedNumber(input, { min, max, get: () => style[key], apply: value => setStyle({ [key]: value }, input), digits: ["x", "y"].includes(key) ? 1 : 0 });
  input.addEventListener("wheel", () => { if (document.activeElement === input) input.blur(); }, { passive: true });
});
$("applyFontAll").onclick = () => { pushUndo(); [...blocks, ...manualDraft].forEach(cue => delete cue.font); renderPreview(); renderInspector(); refreshFonts(); status("Every line now uses the selected global font. Undo restores individual fonts."); };
$("applyWeightAll").onclick = () => { styleEditTarget = null; pushUndo(); [...blocks, ...manualDraft].forEach(cue => delete cue.weight); renderPreview(); renderInspector(); refreshFonts(); status(`Every line now uses weight ${style.weight}. Undo restores individual weights.`); };
$("applySizeAll").onclick = () => { pushUndo(); [...blocks, ...manualDraft].forEach(b => delete b.size); renderPreview(); renderInspector(); status(`All lines now inherit the global size ${style.size}. Undo restores custom sizes.`); };
$("applyWidthAll").onclick = () => {
  styleEditTarget = null;
  pushUndo();
  applyGlobalStyle({ width: style.width });
  renderPreview(); renderInspector();
  status(`All lines now inherit the global width ${style.width}%. Undo restores custom widths.`);
};
$("centerGlobalPosition").onclick = e => { setStyle({ x: 50, y: 50 }, e.currentTarget); syncStyleInputs(); };
$("useSelectedGlobalPosition").onclick = () => { if (blocks[selected]) resetCueStyle(blocks[selected], ["x", "y"]); };

$("styleColor").oninput = e => setStyle({ color: e.target.value }, e.target);
$("styleX").oninput = e => setStyle({ x: Number(e.target.value) }, e.target);
$("styleY").oninput = e => setStyle({ y: Number(e.target.value) }, e.target);
$("styleFont").onchange = e => setStyle({ font: e.target.value }, e.target);
$("styleWeight").onchange = e => setStyle({ weight: Number(e.target.value) }, e.target);
$("styleItalic").onchange = e => setStyle({ italic: e.target.checked }, e.target);
$("styleOutline").oninput = e => setStyle({ outline: e.target.value }, e.target);
$("styleBox").onchange = e => setStyle({ box: e.target.checked }, e.target);
$("styleBoxColor").oninput = e => setStyle({ boxColor: e.target.value }, e.target);
$("styleBoxOpacity").oninput = e => setStyle({ boxOpacity: Number(e.target.value) }, e.target);

$("resetStyle").onclick = e => {
  setStyle({ ...DEFAULT_STYLE }, e.currentTarget);
  styleEditTarget = null;
  syncStyleInputs();
  status("The style is back to the default: white text, size 36, no outline and no box.");
};
$("applyAllStyle").onclick = () => {
  const keys = cueStyleKeys;
  if (![...blocks,...manualDraft].some(cue => keys.some(key => Object.hasOwn(cue,key)))) return;
  styleEditTarget = null;
  pushUndo();
  for (const cue of [...blocks,...manualDraft]) for (const key of keys) delete cue[key];
  renderAll(); refreshFonts();
  status("All lines now use the current global style. Text, timings and lanes are unchanged. Undo restores individual styles.");
};

// Settings that do nothing at the moment are greyed out: the outline color without an outline, and
// the box color and opacity without a box.
function updateStyleControls() {
  for (const key of ["x", "y"]) {
    const input = $(key === "x" ? "styleXNumber" : "styleYNumber");
    if (document.activeElement !== input) input.value = style[key];
    $(key === "x" ? "styleX" : "styleY").value = style[key];
  }
  updateStyleFeedback();
  $("globalPositionReadout").textContent = `X ${style.x.toFixed(1)}% · Y ${style.y.toFixed(1)}%`;
  $("styleOutline").disabled = style.outlineWidth === 0;
  if ($("styleOutlineEnabled")) {
    $("styleOutlineEnabled").checked = style.outlineWidth > 0;
    $("outlineOptions").classList.toggle("hidden", style.outlineWidth === 0);
  }
  $("styleBoxColor").disabled = !style.box;
  $("styleBoxOpacity").disabled = !style.box;
  $("boxOptions")?.classList.toggle("hidden", !style.box);
  $("styleBoxOpacityValue").textContent = `${Math.round(style.boxOpacity * 100)}%`;
}

function syncStyleInputs() {
  $("styleXNumber").value = style.x;
  $("styleYNumber").value = style.y;
  $("styleX").value = style.x;
  $("styleY").value = style.y;
  $("styleFont").value = style.font;
  $("styleWeight").value = style.weight;
  $("styleItalic").checked = style.italic;
  $("styleSize").value = style.size;
  $("styleWidth").value = style.width;
  $("styleColor").value = style.color;
  $("styleOutline").value = style.outline;
  $("styleOutlineWidth").value = style.outlineWidth;
  $("styleBox").checked = style.box;
  $("styleBoxColor").value = style.boxColor;
  $("styleBoxOpacity").value = style.boxOpacity;
  $("styleStartEffect").value = style.startEffect;
  $("styleEndEffect").value = style.endEffect;
  updateStyleControls();
}

// Copies the style settings from a project file, the autosave or an Undo step. Values of the wrong
// type are skipped and numbers are put into range, so a damaged file cannot hide the text.
function applyStyle(source) {
  Object.assign(style, DEFAULT_STYLE);
  if (!source || typeof source !== "object") { syncStyleInputs(); return; }
  Object.assign(style, readCaptionEffects(source));
  // Older project files predate the font picker and used the original sans face.
  if (!("font" in source)) style.font = "sans";
  for (const key of Object.keys(style)) {
    if (key === "startEffect" || key === "endEffect") continue;
    const value = source[key];
    if (typeof value !== typeof style[key]) continue;
    if (typeof value === "number") {
      if (!Number.isFinite(value)) continue;
      const [min, max] = STYLE_LIMITS[key];
      style[key] = Math.min(max, Math.max(min, value));
    } else if (typeof value === "string") {
      if (key === "font" && value in FONT_FAMILIES) style.font = value;
      else if (/^#[0-9a-f]{6}$/i.test(value)) style[key] = value.toLowerCase();
    } else {
      style[key] = value;
    }
  }
  syncStyleInputs();
  refreshFonts();
}

function inlineAction(inputId, button) {
  const input = $(inputId), label = input.closest("label"), pair = document.createElement("div");
  pair.className = "field-action"; label.after(pair);
  label.htmlFor = inputId;
  const controls = document.createElement("div"); controls.className = "field-action-controls";
  controls.append(input, button); pair.append(label, controls);
}
function propertyReset(inputId, key, cue, existingId) {
  const button = existingId ? $(existingId) : document.createElement("button");
  button.type = "button"; button.className = "ghost compact"; button.textContent = "Use global";
  button.dataset.resetProperty = key; button.setAttribute("aria-label", `Use global ${key}`);
  button.onclick = () => { resetCueStyle(cue, [key]); $(inputId)?.focus({ preventScroll: true }); }; inlineAction(inputId, button);
}
function compactSelected(cue) {
  const panel = $("inspector"), timing = $("editStart").closest("section"), section = $("editSize").closest("section");
  const heading = document.createElement("h2"); heading.className = "mockup-heading"; heading.textContent = `Line ${selected + 1}`; panel.prepend(heading);
  inlineAction("editStart", $("setStart")); inlineAction("editEnd", $("setEnd"));
  const sizeRow = $("editSize").closest(".editor-row"); timing.after(sizeRow);
  propertyReset("editSize", "size", cue, "resetCueSize"); propertyReset("editWidth", "width", cue, "resetCueWidth");
  propertyReset("posX", "x", cue); propertyReset("posY", "y", cue);
  const more = document.createElement("details"); more.className = "editor-help more-style"; more.innerHTML = "<summary>More style</summary>";
  section.append(more);
  more.append($("cueFont").closest("label"), $("cueWeight").closest(".editor-row"), $("resetCueFont"));
  propertyReset("cueFont", "font", cue); propertyReset("cueWeight", "weight", cue); propertyReset("cueItalic", "italic", cue);
  const help = section.querySelector('details:not(.more-style)');
  if (help) help.append($("resetCuePosition"), $("resetCueFont"), $("useGlobal"));
  $("editSize").closest(".field-action").querySelector("label span").firstChild.textContent = "Text size ";
  panel.querySelectorAll(".section-actions:empty,.section-heading:empty").forEach(node => node.remove());
  $("deleteSelected").classList.replace("danger","ghost");
  const footer = panel.querySelector(".editor-footer"); footer.prepend($("useGlobal"));
  if(help) help.hidden=true;
  for(const id of ["cueFont","cueWeight","cueItalic"]) $(id).querySelector('option[value=""]')?.remove();
  section.classList.add("selected-position");
  const timingHelp = timing.querySelector("details"); if (timingHelp && help) help.append(timingHelp);
}
function compactGlobal() {
  const panel = $("stylePanel"), position = $("styleX").closest("section"), type = $("styleFont").closest("section");
  panel.prepend(type); type.querySelector("h3").textContent = "Applies to all lines";
  position.querySelector("details").append($("positionScopeNotice"), $("centerGlobalPosition"));
  const color = $("styleColor").closest("label"), font = $("styleFont").closest("label"); font.after(color);
  const more = document.createElement("details"); more.className = "editor-help more-style"; more.innerHTML = "<summary>More style</summary>";
  type.append(more); more.append($("styleWeight").closest(".editor-row"), $("armenianFontSamples"), $("styleSwatch"), $("fontAvailabilityHint"));
  for (const [input, button] of [["styleFont","applyFontAll"],["styleWeight","applyWeightAll"],["styleSize","applySizeAll"],["styleWidth","applyWidthAll"]]) {
    inlineAction(input,$(button));
    $(button).addEventListener("click", () => $(input).focus({ preventScroll: true }));
  }
  for (const [id,label] of [["styleSize","Text size"],["styleWidth","Box width (%)"]]) $(id).closest(".field-action").querySelector("label").firstChild.textContent=label;
  const effects = $("styleOutlineWidth").closest("section"), outline = document.createElement("details"); outline.className="editor-help";outline.innerHTML="<summary>Outline</summary>";effects.querySelector("h3").after(outline);outline.append($("styleOutlineWidth").closest(".editor-row"));
  $("styleBoxColor").closest(".editor-row").id="boxOptions";
  panel.querySelectorAll(".section-actions:empty").forEach(node=>node.remove());
  refineMockupGlobal();
}
function refineMockupGlobal() {
  const panel = $("stylePanel"), type = $("styleFont").closest("section"), position = $("styleX").closest("section");
  const heading = document.createElement("div"); heading.className = "mockup-title-row"; heading.innerHTML = '<h2 class="mockup-heading">Global style</h2><span>Applies to all lines</span>'; panel.prepend(heading);
  type.querySelector("h3").hidden = true;
  const font = $("styleFont").closest(".field-action"), color = $("styleColor").closest("label"), row = document.createElement("div"); row.className = "mockup-font-row"; font.before(row); row.append(font,color);
  font.querySelector("label").firstChild.textContent = "Font";
  const more = type.querySelector(".more-style"); more.querySelector("summary").textContent = "More typography";
  $("animationSection").after(more);
  const help = type.querySelector("details"); if(help) more.append(help);
  const outline = $("styleOutlineWidth").closest("details"), options = document.createElement("div"); options.id = "outlineOptions"; options.append($("styleOutlineWidth").closest(".editor-row"));
  const toggle = document.createElement("label"); toggle.className="effect-toggle"; toggle.innerHTML='<span>Outline</span><input id="styleOutlineEnabled" type="checkbox" role="switch" aria-label="Outline">'; outline.replaceWith(toggle,options);
  $("styleOutlineEnabled").onchange = event => {
    setStyle({outlineWidth:event.target.checked ? 2 : 0},event.target);
    $("styleOutlineWidth").value = style.outlineWidth;
  };
  $("styleBox").closest("label").classList.add("effect-toggle"); $("styleBox").setAttribute("role","switch");
  const boxLabel=$("styleBox").closest("label"); const boxText=document.createElement("span");boxText.textContent="Background";boxLabel.replaceChildren(boxText,$("styleBox"));
  position.classList.add("global-position-section");
  const positionHelp=position.querySelector("details"); positionHelp.hidden=true;
  const positionFooter=document.createElement("div"); positionFooter.className="position-footer"; position.append(positionFooter); positionFooter.append($("centerGlobalPosition"),$("globalPositionReadout"));
  for(const id of ["applyFontAll","applyWeightAll","applySizeAll","applyWidthAll"]) $(id).hidden=true;
  const styleHelp=more.querySelector("details:not(#armenianFontSamples)"); if(styleHelp) styleHelp.hidden=true;
  $("styleWeight").closest(".editor-row").classList.add("weight-slant-row");
}
compactGlobal();
syncStyleInputs(); // greys out what the default style does not use

// ---------------------------------------------------------------------------
// Video export
// ---------------------------------------------------------------------------

function downloadFile(content, filename, type) {
  const blob = content instanceof Blob ? content : new Blob([content], { type });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url; a.download = filename; document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

let ffmpeg = null, ffmpegLoaded = false;
// Receives FFmpeg's progress (0 to 1) during a conversion, or null when no message is wanted.
let ffmpegJob = null;

async function loadFFmpeg() {
  if (ffmpegLoaded) return ffmpeg;
  status("Loading the FFmpeg video converter into the browser...");
  const { FFmpeg } = await import("https://cdn.jsdelivr.net/npm/@ffmpeg/ffmpeg@0.12.15/dist/esm/index.js");
  const encoder = new FFmpeg();
  ffmpeg = encoder;
  encoder.on("progress", ({ progress }) => {
    if (ffmpegJob && Number.isFinite(progress)) ffmpegJob(Math.max(0, Math.min(1, progress)));
  });
  const { toBlobURL } = await import("https://cdn.jsdelivr.net/npm/@ffmpeg/util@0.12.2/dist/esm/index.js");
  const baseURL = "https://cdn.jsdelivr.net/npm/@ffmpeg/core@0.12.10/dist/esm";
  // The FFmpeg worker imports its helper files with relative paths, which do not work when the
  // worker runs from a blob URL. Download the worker and point those imports at the CDN.
  const workerBase = "https://cdn.jsdelivr.net/npm/@ffmpeg/ffmpeg@0.12.15/dist/esm";
  const workerSource = await (await fetch(`${workerBase}/worker.js`)).text();
  const workerModule = workerSource
    .replaceAll('"./const.js"', `"${workerBase}/const.js"`)
    .replaceAll('"./errors.js"', `"${workerBase}/errors.js"`);
  const classWorkerURL = URL.createObjectURL(new Blob([workerModule], { type: "text/javascript" }));
  try {
    await encoder.load({
      coreURL: await toBlobURL(`${baseURL}/ffmpeg-core.js`, "text/javascript"),
      wasmURL: await toBlobURL(`${baseURL}/ffmpeg-core.wasm`, "application/wasm"),
      classWorkerURL
    });
  } finally {
    URL.revokeObjectURL(classWorkerURL);
  }
  if (ffmpeg !== encoder) throw new DOMException("Converter loading cancelled", "AbortError");
  ffmpegLoaded = true;
  return encoder;
}

// Draws all active subtitles onto the export canvas. Sizes are scaled from the preview to the full
// video resolution, so the export looks like the preview.
function drawCaptions(ctx, cues, vw, vh, previewHeight, time = video.currentTime) {
  const scale = vh / previewHeight;
  for (const l of captionLayouts(ctx, cues, style, vw, vh, scale)) {
    ctx.save();
    ctx.beginPath(); ctx.rect(0, 0, vw, vh); ctx.clip();
    const frame = boundedMotion(l, time, vw, vh);
    ctx.globalAlpha *= frame.opacity;
    if (frame.offsetX || frame.offsetY || frame.scale !== 1) {
      ctx.translate(l.x + frame.offsetX, l.y + frame.offsetY);
      ctx.scale(frame.scale, frame.scale);
      ctx.translate(-l.x, -l.y);
    }
    if (frame.opacity === 1) {
      paintCaption(ctx, l, scale, frame);
    } else if (frame.opacity > 0) {
      // CSS opacity composites the entire caption, including its background and outline.
      const left = Math.floor(l.x - l.boxWidth / 2), top = Math.floor(l.y - l.boxHeight / 2);
      const width = Math.ceil(l.x + l.boxWidth / 2) - left;
      const height = Math.ceil(l.y + l.boxHeight / 2) - top;
      if (width > 0 && height > 0) {
        const canvas = captionLayer;
        if (canvas.width !== width) canvas.width = width;
        if (canvas.height !== height) canvas.height = height;
        const layer = canvas.getContext("2d");
        layer.clearRect(0, 0, width, height);
        layer.save();
        layer.translate(-left, -top);
        paintCaption(layer, l, scale, frame);
        layer.restore();
        ctx.drawImage(canvas, left, top);
      }
    }
    ctx.restore();
  }
}

const captionLayer = document.createElement("canvas");
// Count visible units in the original text so a word split across wrapped rows appears together.
function revealedLines(layout, frame) {
  if (!frame.reveal) return layout.lines;
  const units = frame.reveal === "typewriter"
    ? graphemes(layout.cue.text).filter(char => char.trim())
    : layout.cue.text.match(/\S+/gu) ?? [];
  const count = Math.min(units.length, Math.floor(frame.progress * units.length + 1e-8) + 1);
  let remaining = units.slice(0, count).join("").length;
  return layout.lines.map(line => {
    let end = 0;
    for (const char of line) {
      if (remaining <= 0) break;
      if (char.trim()) remaining -= char.length;
      end += char.length;
    }
    return line.slice(0, end);
  });
}

function paintCaption(ctx, l, scale, frame) {
  ctx.beginPath(); ctx.rect(l.x - l.boxWidth / 2, l.y - l.boxHeight / 2, l.boxWidth, l.boxHeight); ctx.clip();
  ctx.font = fontSpec(l.cue, style, l.size);
  ctx.textAlign = "center"; ctx.textBaseline = "middle";
  if (style.box) {
    ctx.fillStyle = `rgba(${hexToRgb(style.boxColor)},${style.boxOpacity})`;
    ctx.fillRect(l.x - l.boxWidth / 2, l.y - l.boxHeight / 2, l.boxWidth, l.boxHeight);
  }
  if (frame.textOpacity !== undefined) ctx.globalAlpha *= frame.textOpacity;
  if (frame.glow) {
    ctx.shadowColor = `rgba(${hexToRgb(style.color)}, ${frame.glow})`;
    ctx.shadowBlur = l.size * 0.45 * ctx.getTransform().a;
  }
  if (frame.tilt) {
    ctx.translate(l.x, l.y);
    ctx.rotate(frame.tilt);
    // Fit the rotated text within the stationary box, even without background padding.
    const textWidth = Math.max(...l.lines.map(line => ctx.measureText(line).width));
    const textHeight = l.boxHeight - 2 * l.padY;
    const sine = Math.abs(Math.sin(frame.tilt));
    const fit = Math.min(1, l.boxWidth / (textWidth + textHeight * sine), l.boxHeight / (textHeight + textWidth * sine));
    ctx.scale(fit, fit);
    ctx.translate(-l.x, -l.y);
  }
  if (frame.blur) ctx.filter = `blur(${frame.blur * l.size * 0.12 * ctx.getTransform().a}px)`;
  revealedLines(l, frame).forEach((line, i) => {
    if (!line) return;
    // Anchor partial rows to the full row's left edge, including when seeking backwards.
    let x = l.x;
    if (frame.reveal) {
      ctx.textAlign = "left";
      x -= ctx.measureText(l.lines[i]).width / 2;
    }
    const y = l.y - (l.boxHeight - 2 * l.padY) / 2 + (i + .5) * l.size * 1.2;
    const wipe = frame.wipeLeft !== undefined || frame.wipeRight !== undefined;
    if (wipe) {
      const width = ctx.measureText(line).width + 2 * (style.outlineWidth * scale + l.size * 0.06);
      const left = frame.wipeLeft ?? 0;
      const right = frame.wipeRight ?? 1;
      ctx.save();
      ctx.beginPath();
      ctx.rect(x + (left - 0.5) * width, l.y - l.boxHeight / 2, (right - left) * width, l.boxHeight);
      ctx.clip();
    }
    if (style.outlineWidth > 0) {
      ctx.strokeStyle = style.outline; ctx.lineWidth = style.outlineWidth * scale * 2; ctx.lineJoin = "round";
      ctx.strokeText(line, x, y);
    }
    ctx.fillStyle = style.color;
    ctx.fillText(line, x, y);
    if (wipe) ctx.restore();
    if (frame.underline) {
      const width = ctx.measureText(line).width;
      ctx.fillRect(x - width / 2, y + l.size * 0.51, width * frame.underline, l.size * 0.055);
    }
  });
}

async function waitForMedia(element, event, ready, signal) {
  if (element.error) throw Error("This browser cannot read the selected media. Choose another file.");
  signal?.throwIfAborted();
  if (ready()) return;
  await new Promise((resolve, reject) => {
    const cleanup = () => { clearTimeout(timer); element.removeEventListener(event, done); element.removeEventListener("error", fail); signal?.removeEventListener("abort", abort); };
    const done = () => { cleanup(); resolve(); };
    const fail = () => { cleanup(); reject(Error("The media could not be decoded.")); };
    const abort = () => { cleanup(); reject(new DOMException("Export cancelled", "AbortError")); };
    const timer = setTimeout(() => { cleanup(); reject(Error("Timed out waiting for the media. Choose a readable file and try again.")); }, 15000);
    element.addEventListener(event, done); element.addEventListener("error", fail); signal?.addEventListener("abort", abort, { once: true });
  });
}
function withAbort(promise, signal) {
  signal.throwIfAborted();
  return new Promise((resolve, reject) => {
    const abort = () => reject(new DOMException("Export cancelled", "AbortError"));
    signal.addEventListener("abort", abort, { once: true });
    Promise.resolve(promise).then(resolve, reject).finally(() => signal.removeEventListener("abort", abort));
  });
}
async function refreshFonts() {
  try { await waitForFonts(); shownKey = ""; renderPreview(); }
  catch (err) { status(`Font loading failed: ${err.message}. Export will wait for the font.`); }
}
async function waitForFonts() {
  const specs = new Set([fontSpec({}, style, 36), ...blocks.map(b => fontSpec(b, style, 36))]);
  await Promise.all([...specs].flatMap(spec => [document.fonts.load(spec, "Hello"), document.fonts.load(spec, "Հայերեն")]));
  await document.fonts.ready;
}

// Render frames on the selected rational frame clock, including time zero. Seeking never edits saved cues.
async function recordCanvasVideo(canvas, ctx, vw, vh, signal, frameRate = { num: 30, den: 1 }) {
  const originalTime = video.currentTime;
  const previewHeight = captionReferenceHeight();
  const total = video.duration;
  if (!Number.isFinite(total) || total <= 0) throw Error("The media duration is unavailable. Reopen the source file.");
  video.pause(); linePlaybackEnd = null;
  try {
    return await encodeFrames({ width: vw, height: vh, duration: total, signal, frameRate,
      draw: async time => {
        signal.throwIfAborted();
        if (video.videoWidth) {
          // Sample inside the frame interval. Seeking to a repeating fraction such
          // as 2/30 can round just before the source frame's timestamp in Chromium.
          // Captions and encoded timestamps still use the interval's exact start.
          const sampleTime = Math.min(total - .000001, time + .5 * frameRate.den / frameRate.num);
          if (Math.abs(video.currentTime - sampleTime) > .000001) {
            video.currentTime = sampleTime;
            await waitForMedia(video, "seeked", () => !video.seeking, signal);
          }
          await waitForMedia(video, "loadeddata", () => video.readyState >= 2, signal);
          ctx.fillStyle = "#000"; ctx.fillRect(0, 0, vw, vh);
          const fit = Math.min(vw / video.videoWidth, vh / video.videoHeight);
          const w = video.videoWidth * fit, h = video.videoHeight * fit;
          const x = (vw - w) / 2, y = (vh - h) / 2;
          ctx.drawImage(video, x, y, w, h);
          ctx.save(); ctx.translate(x, y);
          drawCaptions(ctx, blocks.filter(b => time >= b.start && time < b.end), w, h, previewHeight, time);
          ctx.restore();
        } else {
          ctx.fillStyle = "#000"; ctx.fillRect(0, 0, vw, vh);
          drawCaptions(ctx, blocks.filter(b => time >= b.start && time < b.end), vw, vh, previewHeight, time);
        }
        return canvas;
      },
      progress: value => status(`Rendering video... ${Math.round(value * 100)}%. You can cancel the export.`, value * 70)
    });
  } finally { video.pause(); video.currentTime = originalTime; }
}

let sourceFrameRate = null;
function updateExportDetails() {
  const width = Math.ceil((video.videoWidth || AUDIO_EXPORT_WIDTH) / 2) * 2;
  const height = Math.ceil((video.videoHeight || AUDIO_EXPORT_HEIGHT) / 2) * 2;
  const choice = $("exportFps").value;
  const rate = choice === "source" ? (video.videoWidth ? sourceFrameRate : 30) : Number(choice);
  $("exportDetails").textContent = `${width}×${height} · ${rate ? `${Number(rate.toFixed(3))} fps` : "source FPS checked before rendering"}`;
}
$("exportFps").onchange = updateExportDetails;
video.addEventListener("loadedmetadata", updateExportDetails);

function reviewClipping(signal) {
  const clipped = editingLayouts().filter(layout => (layout.overflow && layout.cue.start < video.duration && layout.cue.end > 0) || layout.cue.end > video.duration + 1e-7)
    .sort((a, b) => blocks.indexOf(a.cue) - blocks.indexOf(b.cue));
  if (!clipped.length) return Promise.resolve(true);
  const dialog = $("exportReview"), list = $("exportClippingList");
  $("exportClippingSummary").textContent = `${clipped.length} caption${clipped.length === 1 ? " is" : "s are"} clipped. Review a line to fit or widen it, or export with the current placement.`;
  const timing = clipped.some(layout => layout.cue.end > video.duration + 1e-7);
  $("exportReviewHeading").textContent = timing ? "Review export timings" : "Review clipped captions";
  $("exportAsIs").textContent = timing ? "Export anyway" : "Export as-is";
  if (timing) $("exportClippingSummary").textContent = "Some captions extend beyond the attached source. Reattach the intended media or adjust the timings, or explicitly export the shorter video.";
  list.replaceChildren();
  return new Promise(resolve => {
    const finish = result => {
      signal.removeEventListener("abort", abort);
      dialog.oncancel = null; dialog.onclose = null;
      dialog.close(); resolve(result);
    };
    const abort = () => finish(false);
    for (const layout of clipped) {
      const index = blocks.indexOf(layout.cue), row = document.createElement("li");
      const text = document.createElement("p"); text.textContent = `Line ${index + 1} · ${shorten(layout.cue.text, 65)} — ${layout.cue.end > video.duration + 1e-7 ? (layout.cue.start >= video.duration - 1e-7 ? "Entirely outside the source: this line will be omitted." : "Ends after the source: this line will be cut short.") : clippingReason(layout)}`;
      const edit = document.createElement("button"); edit.type = "button"; edit.className = "ghost compact"; edit.textContent = `Edit line ${index + 1}`; edit.onclick = () => finish(index);
      row.append(text, edit); list.append(row);
    }
    $("exportAsIs").onclick = () => finish(true);
    $("cancelExportReview").onclick = () => finish(false);
    dialog.oncancel = event => { event.preventDefault(); finish(false); };
    dialog.onclose = () => finish(false);
    signal.addEventListener("abort", abort, { once: true });
    dialog.showModal(); $("cancelExportReview").focus();
  });
}

$("exportVideo").onclick = async event => {
  event.preventDefault();
  event.stopPropagation();
  if (!mediaFile || !video.src) return status("Choose a video or song first.", 0);
  if (!blocks.length) return status("There are no timed lines to put on the video yet.", 0);
  if (!window.VideoEncoder || !window.VideoFrame) return status("Frame-accurate export needs Chrome or Edge on a computer.", 0);
  if (aiBusy || tap) return status("Finish timing before exporting.");
  const exportFile = mediaFile;
  const exportBtn = $("exportVideo");
  exportController = new AbortController();
  const signal = exportController.signal;
  setExportLocked(true);
  exportBtn.disabled = true;
  const wasMuted = video.muted;
  let exportEncoder = null, reviewIndex = null;
  try {
    await waitForMedia(video, "loadedmetadata", () => video.readyState >= 1, signal);
    await withAbort(waitForFonts(), signal);
    signal.throwIfAborted();
    const review = await reviewClipping(signal);
    signal.throwIfAborted();
    if (review !== true) {
      if (typeof review === "number") reviewIndex = review;
      status("Export not started. Review the source, timings or caption layout, or explicitly export with the current settings.", 0);
      return;
    }
    // A song without video becomes a 1920×1080 video with the lyrics on black.
    const vw = Math.ceil((video.videoWidth || AUDIO_EXPORT_WIDTH) / 2) * 2;
    const vh = Math.ceil((video.videoHeight || AUDIO_EXPORT_HEIGHT) / 2) * 2;
    status("Loading the MP4 converter...", 0);
    const enc = await withAbort(loadFFmpeg(), signal);
    exportEncoder = enc;
    signal.throwIfAborted();
    const inputName = "lyrics-render.ivf", sourceName = "original-media", outputName = "subtitled-video.mp4";
    await enc.writeFile(sourceName, new Uint8Array(await exportFile.arrayBuffer()));
    let frameRate = { num: Number($("exportFps").value) || 30, den: 1 };
    if ($("exportFps").value === "source" && video.videoWidth) {
      status("Checking source frame rate...", 0);
      try { await enc.deleteFile("source-probe.json"); } catch { /* No previous probe. */ }
      const code = await enc.ffprobe(["-v", "error", "-select_streams", "v:0", "-show_entries", "stream=avg_frame_rate,r_frame_rate", "-of", "json", sourceName, "-o", "source-probe.json"]);
      // Pinned core 0.12.10 leaves ret at -1 after a successful ffprobe call.
      // Require fresh, valid probe data as well; never reuse an earlier source's rate.
      if (code !== 0 && code !== -1) throw Error("Could not check source FPS. Choose 30 or 60 fps in export settings.");
      const info = JSON.parse(await enc.readFile("source-probe.json", "utf8"));
      await enc.deleteFile("source-probe.json");
      const stream = info.streams?.[0];
      const rate = [stream?.avg_frame_rate, stream?.r_frame_rate].map(value => String(value).split("/").map(Number)).find(([num, den]) => num > 0 && den > 0 && num / den >= 1 && num / den <= 240);
      if (!rate) throw Error("Source FPS is unavailable or unsupported. Choose 30 or 60 fps in export settings.");
      frameRate = { num: rate[0], den: rate[1] };
      sourceFrameRate = frameRate.num / frameRate.den; updateExportDetails();
    }
    status(`Preparing a ${vw}×${vh} video. ${(frameRate.num / frameRate.den).toFixed(3).replace(/\.?0+$/, "")} fps. Keep this frame rate for smooth motion. Keep this tab open until the download starts.`, 0);
    const canvas = document.createElement("canvas");
    canvas.width = vw;
    canvas.height = vh;
    const ctx = canvas.getContext("2d", { alpha: false });
    if (!ctx) throw Error("Could not create the export canvas.");

    // Audio is added from the immutable source file after timestamped frame rendering.
    video.muted = true;
    const { blob } = await recordCanvasVideo(canvas, ctx, vw, vh, signal, frameRate);
    video.muted = wasMuted;

    signal.throwIfAborted();
    await enc.writeFile(inputName, new Uint8Array(await blob.arrayBuffer()));
    // Timestamped picture frames and audio from the original source share time zero.
    const inputs = ["-y", "-i", inputName, "-i", sourceName, "-map", "0:v:0", "-map", "1:a:0?"]; // -y: overwrite leftovers
    const output = ["-c:a", "aac", "-b:a", "256k", "-t", String(video.duration), "-movflags", "+faststart", outputName];
    ffmpegJob = progress => status(`Converting to MP4... ${Math.round(progress * 100)}%`, 70 + progress * 30);
    try {
      status("Converting the video to MP4. For long or large videos this can take a while...", 72);
      const exitCode = await enc.exec([...inputs, "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-pix_fmt", "yuv420p", ...output]);
      if (exitCode !== 0) throw Error("FFmpeg could not create the MP4 file.");
    } finally {
      ffmpegJob = null;
    }
    signal.throwIfAborted();
    const data = await enc.readFile(outputName);
    const fileName = `${baseName(exportFile.name)} - lyrics.mp4`;
    downloadFile(new Blob([data], { type: "video/mp4" }), fileName, "video/mp4");
    status(`Done! "${fileName}" (${vw}×${vh}, ${(frameRate.num / frameRate.den).toFixed(3).replace(/\.?0+$/, "")} fps) was saved to your downloads.`, 100);
    video.currentTime = 0;
  } catch (err) {
    if (signal.aborted) { status("Export cancelled. Your project is ready to edit.", 0); return; }
    console.error(err);
    status(`Export error: ${err?.message || err}`, 0);
    alert(`Export failed: ${err?.message || err}`);
  } finally {
    if (exportEncoder && !signal.aborted) {
      for (const name of ["lyrics-render.ivf", "original-media", "subtitled-video.mp4", "source-probe.json"]) {
        try { await exportEncoder.deleteFile(name); } catch { /* Failed exports may not create every file. */ }
      }
    }
    video.muted = wasMuted;
    exportController = null;
    setExportLocked(false);
    exportBtn.disabled = false;
    if (reviewIndex !== null) {
      setActiveTab("selected"); selectBlock(reviewIndex, true);
      const cue = blocks[reviewIndex];
      const action = cue.end > video.duration + 1e-7 ? $(cue.start >= video.duration - 1e-7 ? "editStart" : "editEnd") : !$("fitCaption").disabled ? $("fitCaption") : !$("widenCaption").classList.contains("hidden") ? $("widenCaption") : $("editWidth");
      action.focus();
    }
  }
};

// ---------------------------------------------------------------------------
// Saving: project files and the automatic save in this browser
// ---------------------------------------------------------------------------

function sessionData() {
  return { lyrics: lyrics.value, blocks, style, manualDraft, manualSelected, mediaName: savedMediaName || mediaFile?.name || "" };
}

$("saveProject").onclick = () => {
  if (!blocks.length && !manualDraft.length && !lyrics.value.trim()) return status("There is nothing to save yet.");
  const projectData = JSON.stringify({ app: "Lyrics Studio", version: 2, ...sessionData() }, null, 2);
  downloadFile(projectData, `${baseName(mediaFile?.name || savedMediaName)} - lyrics project.json`, "application/json");
  status("Project saved to your downloads. Open it later with Open project.", 100);
};

$("loadProject").onclick = () => $("projectFile").click();
$("projectFile").onchange = async e => {
  const f = e.target.files?.[0];
  e.target.value = ""; // lets the same file be chosen again later
  if (!f) return;
  try {
    const json = JSON.parse(await f.text());
    if (!json || !Array.isArray(json.blocks)) throw Error("it is not a Lyrics Studio project");
    pushUndo();
    blocks = sanitizeBlocks(json.blocks);
    applyStyle(json.style);
    projectRevision++;
    if (typeof json.lyrics === "string") lyrics.value = json.lyrics;
    manualDraft = sanitizeBlocks(json.manualDraft);
    manualSelected = Number.isInteger(json.manualSelected) ? json.manualSelected : -1;
    renderManualDraft();
    if (typeof json.mediaName === "string") savedMediaName = json.mediaName;
    selected = blocks.length ? 0 : -1;
    renderAll();
    const repairs = json.blocks.filter((b, i) => Number.isInteger(b?.lane) && blocks[i]?.lane !== b.lane).length;
    status(`Opened a project with ${blocks.length} lines and ${manualDraft.length} draft lines.${repairs ? ` ${repairs} colliding saved lanes were moved to free lanes; all cue times were kept.` : ""}${mediaFile ? "" : " Choose its video or song to preview it."}${mismatchWarning()}`, 100);
  } catch (err) {
    status(`This file could not be opened as a project: ${err.message}.`, 0);
  }
};

// Everything except the media file is saved in this browser every few seconds and when the page
// is hidden or closed, so a reload or a closed tab does not lose work. The media file itself is
// too large to store, so the user chooses it again.
let lastAutosave = "";
const recoverySavedTime = item => item.savedAt ? new Date(item.savedAt).toLocaleString() : "Original time unknown";
function updateRecoveryControls() {
  $("storageNotice").classList.toggle("hidden", !sessionStore.conflict);
  const recoveries = sessionStore.recoveries(), select = $("recoveryDraft");
  const selectedKey = select.value;
  select.replaceChildren();
  for (const [index, item] of recoveries.entries()) {
    const option = document.createElement("option"); option.value = item.key;
    const kind = item.kind === "previous" ? "Previous version" : item.kind === "conflict" ? "Conflict copy" : "Saved copy";
    const cues = [item.data.blocks, item.data.manualDraft].filter(Array.isArray).flat();
    const snippet = shorten(cues.map(cue => cue?.text).filter(Boolean).join(" · ") || item.data.lyrics || "", 65);
    option.textContent = `Version ${index + 1} · ${kind} · ${recoverySavedTime(item)} — ${item.data.mediaName || "Untitled project"} — ${item.data.blocks?.length || 0} lines${snippet ? ` — ${snippet}` : ""}`;
    select.appendChild(option);
  }
  if (recoveries.some(item => item.key === selectedKey)) select.value = selectedKey;
  $("browserRecovery").classList.toggle("hidden", !recoveries.length);
  previewRecovery();
}
function previewRecovery() {
  const item = sessionStore.recoveries().find(item => item.key === $("recoveryDraft").value);
  const preview = $("recoveryPreview");
  if (!item) { preview.textContent = ""; return; }
  const describe = cue => `${fmt(cue?.start)}–${fmt(cue?.end)}  ${String(cue?.text ?? "")}`;
  const lines = key => Array.isArray(item.data[key]) ? item.data[key].map(describe) : [];
  preview.textContent = [`Media: ${item.data.mediaName || "Untitled project"}`, `Saved: ${recoverySavedTime(item)}`, `Copy: ${item.key.split(".recovery.").at(-1)}`, "", "Lyrics:", item.data.lyrics || "(none)", "", "Timed lines:", ...lines("blocks"), "", "Uncommitted lines:", ...lines("manualDraft")].join("\n");
}
$("recoveryDraft").onchange = previewRecovery;
async function autosave(force = false) {
  const json = JSON.stringify(sessionData());
  if (json === lastAutosave && !force && !sessionStore.conflict) return;
  const result = await sessionStore.save(json, force === true);
  if (result.ok) lastAutosave = json;
  if (result.error) status(result.error);
  updateRecoveryControls();
}
window.addEventListener("storage", event => {
  if (event.key === STORAGE_KEY && sessionStore.observe(event.newValue, JSON.stringify(sessionData()))) updateRecoveryControls();
});
$("downloadLocalDraft").onclick = () => $("saveProject").click();
$("takeOverAutosave").onclick = async () => {
  await autosave(true);
  if (!sessionStore.conflict) status("This tab now controls autosave. The other saved version remains in Recover saved browser drafts.");
};
$("restoreRecovery").onclick = () => {
  const saved = sessionStore.recoveries().find(item => item.key === $("recoveryDraft").value)?.data;
  if (!saved) return;
  sessionStore.preserve(JSON.stringify(sessionData()), sessionStore.writer, "previous");
  pushUndo();
  blocks = sanitizeBlocks(saved.blocks); lyrics.value = typeof saved.lyrics === "string" ? saved.lyrics : "";
  manualDraft = sanitizeBlocks(saved.manualDraft); manualSelected = saved.manualSelected ?? -1;
  savedMediaName = saved.mediaName || ""; applyStyle(saved.style); selected = blocks.length ? 0 : -1;
  sessionStore.conflict = true;
  renderManualDraft(); renderAll(); updateRecoveryControls();
  status("Recovery draft opened. Choose its media again, then download the project or use this tab for autosave.");
};

function restoreSession() {
  let saved = null;
  saved = sessionStore.restore();
  if (!saved || typeof saved !== "object") return;
  if (typeof saved.lyrics === "string") lyrics.value = saved.lyrics;
  applyStyle(saved.style);
  blocks = sanitizeBlocks(saved.blocks);
  manualDraft = sanitizeBlocks(saved.manualDraft);
  manualSelected = Number.isInteger(saved.manualSelected) ? saved.manualSelected : -1;
  renderManualDraft();
  savedMediaName = typeof saved.mediaName === "string" ? saved.mediaName : "";
  selected = blocks.length ? 0 : -1;
  lastAutosave = JSON.stringify(sessionData());
  if (blocks.length) {
    status(`Welcome back! Your ${blocks.length} timed lines were restored. Choose ${savedMediaName ? `"${savedMediaName}"` : "your video"} again to keep working.`);
  } else if (lyrics.value.trim()) {
    status("Welcome back! Your lyrics were restored.");
  }
}

const autosaveTimer = setInterval(() => autosave(), 2000);
updateRecoveryControls();
document.addEventListener("visibilitychange", () => { if (document.hidden) autosave(); });
window.addEventListener("pagehide", () => autosave());
document.fonts.addEventListener("loadingdone", () => { shownKey = ""; renderPreview(); });

// ---------------------------------------------------------------------------
// Clear everything, to start a new video. One Undo brings it all back.
// ---------------------------------------------------------------------------

// An Undo step stores text only, so the video, song and vocals files it needs are kept here and the
// step stores their numbers.
const keptFiles = new Map();
function fileNumber(file) {
  if (!file) return 0;
  for (const [number, kept] of keptFiles) if (kept === file) return number;
  keptFiles.set(keptFiles.size + 1, file);
  return keptFiles.size;
}

// The whole page: the lines and the style, as in every Undo step, and also the lyrics, the files and
// the Split evenly list. Only Clear saves a step like this, so undoing other changes never touches
// the Lyrics box.
function pageSnapshot() {
  return JSON.stringify({ ...JSON.parse(snapshot()), page: { lyrics: lyrics.value, media: fileNumber(mediaFile), vocals: fileNumber(vocalsFile), mediaName: savedMediaName, draft: manualDraft } });
}

// Shows a file in a file field again (or empties it) without choosing it anew.
function showFileInField(input, file) {
  try {
    const list = new DataTransfer();
    if (file) list.items.add(file);
    input.files = list.files;
  } catch {
    if (!file) input.value = "";
  }
}

function unloadMedia() {
  mediaLoadToken++;
  projectRevision++;
  video.pause();
  video.onloadedmetadata = null;
  video.onerror = null;
  video.removeAttribute("src");
  video.load();
  if (mediaUrl) URL.revokeObjectURL(mediaUrl);
  mediaUrl = null;
  mediaFile = null;
  video.classList.add("hidden");
  $("emptyStage").classList.remove("hidden");
  $("videoWrap").classList.remove("audio-only");
  $("videoWrap").style.aspectRatio = "";
}

function restorePage(page) {
  lyrics.value = page.lyrics;
  manualDraft = page.draft;
  renderManualDraft();
  const file = keptFiles.get(page.media) || null;
  if (file !== mediaFile) {
    if (file) loadMedia(file); else unloadMedia();
  }
  vocalsFile = keptFiles.get(page.vocals) || null; // after loadMedia, which forgets the vocals of the old song
  showFileInField(media, mediaFile);
  showFileInField($("vocals"), vocalsFile);
  savedMediaName = page.mediaName;
}

const pageIsEmpty = () => !mediaFile && !vocalsFile && !lyrics.value.trim() && !blocks.length && !manualDraft.length &&
  Object.keys(DEFAULT_STYLE).every(key => style[key] === DEFAULT_STYLE[key]);

$("clearAll").onclick = () => {
  if ($("exportVideo").disabled) return status("Wait until the export has finished, then clear the page.");
  if (pageIsEmpty()) return status("The page is already empty.");
  if (!confirm("Clear this project? This removes the video or song, the lyrics, all lines and the style. Saved browser recovery copies are kept.\n\nUntil you close or reload the page, Undo brings it all back.")) return;
  if (tap) finishTapAlong(false);
  pushUndo(pageSnapshot());
  projectRevision++;
  blocks = [];
  selected = -1;
  Object.assign(style, DEFAULT_STYLE);
  syncStyleInputs();
  lyrics.value = "";
  manualDraft = [];
  manualSelected = -1;
  renderManualDraft();
  vocalsFile = null;
  unloadMedia();
  showFileInField(media, null);
  showFileInField($("vocals"), null);
  savedMediaName = "";
  renderAll();
  dismissAddLineOffer();
  status("Current project cleared. Saved browser recovery copies are kept. Press Undo to bring the project back.", 0);
  window.scrollTo({ top: 0, behavior: "smooth" });
};

// ---------------------------------------------------------------------------
// Keyboard shortcuts
// ---------------------------------------------------------------------------

// Space: play or pause. Delete or Backspace: delete the selected line.
// Left and Right: previous and next line (with Shift: move 1 second). Ctrl+Z / Ctrl+Y: undo and redo.
window.addEventListener("keydown", e => {
  // During Tap along, Space or Enter is the tap button and Esc stops.
  if (exportController) return;
  if (tap) {
    if (document.activeElement?.closest?.("input, textarea, select, button:not(#tapButton), a, summary")) return;
    if (e.code === "Space" || e.code === "Enter" || e.code === "NumpadEnter") {
      e.preventDefault();
      if (!e.repeat) tapDown();
    } else if (e.code === "Escape") {
      e.preventDefault();
      finishTapAlong(false);
    }
    return;
  }
  const el = document.activeElement;
  const typing = el && (["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName) || el.isContentEditable);
  const key = (e.key || "").toLowerCase();
  if ((e.ctrlKey || e.metaKey) && !e.altKey && (key === "z" || key === "y")) {
    if (typing && !numberFieldEdits.has(el)) return; // text fields keep their own undo
    e.preventDefault();
    if (key === "y" || e.shiftKey) redo(); else undo();
    return;
  }
  if (el?.closest?.("button, a, summary, [role=button]")) return;
  if (typing || e.ctrlKey || e.metaKey || e.altKey) return;
  if (el?.tagName === "VIDEO" && el.controls) return;
  if (e.code === "Space") {
    e.preventDefault();
    if (!e.repeat && !drag && !scrubbing && !previewImageGesture) togglePlay();
  } else if (e.code === "Delete" || e.code === "Backspace") {
    if (selected >= 0) {
      e.preventDefault();
      deleteBlock(selected);
    }
  } else if (e.code === "ArrowLeft") {
    e.preventDefault();
    if (e.shiftKey) seekBy(-1); else stepBlock(-1);
  } else if (e.code === "ArrowRight") {
    e.preventDefault();
    if (e.shiftKey) seekBy(1); else stepBlock(1);
  }
});

window.addEventListener("keyup", e => {
  if (tap && (e.code === "Space" || e.code === "Enter" || e.code === "NumpadEnter")) {
    e.preventDefault();
    tapUp();
  }
});

// ---------------------------------------------------------------------------
// Start
// ---------------------------------------------------------------------------

if (storageGet(STEPS_HIDDEN_KEY) === "1") $("steps").classList.add("hidden");
$("closeSteps").onclick = () => {
  $("steps").classList.add("hidden");
  storageSet(STEPS_HIDDEN_KEY, "1");
};

// Phones start zoomed out, so a whole line, including both edges, fits on the screen.
if (matchMedia("(max-width: 680px)").matches) {
  timelineScale = 30;
  $("timelineZoom").value = timelineScale;
}

setActiveTab("selected");
restoreSession();
updateRecoveryControls();
renderAll();
updateUndoButtons();

import("./song-mode.js").then(({ installSongMode }) => {
  refreshSongMode = installSongMode({
    source: () => mediaFile, lyrics, revision: () => projectRevision,
    busy: () => aiBusy || Boolean(tap || exportController) || $("generate").disabled,
    apply: text => { pushUndo(); lyrics.value = text; renderAll(); lyrics.focus(); },
    status
  });
  refreshSongMode();
});

const editorScroller = document.querySelector(".tab-panel-body");
let scrollInsetPending = false;
function updateEditorScrollInset() {
  scrollInsetPending = false;
  const contentHeight = [...editorScroller.children].reduce((total, child) => total + (getComputedStyle(child).display === "none" ? 0 : child.getBoundingClientRect().height), 0) - (editorScroller.dataset.overflow === "true" ? 56 : 0);
  editorScroller.dataset.overflow = String(contentHeight > editorScroller.clientHeight + 1);
}
function scheduleEditorScrollInset() {
  if (!scrollInsetPending) { scrollInsetPending = true; requestAnimationFrame(updateEditorScrollInset); }
}
const editorResizeObserver = new ResizeObserver(scheduleEditorScrollInset);
[editorScroller, ...editorScroller.children].forEach(element => editorResizeObserver.observe(element));
editorScroller.addEventListener("focusin", event => {
  updateEditorScrollInset();
  if (editorScroller.dataset.overflow !== "true") return;
  requestAnimationFrame(() => {
    const bottom = event.target.getBoundingClientRect().bottom, limit = editorScroller.getBoundingClientRect().bottom - 56;
    if (bottom > limit) editorScroller.scrollTop += bottom - limit;
  });
});
