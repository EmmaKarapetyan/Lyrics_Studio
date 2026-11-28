// IVF carries explicit frame timestamps to FFmpeg. Encoding speed and playback startup
// cannot shift captions against the original audio. No media is uploaded.
export async function encodeFrames({ width, height, duration, draw, signal, progress, frameRate = { num: 30, den: 1 } }) {
  if (!globalThis.VideoEncoder || !globalThis.VideoFrame) throw Error("Frame-accurate export needs Chrome or Edge on a computer.");
  const { num, den } = frameRate;
  const fps = num / den;
  if (!Number.isInteger(num) || !Number.isInteger(den) || num <= 0 || den <= 0 || num > 4294967295 || den > 4294967295 || fps < 1 || fps > 240) throw Error("Unsupported frame rate. Choose 30 or 60 fps.");
  const count = Math.max(1, Math.ceil(duration * fps - 1e-7));
  const config = { codec: "vp8", width, height, bitrate: Math.round(Math.min(20e6, Math.max(4e6, width * height * fps * .3))), framerate: fps, latencyMode: "realtime" };
  const support = await VideoEncoder.isConfigSupported(config);
  if (!support.supported) throw Error("This browser cannot encode this video size. Try Chrome or Edge on a computer.");
  const packets = [];
  let failure;
  const encoder = new VideoEncoder({
    output: chunk => {
      const header = new Uint8Array(12), view = new DataView(header.buffer);
      view.setUint32(0, chunk.byteLength, true);
      view.setBigUint64(4, BigInt(Math.round(chunk.timestamp * fps / 1e6)), true);
      const data = new Uint8Array(chunk.byteLength); chunk.copyTo(data);
      packets.push(header, data);
    },
    error: err => { failure = err; }
  });
  const abort = () => { if (encoder.state !== "closed") encoder.close(); };
  signal.addEventListener("abort", abort, { once: true });
  try {
    signal.throwIfAborted(); encoder.configure(config);
    for (let index = 0; index < count; index++) {
      signal.throwIfAborted();
      if (failure) throw failure;
      const canvas = await draw(index / fps);
      const frame = new VideoFrame(canvas, { timestamp: Math.round(index * 1e6 / fps), duration: Math.round(1e6 / fps) });
      try { encoder.encode(frame, { keyFrame: index % Math.max(1, Math.round(fps * 2)) === 0 }); } finally { frame.close(); }
      // Bound the encoder queue and yield for cancellation even for audio-only sources.
      if (encoder.encodeQueueSize > 4) await encoder.flush();
      if (index % 10 === 0) { progress(index / count); await new Promise(resolve => setTimeout(resolve, 0)); }
    }
    await encoder.flush(); signal.throwIfAborted(); if (failure) throw failure;
    const header = new Uint8Array(32), view = new DataView(header.buffer);
    header.set(new TextEncoder().encode("DKIF"));
    view.setUint16(6, 32, true); header.set(new TextEncoder().encode("VP80"), 8);
    view.setUint16(12, width, true); view.setUint16(14, height, true);
    view.setUint32(16, num, true); view.setUint32(20, den, true); view.setUint32(24, count, true);
    return { blob: new Blob([header, ...packets], { type: "video/x-ivf" }), mimeType: "video/x-ivf" };
  } finally {
    signal.removeEventListener("abort", abort);
    if (encoder.state !== "closed") encoder.close();
  }
}
