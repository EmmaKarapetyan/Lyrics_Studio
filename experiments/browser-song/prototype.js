const file = document.querySelector("#media");
const create = document.querySelector("#create");
const cancel = document.querySelector("#cancel");
const status = document.querySelector("#status");
const draft = document.querySelector("#draft");
let job;

function runWorker(script, data, transfer, signal) {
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
      else status.textContent = data.status;
    };
    worker.postMessage(data, transfer);
  });
}

file.onchange = () => { create.disabled = !file.files.length; };
cancel.onclick = () => job?.abort();
create.onclick = async () => {
  if (!file.files.length || job) return;
  const controller = new AbortController();
  const {signal} = controller;
  job = controller;
  file.disabled = create.disabled = true;
  draft.readOnly = true;
  cancel.hidden = false;
  try {
    if (!crossOriginIsolated) throw Error("This static host must enable cross-origin isolation for the browser engines.");
    status.textContent = "Decoding media…";
    let decoded = await new OfflineAudioContext(2, 1, 44100).decodeAudioData(await file.files[0].arrayBuffer());
    if (decoded.numberOfChannels > 2) {
      const mix = new OfflineAudioContext(2, decoded.length, 44100);
      const source = mix.createBufferSource();
      source.buffer = decoded; source.connect(mix.destination); source.start();
      decoded = await mix.startRendering();
    }
    const channels = [decoded.getChannelData(0).slice(), decoded.getChannelData(Math.min(1, decoded.numberOfChannels-1)).slice()];
    const vocals = await runWorker("separator.js", channels, channels.map(c => c.buffer), signal);
    status.textContent = "Resampling vocals…";
    const context = new OfflineAudioContext(1, Math.ceil(vocals.length * 16000 / 44100), 16000);
    const buffer = context.createBuffer(1, vocals.length, 44100);
    buffer.copyToChannel(vocals, 0);
    const src = context.createBufferSource();
    src.buffer = buffer; src.connect(context.destination); src.start();
    const pcm = (await context.startRendering()).getChannelData(0).slice();
    for (let i=0; i<pcm.length; i++) pcm[i] = Math.max(-32768, Math.min(32767, Math.round(pcm[i]*32768))) / 32768;
    const text = await runWorker("whisper.js", pcm, [pcm.buffer], signal);
    if (!text.trim()) throw Error("Whisper returned no lyrics.");
    draft.value = text;
    status.textContent = "Draft ready. Review and edit your lyrics.";
  } catch (e) {
    status.textContent = signal.aborted ? "Cancelled." : "Could not create draft. " + e.message;
  } finally {
    job = null; draft.readOnly = false; file.disabled = create.disabled = false; cancel.hidden = true;
  }
};
