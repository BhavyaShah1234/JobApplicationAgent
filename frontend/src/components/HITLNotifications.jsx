import { useEffect, useRef, useState } from "react";
import { get, SignedOut } from "../api.js";
import { ALERTS_ENABLED, createHitlAlerts } from "../hitlAlerts.js";
import { alertStatus, TEST_ALERT, TEST_TEXT } from "../hitlStatus.js";

const BLOCKERS = new Set(["unsupported", "insecure", "denied", "ask", "failed", "away"]);
const supported = () => typeof window.Notification === "function";
function optedIn() {
  try { return localStorage.getItem(ALERTS_ENABLED) === "true"; } catch { return false; }
}

export default function HITLNotifications({ onOpen }) {
  const [enabled, setEnabled] = useState(() => supported() && Notification.permission === "granted" && optedIn());
  const [message, setMessage] = useState("");
  const [asking, setAsking] = useState(false);
  const [available, setAvailable] = useState(null);     // the dashboard's own Available/Away flag, from the same poll as the alerts
  const [halted, setHalted] = useState(false);
  const [permission, setPermission] = useState(() => (supported() ? Notification.permission : "denied"));
  const [testNote, setTestNote] = useState("");
  const testTimer = useRef(null);
  const testAlertRef = useRef(null);
  const open = useRef(onOpen);
  open.current = onOpen;
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    let halted = false;     // the browser refused to show an alert: stop polling until the owner disables and enables alerts again
    let timer;
    const alerts = createHitlAlerts({
      storage: { getItem: (key) => localStorage.getItem(key), setItem: (key, value) => localStorage.setItem(key, value) },
      locks: navigator.locks,
      notify: (title, options) => new Notification(title, options),
      openQuestions: () => { window.focus(); open.current?.(); },
    });
    async function poll() {
      try {
        // The ordinary view poll pauses in hidden tabs. Alerts intentionally keep polling while this tab is backgrounded.
        const [questions, presence] = await Promise.all([get("/api/hitl"), get("/api/presence")]);
        if (alive) { setAvailable(typeof presence?.available === "boolean" ? presence.available : null); setPermission(Notification.permission); }
        if (alive && Notification.permission === "granted") {
          const result = await alerts.update(questions, presence);
          if (alive && result?.failed) {
            halted = true; setHalted(true);
            setMessage("This browser could not show a desktop alert. Check browser or system notification settings, then disable and enable alerts.");
          } else if (alive) setMessage("");
        } else if (alive) setMessage("Notifications are blocked in browser settings.");
      } catch (error) {
        if (alive && error instanceof SignedOut) window.dispatchEvent(new Event("signed-out"));
        if (alive) setMessage("Alerts are paused until the dashboard reconnects.");
      } finally { if (alive && !halted) timer = setTimeout(poll, 5000); }
    }
    setHalted(false);
    poll();
    return () => { alive = false; clearTimeout(timer); alerts.dispose(); };
  }, [enabled]);
  useEffect(() => {      // the owner can change the site permission without reloading
    if (!supported() || !navigator.permissions?.query) return undefined;
    let status; let gone = false;
    navigator.permissions.query({ name: "notifications" }).then((s) => {
      if (gone) return;
      status = s; status.onchange = () => setPermission(Notification.permission);
    }).catch(() => {});
    return () => { gone = true; if (status) status.onchange = null; };
  }, []);
  // An old test alert's callbacks must never overwrite a newer result or outlive the component or the permission.
  function disarmTest() {
    clearTimeout(testTimer.current);
    const old = testAlertRef.current; testAlertRef.current = null;
    if (old) { old.onshow = null; old.onerror = null; old.onclick = null; try { old.close(); } catch { /* already closed */ } }
  }
  useEffect(() => () => disarmTest(), []);
  useEffect(() => { if (permission !== "granted") { disarmTest(); setTestNote(""); } }, [permission]);
  useEffect(() => {
    const changed = (event) => {
      if (event.key === ALERTS_ENABLED) setEnabled(event.newValue === "true" && supported() && Notification.permission === "granted");
    };
    window.addEventListener("storage", changed);
    return () => window.removeEventListener("storage", changed);
  }, []);
  async function toggle() {
    if (asking) return;
    if (enabled) {
      setEnabled(false); setMessage("");
      try { localStorage.setItem(ALERTS_ENABLED, "false"); } catch { /* This session still disables alerts. */ }
      return;
    }
    setAsking(true);
    try {
      // Chrome requires an explicit user gesture; never request or grant this permission on page load.
      const result = Notification.permission === "granted" ? "granted" : await Notification.requestPermission();
      setPermission(result);
      if (result !== "granted") { setMessage("Allow notifications for this dashboard in browser settings."); return; }
      try { localStorage.setItem(ALERTS_ENABLED, "true"); } catch { /* Enabled until this dashboard closes. */ }
      setMessage(""); setEnabled(true);
    } catch { setMessage("This browser could not enable notifications."); }
    finally { setAsking(false); }
  }
  // A clearly labelled diagnostic: no request, no job, nothing stored. Success here means the browser handed it to the system, never that it was seen.
  function testAlert() {
    disarmTest();
    if (Notification.permission !== "granted") { setTestNote(TEST_TEXT.blocked); return; }
    try {
      const alert = new Notification(TEST_ALERT.title, { body: TEST_ALERT.body, tag: TEST_ALERT.tag });
      testAlertRef.current = alert;
      alert.onshow = () => { clearTimeout(testTimer.current); setTestNote(TEST_TEXT.shown); };
      alert.onerror = () => { clearTimeout(testTimer.current); setTestNote(TEST_TEXT.error); };
      alert.onclick = () => { setTestNote(TEST_TEXT.clicked); try { alert.close(); } catch { /* already closed */ } };
      setTestNote(TEST_TEXT.sent);
      testTimer.current = setTimeout(() => setTestNote((note) => (note === TEST_TEXT.sent ? TEST_TEXT.silent : note)), 4000);
    } catch { setTestNote(TEST_TEXT.error); }
  }
  const status = alertStatus({ supported: supported(), secure: window.isSecureContext, permission, enabled, available, halted });
  if (!supported()) return <span className="mut">{status.text}</span>;
  // What the owner reads: a current blocker is always shown (a lingering test result must never hide a revoked permission or Away), then any
  // operational error, then the last test result. Informational states (on/off/checking) only fill an otherwise empty line.
  const parts = [];
  if (message) parts.push(message);
  if (BLOCKERS.has(status.code) && status.text !== message) parts.push(status.text);
  else if (!message && !testNote && status.code !== "on") parts.push(status.text);
  if (testNote) parts.push(testNote);
  const shown = parts.join(" ");
  return <span>
    <button type="button" onClick={toggle} disabled={asking} aria-pressed={enabled}
      title="Keep this dashboard open. Alerts appear only while Available; browser or OS settings may delay or silence them.">
      {enabled ? "Disable HITL alerts" : "Enable HITL alerts"}
    </button>
    {permission === "granted" && <button type="button" onClick={testAlert}
      title="Show one generic test alert to check that your desktop displays it. It is not a real request.">Send test alert</button>}
    <span role="status" className="mut" data-alert-status={status.code}> {shown}</span>
  </span>;
}
