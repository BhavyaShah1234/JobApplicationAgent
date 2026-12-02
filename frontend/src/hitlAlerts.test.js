import { vi } from "vitest";
import { createHitlAlerts } from "./hitlAlerts.js";
const request = (id = "abc12345") => ({ id, created: "now", prompt: "PRIVATE QUESTION", secret: true, default: "PRIVATE ANSWER" });
function setup(extra = {}) {
  const values = new Map();
  const storage = { getItem: (k) => values.get(k), setItem: (k, v) => values.set(k, v) };
  const notify = vi.fn(() => ({ close: vi.fn() })), openQuestions = vi.fn();
  return { notify, storage, values, openQuestions, alerts: createHitlAlerts({ notify, storage, openQuestions, ...extra }) };
}
test("fresh requests alert once without exposing prompt/answer; removal retires alerts", async () => {
  const s = setup();
  await s.alerts.update([request()], { available: true }); await s.alerts.update([request()], { available: true });
  expect(s.notify).toHaveBeenCalledTimes(1);
  expect(JSON.stringify(s.notify.mock.calls) + JSON.stringify([...s.values])).not.toContain("PRIVATE");
  const alert = s.notify.mock.results[0].value;
  expect(s.openQuestions).not.toHaveBeenCalled(); alert.onclick(); expect(s.openQuestions).toHaveBeenCalledTimes(1);
  await s.alerts.update([], { available: true }); expect(alert.close).toHaveBeenCalled();
  await s.alerts.update([request("def67890")], { available: true }); expect(s.notify).toHaveBeenCalledTimes(2);
});
test("Away closes existing alerts and suppresses new ones; unknown availability never grants permission", async () => {
  const s = setup();
  await s.alerts.update([request()], { available: false }); await s.alerts.update([request()], {});
  expect(s.notify).not.toHaveBeenCalled();
  await s.alerts.update([request()], { available: true });
  await s.alerts.update([request(), request("another")], { available: false });
  expect(s.notify).toHaveBeenCalledTimes(1); expect(s.notify.mock.results[0].value.close).toHaveBeenCalled();
});
test("reloads and two tabs deduplicate through shared storage and Web Locks", async () => {
  let serial = Promise.resolve(); const locks = { request: vi.fn((_name, work) => (serial = serial.then(work))) };
  const s = setup({ locks });
  const other = () => createHitlAlerts({ notify: s.notify, storage: s.storage, locks, openQuestions: s.openQuestions });
  await Promise.all([s.alerts.update([request()], { available: true }), other().update([request()], { available: true })]);
  await other().update([request()], { available: true }); expect(s.notify).toHaveBeenCalledTimes(1);
});
test("unmounting while a lock is pending cannot create a late notification", async () => {
  let release; const s = setup({ locks: { request: (_name, work) => new Promise((resolve) => { release = () => resolve(work()); }) } });
  const pending = s.alerts.update([request()], { available: true }); s.alerts.dispose(); release(); await pending;
  expect(s.notify).not.toHaveBeenCalled();
});
test("blocked storage cannot crash or repeat alerts in this tab", async () => {
  const s = setup({ storage: { getItem() { throw Error(); }, setItem() { throw Error(); } } });
  await s.alerts.update([request()], { available: true }); await s.alerts.update([request()], { available: true });
  expect(s.notify).toHaveBeenCalledTimes(1);
});
