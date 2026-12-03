import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { vi } from "vitest";
import HITLNotifications from "./HITLNotifications.jsx";
import { ALERTS_ENABLED } from "../hitlAlerts.js";
import { mockFetch } from "../test/mockFetch.js";
let Notice;
beforeEach(() => {
  localStorage.clear(); Notice = vi.fn(function () { this.close = vi.fn(); }); Notice.permission = "default";
  Notice.requestPermission = vi.fn(async () => { Notice.permission = "granted"; return "granted"; });
  vi.stubGlobal("Notification", Notice);
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });
const question = { id: "test1234", created: "now", prompt: "private" };
test("permission needs an Enable gesture; only clicking an alert focuses Questions", async () => {
  const fetch = mockFetch({ "/api/hitl": [question], "/api/presence": { available: true } });
  const onOpen = vi.fn(); vi.spyOn(window, "focus").mockImplementation(() => {});
  render(<HITLNotifications onOpen={onOpen} />);
  expect(Notice.requestPermission).not.toHaveBeenCalled(); expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Enable HITL alerts" }));
  await waitFor(() => expect(Notice).toHaveBeenCalledTimes(1));
  expect(Notice.requestPermission).toHaveBeenCalledTimes(1); expect(onOpen).not.toHaveBeenCalled();
  Notice.mock.instances[0].onclick(); expect(onOpen).toHaveBeenCalledTimes(1); expect(window.focus).toHaveBeenCalledTimes(1);
});
test("a hidden dashboard still polls, deduplicates, and closes resolved alerts", async () => {
  vi.useFakeTimers(); Notice.permission = "granted"; localStorage.setItem(ALERTS_ENABLED, "true");
  vi.spyOn(document, "hidden", "get").mockReturnValue(true);
  let rows = []; mockFetch({ "/api/hitl": () => rows, "/api/presence": { available: true } });
  render(<HITLNotifications onOpen={vi.fn()} />); await act(async () => {}); expect(Notice).not.toHaveBeenCalled();
  rows = [question]; await act(async () => { vi.advanceTimersByTime(5000); }); expect(Notice).toHaveBeenCalledTimes(1);
  await act(async () => { vi.advanceTimersByTime(5000); }); expect(Notice).toHaveBeenCalledTimes(1);
  rows = []; await act(async () => { vi.advanceTimersByTime(5000); }); expect(Notice.mock.instances[0].close).toHaveBeenCalled();
});
test("permission denial does not start an alert watcher", async () => {
  Notice.permission = "denied"; Notice.requestPermission.mockResolvedValue("denied");
  const fetch = mockFetch({ "/api/hitl": [question], "/api/presence": { available: true } });
  render(<HITLNotifications onOpen={vi.fn()} />); fireEvent.click(screen.getByRole("button", { name: "Enable HITL alerts" }));
  expect(await screen.findByRole("status")).toHaveTextContent("Allow notifications");
  expect(Notice).not.toHaveBeenCalled(); expect(fetch).not.toHaveBeenCalled();
});
test("authentication failure cannot produce alerts and is forwarded to the App", async () => {
  Notice.permission = "granted"; localStorage.setItem(ALERTS_ENABLED, "true");
  mockFetch({ "/api/hitl": [question], "/api/presence": { __status: 401 } });
  const out = vi.fn(); window.addEventListener("signed-out", out);
  const { unmount } = render(<HITLNotifications onOpen={vi.fn()} />);
  await waitFor(() => expect(out).toHaveBeenCalledTimes(1)); expect(Notice).not.toHaveBeenCalled();
  unmount(); window.removeEventListener("signed-out", out);
});
test("disabling alerts in another tab disables this watcher", async () => {
  Notice.permission = "granted"; localStorage.setItem(ALERTS_ENABLED, "true");
  mockFetch({ "/api/hitl": [], "/api/presence": { available: true } }); render(<HITLNotifications onOpen={vi.fn()} />);
  expect(screen.getByRole("button", { name: "Disable HITL alerts" })).toBeInTheDocument();
  fireEvent(window, new StorageEvent("storage", { key: ALERTS_ENABLED, newValue: "false" }));
  expect(await screen.findByRole("button", { name: "Enable HITL alerts" })).toBeInTheDocument();
});
test("a notification-constructor failure shows an accurate message, stops polling, and recovers after disable and enable", async () => {
  vi.useFakeTimers(); Notice.permission = "granted"; localStorage.setItem(ALERTS_ENABLED, "true");
  Notice.mockImplementation(() => { throw new Error("blocked"); });
  const fetch = mockFetch({ "/api/hitl": [question], "/api/presence": { available: true } });
  render(<HITLNotifications onOpen={vi.fn()} />); await act(async () => {});
  expect(screen.getByRole("status")).toHaveTextContent("could not show a desktop alert");
  expect(screen.getByRole("status")).not.toHaveTextContent("reconnects");
  const calls = fetch.mock.calls.length; expect(Notice).toHaveBeenCalledTimes(1);
  await act(async () => { vi.advanceTimersByTime(30000); });
  expect(fetch.mock.calls.length).toBe(calls); expect(Notice).toHaveBeenCalledTimes(1);          // no 5 s error loop
  Notice.mockImplementation(function () { this.close = vi.fn(); });
  fireEvent.click(screen.getByRole("button", { name: "Disable HITL alerts" }));
  await act(async () => {}); fireEvent.click(screen.getByRole("button", { name: "Enable HITL alerts" })); await act(async () => {});
  expect(Notice).toHaveBeenCalledTimes(2); expect(screen.queryByText(/could not show/)).toBeNull();
});

// --- delivery diagnostics: honest status, a labelled test alert, and permission changes without a reload ------------------------------
const granted = () => { Notice.permission = "granted"; localStorage.setItem(ALERTS_ENABLED, "true"); };
const statusText = () => screen.getByRole("status").textContent;

test("the test alert is a labelled diagnostic: generic text, no request, nothing stored, and success never claims delivery", async () => {
  vi.useFakeTimers(); Notice.permission = "granted";
  const fetch = mockFetch({ "/api/hitl": [question], "/api/presence": { available: true } });
  render(<HITLNotifications onOpen={vi.fn()} />); await act(async () => {});
  fireEvent.click(screen.getByRole("button", { name: "Send test alert" }));
  expect(Notice).toHaveBeenCalledTimes(1);
  const [title, options] = Notice.mock.calls[0];
  expect(title).toBe("Job agent test alert"); expect(options.body).toMatch(/test from the dashboard.*No application is waiting/);
  expect(JSON.stringify(Notice.mock.calls)).not.toContain("private");
  expect(fetch).not.toHaveBeenCalled();                                   // alerts are off: a test must not start polling or read requests
  expect(localStorage.getItem("jobagent.hitl.alerts.seen.v1")).toBeNull();  // and must not enter the once-per-request memory
  expect(statusText()).toMatch(/Waiting for Chrome/);
  await act(async () => { Notice.mock.instances[0].onshow(); });
  expect(statusText()).toMatch(/Please confirm you saw it on your desktop/);
  expect(statusText()).not.toMatch(/delivered|confirmed/i);                // the browser's onshow is not proof of display
  await act(async () => { Notice.mock.instances[0].onclick(); });
  expect(statusText()).toMatch(/Delivery confirmed on your side/); expect(Notice.mock.instances[0].close).toHaveBeenCalled();
});

test("a test alert that Chrome never reports shown says so, and a refused one gives the system-settings hint", async () => {
  vi.useFakeTimers(); Notice.permission = "granted";
  mockFetch({ "/api/hitl": [], "/api/presence": { available: true } });
  render(<HITLNotifications onOpen={vi.fn()} />); await act(async () => {});
  fireEvent.click(screen.getByRole("button", { name: "Send test alert" }));
  await act(async () => { vi.advanceTimersByTime(4100); });
  expect(statusText()).toMatch(/has not reported showing.*Do Not Disturb/);
  fireEvent.click(screen.getByRole("button", { name: "Send test alert" }));
  await act(async () => { Notice.mock.instances[1].onerror(); });
  expect(statusText()).toMatch(/could not show the test alert.*system notification settings/);
  Notice.mockImplementation(() => { throw new Error("blocked"); });
  fireEvent.click(screen.getByRole("button", { name: "Send test alert" }));
  expect(statusText()).toMatch(/could not show the test alert/);
});

test("the test button exists only once the owner has granted permission", async () => {
  mockFetch({ "/api/hitl": [], "/api/presence": { available: true } });
  render(<HITLNotifications onOpen={vi.fn()} />);
  expect(screen.queryByRole("button", { name: "Send test alert" })).toBeNull();     // default permission: never prompt from here
  expect(Notice.requestPermission).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Enable HITL alerts" }));
  expect(await screen.findByRole("button", { name: "Send test alert" })).toBeInTheDocument();
});

test("the status line explains Away, an insecure address, a denied site and a missing browser API", async () => {
  granted(); mockFetch({ "/api/hitl": [question], "/api/presence": { available: false } });
  const view = render(<HITLNotifications onOpen={vi.fn()} />);
  await waitFor(() => expect(statusText()).toMatch(/paused while you are Away.*Available/));
  expect(Notice).not.toHaveBeenCalled();                                              // Away: described, and still silent
  view.unmount(); await act(async () => {});
  Object.defineProperty(window, "isSecureContext", { value: false, configurable: true });
  render(<HITLNotifications onOpen={vi.fn()} />); await act(async () => {});
  expect(statusText()).toMatch(/https or localhost/);
  Object.defineProperty(window, "isSecureContext", { value: true, configurable: true });
});

test("a permission change made in Chrome's site settings is noticed without reloading", async () => {
  let handle;
  vi.stubGlobal("navigator", { ...navigator, locks: undefined,
    permissions: { query: vi.fn(async () => (handle = { onchange: null })) } });
  Notice.permission = "granted"; mockFetch({ "/api/hitl": [], "/api/presence": { available: true } });
  render(<HITLNotifications onOpen={vi.fn()} />); await act(async () => {});
  expect(screen.getByRole("button", { name: "Send test alert" })).toBeInTheDocument();
  Notice.permission = "denied"; await act(async () => { handle.onchange(); });
  expect(screen.queryByRole("button", { name: "Send test alert" })).toBeNull();
  expect(statusText()).toMatch(/blocked for this site.*site settings/);
});

test("without the Notification API the owner is told plainly", () => {
  vi.stubGlobal("Notification", undefined);
  render(<HITLNotifications onOpen={vi.fn()} />);
  expect(screen.getByText(/unavailable in this browser/)).toBeInTheDocument();
});

// --- transitions AFTER a diagnostic: a lingering test result must never hide a current blocker -----------------------------------------
function permissionHandle() {
  let handle; vi.stubGlobal("navigator", { ...navigator, locks: undefined, permissions: { query: vi.fn(async () => (handle = { onchange: null })) } });
  return () => handle;
}

test("a successful test result does not hide a permission that is revoked afterwards", async () => {
  const handle = permissionHandle(); Notice.permission = "granted";
  mockFetch({ "/api/hitl": [], "/api/presence": { available: true } });
  render(<HITLNotifications onOpen={vi.fn()} />); await act(async () => {});
  fireEvent.click(screen.getByRole("button", { name: "Send test alert" }));
  await act(async () => { Notice.mock.instances[0].onshow(); });
  expect(statusText()).toMatch(/Chrome reports the test alert was shown/);
  Notice.permission = "denied"; await act(async () => { handle().onchange(); });
  expect(screen.getByRole("status")).toHaveAttribute("data-alert-status", "denied");
  expect(statusText()).toMatch(/blocked for this site.*site settings/);
  expect(statusText()).not.toMatch(/reports the test alert was shown/);          // the old result no longer describes the situation
  expect(screen.queryByRole("button", { name: "Send test alert" })).toBeNull();
});

test("Away is shown beside the last test result, and clears when Available again", async () => {
  vi.useFakeTimers(); granted();
  let available = true; mockFetch({ "/api/hitl": [], "/api/presence": () => ({ available }) });
  render(<HITLNotifications onOpen={vi.fn()} />); await act(async () => {});
  fireEvent.click(screen.getByRole("button", { name: "Send test alert" }));
  await act(async () => { Notice.mock.instances[0].onshow(); });
  available = false; await act(async () => { vi.advanceTimersByTime(5000); });
  expect(screen.getByRole("status")).toHaveAttribute("data-alert-status", "away");
  expect(statusText()).toMatch(/paused while you are Away.*Available/);
  expect(statusText()).toMatch(/reports the test alert was shown/);               // the test result is still true and stays visible
  available = true; await act(async () => { vi.advanceTimersByTime(5000); });
  expect(screen.getByRole("status")).toHaveAttribute("data-alert-status", "on");
  expect(statusText()).not.toMatch(/Away/);
});

test("a refused real alert keeps its explanation next to the test result", async () => {
  vi.useFakeTimers(); granted();
  mockFetch({ "/api/hitl": [question], "/api/presence": { available: true } });
  Notice.mockImplementationOnce(() => { throw new Error("blocked"); });          // the first constructor call is the real request alert
  render(<HITLNotifications onOpen={vi.fn()} />); await act(async () => {});
  expect(statusText()).toMatch(/could not show a desktop alert/);
  fireEvent.click(screen.getByRole("button", { name: "Send test alert" }));
  await act(async () => { Notice.mock.instances[Notice.mock.instances.length - 1].onshow(); });
  expect(statusText()).toMatch(/could not show a desktop alert/);                 // not replaced by the test result
  expect(statusText()).toMatch(/reports the test alert was shown/);
});

test("a replaced or abandoned test alert can no longer change the status or stays open", async () => {
  vi.useFakeTimers(); Notice.permission = "granted";
  mockFetch({ "/api/hitl": [], "/api/presence": { available: true } });
  const view = render(<HITLNotifications onOpen={vi.fn()} />); await act(async () => {});
  fireEvent.click(screen.getByRole("button", { name: "Send test alert" }));
  const first = Notice.mock.instances[0];
  fireEvent.click(screen.getByRole("button", { name: "Send test alert" }));
  expect(first.close).toHaveBeenCalled(); expect(first.onshow).toBeNull(); expect(first.onerror).toBeNull(); expect(first.onclick).toBeNull();
  await act(async () => { Notice.mock.instances[1].onshow(); });
  expect(statusText()).toMatch(/reports the test alert was shown/);
  const second = Notice.mock.instances[1];
  view.unmount();
  expect(second.close).toHaveBeenCalled(); expect(second.onshow).toBeNull();      // nothing can call back into an unmounted component
});
