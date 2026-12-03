import { usePoll } from "../hooks.js";
import { ago, parse, STATE_TEXT } from "../format.js";

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const STOPPED = ["blocked", "failed", "stalled"];
const OLD = " (may be out of date)";

// What needs the owner, first on the Overview. Every row is a real link to the page where it is handled, says in words why it is here
// (colour is never the only signal) and shows how long it has waited when the dashboard knows. Nothing here is invented: counts come from the
// overview and from the request, review and job lists the dashboard already reads. When one of those cannot be read the row says so;
// "Nothing needs you" is only claimed when everything it depends on has loaded.
export default function Attention({ overview: o, jobs, jobsError, stale = false, onGo }) {
  const requests = usePoll("/api/hitl", 6000);
  const review = usePoll("/api/review", 9000);
  const records = Array.isArray(requests.data) ? requests.data : null;
  const lists = Array.isArray(review.data) ? review.data : null;
  const jobList = Array.isArray(jobs) ? jobs : null;
  // A time is shown only when it parses and is not in the future: never an invented or negative wait.
  const since = (t) => { const d = parse(t); return d && d.getTime() <= Date.now() + 60000 ? ago(t) : ""; };
  const oldest = (items) => since((items || []).map((x) => parse(x.created)).filter(Boolean).sort((a, b) => a - b)[0]?.toISOString());
  const rows = [];

  // /api/hitl also carries browser actions (allow Chrome's connection): those are not questions you can type an answer to.
  const answerable = records ? records.filter((x) => !x.action_only) : null;
  const actions = records ? records.filter((x) => x.action_only) : [];
  const knownRequests = records ? records.length : null;
  const staleRequests = requests.error && records ? OLD : "";
  if (answerable && answerable.length > 0) {
    const age = oldest(answerable);
    rows.push({ key: "questions", tone: "needs", tag: "Needs you", to: "questions", cta: "Answer",
      text: `${plural(answerable.length, "question")} waiting for your answer`, detail: (age ? `Oldest asked ${age}` : "") + staleRequests });
  }
  if (actions.length > 0) {
    const age = oldest(actions);
    rows.push({ key: "actions", tone: "needs", tag: "Needs you", to: "questions", cta: "Open",
      text: `${plural(actions.length, "browser action")} waiting for you`, detail: (age ? `Asked ${age}` : "") + staleRequests });
  }
  if (o.questions > 0 && (knownRequests === null || knownRequests === 0))     // the list is unavailable or disagrees: say what is known, no more
    rows.push({ key: "requests", tone: "needs", tag: "Needs you", to: "questions", cta: "Open",
      text: `${plural(o.questions, "request")} waiting for you`, detail: knownRequests === null ? "Details are not available right now" : "" });
  if (o.waiting > 0) {
    const longest = Math.max(0, ...(lists || []).map((x) => Number(x.age_hours)).filter((h) => Number.isFinite(h) && h >= 0));
    rows.push({ key: "review", tone: "needs", tag: "Needs you", to: "review", cta: "Review",
      text: `${plural(o.waiting, "application")} waiting for your review`,
      detail: [o.ready > 0 ? `${o.ready} ready to send` : "", longest > 0 ? `longest wait ${longest} h` : "", review.error && lists ? OLD.trim() : ""].filter(Boolean).join(" · ") });
  }
  const stopped = (jobList || []).filter((j) => STOPPED.includes(j.state));
  stopped.slice(0, 3).forEach((j) => rows.push({ key: `job-${j.identity || j.job_dir || j.url || j.job}`, tone: "stopped", tag: "Stopped", to: "jobs", cta: "Open",
    text: `${j.title || "A job"}${j.company ? ` at ${j.company}` : ""} is ${STATE_TEXT[j.state] || j.state}`,
    detail: [j.stages?.find((s) => STOPPED.includes(s.status))?.label, j.updated ? since(j.updated) : ""].filter(Boolean).join(" · ") }));
  if (stopped.length > 3) rows.push({ key: "more", tone: "stopped", tag: "Stopped", to: "jobs", cta: "See all", text: `${stopped.length - 3} more stopped jobs`, detail: "" });
  // A list that has never loaded and cannot be read leaves part of the question unanswered: say so rather than imply all is well.
  if (requests.error && !records) rows.push({ key: "requests-unknown", tone: "info", tag: "Unknown", text: "Waiting requests could not be checked", detail: "The request list is not available right now." });
  if (review.error && !lists) rows.push({ key: "review-unknown", tone: "info", tag: "Unknown", text: "Waiting reviews could not be checked", detail: "The review list is not available right now." });
  if (jobsError) rows.push({ key: "jobs-unknown", tone: "info", tag: "Unknown",
    text: jobList ? "The job list may be out of date" : "Stopped jobs could not be checked", detail: jobList ? "" : "The job list is not available right now." });
  if (o.presence?.available === false && o.deferred > 0)
    rows.push({ key: "away", tone: "info", tag: "You are away", text: `${plural(o.deferred, "job")} waiting at the end of the queue`, detail: "Switch to Available before processing these jobs." });
  const running = o.jobs_active || 0;
  const checking = (!jobList && !jobsError) || (!records && !requests.error) || (!lists && !review.error);   // a list the all-clear depends on has not answered yet
  return (
    <section aria-labelledby="needs-you" aria-busy={checking && rows.length === 0}>
      <h2 id="needs-you">Needs you</h2>
      <p className="mut attention-note">Questions the agent stopped to ask, and forms filled to their review screen. Nothing is sent without your typed approval in a terminal.</p>
      {rows.length ? (
        <ul className="attention">
          {rows.map((r) => (
            <li key={r.key} className={`attn ${r.tone}`}>
              <span className="tag">{r.tag}</span>
              <span className="what"><b>{r.text}</b>{r.detail && <span className="mut"> {r.detail}</span>}</span>
              {r.to && <a className="go" href={"/" + r.to} aria-label={`${r.cta}: ${r.text}`} onClick={(event) => {
                if (onGo && event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey) { event.preventDefault(); onGo(r.to); }
              }}>{r.cta}</a>}
            </li>
          ))}
        </ul>
      ) : checking ? (
        <p className="attention-empty">Checking whether anything needs you…</p>
      ) : stale ? (
        <p className="attention-empty">Nothing needed you at the last update. Updates are unavailable right now.</p>
      ) : (
        <p className="attention-empty">Nothing needs you right now.{running > 0 ? ` The agent is working on ${plural(running, "job")}.` : " Nothing is running either."}</p>
      )}
    </section>
  );
}
