import { useEffect, useId, useRef, useState } from "react";
import { ExternalLink, KeyRound } from "lucide-react";
import { apiUrl } from "../lib/api.js";
import { settingsReadKey, useSettingsRead } from "../lib/settingsReads.js";
import { usageDashboardUrl } from "../lib/usage.js";
import SettingsSkeleton from "./SettingsSkeleton.jsx";

export const CONFIGURE_USAGE_REPORTING = "Configure usage reporting";

async function loadCredentials(provider, profile) {
  const query = new URLSearchParams({ provider });
  if (profile) query.set("profile", profile);
  const response = await fetch(apiUrl(`/usage/credentials?${query}`));
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Could not load reporting settings.");
  return data;
}

export default function UsageCredentials({ provider, profile, onSaved }) {
  const [open, setOpen] = useState(false);
  return <div className="usage-credentials">
    <button className="usage-configure" type="button" aria-expanded={open} onClick={() => setOpen(value => !value)}>
      <KeyRound size={13} aria-hidden="true" />{open ? "Close reporting settings" : CONFIGURE_USAGE_REPORTING}
    </button>
    {open ? <CredentialForm provider={provider} profile={profile} onSaved={onSaved} /> : null}
  </div>;
}

function CredentialForm({ provider, profile, onSaved }) {
  const [config, setConfig] = useState(null);
  const [draft, setDraft] = useState({});
  const [remove, setRemove] = useState([]);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const request = useRef(null);
  const id = useId();

  // Typing in the form before the refresh answers keeps what was typed.
  const touched = useRef(false);
  function acceptConfig(data, { keepDraft = false } = {}) {
    setConfig(data);
    if (keepDraft && touched.current) return;
    touched.current = false;
    setDraft(Object.fromEntries(data.fields.map(field => [field.name, field.secret ? "" : field.value || ""])));
    setRemove([]);
  }

  // The form shows its last answer at once, in memory only, and refreshes behind it.
  // No answer holds a saved secret: secret fields only say whether one is saved.
  const read = useSettingsRead(settingsReadKey("usage-credentials", provider, profile), () => loadCredentials(provider, profile),
    data => acceptConfig(data, { keepDraft: true }), { saving, shown: config });
  useEffect(() => () => request.current?.abort(), []);

  async function save(event) {
    event.preventDefault();
    if (saving || !config?.storage_available) return;
    setSaving(true);
    setError("");
    setSaved(false);
    const controller = new AbortController();
    request.current = controller;
    const values = Object.fromEntries(config.fields
      .filter(field => !remove.includes(field.name) && (!field.secret || draft[field.name] !== ""))
      .map(field => [field.name, draft[field.name]]));
    try {
      const response = await fetch(apiUrl("/usage/credentials"), {
        method: "POST", signal: controller.signal, headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider, profile, values, remove }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Could not save reporting settings.");
      if (!controller.signal.aborted) {
        acceptConfig(data);
        setSaved(true);
        void onSaved();
      }
    } catch (failure) {
      if (!controller.signal.aborted) setError(failure.message || "Could not save reporting settings.");
    } finally {
      if (!controller.signal.aborted) setSaving(false);
    }
  }

  const helpUrl = usageDashboardUrl(config?.help_url);
  return <form className="usage-credential-form" aria-label="Usage reporting settings" onSubmit={save}>
    {!config && !read.error ? <SettingsSkeleton label="Loading reporting settings…" rows={3} /> : null}
    {error || read.error ? <p className="usage-error" role="alert">{error || read.error}</p> : null}
    {config ? <>
      <p>{config.description}</p>
      <p className="usage-credential-scope">{profile ? `Reporting for profile ${profile}.` : "Reporting for the default account."} Saved secrets stay in your operating system&apos;s credential store.</p>
      {!config.storage_available ? <p className="usage-error" role="alert">{config.storage_error || "The operating system credential store is unavailable. Unlock it to configure reporting."}</p> : null}
      <fieldset disabled={saving || !config.storage_available}>
        {config.fields.map(field => <div className="usage-credential-field" key={field.name}>
          <label htmlFor={`${id}-${field.name}`}>{field.label}{field.secret ? <span>{field.configured ? "Saved" : "Not saved"}</span> : null}</label>
          <input id={`${id}-${field.name}`} name={field.name} type={field.secret ? "password" : "text"}
            autoComplete="off" spellCheck={false} value={draft[field.name] ?? ""} disabled={remove.includes(field.name)}
            placeholder={field.secret && field.configured ? "Leave blank to keep the saved credential" : undefined}
            aria-describedby={field.help ? `${id}-${field.name}-help` : undefined}
            onChange={event => { touched.current = true; setDraft(value => ({ ...value, [field.name]: event.target.value })); setSaved(false); }} />
          {field.help ? <p id={`${id}-${field.name}-help`} className="usage-field-help">{field.help}</p> : null}
          {field.secret && field.configured ? <label className="usage-remove-credential">
            <input type="checkbox" checked={remove.includes(field.name)} onChange={event => {
              touched.current = true;
              setRemove(value => event.target.checked ? [...value, field.name] : value.filter(name => name !== field.name));
              setDraft(value => ({ ...value, [field.name]: "" }));
              setSaved(false);
            }} />Remove saved {field.label.toLowerCase()}
          </label> : null}
        </div>)}
        <button className="usage-save-credentials" type="submit">{saving ? "Saving…" : "Save reporting settings"}</button>
      </fieldset>
      {saved ? <p role="status" className="usage-credential-saved">Reporting settings saved. Usage is refreshing.</p> : null}
      {helpUrl ? <a href={helpUrl} target="_blank" rel="noreferrer">Reporting setup guide <ExternalLink size={12} aria-hidden="true" /></a> : null}
    </> : null}
  </form>;
}
