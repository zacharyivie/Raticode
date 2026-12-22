import { useEffect, useRef, useState } from "react";
import { apiJson } from "../lib/api";
import { SETTINGS_LOADERS, settingsReadKey, useSettingsRead } from "../lib/settingsReads.js";
import { dateTime } from "../lib/timeText.js";
import { useConfirm } from "./ConfirmDialog.jsx";
import SettingsSkeleton from "./SettingsSkeleton.jsx";

export const JEV_TEXT = {
  description: "Used by jev workflow nodes to answer yes/no and multiple-choice questions. These aren't coding providers, so Rem's model picker and agent nodes don't list them.",
  title: "Jev (TypeSafe)",
  key: "Jev API key",
  replace: "Replace API key",
  check: "Check key",
  remove: "Remove key",
  status: "Jev status",
  removeQuestion: "Remove the Jev key from the system keychain? Every jev node stops until you paste a key again. To pause Jev and keep the key, choose Disabled instead.",
};

// Jev is a classification provider for jev workflow nodes, not a coding provider, so it
// gets its own card. The key goes to the backend once and lives in the system keychain;
// no response ever returns it, so the field always starts empty. Inside Settings > Providers
// the card sits in a group that supplies its heading (labelledBy) and summarizes the status
// it reports (onStatusChange).
export default function JevProviderSettings({ labelledBy = "", onStatusChange } = {}) {
  const [status, setStatus] = useState(null);
  const reportStatus = useRef(onStatusChange);
  reportStatus.current = onStatusChange;
  useEffect(() => { if (status) reportStatus.current?.(status); }, [status]);
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [confirm, confirmDialog] = useConfirm();

  const request = (path, options = {}) => apiJson(path, { ...options, failure: "Jev settings couldn't be saved." });

  // Shows the last answer at once and refreshes behind it.
  const read = useSettingsRead(settingsReadKey("jev"), SETTINGS_LOADERS.jev, setStatus, { saving: Boolean(busy), shown: status });

  async function run(label, path, options) {
    setBusy(label);
    setError("");
    try {
      setStatus(await request(path, options));
      return true;
    } catch (failure) {
      setError(failure.message || "Jev settings couldn't be saved.");
      return false;
    } finally {
      setBusy("");
    }
  }

  async function saveKey(event) {
    event.preventDefault();
    if (!key.trim()) return;
    if (await run("save", "/classifiers/jev/key", { method: "POST", body: { key } })) setKey("");
  }

  // Removing the key stops every jev node, so it asks first and points at Disabled.
  async function removeKey() {
    if (!await confirm({ confirmLabel: JEV_TEXT.remove, danger: true, message: JEV_TEXT.removeQuestion })) return;
    await run("remove", "/classifiers/jev/key", { method: "DELETE" });
  }

  const configured = Boolean(status?.configured);
  const enabled = status?.enabled !== false;
  const models = status?.models ?? [];
  return <section aria-labelledby={labelledBy || "classification-models-heading"} className={labelledBy ? "space-y-2" : "space-y-2 border-t border-line pt-3"}>
    {labelledBy ? null : <h3 id="classification-models-heading" className="text-xs font-semibold">Classification models</h3>}
    <p className="text-xs text-muted">{JEV_TEXT.description}</p>
    <div className="flex items-center justify-between gap-3 pt-1">
      <h4 className="text-xs font-semibold">{JEV_TEXT.title}</h4>
      {configured ? <select aria-label={JEV_TEXT.status} className="rounded border border-line bg-white px-2 py-1 text-xs" disabled={Boolean(busy)}
        value={enabled ? "enabled" : "disabled"} onChange={event => run("toggle", "/classifiers/jev/settings", { method: "POST", body: { enabled: event.target.value === "enabled" } })}>
        <option value="enabled">Enabled</option><option value="disabled">Disabled</option>
      </select> : null}
    </div>
    {status === null && !error && !read.error ? <SettingsSkeleton label="Loading Jev settings…" rows={1} rowHeight={16} />
      : <p role="status" className="text-xs text-muted">{configured ? "Key saved in the system keychain." : "No key saved."}</p>}
    <form className="flex items-end gap-2" onSubmit={saveKey}>
      <label className="block min-w-0 flex-1 text-xs text-muted">{configured ? JEV_TEXT.replace : "API key"}
        <input aria-label={JEV_TEXT.key} type="password" autoComplete="off" spellCheck={false} className="mt-1 w-full rounded border border-line bg-white px-2 py-1.5 text-xs text-ink"
          placeholder="Paste a TypeSafe API key" value={key} disabled={Boolean(busy)} onChange={event => setKey(event.target.value)} />
      </label>
      <button type="submit" className="rounded border border-line px-2 py-1.5 text-xs font-semibold text-brand disabled:opacity-50" disabled={Boolean(busy) || !key.trim()}>{busy === "save" ? "Saving…" : "Save"}</button>
    </form>
    {configured ? <div className="flex flex-wrap gap-3">
      <button type="button" className="text-xs font-semibold text-brand disabled:opacity-50" disabled={Boolean(busy) || !enabled} onClick={() => run("check", "/classifiers/jev/check", { method: "POST", body: {} })}>{busy === "check" ? "Checking key…" : JEV_TEXT.check}</button>
      <button type="button" className="text-xs font-semibold text-red-700 disabled:opacity-50" disabled={Boolean(busy)} onClick={removeKey}>{busy === "remove" ? "Removing…" : JEV_TEXT.remove}</button>
    </div> : null}
    {status?.checkedAt ? <p className={`text-xs ${status.checkError ? "text-red-700" : "text-muted"}`}>
      {status.checkError ? `Check failed: ${status.checkError}` : "Jev accepted the key."} Checked {dateTime(status.checkedAt)}.
    </p> : null}
    {models.length ? <p className="text-xs text-muted">Models Jev lists: {models.join(", ")}</p> : null}
    {status?.defaultModel ? <p className="text-xs text-muted">Nodes use {status.defaultModel} unless they set model. Text a jev node classifies is sent to TypeSafe, and each call is billed by input tokens.</p> : null}
    {error || read.error ? <p role="alert" className="text-xs text-red-600">{error || read.error}</p> : null}
    {confirmDialog}
  </section>;
}
