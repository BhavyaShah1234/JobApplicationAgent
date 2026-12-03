import { useEffect, useRef, useState } from "react";
import { get, SignedOut } from "../api.js";
import { ALERTS_ENABLED, createHitlAlerts } from "../hitlAlerts.js";

const supported = () => typeof window.Notification === "function";
function optedIn() {
  try { return localStorage.getItem(ALERTS_ENABLED) === "true"; } catch { return false; }
}

export default function HITLNotifications({ onOpen }) {
  const [enabled, setEnabled] = useState(() => supported() && Notification.permission === "granted" && optedIn());
  const [message, setMessage] = useState("");
  const [asking, setAsking] = useState(false);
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
        if (alive && Notification.permission === "granted") {
          const result = await alerts.update(questions, presence);
          if (alive && result?.failed) {
            halted = true;
            setMessage("This browser could not show a desktop alert. Check browser or system notification settings, then disable and enable alerts.");
          } else if (alive) setMessage("");
        } else if (alive) setMessage("Notifications are blocked in browser settings.");
      } catch (error) {
        if (alive && error instanceof SignedOut) window.dispatchEvent(new Event("signed-out"));
        if (alive) setMessage("Alerts are paused until the dashboard reconnects.");
      } finally { if (alive && !halted) timer = setTimeout(poll, 5000); }
    }
    poll();
    return () => { alive = false; clearTimeout(timer); alerts.dispose(); };
  }, [enabled]);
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
      const permission = Notification.permission === "granted" ? "granted" : await Notification.requestPermission();
      if (permission !== "granted") { setMessage("Allow notifications for this dashboard in browser settings."); return; }
      try { localStorage.setItem(ALERTS_ENABLED, "true"); } catch { /* Enabled until this dashboard closes. */ }
      setMessage(""); setEnabled(true);
    } catch { setMessage("This browser could not enable notifications."); }
    finally { setAsking(false); }
  }
  if (!supported()) return <span className="mut">Desktop alerts unavailable in this browser.</span>;
  return <span>
    <button type="button" onClick={toggle} disabled={asking} aria-pressed={enabled}
      title="Keep this dashboard open. Alerts appear only while Available; browser or OS settings may delay or silence them.">
      {enabled ? "Disable HITL alerts" : "Enable HITL alerts"}
    </button>
    {message && <span role="status" className="mut"> {message}</span>}
  </span>;
}
