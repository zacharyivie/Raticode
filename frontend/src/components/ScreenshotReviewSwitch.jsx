import { useEffect, useState } from "react";
import { apiUrl } from "../lib/api";
import { SwitchControl } from "./SettingControls.jsx";

// Settings > Rem > Commits and landing: whether reviews check changed UI from
// screenshots (src/gofer/ui/rem_ui_review.py). Off by default; saved in Rem's settings on
// this computer, so it applies to every Rem's tasks from their next review.
export default function ScreenshotReviewSwitch() {
  const [enabled, setEnabled] = useState(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      try {
        const response = await fetch(apiUrl("/rem/screenshot-review"), { signal: controller.signal });
        const payload = await response.json();
        if (!response.ok) throw new Error(payload.error || "Could not load the screenshot review setting");
        if (!controller.signal.aborted) setEnabled(payload.enabled === true);
      } catch (failure) { if (!controller.signal.aborted) setError(failure.message); }
    }
    void load();
    return () => controller.abort();
  }, []);
  async function save(next) {
    setSaving(true); setError("");
    try {
      const response = await fetch(apiUrl("/rem/screenshot-review"), {
        method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ enabled: next }),
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "Could not save the screenshot review setting");
      setEnabled(payload.enabled === true);
    } catch (failure) { setError(failure.message); }
    finally { setSaving(false); }
  }
  return <div className="flex flex-col items-end gap-1">
    <SwitchControl checked={enabled === true} disabled={enabled === null || saving} onChange={value => void save(value)} />
    {error ? <p role="alert" className="text-right text-[11px] leading-4 text-red-600">{error}</p> : null}
  </div>;
}
