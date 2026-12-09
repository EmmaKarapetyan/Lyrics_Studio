function runWorker(script, data, transfer, signal, status) {
  signal.throwIfAborted();
  return new Promise((resolve, reject) => {
    const worker = new Worker(script);
    const abort = () => finish(reject, signal.reason);
    function finish(callback, value) {
      worker.terminate();
      signal.removeEventListener("abort", abort);
      callback(value);
    }
    signal.addEventListener("abort", abort, {once: true});
    worker.onerror = e => finish(reject, Error(e.message || "Browser worker stopped."));
    worker.onmessage = ({data}) => {
      if (data.error) finish(reject, Error(data.error));
      else if ("result" in data) finish(resolve, data.result);
      else status(data.status);
    };
    worker.postMessage(data, transfer);
  });
}


export async function songDraft(file, signal, status) {
  signal.throwIfAborted();
  status("Decoding media…");
  let decoded = await new OfflineAudioContext(2, 1, 44100).decodeAudioData(await file.arrayBuffer());
  if (decoded.numberOfChannels > 2) {
    const mix = new OfflineAudioContext(2, decoded.length, 44100);
    const source = mix.createBufferSource();
    source.buffer = decoded; source.connect(mix.destination); source.start();
    decoded = await mix.startRendering();
  }
  const channels = [decoded.getChannelData(0).slice(), decoded.getChannelData(Math.min(1, decoded.numberOfChannels-1)).slice()];
  const vocals = await runWorker(new URL("../experiments/browser-song/separator.js",import.meta.url), {
    channels, runtime:"https://cdn.jsdelivr.net/npm/onnxruntime-web@1.22.0/dist/",
    fftURL:"https://cdn.jsdelivr.net/npm/kissfft-js@0.1.8/src/KissFFT.js",
    modelURL:"https://huggingface.co/Blane187/all_public_uvr_models/resolve/fddec39677560e41e3194f24a9e4c4cd32ef0e83/UVR-MDX-NET-Voc_FT.onnx"
  }, channels.map(c => c.buffer), signal, status);
  signal.throwIfAborted();
  status("Resampling vocals…");
  const context = new OfflineAudioContext(1, Math.ceil(vocals.length * 16000 / 44100), 16000);
  const buffer = context.createBuffer(1, vocals.length, 44100);
  buffer.copyToChannel(vocals, 0);
  const src = context.createBufferSource();
  src.buffer = buffer; src.connect(context.destination); src.start();
  const pcm = (await context.startRendering()).getChannelData(0).slice();
  for (let i=0; i<pcm.length; i++) pcm[i] = Math.max(-32768, Math.min(32767, Math.round(pcm[i]*32768))) / 32768;
  return runWorker(new URL("./mms.js",import.meta.url), pcm, [pcm.buffer], signal, status);
}
