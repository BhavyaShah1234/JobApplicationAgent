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
