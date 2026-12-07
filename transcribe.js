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
  return { session, tokens };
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
  const { session, tokens } = await recognizer;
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
        let id = 0;
        for (let k = 1; k < classes; k++) if (scores[k] > scores[id]) id = k;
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
          line.text += (space && line.text ? " " : "") + piece;
          space = false;
        }
        lastTokenEnd = line.end = Math.min(t + FRAME_SAMPLES / RATE, pcm.length / RATE);
      }
    } else { previous = -1; space = true; }
    progress(stop / pcm.length);
  }
  for (const line of lines) line.text = correctArmenianSpelling(line.text);
  return lines;
}

// Fix the reported բ/վ confusion only in known forms of շնորհավորել.
function correctArmenianSpelling(text) {
  return text.replace(/(?<![\p{L}\p{M}\p{N}])շնորհաբոր(?:ում|ել|եմ|ես|ենք|եք|են)(?![\p{L}\p{M}\p{N}])/giu,
    word => word.replace(/բ/iu, letter => letter === "Բ" ? "Վ" : "վ"));
}
