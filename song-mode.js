export function installSongMode({ source, lyrics, revision, busy, apply, status }) {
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
  function cancel() {
    if (!job) return;
    job.abort();
    job = null;
    status("Song transcription cancelled.");
    refresh();
  }
  button.onclick = async () => {
    if (job) return cancel();
    if (!source() || lyrics.value.trim() || busy()) return refresh();
    const file = source(), version = revision(), initialLyrics = lyrics.value;
    const controller = new AbortController();
    job = controller;
    refresh();
    try {
      const { songDraft } = await import("./song-browser/draft.js");
      const raw = await songDraft(file, controller.signal, message => {
        if (job === controller) status(message);
      });
      if (job !== controller) return;
      if (!raw?.trim()) throw Error("No draft was returned.");
      if (file !== source() || revision() !== version || lyrics.value !== initialLyrics || busy())
        return status("Song draft discarded because the project changed.");
      apply(raw);
      status("Armenian draft ready. Review the lyrics before timing.", 100);
    } catch (error) {
      if (job === controller) status("Song mode: " + error.message);
    } finally {
      if (job === controller) job = null;
      refresh();
    }
  };
  lyrics.addEventListener("input", refresh);
  window.addEventListener("pagehide", cancel);
  return refresh;
}
