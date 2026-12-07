import * as ort from "https://cdn.jsdelivr.net/npm/onnxruntime-web@1.22.0/dist/ort.wasm.min.mjs";
const MODEL = "https://huggingface.co/esigoing/orbit-align-v2/resolve/e8e9c273ae261135d6a0fc81767acb6c91318eb7/";
const RATE = 16000;
const FRAME_SAMPLES = 320;
const CONTEXT_SAMPLES = RATE;
ort.env.wasm.numThreads = 1;
ort.env.wasm.wasmPaths = "https://cdn.jsdelivr.net/npm/onnxruntime-web@1.22.0/dist/";
let recognizer;

async function asset(name) {
  const url = MODEL + name;
  const cache = await globalThis.caches?.open("lyrics-studio-asr").catch(() => null);
  const cached = await cache?.match(url);
  if (cached) return cached;
  const response = await fetch(url);
  if (!response.ok) throw Error("Could not download the Armenian recognition model. Check your connection and try again.");
  if (cache) await cache.put(url, response.clone()).catch(() => {});
  return response;
}

async function load() {
  const [weights, vocabulary] = await Promise.all([asset("model.int8.onnx"), asset("tokens.txt")]);
  const tokens = [];
  for (const line of (await vocabulary.text()).split(/\r?\n/)) {
    // The vocabulary contains a literal space token, so keep leading spaces.
    const entry = /^(.*) (\d+)$/.exec(line);
    if (entry) tokens[Number(entry[2])] = entry[1];
  }
  const session = await ort.InferenceSession.create(await weights.arrayBuffer(), { executionProviders: ["wasm"] });
  const letters = tokens.flatMap((letter, id) => /^[ա-ֆևԱ-Ֆ]$/u.test(letter) ? [{ letter, id }] : []);
  // Restrict the frame search itself so a foreign letter cannot beat an Armenian candidate.
  const armenianTokens = tokens.flatMap((token, id) =>
    /^[\p{Script=Armenian}0-9 .,!?;:«»“”"'’()…—–-]$/u.test(token) ? [id] : []);
  const response = await fetch(new URL("./armenian-words.txt", import.meta.url));
  if (!response.ok) throw Error("The Armenian vocabulary could not be loaded. Please retry.");
  const words = new Map();
  for (const entry of (await response.text()).split("\n")) {
    if (!entry || entry.startsWith("#")) continue;
    const [word, count] = entry.trim().split(" ");
    words.set(word, Number(count));
  }
  return { session, tokens, words, letters, armenianTokens };
}

// Omnilingual ASR takes normalized waveform samples.
function waveform(samples) {
  const mean = samples.reduce((sum, x) => sum + x, 0) / samples.length;
  const variance = samples.reduce((sum, x) => sum + (x - mean) ** 2, 0) / samples.length;
  const scale = Math.sqrt(variance + 1e-7);
  return new ort.Tensor("float32", Float32Array.from(samples, x => (x - mean) / scale), [1, samples.length]);
}

export async function transcribe(pcm, progress) {
  recognizer ??= load().catch(error => { recognizer = null; throw error; });
  const { session, tokens, words, letters, armenianTokens } = await recognizer;
  const lines = [];
  let previous = -1, lastTokenEnd = -1, space = false;
  // Keep context on both sides, aligned to the model's 20 ms output frames.
  for (let start = 0; start < pcm.length; start += 16 * RATE) {
    const stop = Math.min(start + 16 * RATE, pcm.length);
    const offset = Math.max(0, start - CONTEXT_SAMPLES);
    const samples = pcm.subarray(offset, Math.min(stop + CONTEXT_SAMPLES, pcm.length));
    if (samples.length >= 400 && samples.some(x => Math.abs(x) > .0001)) {
      const { logits } = await session.run({ x: waveform(samples) });
      const [, frames, classes] = logits.dims;
      for (let f = (start - offset) / FRAME_SAMPLES; f < frames && offset + f * FRAME_SAMPLES < stop; f++) {
        const scores = logits.data.subarray(f * classes, (f + 1) * classes);
        let id = 0; // Always allow the CTC blank (no new character).
        for (const k of armenianTokens) if (scores[k] > scores[id]) id = k;
        const t = (offset + f * FRAME_SAMPLES) / RATE;
        const repeated = id === previous;
        previous = id;
        if (id < 4 || !tokens[id]) continue; // CTC blank and other special tokens
        const piece = tokens[id];
        if (piece === " ") { space = true; continue; }
        let line = lines.at(-1);
        if (!repeated) {
          if (!line || (space && (t - lastTokenEnd > .8 || line.text.length >= 36 || t - line.start >= 5))) {
            line = { text: "", start: t, end: t }; lines.push(line);
          }
          if (space && line.text) line.text += " ";
          if (/^[ա-ֆևԱ-Ֆ]$/u.test(piece)) {
            const choices = letters.filter(({ letter, id: other }) =>
              other !== id && scores[id] - scores[other] < 2.5 &&
              (piece === piece.toUpperCase()) === (letter === letter.toUpperCase()));
            if (choices.length) {
              line.alternatives ??= new Map();
              line.alternatives.set(line.text.length, choices.map(({ letter, id: other }) =>
                ({ letter, cost: scores[id] - scores[other] })));
            }
          }
          line.text += piece;
          space = false;
        }
        lastTokenEnd = line.end = Math.min(t + FRAME_SAMPLES / RATE, pcm.length / RATE);
      }
    } else { previous = -1; space = true; }
    progress(stop / pcm.length);
  }
  return lines.map(({ text, alternatives, start, end }) => ({
    text: rescoreWords(text, alternatives, words), start, end
  }));
}

// Consider one uncertain letter per unknown word. Keep the acoustic reading
// when two vocabulary candidates score similarly.
function rescoreWords(text, alternatives, words) {
  if (!alternatives) return text;
  return text.replace(/[\p{L}\p{M}\p{N}]+/gu, (word, offset) => {
    if (!/^[ա-ֆևԱ-Ֆ]{4,}$/u.test(word) || words.has(word.toLowerCase())) return word;
    let best = word, bestScore = 0, runnerUp = 0;
    for (let i = 0; i < word.length; i++) {
      for (const { letter, cost } of alternatives.get(offset + i) || []) {
        const candidate = word.slice(0, i) + letter + word.slice(i + 1);
        const count = words.get(candidate.toLowerCase()) || 0;
        if (count < 2) continue;
        const score = Math.min(3, Math.log1p(count)) - cost;
        if (score > bestScore) {
          runnerUp = bestScore; bestScore = score; best = candidate;
        } else runnerUp = Math.max(runnerUp, score);
      }
    }
    return bestScore - runnerUp >= .5 ? best : word;
  });
}
