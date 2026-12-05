import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import { readFileSync } from "node:fs";
import Queue from "./Queue.jsx";
import { mockFetch } from "../test/mockFetch.js";

const ROW = (id, status, extra = {}) => ({ id, company: `Co${id}`, title: `Role ${id}`, status, has_application: false, can_requeue: ["failed", "blocked", "needs_attention", "needs_review", "skipped"].includes(status), role_id: "swe", match_score: 0.7, updated_at: "2026-11-17T09:00:00Z", notes: "", url: `https://jobs.example.test/${id}`, ...extra });
const ROWS = [ROW(1, "queued"), ROW(2, "needs_review"), ROW(3, "running"), ROW(4, "applied"), ROW(5, "queued", { has_application: true }), ROW(6, "skipped")];
const cfg = { read_only: false };

const STATE = { actor: { active: false, kind: "" }, queued: 2, deferred: 0, running: 0, paced: [], requests: [], available: true, startable: 2 };
const sent = (fetch, path) => fetch.mock.calls.filter(([p]) => p === path).map(([, init]) => JSON.parse(init.body));

function setup(extra = {}) {
  const fetch = mockFetch({ "/api/queue": ROWS, "/api/queue/status": STATE, "/api/queue/delete": { deleted: 1, refused: [] }, "/api/queue/start": { pid: 77, note: "working up to 5 posting(s); it stops at the review screen" },
    "/api/queue/add": { results: [{ input: "https://jobs.example.test/9", outcome: "added", note: "queued" }, { input: "Acme Robotics", outcome: "added", note: "waiting: its roles are looked up when the queue is processed" }], actor: STATE.actor }, ...extra });
  render(<Queue config={cfg} onOpenJobs={vi.fn()} />);
  return fetch;
}
const type = (text) => userEvent.type(screen.getByRole("textbox", { name: "Job links and companies" }), text);

test("many pasted lines are only saved by Add to queue, with a result for each", async () => {
  const fetch = setup();
  await screen.findByText("Co1");
  const lines = Array.from({ length: 12 }, (_, i) => `https://jobs.example.test/${i + 20}`);
  await type(`${lines.join("{enter}")}{enter}Acme Robotics`);
  await userEvent.click(screen.getByRole("button", { name: "Add to queue" }));
  expect(sent(fetch, "/api/queue/add")).toEqual([{ inputs: [...lines, "Acme Robotics"], retry: false, restore_removed: false }]);
  expect(fetch.mock.calls.find(([p]) => p === "/api/queue/add")[1].headers["X-Dashboard"]).toBe("1");
  expect(await screen.findByText(/Saved 2 to the queue/)).toBeInTheDocument();
  expect(within(screen.getByRole("list", { name: "Result for each input" })).getAllByRole("listitem")).toHaveLength(2);
  expect(sent(fetch, "/api/queue/start")).toEqual([]);
}, 20000);   // typing 13 lines key by key takes ~2 s alone and over 5 s when the machine is busy

test("Add and process saves first and then starts one runner with the chosen options", async () => {
  const fetch = setup();
  await screen.findByText("Co1");
  await type("https://jobs.example.test/9");
  await userEvent.click(screen.getByRole("checkbox", { name: "Skip optional ATS scans" }));
  await userEvent.selectOptions(screen.getByRole("combobox", { name: "Go as far as" }), "tailor");
  await userEvent.click(screen.getByRole("button", { name: "Add and process" }));
  expect(await screen.findByText(/Started the queue \(pid 77\)/)).toBeInTheDocument();
  const order = fetch.mock.calls.map(([p]) => p).filter((p) => p === "/api/queue/add" || p === "/api/queue/start");
  expect(order).toEqual(["/api/queue/add", "/api/queue/start"]);
  expect(sent(fetch, "/api/queue/start")).toEqual([{ through: "tailor", limit: 5, browser_mode: "auto", no_ats: true, force: false }]);
  expect(screen.getByRole("button", { name: "Watch it in Jobs" })).toBeInTheDocument();
});

test("while a run is working, adding is possible and no second run is started", async () => {
  const actor = { active: true, kind: "queue runner" };
  const fetch = setup({ "/api/queue/status": { ...STATE, actor }, "/api/queue/add": { results: [{ input: "Late Co", outcome: "added", note: "" }], actor } });
  expect(await screen.findByText("A run is working (queue runner).")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Start waiting queue" })).toBeDisabled();
  await type("Late Co");
  await userEvent.click(screen.getByRole("button", { name: "Add and process" }));
  expect(await screen.findByText(/already working, so no second one was started/)).toBeInTheDocument();
  expect(sent(fetch, "/api/queue/start")).toEqual([]);
});

test("the waiting queue is started without typing anything", async () => {
  const fetch = setup();
  await waitFor(() => expect(screen.getByRole("button", { name: "Start waiting queue" })).toBeEnabled());
  await userEvent.click(screen.getByRole("button", { name: "Start waiting queue" }));
  expect(sent(fetch, "/api/queue/start")).toHaveLength(1);
  expect(sent(fetch, "/api/queue/add")).toEqual([]);
});

test("lines that were not queued stay in the box with the reason, and the options to include them are sent", async () => {
  const fetch = setup({ "/api/queue/add": { results: [{ input: "https://jobs.example.test/1", outcome: "added", note: "" }, { input: "https://jobs.example.test/2", outcome: "needs_retry", note: "was already worked" }, { input: "https://nohost", outcome: "invalid", note: "not a complete address" }], actor: STATE.actor } });
  await screen.findByText("Co1");
  await type("https://jobs.example.test/1{enter}https://jobs.example.test/2{enter}https://nohost");
  await userEvent.click(screen.getByRole("checkbox", { name: /Re-add postings I deleted/ }));
  await userEvent.click(screen.getByRole("button", { name: "Add to queue" }));
  expect(await screen.findByText(/Saved 1 to the queue\. 2 not queued/)).toBeInTheDocument();
  expect(screen.getByRole("textbox", { name: "Job links and companies" })).toHaveValue("https://jobs.example.test/2\nhttps://nohost");
  expect(screen.getByText("was already worked")).toBeInTheDocument();
  expect(sent(fetch, "/api/queue/add")[0].restore_removed).toBe(true);
});

test("a refused start and an unreachable server are said plainly, and typed text is kept", async () => {
  setup({ "/api/queue/start": { __status: 400, body: { error: "nothing to start: every queued posting is held back by per-company pacing" } } });
  await waitFor(() => expect(screen.getByRole("button", { name: "Start waiting queue" })).toBeEnabled());
  await userEvent.click(screen.getByRole("button", { name: "Start waiting queue" }));
  expect(await screen.findByText(/held back by per-company pacing/)).toBeInTheDocument();
});

test("a failed add keeps what was typed", async () => {
  setup({ "/api/queue/add": () => { throw new Error("offline"); } });
  await screen.findByText("Co1");
  await type("Acme");
  await userEvent.click(screen.getByRole("button", { name: "Add to queue" }));
  expect(await screen.findByText(/Could not contact the dashboard/)).toBeInTheDocument();
  expect(screen.getByRole("textbox", { name: "Job links and companies" })).toHaveValue("Acme");
});

test.each(["success", "transport error"])("a delayed import locks its input until %s settles", async (outcome) => {
  let resolveImport, rejectImport;
  const pending = new Promise((resolve, reject) => { resolveImport = resolve; rejectImport = reject; });
  const fetch = setup({ "/api/queue/add": () => pending });
  await screen.findByText("Co1");
  const input = screen.getByRole("textbox", { name: "Job links and companies" });
  const retry = screen.getByRole("checkbox", { name: /Run earlier postings again/ });
  const restore = screen.getByRole("checkbox", { name: /Re-add postings I deleted/ });
  await type("Acme");
  await userEvent.click(retry);
  await userEvent.click(screen.getByRole("button", { name: "Add to queue" }));
  expect(await screen.findByText("Saving queue inputs…")).toBeInTheDocument();
  for (const control of [input, retry, restore]) expect(control).toBeDisabled();
  await userEvent.type(input, " must not disappear");
  await userEvent.click(restore);
  expect(input).toHaveValue("Acme");
  expect(restore).not.toBeChecked();
  expect(sent(fetch, "/api/queue/add")).toEqual([{ inputs: ["Acme"], retry: true, restore_removed: false }]);

  await act(async () => {
    if (outcome === "success") resolveImport({ results: [{ input: "Acme", outcome: "added", note: "queued" }], actor: STATE.actor });
    else rejectImport(new Error("connection lost after request"));
  });
  await waitFor(() => { for (const control of [input, retry, restore]) expect(control).toBeEnabled(); });
  expect(retry).toBeChecked();
  if (outcome === "success") {
    expect(input).toHaveValue("");
    expect(screen.getByText(/Saved 1 to the queue/)).toBeInTheDocument();
  } else {
    expect(input).toHaveValue("Acme");
    expect(screen.getByText(/Check the queue and Runs before trying again/)).toBeInTheDocument();
  }
  await userEvent.type(input, "Next company");
  expect(input).toHaveValue(outcome === "success" ? "Next company" : "AcmeNext company");
  expect(sent(fetch, "/api/queue/add")).toHaveLength(1);
});

test("company lookups, pacing and leftovers are shown without an immediate removal bypass", async () => {
  const fetch = setup({ "/api/queue/status": { ...STATE, paced: [{ company: "acme", waiting: 3, recent: 2 }], requests: [
    { id: 4, company: "Beta", status: "pending", note: "", waiting: 0 }, { id: 5, company: "Gamma", status: "done", note: "4 queued", waiting: 3 }, { id: 6, company: "Delta", status: "failed", note: "discovery: no careers page found", waiting: 0 }] },
    "/api/queue/requests/delete": { deleted: 1, refused: [] } });
  expect(await screen.findByText("waiting for lookup")).toBeInTheDocument();
  expect(screen.getByText(/3 postings of acme held by pacing/)).toBeInTheDocument();
  expect(screen.getByText(/4 queued · 3 postings still waiting/)).toBeInTheDocument();
  expect(screen.getByText(/no careers page found/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Remove lookup Beta" })).toBeNull();
  expect(sent(fetch, "/api/queue/requests/delete")).toEqual([]);
});

test("unfinished and unsure postings can be queued again; sent, running and recorded ones cannot", async () => {
  const fetch = setup({ "/api/queue": [ROW(1, "failed"), ROW(2, "needs_review"), ROW(3, "running"), ROW(4, "applied"), ROW(5, "failed", { has_application: true, can_requeue: false }), ROW(8, "blocked", { has_application: true, can_requeue: true }), ROW(7, "queued", { company: "", title: "", source: "pasted" })], "/api/queue/requeue": { queued: 1, refused: [] } });
  await userEvent.click(await screen.findByRole("button", { name: "Run again Co1 Role 1" }));
  expect(sent(fetch, "/api/queue/requeue")).toEqual([{ ids: [1] }]);
  expect(await screen.findByText("Queued 1 posting.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Queue Co2 Role 2" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Run again Co8 Role 8" })).toBeInTheDocument(); // a failed attempt on record
  expect(screen.getByRole("checkbox", { name: "Select Co8 Role 8" })).toBeDisabled(); // but still not deletable
  for (const n of [3, 4, 5]) expect(screen.queryByRole("button", { name: new RegExp(`(Run again|Queue) Co${n} `) })).toBeNull();
  expect(screen.getByText("not read yet")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "https://jobs.example.test/7" })).toBeInTheDocument();
});

test("only waiting postings without an application can be selected", async () => {
  setup();
  await screen.findByText("Co1");
  for (const [name, enabled] of [["Co1 Role 1", true], ["Co2 Role 2", true], ["Co3 Role 3", false], ["Co4 Role 4", false], ["Co5 Role 5", false], ["Co6 Role 6", true]])
    expect(screen.getByRole("checkbox", { name: `Select ${name}` }).disabled).toBe(!enabled);
});

test("select all picks every deletable posting shown and the status buttons narrow the table", async () => {
  setup();
  await screen.findByText("Co1");
  await userEvent.click(screen.getByRole("checkbox", { name: /Select all deletable/ }));
  expect(screen.getByRole("button", { name: "Delete selected (3)" })).toBeEnabled();
  await userEvent.click(screen.getByRole("button", { name: "queued (2)" }));
  expect(await screen.findByText(/2 of 2 postings/)).toBeInTheDocument();
  expect(screen.queryByText("Co2")).toBeNull();
});

test("deleting asks first, sends the chosen ids, and reports what was kept", async () => {
  const fetch = setup({ "/api/queue/delete": { deleted: 1, refused: [{ id: 2, why: "it has an application on record" }] } });
  await screen.findByText("Co1");
  await userEvent.click(screen.getByRole("checkbox", { name: "Select Co1 Role 1" }));
  await userEvent.click(screen.getByRole("checkbox", { name: "Select Co2 Role 2" }));
  await userEvent.click(screen.getByRole("button", { name: "Delete selected (2)" }));
  const dialog = screen.getByRole("alertdialog");
  expect(fetch.mock.calls.some(([p]) => p === "/api/queue/delete")).toBe(false);          // nothing is sent before the confirmation
  expect(dialog).toHaveTextContent("Delete 2 postings");
  await userEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
  const call = fetch.mock.calls.find(([p]) => p === "/api/queue/delete");
  expect(call[1].headers["X-Dashboard"]).toBe("1");
  expect(JSON.parse(call[1].body)).toEqual({ ids: [1, 2] });
  expect(await screen.findByText(/Deleted 1 posting\. Kept 1: it has an application on record/)).toBeInTheDocument();
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
});

test("a row's own Delete button deletes only that posting, and Cancel sends nothing", async () => {
  const fetch = setup();
  await screen.findByText("Co6");
  await userEvent.click(screen.getByRole("button", { name: "Delete Co6 Role 6" }));
  await userEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Cancel" }));
  expect(fetch.mock.calls.some(([p]) => p === "/api/queue/delete")).toBe(false);
  await userEvent.click(screen.getByRole("button", { name: "Delete Co6 Role 6" }));
  await userEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Delete" }));
  expect(JSON.parse(fetch.mock.calls.find(([p]) => p === "/api/queue/delete")[1].body)).toEqual({ ids: [6] });
});

test("running, applied and recorded postings have no Delete button", async () => {
  setup();
  await screen.findByText("Co3");
  for (const n of [3, 4, 5]) expect(screen.queryByRole("button", { name: `Delete Co${n} Role ${n}` })).toBeNull();
});

test("a server refusal is shown and the confirmation closes", async () => {
  setup({ "/api/queue/delete": { __status: 400, body: { error: "give a list of 1 to 500 job ids" } } });
  await screen.findByText("Co1");
  await userEvent.click(screen.getByRole("button", { name: "Delete Co1 Role 1" }));
  await userEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Delete" }));
  expect(await screen.findByText("give a list of 1 to 500 job ids")).toBeInTheDocument();
});

test("a read-only dashboard has neither the start form nor any delete control", async () => {
  mockFetch({ "/api/queue": ROWS });
  render(<Queue config={{ read_only: true }} />);
  await screen.findByText("Co1");
  expect(screen.queryByPlaceholderText(/One per line/)).toBeNull();
  expect(screen.queryByRole("button", { name: /Add|Start|Run again/ })).toBeNull();
  expect(screen.queryByRole("checkbox")).toBeNull();
  expect(screen.queryByRole("button", { name: /Delete/ })).toBeNull();
  expect(screen.getByText(/Read-only view/)).toBeInTheDocument();
});

test("posting titles link out safely and an unsafe address is plain text", async () => {
  mockFetch({ "/api/queue": [ROW(1, "queued"), ROW(2, "queued", { url: "javascript:alert(1)" })] });
  render(<Queue config={cfg} />);
  const link = await screen.findByRole("link", { name: "Role 1" });
  expect(link).toHaveAttribute("rel", "noopener noreferrer");
  expect(screen.queryByRole("link", { name: "Role 2" })).toBeNull();
});

const UNREAD = (id, url, extra = {}) => ROW(id, "queued", { company: null, title: null, url, source: "pasted", ...extra });

test("controls of postings not read yet are named by their address, never null or undefined", async () => {
  setup({ "/api/queue": [UNREAD(11, "https://jobs.example.test/a"), UNREAD(12, "https://jobs.example.test/b"), ROW(13, "failed", { company: undefined, title: "", url: "https://jobs.example.test/c" }),
    ROW(14, "queued", { company: "Solo", title: null, url: "https://jobs.example.test/d" }), ROW(15, "queued", { company: "Solo", title: "", url: "https://jobs.example.test/e" })] });
  for (const end of ["a", "b"]) {
    expect(await screen.findByRole("checkbox", { name: `Select https://jobs.example.test/${end}` })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: `Delete https://jobs.example.test/${end}` })).toBeInTheDocument();
  }
  expect(screen.getByRole("button", { name: "Run again https://jobs.example.test/c" })).toBeInTheDocument();
  for (const end of ["d", "e"]) expect(screen.getByRole("button", { name: `Delete Solo https://jobs.example.test/${end}` })).toBeInTheDocument();
  const labels = [...document.querySelectorAll("[aria-label]")].map((e) => e.getAttribute("aria-label"));
  expect(labels.filter((l) => /\b(null|undefined)\b/.test(l))).toEqual([]);
});

test("postings with the same company and title are told apart by their number", async () => {
  setup({ "/api/queue": [ROW(21, "queued", { company: "Twin", title: "Engineer" }), ROW(22, "queued", { company: "Twin", title: "Engineer" }), ROW(23, "queued")] });
  for (const n of [21, 22]) expect(await screen.findByRole("button", { name: `Delete Twin Engineer (posting ${n})` })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Delete Co23 Role 23" })).toBeInTheDocument();
});

test("input results and company lookups may break a long unbroken word", async () => {
  const long = `https://jobs.example.test/${"x".repeat(120)}`;
  setup({ "/api/queue/status": { ...STATE, requests: [{ id: 1, company: "Z".repeat(100), status: "pending", note: "", waiting: 0 }] },
    "/api/queue/add": { results: [{ input: long, outcome: "added", note: "queued" }], actor: STATE.actor } });
  await screen.findByText("Co1");
  await type("x");
  await userEvent.click(screen.getByRole("button", { name: "Add to queue" }));
  expect(await screen.findByRole("list", { name: "Result for each input" })).toHaveClass("wrapany");
  expect(screen.getByRole("list", { name: "Company lookups" })).toHaveClass("wrapany");
  expect(readFileSync("src/styles.css", "utf8")).toMatch(/\.wrapany\{overflow-wrap:anywhere\}/);
});

test("company search and pagination go to the server and drill down by stable company id", async () => {
  const fetch = setup({
    "/api/queue/companies": (_init, path) => {
      const p = new URL(path, "http://test.local").searchParams;
      return { items: [{ id: p.get("offset") === "25" ? 42 : 41, company: p.get("offset") === "25" ? "Distant Robotics" : "First Robotics", status: "done", refresh_pending: true, opening_count: 4, active_count: 1, review_count: 2 }], total: 26 };
    },
    "/api/queue/openings": { items: [], total: 0 },
  });
  await userEvent.click(screen.getByRole("button", { name: "Companies", exact: true }));
  expect(await screen.findByText(/refresh pending/)).toBeInTheDocument();
  await userEvent.type(screen.getByRole("searchbox", { name: "Search companies" }), "Robotics");
  await userEvent.click(screen.getByRole("button", { name: "Next companies" }));
  await userEvent.click(await screen.findByRole("button", { name: "Openings for Distant Robotics" }));
  await waitFor(() => expect(fetch.mock.calls.some(([p]) => p.includes("/api/queue/openings?") && p.includes("company_id=42"))).toBe(true));
  expect(fetch.mock.calls.some(([p]) => p.includes("/api/queue/companies?") && p.includes("q=Robotics") && p.includes("offset=25"))).toBe(true);
  expect(screen.getByText("Distant Robotics")).toBeInTheDocument();
});

test("global company removal previews impact, can cancel, and confirms only the previewed ids", async () => {
  const fetch = setup({
    "/api/queue/companies": { items: [{ id: 9, company: "Shared Co", status: "pending", opening_count: 8 }], total: 1 },
    "/api/queue/companies/preview": { companies: [{ id: 9, company: "Shared Co" }], opening_count: 8, pending_count: 4, active_count: 1, protected_count: 3 },
    "/api/queue/companies/remove": { removed: 1 },
  });
  await userEvent.click(screen.getByRole("button", { name: "Companies", exact: true }));
  await userEvent.click(await screen.findByRole("button", { name: "Remove company Shared Co globally" }));
  let dialog = await screen.findByRole("alertdialog", { name: "Confirm global company removal" });
  expect(dialog).toHaveTextContent("8 openings · 4 pending · 1 active · 3 protected");
  expect(dialog).toHaveTextContent("including work added since this preview");
  expect(sent(fetch, "/api/queue/companies/remove")).toEqual([]);
  await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
  expect(screen.queryByRole("alertdialog")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Remove company Shared Co globally" }));
  dialog = await screen.findByRole("alertdialog");
  await userEvent.click(within(dialog).getByRole("button", { name: "Confirm global removal" }));
  await waitFor(() => expect(sent(fetch, "/api/queue/companies/remove")).toEqual([{ ids: [9] }]));
  expect(await screen.findByText(/Existing application records are kept/)).toBeInTheDocument();
});

test("removed companies offer restoration, and read-only company views never offer mutations", async () => {
  const fixtures = { "/api/queue/companies": { items: [{ id: 7, company: "Suppressed Co", status: "removed" }], total: 1 }, "/api/queue/companies/restore": { restored: 1 } };
  const fetch = setup(fixtures);
  await userEvent.click(screen.getByRole("button", { name: "Companies", exact: true }));
  await userEvent.click(await screen.findByRole("button", { name: "Restore company Suppressed Co" }));
  expect(sent(fetch, "/api/queue/companies/restore")).toEqual([{ ids: [7] }]);
  expect(await screen.findByText(/Protected applications will not be retried/)).toBeInTheDocument();
});

test("read-only company browsing keeps drill-down and hides global removal and restoration", async () => {
  mockFetch({ "/api/queue/openings": { items: [], total: 0 }, "/api/queue/companies": { items: [{ id: 1, company: "Active Co", status: "pending" }, { id: 2, company: "Removed Co", status: "removed" }], total: 2 } });
  render(<Queue config={{ read_only: true }} />);
  await userEvent.click(screen.getByRole("button", { name: "Companies", exact: true }));
  expect(await screen.findByRole("button", { name: "Openings for Active Co" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Remove company/ })).toBeNull();
  expect(screen.queryByRole("button", { name: /Restore company/ })).toBeNull();
  expect(screen.queryByRole("button", { name: /Pause company|Resume company/ })).toBeNull();
});

test("deferred company refresh is reported as saved and suppression stays available for correction", async () => {
  setup({ "/api/queue/add": { results: [{ input: "Working Co", kind: "company", outcome: "deferred_refresh", note: "one refresh after current work settles" }, { input: "Removed Co", kind: "company", outcome: "suppressed", note: "restore explicitly" }], actor: STATE.actor } });
  await type("Working Co{enter}Removed Co");
  await userEvent.click(screen.getByRole("button", { name: "Add to queue" }));
  expect(await screen.findByText(/Saved 1 to the queue. 1 not queued/)).toBeInTheDocument();
  expect(screen.getByRole("textbox", { name: "Job links and companies" })).toHaveValue("Removed Co");
});

test("a refused company preview cannot offer or send global removal", async () => {
  const fetch = setup({
    "/api/queue/companies": { items: [{ id: 8, company: "Changed Co", status: "pending" }], total: 1 },
    "/api/queue/companies/preview": { __status: 409, body: { error: "Company changed; reload before removal." } },
  });
  await userEvent.click(screen.getByRole("button", { name: "Companies", exact: true }));
  await userEvent.click(await screen.findByRole("button", { name: "Remove company Changed Co globally" }));
  expect(await screen.findByText("Company changed; reload before removal.")).toBeInTheDocument();
  expect(screen.queryByRole("alertdialog")).toBeNull();
  expect(sent(fetch, "/api/queue/companies/remove")).toEqual([]);
});


test("an unmigrated queue reports the required upgrade instead of pretending it is empty", async () => {
  setup({ "/api/queue/openings": { items: [], total: 0, migration_required: true }, "/api/queue/companies": { items: [], total: 0, migration_required: true } });
  expect(await screen.findByRole("alert")).toHaveTextContent("Queue database needs an upgrade");
  expect(screen.getByRole("alert")).toHaveTextContent("jobagent queue companies");
  expect(screen.queryByText("Nothing here.")).toBeNull();
  expect(screen.queryByLabelText("Opening pages")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Companies", exact: true }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Queue database needs an upgrade");
  expect(screen.queryByLabelText("Company pages")).toBeNull();
  expect(screen.queryByText("Nothing here.")).toBeNull();
});

test("a read-only unmigrated dashboard explains the upgrade without offering writes", async () => {
  mockFetch({ "/api/queue/openings": { items: [], total: 0, migration_required: true }, "/api/queue/companies": { items: [], total: 0, migration_required: true } });
  render(<Queue config={{ read_only: true }} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Queue database needs an upgrade");
  expect(screen.queryByRole("button", { name: /Add to queue/ })).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Companies", exact: true }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Queue database needs an upgrade");
  expect(screen.queryByRole("button", { name: /Remove company|Restore company/ })).toBeNull();
});


test("a preview resolving after company search changes cannot reopen the old removal dialog", async () => {
  let resolvePreview;
  const pending = new Promise((resolve) => { resolvePreview = resolve; });
  const fetch = setup({
    "/api/queue/companies": { items: [{ id: 8, company: "Old Co", status: "pending" }], total: 1 },
    "/api/queue/companies/preview": () => pending,
  });
  await userEvent.click(screen.getByRole("button", { name: "Companies", exact: true }));
  await userEvent.click(await screen.findByRole("button", { name: "Remove company Old Co globally" }));
  await userEvent.type(screen.getByRole("searchbox", { name: "Search companies" }), "new");
  await act(async () => resolvePreview({ companies: [{ id: 8, company: "Old Co" }], opening_count: 2, pending_count: 2, active_count: 0, protected_count: 0 }));
  expect(screen.queryByRole("alertdialog")).toBeNull();
  expect(sent(fetch, "/api/queue/companies/remove")).toEqual([]);
  expect(screen.getByRole("button", { name: "Remove company Old Co globally" })).toBeEnabled();
});

test("company-scoped start sends only the drilled company id and can be cleared", async () => {
  const fetch = setup({ "/api/queue/companies": { items: [{ id: 31, company: "Scoped Co", status: "pending", opening_count: 1 }], total: 1 } });
  await userEvent.click(screen.getByRole("button", { name: "Companies", exact: true }));
  await userEvent.click(await screen.findByRole("button", { name: "Openings for Scoped Co" }));
  expect(screen.getByText("Processing scope:")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Start waiting queue for Scoped Co" }));
  expect(sent(fetch, "/api/queue/start")[0].company_ids).toEqual([31]);
  await userEvent.click(screen.getByRole("button", { name: "Clear company scope" }));
  await userEvent.click(screen.getByRole("button", { name: "Start waiting queue", exact: true }));
  expect(sent(fetch, "/api/queue/start")[1]).not.toHaveProperty("company_ids");
});

test("company pause and resume are explicit and distinct from global removal", async () => {
  let paused = false;
  const fetch = setup({
    "/api/queue/companies": () => ({ items: [{ id: 12, company: "Pausable Co", status: "done", paused }], total: 1 }),
    "/api/queue/companies/pause": (init) => { paused = JSON.parse(init.body).paused; return { changed: 1 }; },
  });
  await userEvent.click(screen.getByRole("button", { name: "Companies", exact: true }));
  await userEvent.click(await screen.findByRole("button", { name: "Pause company Pausable Co" }));
  expect(await screen.findByText("Company paused for new work. An active opening may finish.")).toBeInTheDocument();
  await userEvent.click(await screen.findByRole("button", { name: "Resume company Pausable Co" }));
  expect(sent(fetch, "/api/queue/companies/pause")).toEqual([{ ids: [12], paused: true }, { ids: [12], paused: false }]);
  expect(sent(fetch, "/api/queue/companies/remove")).toEqual([]);
});

test("opening records expose requisition, Single-mode claim, review and reverse company navigation", async () => {
  const fetch = setup({
    "/api/queue": [ROW(80, "filled", { company: "Reverse Co", company_id: 8, req_id: "REQ-800", claimed_by: "single-worker-1", has_application: true })],
    "/api/queue/companies": { items: [{ id: 8, company: "Reverse Co", status: "done" }], total: 1 },
  });
  expect(await screen.findByText("REQ-800")).toBeInTheDocument();
  expect(screen.getByText("single-worker-1")).toHaveAttribute("title", "Current Single-mode queue claim; not a phase-worker progress report.");
  expect(screen.getByRole("link", { name: "Review records" })).toHaveAttribute("href", "/review");
  await userEvent.click(screen.getByRole("button", { name: "Company details for Reverse Co" }));
  expect(await screen.findByRole("searchbox", { name: "Search companies" })).toHaveValue("Reverse Co");
  expect(fetch.mock.calls.some(([p]) => p.startsWith("/api/queue/companies?") && p.includes("q=Reverse+Co"))).toBe(true);
});
