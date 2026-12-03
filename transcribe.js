import * as ort from "https://cdn.jsdelivr.net/npm/onnxruntime-web@1.22.0/dist/ort.wasm.min.mjs";
import { mel_filter_bank, spectrogram, window_function } from "https://cdn.jsdelivr.net/npm/@huggingface/transformers@3.8.1";

const MODEL = "https://huggingface.co/OpenVoiceOS/anah1tbaghdassarian-stt_hy-AM_quartznet15x5_armenian-CV17.0_WER11.75_onnx/resolve/b9308d8b468fc9a58888ba999e54e083da13341f/";
const RATE = 16000;
const filters = mel_filter_bank(257, 64, 0, 8000, RATE, "slaney", "slaney");
const window = new Float64Array(512);
window.set(window_function(320, "hann", { periodic: false }), 96);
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
  const [weights, vocabulary] = await Promise.all([asset("model.onnx"), asset("vocab.txt")]);
  const tokens = [];
  for (const line of (await vocabulary.text()).trim().split(/\r?\n/)) {
    const [token, index] = line.trim().split(/\s+/);
    tokens[Number(index)] = token;
  }
  const session = await ort.InferenceSession.create(await weights.arrayBuffer(), { executionProviders: ["wasm"] });
  return { session, tokens };
}

// QuartzNet expects normalized log power in 64 mel bands, with a 10 ms hop.
async function features(samples) {
  const signal = Float64Array.from(samples, (x, i) => i ? x - .97 * samples[i - 1] : x);
  const spec = await spectrogram(signal, window, 512, 160, {
    power: 2, pad_mode: "constant", mel_filters: filters, mel_floor: 0, mel_offset: 2 ** -24, log_mel: "log",
  });
  const frames = spec.dims[1];
  for (let band = 0; band < 64; band++) {
    const row = spec.data.subarray(band * frames, (band + 1) * frames);
    const mean = row.reduce((a, b) => a + b, 0) / frames;
    const deviation = Math.sqrt(row.reduce((sum, x) => sum + (x - mean) ** 2, 0) / Math.max(1, frames - 1)) + 1e-5;
    for (let i = 0; i < frames; i++) row[i] = (row[i] - mean) / deviation;
  }
  return new ort.Tensor("float32", spec.data, [1, 64, frames]);
}

export async function transcribe(pcm, progress) {
  recognizer ??= load().catch(error => { recognizer = null; throw error; });
  const { session, tokens } = await recognizer;
  const lines = [];
  let previous = -1, lastLetterEnd = -1, space = false;
  // Keep a second of context on both sides. Decode only the central frames so
  // words that cross a chunk boundary are neither repeated nor cut in half.
  for (let start = 0; start < pcm.length; start += 16 * RATE) {
    const stop = Math.min(start + 16 * RATE, pcm.length);
    const offset = Math.max(0, start - RATE);
    const samples = pcm.subarray(offset, Math.min(stop + RATE, pcm.length));
    if (samples.length >= 320 && samples.some(x => Math.abs(x) > .0001)) {
      const input = await features(samples);
      const feeds = { audio_signal: input };
      if (session.inputNames.includes("length")) feeds.length = new ort.Tensor("int64", BigInt64Array.of(BigInt(input.dims[2])), [1]);
      const { logprobs } = await session.run(feeds);
      const [, frames, classes] = logprobs.dims;
      for (let f = (start - offset) / 320; f < frames && offset + f * 320 < stop; f++) {
        const scores = logprobs.data.subarray(f * classes, (f + 1) * classes);
        let id = 0;
        for (let k = 1; k < classes; k++) if (scores[k] > scores[id]) id = k;
        const t = (offset + f * 320) / RATE;
        const repeated = id === previous;
        previous = id;
        const token = tokens[id];
        if (token === "<blk>") continue;
        if (token === "▁") { space = true; continue; }
        let line = lines.at(-1);
        if (!repeated) {
          if (!line || t - lastLetterEnd > .8 || (space && (line.text.length >= 36 || t - line.start >= 5))) {
            line = { text: "", start: t, end: t }; lines.push(line);
          }
          line.text += (space && line.text ? " " : "") + token;
          space = false;
        }
        lastLetterEnd = line.end = Math.min(t + .02, pcm.length / RATE);
      }
    } else { previous = -1; space = true; }
    progress(stop / pcm.length);
  }
  return lines;
}
