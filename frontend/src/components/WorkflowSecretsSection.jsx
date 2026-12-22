import { useEffect, useRef, useState } from "react";
import { FileKey, KeyRound, Plus, Trash2 } from "lucide-react";
import { apiJson } from "../lib/api";
import { settingsReadKey, useSettingsRead } from "../lib/settingsReads.js";
import { dateTime } from "../lib/timeText.js";
import SettingsSkeleton from "./SettingsSkeleton.jsx";
import { SecretStatusPill } from "./SecretStatusPill.jsx";

export const SECRETS_TEXT = {
  description: "Workflows, MCP servers in Rem's list and local model servers read these secrets from this computer's system keychain.",
  saved: "Saved on this computer",
  folder: "From the secrets folder",
  folderHelp: "Read-only files this server's backend reads when the keychain has no saved value. Replace or remove a file to change it.",
  add: "Add secret",
};

// Values go to the backend once and live in the system keychain. No response returns
// one, so the value field always starts empty and is cleared after saving.
const INPUT_CLASS =
  "mt-1 h-9 w-full rounded-lg border border-line bg-white px-2.5 text-[13px] text-ink outline-none transition focus:border-indigo-500";
const SMALL_BUTTON_CLASS =
  "inline-flex h-7 items-center gap-1 rounded-md border border-line bg-white px-2 text-[11px] font-medium text-slate-700 transition hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-50";

const request = (path, options) =>
  apiJson(`/rattish/secrets${path}`, { ...options, failure: status => `Request failed (${status}).` });

const secretsApi = {
  load: (workflowId) => request(workflowId ? `?workflowId=${encodeURIComponent(workflowId)}` : ""),
  save: (workflowId, name, value, replace) =>
    request(workflowId ? `?workflowId=${encodeURIComponent(workflowId)}` : "", {
      method: "POST",
      body: { name, value, replace },
    }),
  remove: (workflowId, name) =>
    request(
      `/${encodeURIComponent(name)}${workflowId ? `?workflowId=${encodeURIComponent(workflowId)}` : ""}`,
      { method: "DELETE" },
    ),
};

function formatSaved(value) {
  const saved = dateTime(value);
  return saved && `Saved ${saved}`;
}

function SecretForm({ busy, initialName, replace, onCancel, onSave, children }) {
  const nameLocked = Boolean(initialName);
  const [name, setName] = useState(initialName);
  const [value, setValue] = useState("");
  const valueRef = useRef(null);

  useEffect(() => {
    if (nameLocked) valueRef.current?.focus();
  }, [nameLocked]);

  return (
    <form
      aria-label={replace ? `Replace ${name}` : nameLocked ? `Save ${name}` : "Add secret"}
      className="space-y-2 rounded-lg border border-brand/30 bg-white p-3 shadow-sm"
      onSubmit={async (event) => {
        event.preventDefault();
        if (!name.trim() || !value) return;
        if (await onSave(name.trim(), value, replace)) setValue("");
      }}
    >
      <label className="block">
        <span className="text-xs font-medium text-muted">Name</span>
        <input
          autoComplete="off"
          className={`${INPUT_CLASS} font-mono`}
          disabled={busy || nameLocked}
          placeholder="SERVICE_TOKEN"
          spellCheck={false}
          value={name}
          onChange={(event) => setName(event.target.value)}
        />
      </label>
      <label className="block">
        <span className="text-xs font-medium text-muted">Value</span>
        <input
          ref={valueRef}
          autoComplete="off"
          className={INPUT_CLASS}
          disabled={busy}
          placeholder="Paste the value"
          spellCheck={false}
          type="password"
          value={value}
          onChange={(event) => setValue(event.target.value)}
        />
      </label>
      <p className="text-xs leading-5 text-muted">
        Raticode won&apos;t show this value again. For a value with line breaks, use{" "}
        <code>Raticode rattish secrets set NAME --stdin</code>.
      </p>
      {children}
      <div className="flex justify-end gap-2">
        <button className={SMALL_BUTTON_CLASS} disabled={busy} type="button" onClick={onCancel}>
          Cancel
        </button>
        <button
          className="inline-flex h-7 items-center rounded-md bg-brand-solid px-2.5 text-[11px] font-semibold text-on-brand transition hover:bg-brand-strong disabled:cursor-not-allowed disabled:opacity-50"
          disabled={busy || !name.trim() || !value}
          type="submit"
        >
          {busy ? "Saving…" : replace ? "Replace secret" : "Save secret"}
        </button>
      </div>
    </form>
  );
}

// placement "settings" is Settings > Secrets: every saved secret with no workflow open,
// under the category's own heading. The workflow inspector also lists what its workflow uses.
export function WorkflowSecretsSection({ active = true, placement = "inspector", workflowId }) {
  const inSettings = placement === "settings";
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [form, setForm] = useState(null);
  const [confirming, setConfirming] = useState("");
  // The list shows its last answer at once and refreshes behind it. Only names and
  // states are kept, in memory: no answer holds a secret's value.
  const read = useSettingsRead(active ? settingsReadKey("secrets", workflowId || "") : null, () => secretsApi.load(workflowId), setData, { saving: Boolean(busy), shown: data });

  function showForm(next) {
    setError("");
    setConfirming("");
    setForm(next);
  }

  useEffect(() => {
    showForm(null);
  }, [active, workflowId]);

  async function save(name, value, replace) {
    setBusy("save");
    setError("");
    try {
      setData(await secretsApi.save(workflowId, name, value, replace));
      setForm(null);
      return true;
    } catch (failure) {
      setError(failure.message);
      // Another window may have added the name since this list loaded. Show its Replace button.
      if (failure.status === 409) void read.reload();
      return false;
    } finally {
      setBusy("");
    }
  }

  async function remove(name) {
    setBusy(`remove:${name}`);
    setError("");
    try {
      setData(await secretsApi.remove(workflowId, name));
      setConfirming("");
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy("");
    }
  }

  const secrets = data?.secrets ?? [];
  const used = data?.used ?? [];
  const folder = data?.folder ?? [];
  const alert = error || read.error ? (
    <p className="break-words text-xs leading-5 text-red-700" role="alert">{error || read.error}</p>
  ) : null;
  return (
    <section
      aria-label="Secrets"
      className={inSettings ? "space-y-3 py-3" : "space-y-3 rounded-lg border border-line p-3"}
      data-workflow-secrets="true"
    >
      {inSettings ? (
        <p className="text-xs leading-5 text-muted">
          {SECRETS_TEXT.description}
        </p>
      ) : (
        <>
          <h3 className="text-xs font-semibold uppercase tracking-[0.14em] text-muted">Secrets</h3>
          <p className="text-xs leading-5 text-muted">
            Kept in this computer&apos;s system keychain and shared by your workflows.{" "}
            <code>secret[&quot;NAME&quot;]</code> reads a saved value first, then a headless server&apos;s secrets folder,
            then the environment variable with the same name.
          </p>
        </>
      )}

      {used.length ? (
        <div className="space-y-1.5">
          <h4 className="text-xs font-semibold text-slate-700">This workflow uses</h4>
          <ul aria-label="Secrets this workflow uses" className="space-y-1">
            {used.map((item) => (
              <li key={item.name} className="flex items-center justify-between gap-2 rounded-lg border border-line px-2.5 py-1.5">
                <span className="min-w-0 truncate font-mono text-[12px] text-ink">{item.name}</span>
                <span className="flex shrink-0 items-center gap-1.5">
                  <SecretStatusPill status={item.status} />
                  {item.status !== "saved" ? (
                    <button
                      className={SMALL_BUTTON_CLASS}
                      disabled={Boolean(busy)}
                      title={`Save ${item.name} in the keychain`}
                      type="button"
                      onClick={() => showForm({ name: item.name, replace: false })}
                    >
                      Save value
                    </button>
                  ) : null}
                </span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      <div className="space-y-1.5">
        <h4 className="text-xs font-semibold text-slate-700">{SECRETS_TEXT.saved}</h4>
        {data === null && !error && !read.error ? <SettingsSkeleton label="Loading secrets…" rows={1} rowHeight={20} /> : null}
        {data !== null && !secrets.length ? (
          <p className="text-xs leading-5 text-muted">No secrets saved yet.</p>
        ) : null}
        {secrets.length ? (
          <ul aria-label="Saved secrets" className="space-y-1">
            {secrets.map((item) => (
              <li key={item.name} className="rounded-lg border border-line px-2.5 py-1.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="flex min-w-0 items-center gap-1.5">
                    <KeyRound aria-hidden="true" className="shrink-0 text-muted" size={12} />
                    <span className="truncate font-mono text-[12px] text-ink">{item.name}</span>
                  </span>
                  {confirming === item.name ? (
                    <span className="flex shrink-0 items-center gap-1.5">
                      <button
                        className="inline-flex h-7 items-center rounded-md bg-red-600 px-2 text-[11px] font-semibold text-white transition hover:bg-red-700 disabled:opacity-50"
                        disabled={Boolean(busy)}
                        type="button"
                        onClick={() => remove(item.name)}
                      >
                        {busy === `remove:${item.name}` ? "Removing…" : `Remove ${item.name}`}
                      </button>
                      <button className={SMALL_BUTTON_CLASS} disabled={Boolean(busy)} type="button" onClick={() => setConfirming("")}>
                        Keep
                      </button>
                    </span>
                  ) : (
                    <span className="flex shrink-0 items-center gap-1.5">
                      <button
                        className={SMALL_BUTTON_CLASS}
                        disabled={Boolean(busy)}
                        title={`Replace the saved value of ${item.name}`}
                        type="button"
                        onClick={() => showForm({ name: item.name, replace: true })}
                      >
                        Replace
                      </button>
                      <button
                        aria-label={`Remove ${item.name}`}
                        className="grid h-7 w-7 place-items-center rounded-md border border-line bg-white text-muted transition hover:border-red-200 hover:bg-red-50 hover:text-red-700 disabled:opacity-50"
                        disabled={Boolean(busy)}
                        title={`Remove ${item.name}`}
                        type="button"
                        onClick={() => setConfirming(item.name)}
                      >
                        <Trash2 size={13} />
                      </button>
                    </span>
                  )}
                </div>
                <p className="mt-0.5 text-[11px] leading-4 text-muted">
                  {[
                    formatSaved(item.updatedAt),
                    item.inSecretsFolder ? "Also in the secrets folder; the saved value wins." : "",
                    item.inEnvironment ? "Also set in the environment; the saved value wins." : "",
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </p>
              </li>
            ))}
          </ul>
        ) : null}
      </div>

      {folder.length ? (
        <div className="space-y-1.5">
          <h4 className="text-xs font-semibold text-slate-700">{SECRETS_TEXT.folder}</h4>
          <p className="text-xs leading-5 text-muted">
            {SECRETS_TEXT.folderHelp}
          </p>
          <ul aria-label="Secrets folder secrets" className="space-y-1">
            {folder.map((item) => (
              <li key={item.name} className="rounded-lg border border-line px-2.5 py-1.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="flex min-w-0 items-center gap-1.5">
                    <FileKey aria-hidden="true" className="shrink-0 text-muted" size={12} />
                    <span className="truncate font-mono text-[12px] text-ink">{item.name}</span>
                  </span>
                  <SecretStatusPill status="secrets folder" />
                </div>
                <p className="mt-0.5 truncate text-[11px] leading-4 text-muted">
                  {[item.file, item.alsoSaved ? "Also saved in the keychain, which wins." : ""].filter(Boolean).join(" · ")}
                </p>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {form ? (
        <SecretForm
          key={`${form.name}:${form.replace}`}
          busy={busy === "save"}
          initialName={form.name}
          replace={form.replace}
          onCancel={() => showForm(null)}
          onSave={save}
        >
          {alert}
        </SecretForm>
      ) : (
        <button
          className={SMALL_BUTTON_CLASS}
          disabled={Boolean(busy)}
          type="button"
          onClick={() => showForm({ name: "", replace: false })}
        >
          <Plus size={12} />
          {SECRETS_TEXT.add}
        </button>
      )}
      {!form && alert}
    </section>
  );
}
