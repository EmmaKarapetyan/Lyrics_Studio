// Classic workers share this OPFS cache; terminating the worker cancels its network and compute.
async function modelFile(name, fingerprint, size, label, url = "assets/" + name) {
  return navigator.locks.request(fingerprint, async () => {
    const dir = await navigator.storage.getDirectory();
    const handle = await dir.getFileHandle(fingerprint, {create:true});
    const cached = await handle.getFile();
    if (cached.size === size) return cached;
    postMessage({status:"Starting " + label + " download (" + Math.round(size/1e6) + " MB)"});
    const response = await fetch(url, {cache:"no-store"});
    if (!response.ok) throw Error(label + " download failed (HTTP " + response.status + ").");
    const output = await handle.createWritable();
    let count = 0, last = -1;
    try {
      const reader = response.body.getReader();
      while (true) {
        const {value, done} = await reader.read();
        if (done) break;
        await output.write(value);
        count += value.byteLength;
        const percent = Math.floor(100*count/size);
        if (percent !== last) postMessage({status:"Downloading " + label + " · " + percent + "% (" + Math.round(count/1e6) + " MB)"});
        last = percent;
      }
      if (count !== size) throw Error(label + " download was incomplete.");
      await output.close();
    } catch (e) {
      await output.abort().catch(()=>{});
      throw e;
    }
    return handle.getFile();
  });
}
