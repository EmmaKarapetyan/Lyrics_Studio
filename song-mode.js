export function installSongMode({ source, lyrics, revision, busy, apply, status }) {
  const hosted = document.body.dataset.songCompanion === "qa";
  const companion = hosted ? "http://127.0.0.1:8766" : "";
  const headers = hosted ? { "X-Lyrics-Studio": "song" } : {};
  const button = document.createElement("button");
  button.type = "button";
  button.className = "ghost";
  button.id = "songDraft";
  document.getElementById("generate").parentElement.after(button);
  let job = null;

  function refresh() {
    button.hidden = !job && (!source() || Boolean(lyrics.value.trim()));
    button.disabled = !job && Boolean(busy());
    button.textContent = job ? "Cancel song transcription" : "Armenian Song mode · Create draft";
  }
  async function cancel() {
    if (!job) return;
    const { url, controller } = job;
    controller.abort();
    await fetch(url, { method: "DELETE", headers, keepalive: true }).catch(() => {});
  }
  button.onclick = async () => {
    if (job) return cancel();
    if (!source() || lyrics.value.trim() || busy()) return refresh();
    const file = source(), version = revision(), initialLyrics = lyrics.value;
    const controller = new AbortController();
    job = { controller, url: companion + "/song-job/" + crypto.randomUUID() };
    refresh();
    try {
      status("Preparing local song draft…", 0);
      const response = await fetch(job.url, { method: "POST", headers, body: file, signal: controller.signal });
      if (!response.ok) throw Error(response.status === 409 ? "Another song job is running." : "The local companion could not start.");
      const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
      let pending = "", raw;
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        pending += value;
        const lines = pending.split("\n");
        pending = lines.pop();
        for (const line of lines) {
          const update = JSON.parse(line);
          if (update.error) throw Error(update.error);
          if (update.stage) status(update.stage + "…");
          if (typeof update.text === "string") raw = update.text;
        }
      }
      if (controller.signal.aborted) return status("Song transcription cancelled.");
      if (!raw?.trim()) throw Error("No draft was returned.");
      if (file !== source() || revision() !== version || lyrics.value !== initialLyrics || busy())
        return status("Song draft discarded because the project changed.");
      apply(raw);
      status("Armenian draft ready. Review the lyrics before timing.", 100);
    } catch (error) {
      const message = hosted && error instanceof TypeError
        ? "Start the desktop companion with --qa-preview and allow local network access in your browser."
        : error.message;
      status(controller.signal.aborted ? "Song transcription cancelled." : "Song mode: " + message);
    } finally {
      job = null;
      refresh();
    }
  };
  lyrics.addEventListener("input", refresh);
  window.addEventListener("pagehide", cancel);
  return refresh;
}
