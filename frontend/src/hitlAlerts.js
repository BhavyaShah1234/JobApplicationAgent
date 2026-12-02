// Only opaque request identities are persisted. Question text and answers never enter OS notifications or storage.
export const ALERTS_ENABLED = "jobagent.hitl.alerts.enabled.v1";
const SEEN_KEY = "jobagent.hitl.alerts.seen.v1";
const requestKey = (q) => JSON.stringify([q.id, q.created ?? ""]);

export function createHitlAlerts({ notify, storage, locks, openQuestions, now = Date.now }) {
  const active = new Map();
  const remembered = new Set();
  let disposed = false;
  let revision = 0;
  function load() {
    try {
      const rows = JSON.parse(storage.getItem(SEEN_KEY) || "[]");
      return new Map(Array.isArray(rows) ? rows.filter((x) => Array.isArray(x) && typeof x[0] === "string" && Number.isFinite(x[1])) : []);
    } catch { return new Map(); }
  }
  function closeExcept(keys) {
    for (const [id, alert] of active) if (!keys.has(id)) {
      alert.close(); active.delete(id);
    }
  }
  return {
    async update(questions, presence) {
      const at = ++revision;
      if (disposed || !Array.isArray(questions) || typeof presence?.available !== "boolean") return;
      const pending = new Map(questions.filter((q) => q && typeof q.id === "string" && q.id.length > 0 && q.id.length < 129)
        .map((q) => [requestKey(q), q]));
      closeExcept(presence.available ? new Set(pending.keys()) : new Set());
      if (!presence.available) return;
      const show = () => {
        if (disposed || revision !== at) return;
        const seen = load();
        for (const id of pending.keys()) {
          if (seen.has(id) || remembered.has(id)) continue;
          const alert = notify("Job agent needs your answer", {
            body: "Open Questions in the job agent dashboard. Your application is waiting.",
            tag: "jobagent-hitl-" + id,
          });
          alert.onclick = () => { if (!disposed) openQuestions(); alert.close(); };
          active.set(id, alert); remembered.add(id); seen.set(id, now());
        }
        try { storage.setItem(SEEN_KEY, JSON.stringify([...seen].sort((a, b) => b[1] - a[1]).slice(0, 500))); }
        catch { /* Local memory and stable OS tags still prevent repeat polling alerts in this tab. */ }
      };
      // Chrome supports same-origin Web Locks. Serialize tabs around shared storage so one request makes one alert.
      if (locks?.request) await locks.request("jobagent-hitl-alerts", show);
      else show();
    },
    dispose() { disposed = true; revision++; closeExcept(new Set()); },
  };
}
