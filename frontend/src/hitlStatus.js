// What the owner should be told about desktop alerts. Pure: every input is passed in, so each state can be tested without a browser.
// A browser reporting success never proves the desktop showed the alert; the status therefore says what could be checked and what could not.
export function alertStatus({ supported, secure, permission, enabled, available, halted }) {
  if (!supported) return { code: "unsupported", text: "Desktop alerts are unavailable in this browser." };
  if (secure === false) return { code: "insecure", text: "Desktop alerts need https or localhost. Open the dashboard at the address `jobagent dashboard` printed (127.0.0.1)." };
  if (permission === "denied") return { code: "denied", text: "Notifications are blocked for this site. Allow notifications in Chrome's site settings (lock icon), then reload this page." };
  if (permission !== "granted") return { code: "ask", text: "Click Enable HITL alerts and allow notifications to get desktop alerts." };
  if (!enabled) return { code: "off", text: "HITL alerts are off." };
  if (halted) return { code: "failed", text: "This browser could not show a desktop alert. Check browser or system notification settings, then disable and enable alerts." };
  if (available === false) return { code: "away", text: "Alerts are paused while you are Away. They resume when you switch to Available." };
  if (available === true) return { code: "on", text: "HITL alerts are on and you are Available." };
  return { code: "checking", text: "Checking your availability..." };
}

// The browser can only say it handed the alert to the operating system (`onshow`); only the owner can confirm seeing it.
export const TEST_ALERT = {
  title: "Job agent test alert",
  body: "This is a test from the dashboard. No application is waiting.",
  tag: "jobagent-hitl-test",
};
export const TEST_TEXT = {
  sent: "Test alert sent. Waiting for Chrome to report it...",
  shown: "Chrome reports the test alert was shown. Please confirm you saw it on your desktop; if not, check Do Not Disturb and Chrome's system notification settings.",
  silent: "Chrome has not reported showing the test alert. If you saw nothing, check Do Not Disturb and Chrome's system notification settings.",
  error: "Chrome could not show the test alert. Check Chrome's site settings and your system notification settings.",
  clicked: "Test alert clicked. Delivery confirmed on your side.",
  blocked: "Allow notifications first (use Enable HITL alerts).",
};
