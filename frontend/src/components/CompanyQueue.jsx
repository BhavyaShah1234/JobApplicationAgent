import { useEffect, useRef, useState } from "react";
import { post } from "../api.js";
import { usePoll } from "../hooks.js";
import DataTable from "./DataTable.jsx";
import FetchError from "./FetchError.jsx";
import Chip from "./Chip.jsx";

// Company removal is global. The preview is informative; the server rechecks current work at dispatch.
export default function CompanyQueue({ readOnly, onOpenings, refresh, initialQuery = "" }) {
  const [q, setQ] = useState(initialQuery);
  const [offset, setOffset] = useState(0);
  const [preview, setPreview] = useState(null);
  const [busy, setBusy] = useState(false);
  const [previewBusy, setPreviewBusy] = useState(false);
  const previewRevision = useRef(0);
  const [note, setNote] = useState("");
  const params = new URLSearchParams({ offset: String(offset), limit: "25" });
  if (q.trim()) params.set("q", q.trim());
  const { data, error, reload } = usePoll("/api/queue/companies?" + params, 10000);
  useEffect(() => { setQ(initialQuery); }, [initialQuery]);
  useEffect(() => { setOffset(0); }, [q]);
  useEffect(() => { previewRevision.current++; setPreview(null); setPreviewBusy(false); }, [q, offset]);
  useEffect(() => () => { previewRevision.current++; }, []);
  useEffect(() => { reload(); }, [refresh, reload]);
  useEffect(() => { if (data && offset > 0 && offset >= data.total) setOffset(Math.max(0, Math.ceil(data.total / 25) - 1) * 25); }, [data, offset]);
  async function inspect(row) {
    if (busy || previewBusy) return;
    const revision = ++previewRevision.current;
    setPreviewBusy(true); setNote(""); setPreview(null);
    try {
      const r = await post("/api/queue/companies/preview", { ids: [row.id] });
      if (revision !== previewRevision.current) return;
      if (r.ok) setPreview({ ...r.body, ids: [row.id] });
      else setNote(r.body.error || "Could not preview company removal.");
    } catch { if (revision === previewRevision.current) setNote("Could not contact the dashboard. No company was removed."); }
    finally { if (revision === previewRevision.current) setPreviewBusy(false); }
  }
  async function change(action, ids, extra = {}) {
    if (busy) return;
    setBusy(true); setNote("");
    try {
      const r = await post("/api/queue/companies/" + action, { ids, ...extra });
      if (r.ok) {
        setPreview(null);
        setNote(action === "remove" ? `Removed ${r.body.removed ?? ids.length} company from processing globally. Existing application records are kept.` :
          action === "pause" ? (extra.paused ? "Company paused for new work. An active opening may finish." : "Company resumed for eligible queued work.") :
          "Company restored. Protected applications will not be retried automatically.");
        reload();
      }
      else setNote(r.body.error || "Could not change the company queue.");
    } catch { setNote("Could not contact the dashboard. Recheck the company queue before trying again."); }
    finally { setBusy(false); }
  }
  if (data?.migration_required) return <section aria-label="Company queue">
    <p className="warn" role="alert">Queue database needs an upgrade. Run <code>jobagent queue companies</code> with the current installation, then reload.</p>
    <button type="button" className="act sm sec" onClick={reload}>Reload companies</button>
  </section>;
  const rows = data?.items || [];
  const cols = ["Company", "Discovery", "Openings", "Active", "Review", "Note", ...(readOnly ? [] : ["Actions"])];
  const cells = (row) => [
    <button type="button" className="act sm sec" onClick={() => onOpenings(row)} aria-label={`Openings for ${row.company}`}>{row.company}</button>,
    <><Chip>{row.status}</Chip>{row.refresh_pending ? <span> · refresh pending</span> : null}{row.paused ? <span> · paused</span> : null}</>,
    row.opening_count ?? 0, row.active_count ?? 0, row.review_count ?? 0, row.note || "",
    ...(!readOnly ? [row.status === "removed" || row.suppressed ?
      <button type="button" className="act sm sec" disabled={busy || previewBusy} onClick={() => change("restore", [row.id])} aria-label={`Restore company ${row.company}`}>Restore</button> :
      <>
        <button type="button" className="act sm sec" disabled={busy || previewBusy} onClick={() => change("pause", [row.id], { paused: !row.paused })}
          aria-label={`${row.paused ? "Resume" : "Pause"} company ${row.company}`}>{row.paused ? "Resume" : "Pause"}</button>{" "}
        <button type="button" className="act sm danger" disabled={busy || previewBusy} onClick={() => inspect(row)} aria-label={`Remove company ${row.company} globally`}>Remove globally</button>
      </>] : []),
  ];
  return <section aria-label="Company queue">
    <p className="mut">One item per company. Discovery progress is separate from application progress. Removing a company affects all inputs.</p>
    <div className="tools"><input type="search" aria-label="Search companies" maxLength={200} placeholder="Search companies" value={q} onChange={(e) => setQ(e.target.value)} /></div>
    <FetchError error={error} reload={reload} />
    {preview && !readOnly && <div className="box confirm" role="alertdialog" aria-label="Confirm global company removal">
      <p>Remove {(preview.companies || []).map((x) => x.company).join(", ")} globally from processing?</p>
      <p>{preview.opening_count ?? 0} openings · {preview.pending_count ?? 0} pending · {preview.active_count ?? 0} active · {preview.protected_count ?? 0} protected records.</p>
      <p>The server rechecks current work when you confirm. Removal applies globally to all current company work, including work added since this preview. Stops new work immediately; an active phase may finish before cancellation takes effect. Application history is retained.</p>
      <button type="button" className="act danger" disabled={busy} onClick={() => change("remove", preview.ids)}>Confirm global removal</button>{" "}
      <button type="button" className="act sec" disabled={busy} onClick={() => setPreview(null)}>Cancel</button>
    </div>}
    {note && <p role="status">{note}</p>}
    {!data ? <p className="mut">Loading companies…</p> : <>
      <DataTable cols={cols} rows={rows} rowKey={(x) => x.id} render={cells} />
      <div className="tools" aria-label="Company pages">
        <button type="button" className="act sm sec" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 25))}>Previous companies</button>
        <span>{data.total ? offset + 1 : 0}–{offset + rows.length} of {data.total} companies</span>
        <button type="button" className="act sm sec" disabled={offset + rows.length >= data.total} onClick={() => setOffset(offset + 25)}>Next companies</button>
      </div>
    </>}
  </section>;
}
