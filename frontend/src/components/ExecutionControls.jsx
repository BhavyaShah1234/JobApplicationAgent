import { useEffect, useRef, useState } from "react";
import { get, post } from "../api.js";
import { usePoll } from "../hooks.js";
import FetchError from "./FetchError.jsx";

const MODES = [["single", "Single"], ["multi-container", "Multi-container"], ["multi-phase", "Multi-phase"], ["hybrid", "Hybrid"]];
const TERMINAL = new Set(["completed", "failed", "cancelled", "drained"]);
const PENDING_KEY = "jobagent.executions.pending.v1";
const uuid = () => crypto.randomUUID();
const safeText = (value) => String(value ?? "").replace(/(?:https?|wss?):\/\/\S+/gi, "[link hidden]").slice(0, 500);

function rememberedRequest() {
  try {
    const pending = JSON.parse(sessionStorage.getItem(PENDING_KEY));
    return pending && typeof pending.request_id === "string" && pending.body?.request_id === pending.request_id
      && MODES.some(([mode]) => mode !== "single" && mode === pending.body.mode) ? pending : null;
  } catch { return null; }
}

function remember(pending) {
  try {
    if (pending) sessionStorage.setItem(PENDING_KEY, JSON.stringify(pending));
    else sessionStorage.removeItem(PENDING_KEY);
    return true;
  } catch { return false; }
}

/** Own opt-in requests; transport loss preserves the UUID instead of retrying work. */
export function useExecutionController({ readOnly = false, onChanged } = {}) {
  const [pending, setPending] = useState(rememberedRequest);
  const [mode, changeMode] = useState(() => rememberedRequest()?.body.mode || "single");
  const [backend, setBackend] = useState(() => rememberedRequest()?.body.backend || "container");
  const [replicas, setReplicas] = useState(() => rememberedRequest()?.body.replicas || 1);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const inFlight = useRef(false);
  const pendingRef = useRef(pending);
  const changedRef = useRef(onChanged);
  changedRef.current = onChanged;
  const capabilities = usePoll("/api/executions/capabilities", 15000);
  const executions = usePoll("/api/executions", 4000);
  const items = executions.data?.items || [];
  const active = items.some((item) => !TERMINAL.has(item.state));
  const available = (value) => value === "single" || !!(capabilities.data?.available
    && capabilities.data.modes?.[value]?.implemented && capabilities.data.modes?.[value]?.enabled);
  const backendAvailable = !!capabilities.data?.backends?.[backend]?.available;

  function keep(value) {
    pendingRef.current = value;
    setPending(value);
    return remember(value);
  }

  useEffect(() => {
    if (!pending) return;
    let alive = true, timer;
    const reconcile = async () => {
      try {
        const found = await get("/api/executions?request_id=" + encodeURIComponent(pending.request_id));
        if (!alive) return;
        const execution = found.items?.find((item) => item.request_id === pending.request_id)
          || (found.items?.length === 1 && !found.items[0].request_id ? found.items[0] : null);
        if (execution) {
          keep(null);
          setNote("Existing execution found. No duplicate request was created.");
          executions.reload();
          changedRef.current?.();
          return;
        }
      } catch { /* An unknown outcome stays pending; no automatic POST retry. */ }
      if (alive) timer = setTimeout(reconcile, 4000);
    };
    reconcile();
    return () => { alive = false; clearTimeout(timer); };
  }, [pending?.request_id]);

  function setMode(value) {
    if (readOnly || busy || active || pendingRef.current || !available(value)) return;
    changeMode(value);
    setReplicas(value === "multi-container" || value === "hybrid" ? 2 : 1);
  }

  async function start(config) {
    if (readOnly || inFlight.current) return { ok: false, text: "An execution request is already in progress." };
    if (mode === "single") return { ok: false, text: "Single mode uses the existing queue runner." };
    if (!available(mode) || !backendAvailable) return { ok: false, text: "This execution mode or backend is unavailable." };
    const body = { mode, backend, replicas, ...config };
    const fingerprint = JSON.stringify(body);
    let saved = pendingRef.current;
    const wasPending = !!saved;
    if (saved && saved.fingerprint !== fingerprint) return { ok: false, text: "Resolve the earlier request before changing its inputs." };
    if (!saved && active) return { ok: false, text: "Drain the current execution before starting another mode." };
    if (!saved) {
      const request_id = uuid();
      saved = { request_id, fingerprint, body: { request_id, ...body } };
      if (!keep(saved)) {
        keep(null);
        return { ok: false, text: "Cannot retain a safe request ID in this browser; nothing was started." };
      }
    }
    inFlight.current = true; setBusy(true); setNote("Saving execution request…");
    try {
      const response = await post("/api/executions", saved.body);
      if (!response.ok) {
        // A complete rejection is known; a lost/non-JSON response remains ambiguous.
        // A 409 can name an existing UUID. A generic rejection of a retry also
        // says nothing about an earlier lost receipt; retain that original ID.
        const knownNotCreated = response.status === 409 && response.body?.code === "execution_not_created"
          && response.body?.request_id === saved.request_id;
        if (knownNotCreated || !wasPending && response.status >= 400 && response.status < 500 && response.status !== 409) keep(null);
        const text = safeText(response.body?.error) || "Request outcome is unknown. Checking for the existing execution; retry uses the same request ID.";
        setNote(text); executions.reload();
        return { ok: false, text };
      }
      if (!response.body?.execution?.id) throw new Error("Missing execution receipt");
      keep(null); executions.reload(); changedRef.current?.();
      const text = "Execution request saved. Follow requested and observed progress below; nothing will be submitted.";
      setNote(text);
      return { ok: true, text };
    } catch {
      const text = "Request outcome is unknown. Checking for the existing execution; retry uses the same request ID.";
      setNote(text); executions.reload();
      return { ok: false, text };
    } finally { inFlight.current = false; setBusy(false); }
  }

  async function command(execution, value) {
    if (readOnly || inFlight.current || !["pause", "resume", "drain", "cancel"].includes(value)) return;
    inFlight.current = true; setBusy(true);
    try {
      const response = await post(`/api/executions/${encodeURIComponent(execution.id)}/commands`, {
        command_id: uuid(), expected_revision: execution.revision, command: value,
      });
      setNote(response.ok ? `${value} requested. Waiting for the supervisor to observe it.` :
        `${response.status === 409 ? "Execution changed. " : ""}${safeText(response.body?.error) || "Command was not accepted."} Rechecking execution state; review it before trying again.`);
    } catch {
      setNote("Command outcome is unknown. Rechecking execution state; the command will not be retried automatically.");
    } finally {
      executions.reload(); changedRef.current?.(); inFlight.current = false; setBusy(false);
    }
  }

  function retryPending() {
    const original = pendingRef.current?.body;
    if (!original) return;
    const { through, limit, scope, options } = original;
    return start({ through, limit, scope, options });
  }

  return { mode, setMode, backend, setBackend, replicas, setReplicas, capabilities, executions,
    available, backendAvailable, active, busy, pending, note, start, retryPending, command,
    canStart: !readOnly && !busy && available(mode) && (mode === "single" || backendAvailable && (!active || !!pending)) };
}

function Capacity({ value }) {
  if (!value || typeof value !== "object") return <span>Not reported</span>;
  const fields = [["llm", "LLM"], ["browsers", "browsers"], ["latex", "LaTeX"], ["memory_bytes", "memory"]];
  const entries = fields.filter(([key]) => Number.isFinite(value[key]));
  return entries.length ? <span>{entries.map(([key, label]) => `${label}: ${key === "memory_bytes" ? `${(value[key] / 1073741824).toFixed(2)} GiB` : value[key]}`).join(" · ")}</span> : <span>Not reported</span>;
}

function ExecutionDetails({ id, controller, readOnly }) {
  const { data, error, reload } = usePoll(`/api/executions/${encodeURIComponent(id)}`, 4000);
  const execution = data?.execution;
  const terminal = execution && TERMINAL.has(execution.state);
  return <div className="box" aria-label="Execution details">
    <FetchError error={error} reload={reload} />
    {execution && <>
      <p>Requested state: <strong>{safeText(execution.requested_state)}</strong> · Observed state: <strong>{safeText(execution.state)}</strong> · Revision {execution.revision}</p>
      <p>{safeText(execution.note)}</p>
      <p>Requested workers: {data.resources?.workers?.requested ?? "Not reported"} · Admitted workers: {data.resources?.workers?.admitted ?? "Not reported"}</p>
      <p>Memory capacity: {Number.isFinite(data.resources?.memory?.capacity_bytes) ? `${(data.resources.memory.capacity_bytes / 1073741824).toFixed(2)} GiB` : "Not reported"}
        {" · "}Reserved: {Number.isFinite(data.resources?.memory?.reserved_bytes) ? `${(data.resources.memory.reserved_bytes / 1073741824).toFixed(2)} GiB` : "Not reported"}
        {" · "}Observed: {Number.isFinite(data.resources?.memory?.observed_bytes) ? `${(data.resources.memory.observed_bytes / 1073741824).toFixed(2)} GiB` : "Not reported"}</p>
      <ul aria-label="Execution resource waits">{["llm", "browser", "latex"].map((key) => <li key={key}>
        {key}: capacity {data.resources?.[key]?.capacity ?? "Not reported"}, in use {data.resources?.[key]?.in_use ?? "Not reported"}, waiting {data.resources?.[key]?.waiting ?? "Not reported"}
      </li>)}</ul>
      {!readOnly && !terminal && <div className="tools">{["pause", "resume", "drain", "cancel"].map((value) =>
        <button key={value} type="button" className="act sm sec" disabled={controller.busy || !Number.isInteger(execution.revision)}
          onClick={async () => { await controller.command(execution, value); reload(); }}>{value[0].toUpperCase() + value.slice(1)} execution</button>)}</div>}
      <p className="mut">Pause stops new admission. Drain finishes active work before stopping. A mode change starts a new execution after drain; it does not change this execution.</p>
      <ul aria-label="Execution worker groups">{(data.groups || []).map((group, index) => <li key={group.id || index}>
        Group {safeText(group.id || index + 1)} · {safeText(group.state)} · Generation {safeText(group.generation ?? "Not reported")} {safeText(group.waiting_reason || group.note)}
      </li>)}</ul>
      <ul aria-label="Execution phase tasks">{(data.tasks || []).slice(0, 50).map((task, index) => <li key={task.id || index}>
        {safeText(task.stage || task.kind)} · {safeText(task.state)} · Worker {safeText(task.worker_id || "unassigned")} {safeText(task.waiting_reason || task.note)}
      </li>)}</ul>
      {(data.tasks || []).length > 50 && <p>Showing the first 50 task records.</p>}
    </>}
  </div>;
}

/** Capability-driven mode selection and durable supervisor observations, never Docker controls. */
export default function ExecutionControls({ controller, readOnly = false }) {
  const [selected, setSelected] = useState(null);
  const c = controller;
  const caps = c.capabilities.data;
  const locked = readOnly || c.busy || c.active || !!c.pending;
  return <section className="box" aria-label="Execution modes and progress">
    <h2>Execution mode</h2>
    {!readOnly && <div>
      <label>Mode <select aria-label="Execution mode" value={c.mode} disabled={locked} onChange={(event) => c.setMode(event.target.value)}>
        {MODES.map(([mode, label]) => <option key={mode} value={mode} disabled={!c.available(mode)}>{label}{!c.available(mode) ? " — unavailable" : ""}</option>)}
      </select></label>
      {c.mode !== "single" && <>
        <label> Backend <select aria-label="Worker backend" value={c.backend} disabled={locked} onChange={(event) => c.setBackend(event.target.value)}>
          {["container", "process"].map((backend) => <option key={backend} value={backend} disabled={!caps?.backends?.[backend]?.available}>{backend}</option>)}
        </select></label>
        <label> Replicas <select aria-label="Execution replicas" value={c.replicas} disabled={locked || c.mode === "multi-phase"}
          onChange={(event) => c.setReplicas(Number(event.target.value))}>{[1, 2].map((n) => <option key={n}>{n}</option>)}</select></label>
        <p>{safeText(caps?.backends?.[c.backend]?.detail)}</p>
        {caps?.modes?.[c.mode]?.validated === false && <p className="warn">Validation pending; enabled only for controlled testing.</p>}
      </>}
    </div>}
    <p className="mut">Single uses the existing queue runner. Additional modes are opt-in and require an enabled supervisor and available backend.</p>
    {!caps && <p className="warn">Supervisor capabilities unavailable. Single mode remains available.</p>}
    {caps?.reason && <p>{safeText(caps.reason)}</p>}
    {MODES.filter(([mode]) => mode !== "single" && !c.available(mode)).map(([mode, label]) =>
      <p key={mode} className="mut">{label}: {safeText(caps?.modes?.[mode]?.reason || "Not enabled by the supervisor.")}</p>)}
    {Object.entries(caps?.backends || {}).filter(([, value]) => !value.available).map(([backend, value]) =>
      <p key={backend} className="mut">{backend}: {safeText(value.detail || "Backend unavailable.")}</p>)}
    {caps?.limits && <p>Configured limits: <Capacity value={caps.limits} /> · Admission headroom: {Number.isFinite(caps.limits.headroom_bytes) ? `${(caps.limits.headroom_bytes / 1073741824).toFixed(2)} GiB` : "Not reported"}</p>}
    {c.pending && <p className="warn" role="status">An execution request is awaiting confirmation. Its ID is retained; identical retries reuse it.</p>}
    {c.pending && !readOnly && <button type="button" className="act sm sec" disabled={c.busy || !c.available(c.mode) || !c.backendAvailable}
      onClick={() => c.retryPending()}>Retry same execution request</button>}
    {c.active && <p className="warn">Drain the active execution before changing mode or backend.</p>}
    {c.note && <p role="status">{c.note}</p>}
    <FetchError error={c.executions.error} reload={c.executions.reload} />
    <ul aria-label="Managed executions">{(c.executions.data?.items || []).map((execution) => <li key={execution.id}>
      <button type="button" className="act sm sec" onClick={() => setSelected(execution.id)}>Inspect execution {execution.id}</button>{" "}
      {safeText(execution.mode)} · requested {safeText(execution.requested_state)} · observed {safeText(execution.state)} {safeText(execution.note)}
    </li>)}</ul>
    {selected && <ExecutionDetails key={selected} id={selected} controller={c} readOnly={readOnly} />}
  </section>;
}
