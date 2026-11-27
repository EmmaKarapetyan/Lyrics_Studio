const BASE_KEY = "lyricsStudio.session.v1";
export function sessionKey(pathname) {
  const path = pathname.replace(/\/index\.html$/, "/").replace(/\/?$/, "/");
  return path.includes("/preview/") ? `${BASE_KEY}.preview.${encodeURIComponent(path)}` : BASE_KEY;
}
const payload = raw => {
  if (!raw) return null;
  try { const value = JSON.parse(raw); delete value._save; return JSON.stringify(value); } catch { return null; }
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
  preserve(json, id = this.writer, kind = "conflict") {
    const value = { data: JSON.parse(json), savedAt: new Date().toISOString(), kind };
    this.storage?.setItem(this.key + ".recovery." + id, JSON.stringify(value));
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
        const current = this.read();
        if (!force && (this.conflict || current !== this.baseline)) {
          this.conflict = true; this.preserve(json);
          return { conflict: true };
        }
        if (force && current && payload(current) !== json) this.preserve(payload(current), crypto.randomUUID(), "previous");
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
          if (saved?.data && typeof saved.data === "object" && typeof saved.savedAt === "string") result.push({ key, ...saved });
        } catch { /* skip a damaged backup */ }
      }
    } catch { /* storage unavailable */ }
    return result.sort((a, b) => b.savedAt.localeCompare(a.savedAt) || a.key.localeCompare(b.key));
  }
}
