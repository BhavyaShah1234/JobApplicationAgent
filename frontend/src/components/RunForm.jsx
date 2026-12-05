import { useState } from "react";
import { post } from "../api.js";
import { usePoll } from "../hooks.js";
import Chip from "./Chip.jsx";

const OUTCOME = { added: ["ok", "added"], requeued: ["ok", "queued again"], already: ["", "already queued"], duplicate: ["", "duplicate"], note: ["warn", "note"], needs_retry: ["warn", "not queued"], refused: ["warn", "not queued"], invalid: ["bad", "not understood"], deferred_refresh: ["ok", "refresh queued"], suppressed: ["warn", "company removed"] };
const KEPT = ["needs_retry", "refused", "invalid", "suppressed"]; // lines with these stay in the box to be corrected
const NO_CONTACT = "Could not contact the dashboard. Check the queue and Runs before trying again.";

// The queue: save many job links and companies (also while a run is working), then start the one runner for whatever is waiting. Nothing here can
// submit. `onChanged` is called after anything that changes the queue.
export default function RunForm({ onChanged, onStarted, selectedCompany, onClearCompany, executionController }) {
  const [inputs, setInputs] = useState("");
  const [through, setThrough] = useState("apply");
  const [limit, setLimit] = useState(5);
  const [noAts, setNoAts] = useState(false);
  const [force, setForce] = useState(false);
  const [retry, setRetry] = useState(false);
  const [restore, setRestore] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState({ text: "", ok: true });
  const [results, setResults] = useState([]);
  const { data: state, reload } = usePoll("/api/queue/status", 4000);
  const active = !!state?.actor?.active;
  const managed = executionController && executionController.mode !== "single";
  const canProcess = !executionController || (managed ? executionController.canStart : !executionController.active && !executionController.pending && !executionController.busy);
  const lines = inputs.split("\n").map((s) => s.trim()).filter(Boolean);
  const changed = () => { reload(); onChanged?.(); };

  async function startRunner() {
    if (!canProcess) return { text: "Execution controls are not ready. Resolve pending requests or drain active work first.", ok: false };
    if (managed) return executionController.start({
      through, limit: Number(limit), scope: selectedCompany ? { company_ids: [selectedCompany.id] } : { all_queued: true },
      options: { no_ats: noAts, force },
    });
    const r = await post("/api/queue/start", { through, limit: Number(limit), browser_mode: "auto", no_ats: noAts, force, ...(selectedCompany ? { company_ids: [selectedCompany.id] } : {}) });
    if (r.ok) onStarted?.();
    return r.ok ? { text: `Started the queue (pid ${r.body.pid}): ${r.body.note}.`, ok: true } : { text: r.body.error || "Could not start.", ok: false };
  }

  async function act(work, pendingText = "Starting queue…") {
    if (busy) return;
    setBusy(true);
    setMsg({ text: pendingText, ok: true });
    try {
      setMsg(await work());
    } catch {
      setMsg({ text: NO_CONTACT, ok: false });
    } finally {
      setBusy(false);
      changed();
    }
  }

  const add = (andStart) => act(async () => {
    setResults([]);
    const r = await post("/api/queue/add", { inputs: lines, retry, restore_removed: restore });
    if (!r.ok) return { text: r.body.error || "Could not add.", ok: false };
    const got = r.body.results || [];
    setResults(got);
    const kept = new Set(got.filter((x) => KEPT.includes(x.outcome)).map((x) => x.input));
    setInputs(lines.filter((l) => kept.has(l)).join("\n"));
    const n = got.filter((x) => x.outcome === "added" || x.outcome === "requeued" || x.outcome === "deferred_refresh").length;
    const missed = got.filter((x) => KEPT.includes(x.outcome)).length;
    const saved = `Saved ${n} to the queue.${missed ? ` ${missed} not queued (see below).` : ""}`;
    if (!andStart) return { text: saved, ok: !missed };
    if (r.body.actor?.active) return { text: `${saved} A run is already working, so no second one was started.${r.body.actor.kind === "queue runner" ? " It takes eligible new entries within its scope and limit." : " Start the waiting queue when it has finished."}`, ok: !missed };
    const started = await startRunner();
    return { text: `${saved} ${started.text}`, ok: started.ok && !missed };
  }, "Saving queue inputs…");

  const check = (label, value, set, disabled = false) => <p><label><input type="checkbox" checked={value} disabled={disabled} onChange={(e) => set(e.target.checked)} /> {label}</label></p>;
  return (
    <div>
      <p className="mut">
        Paste many job links or company names, one per line. They are saved first and stay saved across restarts. CSV/XLSX files are parsed into companies and openings; files are not queued. Manage company discovery and removal in Companies. Processing follows the selected execution mode and stops at the review screen: it cannot submit.
      </p>
      <p><strong>Processing scope:</strong> {selectedCompany ? <>{selectedCompany.company} only. <button type="button" className="act sm sec" onClick={onClearCompany}>Clear company scope</button></> : "All eligible companies in the queue."}</p>
      <textarea rows={5} value={inputs} disabled={busy} aria-label="Job links and companies" placeholder="One per line: job URLs, company names, or a CSV/XLSX file name in data/" onChange={(e) => setInputs(e.target.value)} />
      {check("Run earlier postings again (failed, blocked, or only partly done)", retry, setRetry, busy)}
      {check("Re-add postings I deleted", restore, setRestore, busy)}
      <p>
        When processing, go as far as{" "}
        <select value={through} onChange={(e) => setThrough(e.target.value)} aria-label="Go as far as">
          {["scrape", "tailor", "apply"].map((v) => (
            <option key={v}>{v}</option>
          ))}
        </select>
        {"  ·  "}at most{" "}
        <input type="number" min="1" max="20" value={limit} style={{ width: 70 }} aria-label="Postings per start" onChange={(e) => setLimit(e.target.value)} />
        {" "}postings per start, in total (the rest keep waiting)
      </p>
      {check("Skip optional ATS scans", noAts, setNoAts)}
      {check("Rebuild documents and refresh earlier stages", force, setForce)}
      <div className="tools">
        <button type="button" className="act sec" onClick={() => add(false)} disabled={busy || !lines.length}>Add to queue</button>
        <button type="button" className="act" onClick={() => add(true)} disabled={busy || !lines.length || !canProcess}>Add and process</button>
        <button type="button" className="act" onClick={() => act(startRunner)} disabled={busy || active || !state?.startable || !canProcess}>Start waiting queue{selectedCompany ? ` for ${selectedCompany.company}` : ""}</button>
      </div>
      <p className={msg.ok ? "ok" : "bad"} role="status">{msg.text}</p>
      {results.length > 0 && (
        <ul className="wrapany" aria-label="Result for each input">
          {results.map((r, i) => {
            const [tone, word] = OUTCOME[r.outcome] || ["", r.outcome];
            return <li key={i}><Chip tone={tone}>{word}</Chip> <span>{r.input}</span> <span className="mut">{r.note}</span></li>;
          })}
        </ul>
      )}
      {state && (
        <div aria-label="Queue state">
          {state.error && <p className="bad">{state.error}</p>}
          <p>
            <strong>{active ? `A run is working (${state.actor.kind}).` : "No run is working."}</strong>{" "}
            {state.queued} posting{state.queued === 1 ? "" : "s"} waiting{state.deferred ? `, ${state.deferred} of them for you` : ""}{state.running ? `, ${state.running} marked running` : ""}.
            {!state.available && state.deferred > 0 && " Postings that need you resume when you are shown as available."}
          </p>
          {state.paced?.map((p) => <p key={p.company} className="warn">{p.waiting} posting{p.waiting === 1 ? "" : "s"} of {p.company} held by pacing ({p.recent} recent applications).</p>)}
          {state.requests?.length > 0 && (
            <ul className="wrapany" aria-label="Company lookups">
              {state.requests.map((x) => (
                <li key={x.id}>
                  <Chip tone={x.status === "failed" ? "bad" : x.status === "done" ? "ok" : x.status === "running" ? "run" : "warn"}>{x.status === "done" ? "looked up" : x.status === "pending" ? "waiting for lookup" : x.status}</Chip>{" "}
                  <strong>{x.company}</strong> <span className="mut">{x.note}{x.waiting ? ` · ${x.waiting} posting${x.waiting === 1 ? "" : "s"} still waiting` : ""}</span>{" "}

                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
