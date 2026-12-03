import { alertStatus, TEST_ALERT, TEST_TEXT } from "./hitlStatus.js";

const base = { supported: true, secure: true, permission: "granted", enabled: true, available: true, halted: false };
const code = (over) => alertStatus({ ...base, ...over }).code;

test("each browser state gets its own accurate status", () => {
  expect(code({})).toBe("on");
  expect(code({ supported: false })).toBe("unsupported");
  expect(code({ secure: false })).toBe("insecure");
  expect(code({ permission: "denied" })).toBe("denied");
  expect(code({ permission: "default" })).toBe("ask");
  expect(code({ enabled: false })).toBe("off");
  expect(code({ halted: true })).toBe("failed");
  expect(code({ available: false })).toBe("away");
  expect(code({ available: null })).toBe("checking");
});

test("the most fundamental blocker is reported first", () => {
  expect(code({ supported: false, secure: false, permission: "denied" })).toBe("unsupported");
  expect(code({ secure: false, permission: "denied" })).toBe("insecure");
  expect(code({ permission: "denied", enabled: false, available: false })).toBe("denied");
  expect(code({ halted: true, available: false })).toBe("failed");       // a refused alert outranks Away: it is the thing to fix
});

test("an unknown secure-context value (older browsers, test environments) is not treated as insecure", () => {
  expect(code({ secure: undefined })).toBe("on");
});

test("texts name the action to take and never promise delivery", () => {
  expect(alertStatus({ ...base, secure: false }).text).toMatch(/https or localhost/);
  expect(alertStatus({ ...base, permission: "denied" }).text).toMatch(/Allow notifications.*site settings/);
  expect(alertStatus({ ...base, available: false }).text).toMatch(/Away.*Available/);
  expect(TEST_TEXT.shown).toMatch(/confirm you saw it/i);                 // the browser's onshow is not proof the desktop displayed it
  expect(TEST_TEXT.silent).toMatch(/Do Not Disturb/);
  expect(JSON.stringify(TEST_ALERT)).not.toMatch(/answer|password|candidate|secret/i);
});
