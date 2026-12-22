import { useState } from "react";
import { apiJson } from "../lib/api";
import { SETTINGS_LOADERS, settingsReadKey, useSettingsRead } from "../lib/settingsReads.js";
import { useConfirm } from "./ConfirmDialog.jsx";
import SettingsSkeleton from "./SettingsSkeleton.jsx";

const DEFAULT_LOCAL_SERVER_URL = "http://127.0.0.1:11434/v1";

export const SERVER_TEXT = {
  description: "Workflow agent nodes can use a model server you run, such as Ollama, llama.cpp or LM Studio, through its OpenAI-compatible API. Raticode doesn't install a server or download models. Calls cost $0 in usage totals.",
  addTitle: "Add a local model server",
  addressHelp: `Ollama uses ${DEFAULT_LOCAL_SERVER_URL}, llama.cpp's llama-server http://127.0.0.1:8080/v1 and LM Studio http://127.0.0.1:1234/v1.`,
  profile: "Profile name",
  address: "Server address",
  add: "Add server",
  check: "Check server",
  profileLabel: "Local model server profile name",
  addressLabel: "Local model server address",
  remove: "Remove",
  removeConfirm: "Remove server",
};

// The question Remove asks: which server, what stops working, and that its key stays.
function removeServerQuestion(profile) {
  const name = profile.name;
  const question = `Remove the local model server ${name} (${profile.api_base_url})? Agent nodes with profile: ${name} stop passing their pre-run check until you add it again.`;
  return profile.api_key_secret ? `${question} Its saved key stays in Settings › Secrets.` : question;
}

// Mirrors is_loopback_base_url in gofer/core/provider_profiles.py. The backend decides;
// this only picks which fields and warning the form shows while the user types.
export function isLoopbackAddress(address) {
  let host;
  try { host = new URL(address).hostname.toLowerCase().replace(/\.$/, ""); } catch { return false; }
  if (host === "localhost" || host.endsWith(".localhost")) return true;
  if (host === "[::1]") return true;
  return /^127(?:\.\d{1,3}){3}$/.test(host);
}

export function keySecretName(profileName) {
  const base = profileName.toUpperCase().replace(/[^A-Z0-9_]/g, "_").replace(/^([^A-Z_])/, "_$1");
  return `${base || "LOCAL_MODEL"}_API_KEY`;
}

// Local model servers (Ollama, llama.cpp, LM Studio) are provider profiles for workflow
// agent nodes. Raticode doesn't install one; this card points profiles at one the user runs.
// A key for a server on another computer goes to the keychain as a workflow secret and is
// never shown again. Inside Settings > Providers the card sits in a group that supplies its
// heading (labelledBy) and wants the server list for its one-line summary (onProfilesChange).
export default function LocalModelServerSettings({ labelledBy = "", onProfilesChange } = {}) {
  const [profiles, setProfiles] = useState(null);
  const [takenNames, setTakenNames] = useState([]);
  const [name, setName] = useState("ollama");
  const [address, setAddress] = useState(DEFAULT_LOCAL_SERVER_URL);
  const [key, setKey] = useState("");
  const [keyChoice, setKeyChoice] = useState("");
  const [secrets, setSecrets] = useState(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [checks, setChecks] = useState({});
  const [confirm, confirmDialog] = useConfirm();

  const request = (path, options = {}) => apiJson(path, { ...options, failure: "Local model server settings couldn't be saved." });
  function show(payload) {
    const all = Array.isArray(payload?.profiles) ? payload.profiles : [];
    const local = all.filter(profile => profile.local);
    setTakenNames(all.map(profile => profile.name));
    setProfiles(local);
    onProfilesChange?.(local);
  }
  // The card shows the last list at once and refreshes behind it.
  const read = useSettingsRead(settingsReadKey("profiles"), SETTINGS_LOADERS.profiles, show, { saving: Boolean(busy) });
  // After a change, a new read whose answer also becomes the copy.
  const load = read.reload;

  async function check(profileName) {
    setBusy(`check:${profileName}`);
    try {
      const payload = await request(`/provider/profiles/${encodeURIComponent(profileName)}/check`, { method: "POST", body: {} });
      setChecks(current => ({ ...current, [profileName]: payload.check }));
    } catch (failure) {
      setChecks(current => ({ ...current, [profileName]: { reachable: false, error: failure.message } }));
    } finally { setBusy(""); }
  }
  const remote = address.trim() !== "" && !isLoopbackAddress(address.trim());
  const secretName = remote && name.trim() ? keySecretName(name.trim()) : "";
  const secretRead = useSettingsRead(
    remote ? settingsReadKey("secrets", "") : null,
    () => request("/rattish/secrets"),
    setSecrets,
    { saving: busy === "add", shown: secrets },
  );
  const hasSavedKey = payload => payload?.secrets?.some(item => item.name === secretName);
  const saved = hasSavedKey(secrets);
  const reuse = saved && keyChoice === "reuse";
  const replace = saved && keyChoice === "replace";
  const needsKey = remote && (!saved || replace);
  const canAdd = name.trim() && address.trim() && (!remote || reuse || (needsKey && key.trim()));

  function chooseKey(choice) {
    setKeyChoice(choice);
    setKey("");
    setError("");
  }

  async function add(event) {
    event.preventDefault();
    const profileName = name.trim();
    if (!canAdd || busy) return;
    setError("");
    if (takenNames.includes(profileName)) { setError(`A provider profile named ${profileName} already exists. Choose another name.`); return; }
    setBusy("add");
    try {
      const profile = { name: profileName, subscription: "openai_api", local: true, api_base_url: address.trim() };
      if (remote) {
        profile.api_key_secret = secretName;
        profile.api_key_source = "keychain";
        if (!reuse) {
          const body = { name: secretName, value: key };
          if (replace) body.replace = true;
          try {
            setSecrets(await request("/rattish/secrets", { method: "POST", body }));
          } catch (failure) {
            if (failure.status !== 409) throw failure;
            // Offer reuse only if the refreshed list contains the name. Otherwise
            // keep the keychain recovery instructions from the conflict.
            chooseKey("");
            if (!hasSavedKey(await secretRead.reload())) throw failure;
            return;
          }
        }
        // The secret stays saved even if the profile is refused or later removed.
        chooseKey("");
      }
      await request("/provider/profiles", { method: "POST", body: profile });
      await load();
      setBusy("");
      await check(profileName);
    } catch (failure) {
      setError(failure.message || "The local model server profile couldn't be saved.");
    } finally { setBusy(""); }
  }
  async function remove(profile) {
    const profileName = profile.name;
    if (!await confirm({ confirmLabel: SERVER_TEXT.removeConfirm, danger: true, message: removeServerQuestion(profile) })) return;
    setBusy(`remove:${profileName}`);
    setError("");
    try {
      await request(`/provider/profiles/${encodeURIComponent(profileName)}`, { method: "DELETE" });
      setChecks(current => { const next = { ...current }; delete next[profileName]; return next; });
      await load();
    } catch (failure) { setError(failure.message || "The profile couldn't be removed."); }
    finally { setBusy(""); }
  }

  const input = "mt-1 w-full rounded border border-line bg-white px-2 py-1.5 text-xs text-ink";
  return <section aria-labelledby={labelledBy || "local-model-servers-heading"} className={labelledBy ? "space-y-2" : "space-y-2 border-t border-line pt-3"}>
    {labelledBy ? null : <h3 id="local-model-servers-heading" className="text-xs font-semibold">Local model servers</h3>}
    <p className="text-xs text-muted">{SERVER_TEXT.description}</p>
    {profiles === null && !error && !read.error ? <SettingsSkeleton label="Loading local model servers…" rows={1} rowHeight={16} /> : null}
    {(profiles ?? []).map(profile => {
      const result = checks[profile.name];
      return <div key={profile.name} className="space-y-1 rounded border border-line p-2">
        <div className="flex items-center justify-between gap-3">
          <h4 className="text-xs font-semibold">{profile.name}</h4>
          <span className="text-xs text-muted">{profile.loopback ? "On this computer" : "On another computer"}</span>
        </div>
        <p className="break-all text-xs text-muted">{profile.api_base_url}</p>
        {profile.warning ? <p className="text-xs text-amber-700">Warning: {profile.warning}</p> : null}
        <div className="flex flex-wrap gap-3">
          <button type="button" className="text-xs font-semibold text-brand disabled:opacity-50" disabled={Boolean(busy)} onClick={() => check(profile.name)}>{busy === `check:${profile.name}` ? "Checking server…" : SERVER_TEXT.check}</button>
          <button type="button" className="text-xs font-semibold text-red-700 disabled:opacity-50" disabled={Boolean(busy)} onClick={() => remove(profile)}>{busy === `remove:${profile.name}` ? "Removing…" : SERVER_TEXT.remove}</button>
        </div>
        {result ? result.reachable
          ? <p role="status" className="text-xs text-muted">{result.models?.length ? `The server answered. Models: ${result.models.join(", ")}` : "The server answered but lists no models. Load or pull one in the server first."}</p>
          : <p role="alert" className="text-xs text-red-700">{result.error}</p> : null}
        <p className="text-xs text-muted">In an agent node, use <code>provider: openai-api</code>, <code>profile: {profile.name}</code> and a <code>model</code> the server lists.</p>
      </div>;
    })}
    <form className="space-y-2" onSubmit={add}>
      <h4 className="text-xs font-semibold">{SERVER_TEXT.addTitle}</h4>
      <label className="block text-xs text-muted">{SERVER_TEXT.profile}
        <input aria-label={SERVER_TEXT.profileLabel} className={input} value={name} disabled={Boolean(busy)} onChange={event => { setName(event.target.value); chooseKey(""); }} />
      </label>
      <label className="block text-xs text-muted">{SERVER_TEXT.address}
        <input aria-label={SERVER_TEXT.addressLabel} className={input} spellCheck={false} placeholder={DEFAULT_LOCAL_SERVER_URL} value={address} disabled={Boolean(busy)} onChange={event => { setAddress(event.target.value); chooseKey(""); }} />
      </label>
      <p className="text-xs text-muted">{SERVER_TEXT.addressHelp}</p>
      {remote ? <>
        <p role="note" className="text-xs text-amber-700">{"Warning: this address isn't on this computer. Prompts and replies travel over the network, so the server needs an API key. Use HTTPS or a network you trust."}</p>
        {saved ? <fieldset className="min-w-0 space-y-1.5 text-xs" disabled={Boolean(busy)}>
          <legend className="break-words font-medium">{secretName} is already saved.</legend>
          <label className="flex items-center gap-2">
            <input type="radio" name="server-key" checked={reuse} onChange={() => chooseKey("reuse")} />
            Use saved key
          </label>
          <label className="flex items-center gap-2">
            <input type="radio" name="server-key" checked={replace} onChange={() => chooseKey("replace")} />
            Replace saved key
          </label>
          {replace ? <p className="text-amber-700">This changes the key for every workflow and server that uses it.</p> : null}
        </fieldset> : null}
        {needsKey ? <label className="block text-xs text-muted">{replace ? "New API key" : "API key"}
          <input aria-label="Local model server API key" type="password" autoComplete="off" spellCheck={false} className={input} placeholder="Saved in the system keychain" value={key} disabled={Boolean(busy)} onChange={event => setKey(event.target.value)} />
        </label> : null}
        {secretName && !saved ? <p className="break-words text-xs text-muted">This profile uses the workflow secret {secretName}.</p> : null}
      </> : null}
      <button type="submit" className="rounded border border-line px-2 py-1.5 text-xs font-semibold text-brand disabled:opacity-50"
        disabled={Boolean(busy) || !canAdd}>{busy === "add" ? "Adding…" : SERVER_TEXT.add}</button>
    </form>
    {error || read.error || secretRead.error ? <p role="alert" className="break-words text-xs leading-5 text-red-600">{error || read.error || secretRead.error}</p> : null}
    {confirmDialog}
  </section>;
}
