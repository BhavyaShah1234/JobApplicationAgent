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
test("a constructor failure keeps earlier deliveries stored, stops retrying, and recovers only after reset", async () => {
  const s = setup();
  await s.alerts.update([request("aaaa1111")], { available: true });
  s.notify.mockImplementation(() => { throw new Error("blocked by the browser"); });
  const failed = await s.alerts.update([request("aaaa1111"), request("bbbb2222")], { available: true });
  expect(failed).toEqual({ failed: true }); expect(s.notify).toHaveBeenCalledTimes(2);
  await s.alerts.update([request("aaaa1111"), request("bbbb2222")], { available: true });
  expect(s.notify).toHaveBeenCalledTimes(2);                                          // no repeat constructor loop
  expect(JSON.parse(s.values.get("jobagent.hitl.alerts.seen.v1")).map(([key]) => JSON.parse(key)[0])).toEqual(["aaaa1111"]);
  s.notify.mockImplementation(() => ({ close: vi.fn() })); s.alerts.reset();
  expect(await s.alerts.update([request("aaaa1111"), request("bbbb2222")], { available: true })).toEqual({ failed: false });
  expect(s.notify).toHaveBeenCalledTimes(3);                                          // only the undelivered request
});
test("many unseen requests make one generic alert that retires only when none remains; reload does not repeat", async () => {
  const s = setup(); const ids = ["aaaa1111", "bbbb2222", "cccc3333"].map((id) => request(id));
  await s.alerts.update(ids, { available: true });
  expect(s.notify).toHaveBeenCalledTimes(1);
  expect(s.notify.mock.calls[0][1].body).toContain("3 requests are waiting");
  expect(JSON.stringify(s.notify.mock.calls) + JSON.stringify([...s.values])).not.toContain("PRIVATE");
  const alert = s.notify.mock.results[0].value;
  await s.alerts.update(ids.slice(1), { available: true }); expect(alert.close).not.toHaveBeenCalled();     // one answered, two remain
  await s.alerts.update(ids.slice(2), { available: true }); expect(alert.close).not.toHaveBeenCalled();
  const reloaded = createHitlAlerts({ notify: s.notify, storage: s.storage, openQuestions: s.openQuestions });
  await reloaded.update(ids.slice(2), { available: true }); expect(s.notify).toHaveBeenCalledTimes(1);      // reload: no repeat
  await s.alerts.update([], { available: true }); expect(alert.close).toHaveBeenCalledTimes(1);             // none remains
  await s.alerts.update([request("dddd4444")], { available: true }); expect(s.notify).toHaveBeenCalledTimes(2);
  expect(s.notify.mock.calls[1][1].body).not.toContain("requests are waiting");
});
test("a batch is closed when Away begins, and two tabs make one batch alert", async () => {
  let serial = Promise.resolve(); const locks = { request: vi.fn((_name, work) => (serial = serial.then(work))) };
  const s = setup({ locks }); const ids = [request("aaaa1111"), request("bbbb2222")];
  const other = createHitlAlerts({ notify: s.notify, storage: s.storage, locks, openQuestions: s.openQuestions });
  await Promise.all([s.alerts.update(ids, { available: true }), other.update(ids, { available: true })]);
  expect(s.notify).toHaveBeenCalledTimes(1);
  await s.alerts.update(ids, { available: false }); expect(s.notify.mock.results[0].value.close).toHaveBeenCalled();
});
test("an action-only Chrome approval has its own generic wording without a URL or question", async () => {
  const s = setup();
  await s.alerts.update([{ ...request(), action_only: true, browser_url: "http://127.0.0.1:6083/vnc.html" }], { available: true });
  const [title, options] = s.notify.mock.calls[0];
  expect(options.body).toContain("Chrome is waiting"); expect(JSON.stringify([title, options])).not.toMatch(/PRIVATE|127\.0\.0\.1|http/);
});
