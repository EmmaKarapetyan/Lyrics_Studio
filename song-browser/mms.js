// Classic worker: no network request carries audio. The two pinned files supply
// external tensor ranges to an ONNX graph with Meta's Eastern Armenian CTC head.
importScripts("../experiments/browser-song/assets.js");
const runtime = "https://cdn.jsdelivr.net/npm/onnxruntime-web@1.22.0/dist/";
const baseURL = "https://huggingface.co/onnx-community/mms-1b-all-ONNX/resolve/7f9f4f0eedeb1c5af07184cf3aadcdcab2637a92/onnx/model_q4.onnx";
const adapterURL = "https://huggingface.co/facebook/mms-1b-all/resolve/3d33597edbdaaba14a8e858e2c8caa76e3cec0cd/adapter.hye.safetensors";

async function transcribe(pcm) {
  const base = await modelFile("base-q4.onnx", "95ca9a24a861f980947b54ef6fef1e663b66e2c003df063d7d3392e545706a60",
    667046560, "Meta MMS", baseURL);
  const adapter = await modelFile("hye.safetensors", "bb5fb9d584abf90514d615ae378c707c8dc3996d1e4260c5a3439284126ce912",
    9167492, "Armenian adapter", adapterURL);
  postMessage({status:"Loading Armenian MMS…"});
  importScripts(runtime+"ort.wasm.min.js");
  ort.env.wasm.wasmPaths = runtime;
  ort.env.wasm.numThreads = crossOriginIsolated ? Math.min(2, navigator.hardwareConcurrency || 1) : 1;
  const vocab = await fetch("tokens.json");
  if (!vocab.ok) throw Error("Could not load the Armenian alphabet.");
  const tokens = await vocab.json();
  const dependencies = await fetch("last-use.json");
  if (!dependencies.ok) throw Error("Missing Armenian model stage information.");
  const lastUse = await dependencies.json();
  const rate = 16000, step = rate * 10, stride = 320;
  const chunks = [];
  for (let start = 0; start < pcm.length; start += step) {
    const end = Math.min(pcm.length, start + step), left = Math.max(0, start - rate);
    const x = pcm.slice(left, Math.min(pcm.length, end + rate));
    if (x.length < 400 || !x.some(v => Math.abs(v) > .0001)) continue;
    const mean = x.reduce((sum, v) => sum + v, 0) / x.length;
    const scale = Math.sqrt(x.reduce((sum, v) => sum + (v - mean) ** 2, 0) / x.length + 1e-7);
    for (let i = 0; i < x.length; i++) x[i] = (x[i] - mean) / scale;
    chunks.push({start, end, left, state:{input_values:new ort.Tensor("float32", x, [1, x.length])}});
  }
  if (!chunks.length) return "";
  for (let part = 0; part < 8; part++) {
    postMessage({status:"Loading Armenian MMS stage " + (part + 1) + " of 8"});
    const [graph, recipe] = await Promise.all(["graph.bin", "parts.json"].map(async name => {
      const response = await fetch(part + "/" + name);
      if (!response.ok) throw Error("Missing Armenian model asset: " + name);
      return name === "graph.bin" ? response.blob() : response.json();
    }));
    const sources = [graph, base, adapter];
    const weights = new Blob(recipe.map(([source, start, size]) => sources[source].slice(start, start + size)));
    const session = await ort.InferenceSession.create(new Uint8Array(await weights.arrayBuffer()), {
      executionProviders:["wasm"], graphOptimizationLevel:"basic",
      enableCpuMemArena:false, enableMemPattern:false
    });
    try {
      for (const [index, chunk] of chunks.entries()) {
        postMessage({status:"Transcribing Armenian - " + Math.floor(100 * (part + index / chunks.length) / 8) + "%"});
        const feeds = Object.fromEntries(session.inputNames.map(name => [name, chunk.state[name]]));
        Object.assign(chunk.state, await session.run(feeds));
        // A cross-part value may be needed by several subsequent encoder groups.
        for (const name of session.inputNames) {
          if (lastUse[name] === part) {
            chunk.state[name].dispose();
            delete chunk.state[name];
          }
        }
      }
    } finally { await session.release(); }
  }
  let previous = -1, text = "", previousEnd = 0;
  for (const {start, end, left, state} of chunks) {
    if (start !== previousEnd) { previous = -1; text += " "; }
    previousEnd = end;
    const {logits} = state;
    const [,frames,classes] = logits.dims;
    if (classes !== tokens.length) throw Error("Unexpected Armenian vocabulary.");
    for (let f = (start-left)/stride; f < frames && left+f*stride < end; f++) {
      const offset = f*classes;
      let id = 0;
      for (let c=1; c<classes; c++) if (logits.data[offset+c] > logits.data[offset+id]) id=c;
      if (id!==previous && id>=4) text += tokens[id]==="|" ? " " : tokens[id];
      previous=id;
    }
    for (const tensor of Object.values(state)) tensor.dispose();
  }
  return text.replace(/ +/g," ").trim();
}

onmessage = async ({data}) => {
  try { postMessage({result:await transcribe(data)}); }
  catch (e) {
    const detail = e.message || "The browser inference engine failed (code " + e + ").";
    postMessage({error:"Armenian MMS could not transcribe this recording. " + detail});
  }
};
