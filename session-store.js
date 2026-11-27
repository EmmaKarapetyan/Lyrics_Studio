const BASE_KEY = "lyricsStudio.session.v1";
export function sessionKey(pathname) {
  const path = pathname.replace(/\/index\.html$/, "/").replace(/\/?$/, "/");
  return path.includes("/preview/") ? `${BASE_KEY}.preview.${encodeURIComponent(path)}` : BASE_KEY;
}
const payload = raw => {
  if (!raw) return null;
  try { const value = JSON.parse(raw); delete value._save; return JSON.stringify(value); } catch { return null; }
};
const timestamp = value => typeof value === "string" && Number.isFinite(Date.parse(value)) ? new Date(value).toISOString() : null;
// Selection and envelope metadata do not make a new recovery version. Key order in
// older saves is immaterial; cue order, text, timings and styles remain significant.
const recoveryPayload = data => {
  const { _save, manualSelected, ...project } = data;
  const ordered = value => Array.isArray(value) ? value.map(ordered)
    : value && typeof value === "object" ? Object.fromEntries(Object.keys(value).sort().map(key => [key, ordered(value[key])])) : value;
  return JSON.stringify(ordered(project));
};

export class SessionStore {
  constructor(key, legacyKey = null) {
    this.key = key; this.writer = crypto.randomUUID(); this.conflict = false;
    try { this.storage = localStorage; this.tabStorage = sessionStorage; } catch { this.storage = null; this.tabStorage = null; }
    this.baseline = this.read();
    if (this.baseline === null && legacyKey) {
      const legacy = this.storage?.getItem(legacyKey);
      if (legacy) { try { this.storage.setItem(key, legacy); this.baseline = legacy; } catch { /* preserve the legacy copy */ } }
    }
  }
  read() { try { return this.storage?.getItem(this.key) ?? null; } catch { return null; } }
  restore() {
    try {
      const local = this.tabStorage?.getItem(this.key + ".tab-draft");
      if (local && payload(local) !== payload(this.baseline)) { this.conflict = true; this.preserve(local); }
      return JSON.parse(local || this.baseline || "null");
    } catch { return null; }
  }
  preserve(json, id = this.writer, kind = "conflict", savedAt = new Date().toISOString()) {
    const data = JSON.parse(payload(json));
    let key = this.key + ".recovery." + id;
    const copies = this.recoveries(), comparable = recoveryPayload(data), same = item => recoveryPayload(item.data) === comparable;
    const existing = copies.find(item => item.key === key);
    // Saved copies are immutable. A tab can normalize or edit a project after
    // reload; that must never rewrite an older copy under the same identifier.
    if (copies.some(item => (!item.kind || item.kind === kind) && same(item))) return;
    if (existing) {
      if (same(existing)) savedAt = existing.savedAt;
      key = this.key + ".recovery." + crypto.randomUUID();
    }
    this.storage?.setItem(key, JSON.stringify({ data, savedAt: timestamp(savedAt), kind }));
  }
  observe(raw, json) {
    if (raw === this.baseline) return false;
    if (payload(raw) === json) { this.baseline = raw; return false; }
    this.conflict = true;
    try { this.tabStorage?.setItem(this.key + ".tab-draft", json); this.preserve(json); } catch { /* shared save is never overwritten */ }
    return true;
  }
  async save(json, force = false) {
    try { this.tabStorage?.setItem(this.key + ".tab-draft", json); } catch { /* shared-storage result is checked below */ }
    const write = () => {
      try {
        if (!this.storage) throw Error("Browser storage is unavailable. Download a project to keep your work.");
        const current = this.read(), currentPayload = payload(current);
        if (!force && (this.conflict || current !== this.baseline)) {
          this.conflict = true; this.preserve(json);
          return { conflict: true };
        }
        if (force && currentPayload && currentPayload !== json) this.preserve(current, crypto.randomUUID(), "previous", timestamp(JSON.parse(current)._save?.savedAt));
        const envelope = { ...JSON.parse(json), _save: { writer: this.writer, revision: crypto.randomUUID(), savedAt: new Date().toISOString() } };
        const raw = JSON.stringify(envelope);
        this.storage.setItem(this.key, raw);
        this.baseline = raw; this.conflict = false;
        this.tabStorage?.removeItem(this.key + ".tab-draft");
        return { ok: true };
      } catch (error) { return { error: error.message || "Autosave failed. Download a project to keep your work." }; }
    };
    return navigator.locks ? navigator.locks.request(this.key, write) : write();
  }
  recoveries() {
    const result = [];
    try {
      for (let i = 0; i < this.storage.length; i++) {
        const key = this.storage.key(i);
        if (!key.startsWith(this.key + ".recovery.")) continue;
        try {
          const saved = JSON.parse(this.storage.getItem(key));
          if (saved?.data && typeof saved.data === "object" && !Array.isArray(saved.data)) result.push({ ...saved, key, savedAt: timestamp(saved.savedAt) });
        } catch { /* skip a damaged backup */ }
      }
    } catch { /* storage unavailable */ }
    return result.sort((a, b) => (b.savedAt || "").localeCompare(a.savedAt || "") || a.key.localeCompare(b.key));
  }
}
