import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, vi } from "vitest";
import ExecutionControls, { useExecutionController } from "./ExecutionControls.jsx";
import RunForm from "./RunForm.jsx";
import { mockFetch } from "../test/mockFetch.js";

const PENDING_KEY = "jobagent.executions.pending.v1";
const CAPS = {
  default_mode: "single", available: true,
  modes: Object.fromEntries(["single", "multi-container", "multi-phase", "hybrid"].map((mode) => [mode, { implemented: true, validated: false, enabled: true }])),
  backends: { container: { available: true, detail: "Private container supervisor" }, process: { available: true, detail: "Private native process supervisor" } },
  limits: { llm: 2, browsers: 2, latex: 1, memory_bytes: 8589934592, headroom_bytes: 4294967296 },
};
const EXECUTION = { id: "1252b40d-663d-41c5-9f34-35efdf345ce1", mode: "hybrid", backend: "container", replicas: 2,
  state: "running", requested_state: "running", revision: 1, note: "Waiting for document capacity" };
const STATE = { actor: { active: false }, queued: 2, startable: 2, requests: [], paced: [] };
const calls = (fetch, path) => fetch.mock.calls.filter(([url, init]) => url === path && init?.method === "POST").map(([, init]) => JSON.parse(init.body));

function Harness({ readOnly = false, selectedCompany }) {
  const controller = useExecutionController({ readOnly });
  return <><ExecutionControls controller={controller} readOnly={readOnly} />
    {!readOnly && <RunForm executionController={controller} selectedCompany={selectedCompany} />}</>;
}

function setup(routes = {}, props = {}) {
  const fetch = mockFetch({
    "/api/executions/capabilities": CAPS, "/api/executions": { items: [] },
    "/api/queue/status": STATE, "/api/queue/start": { pid: 88, note: "legacy runner" }, ...routes,
  });
  const view = render(<Harness {...props} />);
  return { fetch, ...view };
}

async function choose(mode) {
  await waitFor(() => expect(within(screen.getByRole("combobox", { name: "Execution mode" })).getByRole("option", { name: mode, exact: true })).toBeEnabled());
  await userEvent.selectOptions(screen.getByRole("combobox", { name: "Execution mode" }), mode);
}

beforeEach(() => sessionStorage.clear());
afterEach(() => sessionStorage.clear());

test("Single remains the default and sends exactly the original start contract", async () => {
  const { fetch } = setup();
  expect(screen.getByRole("combobox", { name: "Execution mode" })).toHaveValue("single");
  await waitFor(() => expect(screen.getByRole("button", { name: "Start waiting queue", exact: true })).toBeEnabled());
  await userEvent.click(screen.getByRole("button", { name: "Start waiting queue", exact: true }));
  await screen.findByText(/Started the queue \(pid 88\)/);
  expect(calls(fetch, "/api/queue/start")).toEqual([{ through: "apply", limit: 5, browser_mode: "auto", no_ats: false, force: false }]);
  expect(calls(fetch, "/api/executions")).toHaveLength(0);
});

test("capability and backend failures disable opt-ins and expose their reasons", async () => {
  setup({ "/api/executions/capabilities": {
    ...CAPS, modes: { ...CAPS.modes, hybrid: { implemented: false, enabled: true, reason: "Hybrid not implemented" } },
    backends: { ...CAPS.backends, process: { available: false, detail: "Native display stack missing" } },
  } });
  expect(await screen.findByText("Hybrid: Hybrid not implemented")).toBeInTheDocument();
  expect(screen.getByRole("option", { name: "Hybrid — unavailable" })).toBeDisabled();
  expect(screen.getByText("process: Native display stack missing")).toBeInTheDocument();
  await choose("Multi-container");
  expect(screen.getByRole("option", { name: "process", exact: true })).toBeDisabled();
  expect(screen.getByText("Validation pending; enabled only for controlled testing.")).toBeInTheDocument();
});

test("an unavailable capability endpoint never disables the legacy Single runner", async () => {
  setup({ "/api/executions/capabilities": () => { throw new Error("offline"); } });
  await waitFor(() => expect(screen.getByRole("button", { name: "Start waiting queue", exact: true })).toBeEnabled());
  expect(screen.getByRole("option", { name: "Multi-phase — unavailable" })).toBeDisabled();
});

test("replica defaults and scoped native starts preserve processing options without legacy navigation", async () => {
  const { fetch } = setup({ "/api/executions": (init) => init.method === "POST" ? { __status: 202, body: { execution: EXECUTION } } : { items: [] } }, { selectedCompany: { id: 17, company: "Scoped Co" } });
  await choose("Multi-container");
  expect(screen.getByRole("combobox", { name: "Execution replicas" })).toHaveValue("2");
  await choose("Multi-phase");
  expect(screen.getByRole("combobox", { name: "Execution replicas" })).toHaveValue("1");
  expect(screen.getByRole("combobox", { name: "Execution replicas" })).toBeDisabled();
  await choose("Hybrid");
  expect(screen.getByRole("combobox", { name: "Execution replicas" })).toHaveValue("2");
  await userEvent.selectOptions(screen.getByRole("combobox", { name: "Worker backend" }), "process");
  await userEvent.selectOptions(screen.getByRole("combobox", { name: "Go as far as" }), "tailor");
  await userEvent.click(screen.getByRole("checkbox", { name: "Skip optional ATS scans" }));
  await userEvent.click(screen.getByRole("checkbox", { name: "Rebuild documents and refresh earlier stages" }));
  await userEvent.click(screen.getByRole("button", { name: "Start waiting queue for Scoped Co", exact: true }));
  await screen.findAllByText(/Execution request saved/);
  const [body] = calls(fetch, "/api/executions");
  expect(body).toMatchObject({ mode: "hybrid", backend: "process", replicas: 2, through: "tailor", limit: 5,
    scope: { company_ids: [17] }, options: { no_ats: true, force: true } });
  expect(body.request_id).toMatch(/^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/i);
  expect(calls(fetch, "/api/queue/start")).toHaveLength(0);
  expect(screen.queryByRole("button", { name: "Watch it in Jobs" })).toBeNull();
});

test.each(["transport", "server", "conflict"])("an ambiguous %s response retains its UUID through remount and manual retry", async (failure) => {
  let attempts = 0;
  const routes = { "/api/executions": (init) => {
    if (init.method !== "POST") return { items: [] };
    attempts++;
    if (attempts === 1) {
      if (failure === "transport") throw new Error("receipt lost");
      return { __status: failure === "conflict" ? 409 : 503, body: { error: "Supervisor response needs reconciliation" } };
    }
    return { __status: 202, body: { execution: EXECUTION } };
  } };
  const first = setup(routes);
  await choose("Hybrid");
  await userEvent.selectOptions(screen.getByRole("combobox", { name: "Go as far as" }), "scrape");
  await userEvent.click(screen.getByRole("checkbox", { name: "Skip optional ATS scans" }));
  await userEvent.click(screen.getByRole("button", { name: "Start waiting queue", exact: true }));
  await screen.findByText(/An execution request is awaiting confirmation/);
  const [submitted] = calls(first.fetch, "/api/executions");
  await waitFor(() => expect(screen.getByRole("button", { name: "Start waiting queue", exact: true })).toBeEnabled());
  first.unmount();
  const second = setup(routes);
  expect(screen.getByRole("combobox", { name: "Execution mode" })).toHaveValue("hybrid");
  await waitFor(() => expect(screen.getByRole("button", { name: "Retry same execution request", exact: true })).toBeEnabled());
  await userEvent.click(screen.getByRole("button", { name: "Retry same execution request", exact: true }));
  await screen.findAllByText(/Execution request saved/);
  expect(calls(second.fetch, "/api/executions")).toEqual([submitted]);
  expect(attempts).toBe(2);
  expect(sessionStorage.getItem(PENDING_KEY)).toBeNull();
});

test("a delayed lost receipt reconciles by request ID without posting a second execution", async () => {
  let rejectResponse;
  const pendingResponse = new Promise((_resolve, reject) => { rejectResponse = reject; });
  let submitted, visible = false;
  const { fetch } = setup({ "/api/executions": (init, path) => {
    if (init.method === "POST") { submitted = JSON.parse(init.body); return pendingResponse; }
    if (path.includes("request_id=") && visible) return { items: [{ ...EXECUTION, request_id: submitted.request_id }] };
    return { items: [] };
  } });
  await choose("Multi-container");
  await userEvent.click(screen.getByRole("button", { name: "Start waiting queue", exact: true }));
  expect(screen.getByRole("combobox", { name: "Execution mode" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Start waiting queue", exact: true })).toBeDisabled();
  await act(async () => rejectResponse(new Error("receipt lost")));
  await screen.findByText(/Request outcome is unknown/, { selector: "section p" });
  visible = true;
  await screen.findByText(/Existing execution found/, {}, { timeout: 6500 });
  expect(fetch.mock.calls.some(([path]) => path.includes("request_id=" + submitted.request_id))).toBe(true);
  expect(calls(fetch, "/api/executions")).toHaveLength(1);
  expect(sessionStorage.getItem(PENDING_KEY)).toBeNull();
}, 10000);

test("revision conflicts refresh details without retrying commands; drain is a separate explicit command", async () => {
  let revision = 1;
  const commands = [];
  const { fetch } = setup({
    "/api/executions": { items: [EXECUTION] },
    [`/api/executions/${EXECUTION.id}`]: () => ({ execution: { ...EXECUTION, revision }, groups: [{ id: "g1", state: "waiting", waiting_reason: "browser capacity" }],
      tasks: [{ id: "t1", kind: "documents", state: "waiting", worker_id: "w1", waiting_reason: "LaTeX capacity" }],
      resources: { workers: { requested: 6, admitted: 1 }, memory: { capacity_bytes: 8589934592, reserved_bytes: 4294967296 } } }),
    [`/api/executions/${EXECUTION.id}/commands`]: (init) => {
      const body = JSON.parse(init.body); commands.push(body);
      if (commands.length === 1) { revision = 2; return { __status: 409, body: { error: "Stale revision" } }; }
      revision = 3; return { execution: { ...EXECUTION, revision, requested_state: "draining" }, command: body };
    },
  });
  await userEvent.click(await screen.findByRole("button", { name: `Inspect execution ${EXECUTION.id}` }));
  expect(await screen.findByText(/Requested workers: 6/)).toHaveTextContent("Admitted workers: 1");
  expect(screen.getByText(/Observed: Not reported/)).toBeInTheDocument();
  expect(screen.getByText(/LaTeX capacity/)).toBeInTheDocument();
  expect(screen.getByRole("combobox", { name: "Execution mode" })).toBeDisabled();
  await userEvent.click(screen.getByRole("button", { name: "Pause execution", exact: true }));
  await screen.findByText(/Execution changed\. Stale revision/);
  await screen.findByText(/Revision 2/);
  expect(commands).toHaveLength(1);
  expect(commands[0]).toMatchObject({ command: "pause", expected_revision: 1 });
  await userEvent.click(screen.getByRole("button", { name: "Drain execution", exact: true }));
  await screen.findByText(/drain requested/);
  expect(commands).toHaveLength(2);
  expect(commands[1]).toMatchObject({ command: "drain", expected_revision: 2 });
  expect(commands[1].command_id).not.toBe(commands[0].command_id);
  expect(calls(fetch, "/api/executions")).toHaveLength(0);
});

test("read-only execution views expose observations but hide every mutation", async () => {
  const { fetch } = setup({ "/api/executions": { items: [EXECUTION] },
    [`/api/executions/${EXECUTION.id}`]: { execution: EXECUTION, groups: [], tasks: [], resources: {} },
  }, { readOnly: true });
  await userEvent.click(await screen.findByRole("button", { name: `Inspect execution ${EXECUTION.id}` }));
  expect(await screen.findByText(/Requested state:/)).toHaveTextContent("Observed state:");
  expect(screen.queryByRole("combobox", { name: "Execution mode" })).toBeNull();
  expect(screen.queryByRole("button", { name: /^(Pause|Resume|Drain|Cancel) execution$/ })).toBeNull();
  expect(fetch.mock.calls.filter(([, init]) => init?.method === "POST")).toHaveLength(0);
});

test.each(["Supervisor lease expired", "Another execution is active"])("definitive no-write rejection unlocks mode selection: %s", async (error) => {
  const { fetch } = setup({ "/api/executions": (init) => {
    if (init.method !== "POST") return { items: [] };
    const body = JSON.parse(init.body);
    return { __status: 409, body: { error, code: "execution_not_created", request_id: body.request_id } };
  } });
  await choose("Multi-container");
  await userEvent.click(screen.getByRole("button", { name: "Start waiting queue", exact: true }));
  await screen.findAllByText(error);
  const selector = screen.getByRole("combobox", { name: "Execution mode" });
  await waitFor(() => expect(selector).toBeEnabled());
  expect(sessionStorage.getItem(PENDING_KEY)).toBeNull();
  expect(screen.queryByText(/An execution request is awaiting confirmation/)).toBeNull();
  await userEvent.selectOptions(selector, "Single");
  expect(selector).toHaveValue("single");
  expect(calls(fetch, "/api/executions")).toHaveLength(1);
});


test("a no-write response for a different UUID remains ambiguous", async () => {
  setup({ "/api/executions": (init) => init.method === "POST"
    ? { __status: 409, body: { error: "Different request", code: "execution_not_created", request_id: EXECUTION.id } }
    : { items: [] } });
  await choose("Hybrid");
  await userEvent.click(screen.getByRole("button", { name: "Start waiting queue", exact: true }));
  await screen.findByText(/An execution request is awaiting confirmation/);
  expect(screen.getByRole("combobox", { name: "Execution mode" })).toBeDisabled();
  expect(sessionStorage.getItem(PENDING_KEY)).not.toBeNull();
});


test("an ambiguous committed request survives a retry's 401 and reconciles after authentication returns", async () => {
  let submitted, visible = false, attempts = 0;
  const { fetch } = setup({ "/api/executions": (init, path) => {
    if (init.method === "POST") {
      attempts++;
      if (attempts === 1) {
        submitted = JSON.parse(init.body); // the server committed this one row
        throw new Error("receipt lost after commit");
      }
      return { __status: 401, body: { error: "Session expired before retry lookup" } };
    }
    return path.includes("request_id=") && visible
      ? { items: [{ ...EXECUTION, request_id: submitted.request_id }] } : { items: [] };
  } });
  await choose("Hybrid");
  await userEvent.click(screen.getByRole("button", { name: "Start waiting queue", exact: true }));
  await screen.findByText(/An execution request is awaiting confirmation/);
  await waitFor(() => expect(screen.getByRole("button", { name: "Retry same execution request" })).toBeEnabled());
  await userEvent.click(screen.getByRole("button", { name: "Retry same execution request" }));
  await screen.findAllByText("Session expired before retry lookup");
  expect(JSON.parse(sessionStorage.getItem(PENDING_KEY)).request_id).toBe(submitted.request_id);
  expect(screen.getByRole("combobox", { name: "Execution mode" })).toBeDisabled();
  visible = true;
  await screen.findByText(/Existing execution found/, {}, { timeout: 6500 });
  expect(sessionStorage.getItem(PENDING_KEY)).toBeNull();
  expect(calls(fetch, "/api/executions")).toEqual([submitted, submitted]);
}, 10000);
