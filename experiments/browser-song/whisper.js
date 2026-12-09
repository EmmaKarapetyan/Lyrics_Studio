// The upstream Emscripten loader starts pthreads using the entry worker URL.
if (self.name === "em-pthread") {
  importScripts("assets/main.js");
} else {
  importScripts("assets.js");
  onmessage = async ({data:pcm}) => {
    let memoryFailure = "";
    try {
      const model = await modelFile("ggml-large-v3-turbo-hy.bin",
        "381e511b099560f3eeb0c988ad4658a7fe0d169fb78421ec381b2043fb01c793", 1624555275, "Armenian Whisper");
      postMessage({status:"Loading Armenian Whisper…"});
      let ready, fail;
      const loaded = new Promise((resolve, reject) => { ready = resolve; fail = reject; });
      const lines = [];
      function log(message) {
        console.info(message);
        if (/insufficient memory|out of memory/i.test(message)) memoryFailure = message;
        const segment = /^\s*\[[\d:.]+\s*-->\s*[\d:.]+\]\s*(.*)/.exec(message);
        if (segment) lines.push(segment[1]);
        if (/whisper_print_timings:.*total time/.test(message)) postMessage({result:lines.join("\n")});
      }
      self.Module = {print:log, printErr:log, onRuntimeInitialized:()=>ready(),
                     onAbort:reason=>fail(Error("Whisper runtime failed to start: "+reason))};
      importScripts("assets/main.js");
      await loaded;
      // Read model ranges from the browser's file storage, avoiding a second 1.6 GB RAM copy.
      Module.FS_createDataFile("/", "weights", null, true, false);
      const node = FS.lookupPath("/weights").node;
      const reader = new FileReaderSync();
      let cache = new Uint8Array(), offset = -1;
      node.usedBytes = model.size;
      node.stream_ops = {...node.stream_ops, read(stream, target, index, requested, pos) {
        const length = Math.min(requested, Math.max(0, model.size-pos));
        if (!length) return 0;
        if (pos < offset || pos+length > offset+cache.length) {
          offset = pos;
          cache = new Uint8Array(reader.readAsArrayBuffer(model.slice(pos,pos+Math.max(length,4194304))));
        }
        target.set(cache.subarray(pos-offset,pos-offset+length),index);
        return length;
      }};
      const id = Module.init("weights");
      if (!id) throw Error("The Whisper checkpoint could not initialize.");
      postMessage({status:"Transcribing Armenian…"});
      if (Module.full_default(id, pcm, "hy", 2, false) !== 0) throw Error("Whisper could not start transcription.");
    } catch (e) {
      postMessage({error:memoryFailure ? "The browser Whisper engine ran out of memory. " + memoryFailure : e.message});
    }
  };
}
