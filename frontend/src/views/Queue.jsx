import { useEffect, useMemo, useState } from "react";
import { post } from "../api.js";
import { ago } from "../format.js";
import { usePoll } from "../hooks.js";
import Chip from "../components/Chip.jsx";
import DataTable from "../components/DataTable.jsx";
import FetchError from "../components/FetchError.jsx";
import RunForm from "../components/RunForm.jsx";
import CompanyQueue from "../components/CompanyQueue.jsx";
import ExecutionControls, { useExecutionController } from "../components/ExecutionControls.jsx";

// The statuses a posting can be deleted from: nobody is working on it and nothing was sent. The server enforces this too.
const DELETABLE = new Set(["queued", "needs_review", "skipped", "failed", "blocked"]);
const ORDER = ["queued", "needs_review", "running", "scraped", "applied", "already_applied", "skipped", "failed", "blocked", "closed"];
const canDelete = (x) => DELETABLE.has(x.status) && !x.has_application;
// Statuses that can be put back in the queue by hand: discovery's doubts, and attempts that did not finish. Never anything sent or closed.
const REQUEUE = { needs_review: "Queue", skipped: "Queue", failed: "Run again", blocked: "Run again", needs_attention: "Run again", scraped: "Run again", tailored: "Run again", unavailable: "Run again" };
const canRequeue = (x) => !!REQUEUE[x.status] && x.can_requeue === true; // the server's own rule
const safeLink = (u) => (/^https?:\/\//i.test(u || "") ? u : null);
// What a posting's controls are called: its company and title; the address stands in for what has not been read yet.
const nameOf = (x) => [x.company, x.title || x.url].filter(Boolean).join(" ") || `posting ${x.id}`;

function OpeningsQueue({ config = {}, company, onClearCompany, onCompany, refresh }) {
  const readOnly = !!config.read_only;
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("all");
  const [picked, setPicked] = useState(() => new Set());
  const [confirming, setConfirming] = useState(null);                 // ids waiting for "Delete" to be confirmed
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState({ text: "", ok: true });
  const [offset, setOffset] = useState(0);
  const params = new URLSearchParams({ offset: String(offset), limit: "25" });
  if (q.trim()) params.set("q", q.trim());
  if (company) params.set("company_id", String(company.id));
  if (status !== "all") params.set("status", status);
  const path = "/api/queue/openings?" + params;
  const { data: page, error, reload } = usePoll(path, 10000);
  const data = page?.items || [];
  useEffect(() => { setOffset(0); setPicked(new Set()); setConfirming(null); }, [q, status, company?.id]);
  useEffect(() => { reload(); }, [refresh, reload]);
  useEffect(() => { if (page && offset > 0 && offset >= page.total) setOffset(Math.max(0, Math.ceil(page.total / 25) - 1) * 25); }, [page, offset]);
  const ids = useMemo(() => new Set((data || []).map((x) => x.id)), [data]);
  useEffect(() => setPicked((p) => (p.size && [...p].some((i) => !ids.has(i)) ? new Set([...p].filter((i) => ids.has(i))) : p)), [ids]);

  const counts = data.reduce((m, x) => ({ ...m, [x.status]: (m[x.status] || 0) + 1 }), {});
  const statuses = [...ORDER.filter((s) => counts[s]), ...Object.keys(counts).filter((s) => !ORDER.includes(s))];
  const named = data.reduce((m, x) => m.set(nameOf(x), (m.get(nameOf(x)) || 0) + 1), new Map());
  const label = (x) => (named.get(nameOf(x)) > 1 ? `${nameOf(x)} (posting ${x.id})` : nameOf(x));
  const rows = data;
  const deletable = rows.filter(canDelete);
  const allPicked = deletable.length > 0 && deletable.every((x) => picked.has(x.id));

  const toggle = (id) => setPicked((p) => { const n = new Set(p); n.has(id) ? n.delete(id) : n.add(id); return n; });
  const toggleAll = () => setPicked((p) => { const n = new Set(p); deletable.forEach((x) => (allPicked ? n.delete(x.id) : n.add(x.id))); return n; });

  async function remove() {
    if (busy || !confirming?.length) return;
    setBusy(true);
    try {
      const r = await post("/api/queue/delete", { ids: confirming });
      if (r.ok) {
        const refused = r.body.refused || [];
        setNote({ text: `Deleted ${r.body.deleted} posting${r.body.deleted === 1 ? "" : "s"}.${refused.length ? ` Kept ${refused.length}: ${refused.map((x) => x.why).join("; ")}.` : ""}`, ok: refused.length === 0 });
        setPicked(new Set());
      } else {
        setNote({ text: r.body.error || "Could not delete.", ok: false });
      }
      setConfirming(null);
      reload();
    } catch {
      setNote({ text: "Could not contact the dashboard. Reload before retrying.", ok: false });
    } finally {
      setBusy(false);
    }
  }

  async function requeue(ids) {
    if (busy) return;
    setBusy(true);
    try {
      const r = await post("/api/queue/requeue", { ids });
      const refused = r.ok ? r.body.refused || [] : [];
      setNote(r.ok ? { text: `Queued ${r.body.queued} posting${r.body.queued === 1 ? "" : "s"}.${refused.length ? ` Not queued ${refused.length}: ${refused.map((x) => x.why).join("; ")}.` : ""}`, ok: !refused.length } : { text: r.body.error || "Could not queue.", ok: false });
      reload();
    } catch {
      setNote({ text: "Could not contact the dashboard. Reload before retrying.", ok: false });
    } finally {
      setBusy(false);
    }
  }

  if (page?.migration_required) return <div>
    <p className="warn" role="alert">Queue database needs an upgrade. Run <code>jobagent queue companies</code> with the current installation, then reload.</p>
    <button type="button" className="act sm sec" onClick={reload}>Reload openings</button>
  </div>;

  const cols = [...(readOnly ? [] : [<input key="all" type="checkbox" aria-label="Select all deletable postings shown" checked={allPicked} disabled={!deletable.length} onChange={toggleAll} />]),
    "Company", "Title", "Requisition", "Status", "Role", "Score", "Updated", "Single-mode claim", "Review", "Note", ...(readOnly ? [] : [""])];
  const cells = (x) => {
    const link = safeLink(x.url);
    return [
      ...(readOnly ? [] : [<input key="p" type="checkbox" aria-label={`Select ${label(x)}`} checked={picked.has(x.id)} disabled={!canDelete(x)}
        title={canDelete(x) ? "" : x.has_application ? "It has an application on record" : "Only waiting postings can be deleted"} onChange={() => toggle(x.id)} />]),
      x.company ? <button type="button" className="act sm sec" onClick={() => onCompany(x.company)} aria-label={`Company details for ${x.company}`}>{x.company}</button> : <span key="c" className="mut">not read yet</span>,
      link ? <a key="t" href={link} target="_blank" rel="noopener noreferrer">{x.title || x.url}</a> : x.title || x.url, x.req_id || "", <Chip key="s">{x.status}</Chip>, x.role_id || (x.source === "pasted" ? <span key="r" className="mut">added by you</span> : ""), x.match_score ?? "",
      ago(x.updated_at), x.claimed_by ? <span title="Current Single-mode queue claim; not a phase-worker progress report.">{x.claimed_by}</span> : "",
      x.has_application ? <a href="/review">Review records</a> : "", <span key="n" className="mut">{x.notes || ""}</span>,
      ...(readOnly ? [] : [<span key="a" className="tools">
        {canRequeue(x) && <button type="button" className="act sm sec" aria-label={`${REQUEUE[x.status]} ${label(x)}`} disabled={busy} onClick={() => requeue([x.id])}>{REQUEUE[x.status]}</button>}
        {canDelete(x) && <button type="button" className="act sm sec" aria-label={`Delete ${label(x)}`} onClick={() => setConfirming([x.id])}>Delete</button>}
      </span>]),
    ];
  };
  return (
    <div>
      <FetchError error={error} reload={reload} />
      {company && <p>Openings for <strong>{company.company}</strong> <button type="button" className="act sm sec" onClick={onClearCompany}>All companies</button></p>}
      <div className="tools">
        <input type="search" placeholder="Filter by company, title or status" maxLength={200} value={q} onChange={(e) => setQ(e.target.value)} />
        <button type="button" className={`act sm${status === "all" ? "" : " sec"}`} aria-pressed={status === "all"} onClick={() => setStatus("all")}>All statuses</button>
        {statuses.map((s) => (
          <button key={s} type="button" className={`act sm${status === s ? "" : " sec"}`} aria-pressed={status === s} onClick={() => setStatus(s)}>{s.replace(/_/g, " ")} ({counts[s]})</button>
        ))}
        <span className="mut">{rows.length} of {page?.total ?? 0} postings · status counts on this page</span>
      </div>
      {!readOnly && (
        <div className="tools">
          <button type="button" className="act sm danger" disabled={!picked.size || busy} onClick={() => setConfirming([...picked])}>Delete selected ({picked.size})</button>
          {picked.size > 0 && <button type="button" className="act sm sec" onClick={() => setPicked(new Set())}>Clear selection</button>}
        </div>
      )}
      {confirming && (
        <div className="box confirm" role="alertdialog" aria-label="Confirm delete">
          <p>Delete {confirming.length} posting{confirming.length === 1 ? "" : "s"} from the queue? Discovery will not add {confirming.length === 1 ? "it" : "them"} back. Postings that are running or have an application are always kept.</p>
          <button type="button" className="act danger" disabled={busy} onClick={remove}>{busy ? "Deleting…" : "Delete"}</button>{" "}
          <button type="button" className="act sec" disabled={busy} onClick={() => setConfirming(null)}>Cancel</button>
        </div>
      )}
      {note.text && <p className={note.ok ? "ok" : "bad"} role="status">{note.text}</p>}
      <DataTable cols={cols} rows={rows} rowKey={(x) => x.id} render={cells} />
      <div className="tools" aria-label="Opening pages">
        <button type="button" className="act sm sec" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 25))}>Previous openings</button>
        <span>{page ? `${page.total ? offset + 1 : 0}–${offset + rows.length} of ${page.total}` : "Loading openings…"}</span>
        <button type="button" className="act sm sec" disabled={!page || offset + rows.length >= page.total} onClick={() => setOffset(offset + 25)}>Next openings</button>
      </div>
    </div>
  );
}


export default function Queue({ config = {}, onOpenJobs }) {
  const [view, setView] = useState("openings");
  const [company, setCompany] = useState(null);
  const [companyQuery, setCompanyQuery] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [started, setStarted] = useState(false);
  const reload = () => setRefresh((n) => n + 1);
  const executionController = useExecutionController({ readOnly: !!config.read_only, onChanged: reload });
  return <div>
    <ExecutionControls controller={executionController} readOnly={!!config.read_only} />
    {config.read_only ? <p className="mut">Read-only view: manage the queue from a terminal.</p> : <details className="box" open>
      <summary><strong>Add to the queue / process it</strong></summary>
      <RunForm executionController={executionController} selectedCompany={company} onClearCompany={() => setCompany(null)} onChanged={reload} onStarted={() => { setStarted(true); reload(); }} />
      {started && <p className="ok">The runner was started in the background. <button type="button" className="act sm sec" onClick={() => onOpenJobs?.()}>Watch it in Jobs</button></p>}
    </details>}
    <div className="tools" aria-label="Queue level">
      <button type="button" className="act sm" aria-pressed={view === "companies"} onClick={() => setView("companies")}>Companies</button>
      <button type="button" className="act sm" aria-pressed={view === "openings"} onClick={() => setView("openings")}>Job openings</button>
    </div>
    {view === "companies" ? <CompanyQueue readOnly={!!config.read_only} refresh={refresh} initialQuery={companyQuery} onOpenings={(row) => { setCompany(row); setView("openings"); }} /> :
      <OpeningsQueue config={config} refresh={refresh} company={company} onCompany={(name) => { setCompanyQuery(name); setView("companies"); }} onClearCompany={() => setCompany(null)} />}
  </div>;
}
