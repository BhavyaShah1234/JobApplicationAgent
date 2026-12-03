// Only opaque request identities are persisted. Question text and answers never enter OS notifications or storage.
export const ALERTS_ENABLED = "jobagent.hitl.alerts.enabled.v1";
const SEEN_KEY = "jobagent.hitl.alerts.seen.v1";
const requestKey = (q) => JSON.stringify([q.id, q.created ?? ""]);
const TITLE = "Job agent needs your answer";

export function createHitlAlerts({ notify, storage, locks, openQuestions, now = Date.now }) {
  // Each OS alert represents one or more request keys. A combined alert stays until none of its requests is still waiting.
  const active = new Set();
  const remembered = new Set();
  let disposed = false;
  let failed = false;      // the browser refused to construct an alert: stop trying until the owner explicitly recovers
  let revision = 0;
  function load() {
    try {
      const rows = JSON.parse(storage.getItem(SEEN_KEY) || "[]");
      return new Map(Array.isArray(rows) ? rows.filter((x) => Array.isArray(x) && typeof x[0] === "string" && Number.isFinite(x[1])) : []);
    } catch { return new Map(); }
  }
  function save(seen) {
    try { storage.setItem(SEEN_KEY, JSON.stringify([...seen].sort((a, b) => b[1] - a[1]).slice(0, 500))); }
    catch { /* Local memory and stable OS tags still prevent repeat polling alerts in this tab. */ }
  }
  function retire(waiting) {
    for (const entry of [...active]) {
      for (const key of [...entry.keys]) if (!waiting.has(key)) entry.keys.delete(key);
      if (!entry.keys.size) { try { entry.alert.close(); } catch { /* already gone */ } active.delete(entry); }
    }
  }
  function body(rows) {
    if (rows.length > 1) return `${rows.length} requests are waiting. Open Questions in the job agent dashboard.`;
    if (rows[0].action_only) return "Chrome is waiting for you to allow a connection. Open Questions in the job agent dashboard.";
    return "Open Questions in the job agent dashboard. Your application is waiting.";
  }
  return {
    /** Returns {failed: true} once the browser could not show an alert; the caller should stop polling until `reset()`. */
    async update(questions, presence) {
      const at = ++revision;
      if (disposed || !Array.isArray(questions) || typeof presence?.available !== "boolean") return { failed };
      const pending = new Map(questions.filter((q) => q && typeof q.id === "string" && q.id.length > 0 && q.id.length < 129)
        .map((q) => [requestKey(q), q]));
      retire(presence.available ? new Set(pending.keys()) : new Set());
      if (!presence.available || failed) return { failed };
      const show = () => {
        if (disposed || revision !== at) return { failed };
        const seen = load();
        const fresh = [...pending].filter(([key]) => !seen.has(key) && !remembered.has(key));
        if (!fresh.length) return { failed };
        const rows = fresh.map(([, q]) => q);
        try {
          // One alert per update, however many requests are unseen: no backlog storm after a reload or a long absence.
          const alert = notify(TITLE, {
            body: body(rows),
            tag: "jobagent-hitl-" + fresh.map(([key]) => key).join("|").slice(0, 120),
          });
          alert.onclick = () => { if (!disposed) openQuestions(); alert.close(); };
          active.add({ alert, keys: new Set(fresh.map(([key]) => key)) });
        } catch {
          failed = true;     // nothing was delivered, so nothing is marked seen; earlier deliveries are already stored
          return { failed };
        }
        for (const [key] of fresh) { remembered.add(key); seen.set(key, now()); }
        save(seen);
        return { failed };
      };
      // Chrome supports same-origin Web Locks. Serialize tabs around shared storage so one request makes one alert.
      const result = locks?.request ? await locks.request("jobagent-hitl-alerts", show) : show();
      return result ?? { failed };
    },
    reset() { failed = false; },
    dispose() { disposed = true; revision++; retire(new Set()); },
  };
}
