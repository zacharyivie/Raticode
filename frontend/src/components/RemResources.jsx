import { useComputerPreview } from "../lib/useComputerPreview.js";
import { Fragment, lazy, Suspense, useEffect, useId, useRef, useState } from "react";
import { AppWindow, BookOpen, MousePointerClick, Eraser, FolderOpen, Globe, KeyRound, Network, Pencil, Plug, Plus, Search, Terminal, Trash2, Wrench, X } from "lucide-react";
import { DEFAULT_REM_RESOURCES, remResourceError } from "../lib/remResources.js";
import { listMcpTools, mcpArgumentSummary, mcpToolsQuery } from "../lib/mcpTools.js";
import { editRemLibrary, refreshRemLibrary, skillKey, useRemLibrary } from "../lib/remLibrary.js";
import { apiJson } from "../lib/api.js";
import SteadySpinner from "./SteadySpinner.jsx";
import { SecretStatusPill } from "./SecretStatusPill.jsx";
import { useConfirm } from "./ConfirmDialog.jsx";
import { IconAction, ToolRow, ToolSection } from "./RemToolRows.jsx";
import { useRovingChoice } from "../lib/useRovingChoice.js";

export const RESOURCE_TEXT = {
  commands: "Run commands",
  commandsHelp: "Shell commands, scripts and tests",
  web: "Search the web",
  webHelp: "Look up and read web pages",
  agents: "Subagents",
  agentsHelp: "Hand parts of a task to helper agents",
  browser: "Browser",
  browserHelp: "Open and test pages in the browser chosen in Settings > Browser",
  computer: "Computer",
  computerHelp: "Your screen, mouse and keyboard (RT Computer Use)",
};

const SecondBrainResources = lazy(() => import("./SecondBrainResources.jsx"));

export { DEFAULT_REM_RESOURCES, remResourceError, remToolSummary } from "../lib/remResources.js";

const ORIGINS = { raticode: "Raticode", agents: "Agents", claude: "Claude", codex: "Codex", added: "Folder" };
const SEARCH_THRESHOLD = 8;
const baseName = (path = "") => skillKey(path).split(/[\\/]/).pop() || path;
const serverDetail = (server) => server.description || (server.type === "stdio"
  ? [server.command, ...(server.args || [])].join(" ")
  : server.url);
const serverRowKey = (row) => `${row.kind}:${row.server.name}`;
// keyWarning comes from the library's answer (gofer.core.mcp_secrets.mcp_key_exposure),
// such as "its URL has a query parameter named api_key".
export function serverKeyWarning(server = {}) {
  const reason = String(server.keyWarning || "");
  if (!reason) return "";
  return `${reason[0].toUpperCase()}${reason.slice(1)}, so the key shows in plain text. Edit the server and move it to Keys from workflow secrets.`;
}
// secretStatus also comes from the library's answer: each named secret and where a turn
// would read it. A missing one leaves the server out of every Rem thread's turn.
export function serverSecretWarnings(server = {}) {
  return Object.entries(server.secretStatus || {})
    .filter(([, status]) => status === "missing")
    .map(([name]) => `${name} isn't saved, so Rem threads leave this server out.`);
}
// Sizes as the operating system's file manager shows them (1 MB = 1,000,000 bytes).
export function cacheSizeText(bytes = 0) {
  if (bytes < 1000) return `${bytes} bytes`;
  const units = ["KB", "MB", "GB"];
  let value = bytes / 1000;
  let unit = 0;
  while (value >= 1000 && unit < units.length - 1) { value /= 1000; unit += 1; }
  return `${value.toFixed(1)} ${units[unit]}`;
}
const serverLink = (server) => ({ name: server.name, type: server.type || "http", url: server.url || "", command: server.command || "", args: server.args || [], enabled: true, library: true });

// Thread selections reference Raticode's shared library. Entries that exist only
// in this selection (older threads, or an unavailable library) remain editable.
function remToolRows(config, library) {
  const librarySkills = library.skills || [];
  const libraryServers = library.mcpServers || [];
  const skillKeys = new Set(librarySkills.map((skill) => skillKey(skill.path)));
  const serverNames = new Set(libraryServers.map((server) => server.name));
  const skills = [
    ...librarySkills.map((skill) => ({ kind: "library", skill, selected: config.skills.find((item) => skillKey(item.path) === skillKey(skill.path)) })),
    ...config.skills.filter((item) => !skillKeys.has(skillKey(item.path))).map((item) => ({ kind: "thread", skill: item, selected: item })),
  ];
  const servers = [
    ...libraryServers.map((server) => ({ kind: "library", server, selected: config.mcpServers.find((item) => item.name === server.name) })),
    ...config.mcpServers.filter((item) => !serverNames.has(item.name)).map((item) => ({ kind: serverRowKind(item, library), server: item, selected: item })),
  ];
  return { skills, servers };
}

function serverRowKind(item, library) {
  if (!item.library) return "thread";
  // Until the library loads, show linked servers from their saved copy.
  if (!library.loaded) return "library";
  return library.error ? "thread" : "removed";
}

export default function RemResources({ value = DEFAULT_REM_RESOURCES, onChange, live = false, memory }) {
  const config = { ...DEFAULT_REM_RESOURCES, ...value };
  const computerPreview = useComputerPreview();
  const library = useRemLibrary({ live });
  const libraryReady = library.loaded && !library.error;
  const [query, setQuery] = useState("");
  const [form, setForm] = useState(null);
  const [failure, setFailure] = useState("");
  const [notice, setNotice] = useState("");
  const { toolLists, showTools, hideTools } = useServerTools();
  const [confirm, confirmDialog] = useConfirm();
  const update = (patch) => onChange({ ...config, ...patch });
  const { skills, servers } = remToolRows(config, library);
  const needle = query.trim().toLowerCase();
  const matches = (...fields) => !needle || fields.some((field) => String(field || "").toLowerCase().includes(needle));
  const visibleSkills = skills.filter(({ skill }) => matches(skill.name, skill.description, skill.path));
  const visibleServers = servers.filter(({ server }) => matches(server.name, server.description, server.url, server.command));
  const issue = remResourceError(config);

  const setSkill = (row, on) => {
    if (row.kind === "thread") {
      update({ skills: config.skills.map((item) => item === row.selected ? { ...item, enabled: on } : item) });
    } else if (on) {
      update({ skills: row.selected ? config.skills.map((item) => item === row.selected ? { ...item, enabled: true } : item) : [...config.skills, { path: row.skill.path, enabled: true }] });
    } else {
      update({ skills: config.skills.filter((item) => item !== row.selected) });
    }
  };
  const setServer = (row, on) => {
    if (row.kind !== "library") {
      update({ mcpServers: config.mcpServers.map((item) => item === row.selected ? { ...item, enabled: on } : item) });
    } else if (on) {
      const link = serverLink(row.server);
      update({ mcpServers: row.selected ? config.mcpServers.map((item) => item === row.selected ? link : item) : [...config.mcpServers, link] });
    } else {
      update({ mcpServers: config.mcpServers.filter((item) => item !== row.selected) });
    }
  };

  const addSkill = async (path) => {
    if (libraryReady) await editRemLibrary({ action: "add_skill", path });
    if (!config.skills.some((item) => skillKey(item.path) === skillKey(path))) update({ skills: [...config.skills, { path, enabled: true }] });
    setForm(null);
  };
  const saveServer = async (server, original) => {
    if (original) hideTools(original.server.name);
    const others = config.mcpServers.filter((item) => item !== original?.selected);
    if (libraryReady) {
      await editRemLibrary({ action: "save_mcp", server, replace: original?.kind === "library" ? original.server.name : undefined });
      // Adding turns the server on here; editing keeps this thread's choice.
      const keep = !original || original.selected;
      update({ mcpServers: [...others.filter((item) => item.name !== server.name), ...(keep ? [serverLink(server)] : [])] });
    } else {
      const issue = remResourceError({ mcpServers: [...others, server] });
      if (issue) throw new Error(issue);
      const definition = { name: server.name, type: server.type, url: server.url || "", command: server.command || "", args: server.args || [] };
      update({ mcpServers: [...others, { ...definition, enabled: original?.selected?.enabled ?? true }] });
    }
    setForm(null);
  };
  // Removing from the shared library reaches every thread, so it asks first. A
  // "This thread" or "Removed" row changes only this selection and goes at once.
  const removeServer = async (row) => {
    if (row.kind === "library" && !await confirm({
      message: `Remove ${row.server.name} from Raticode? Every thread that has it on loses it from its next message${row.server.type === "stdio" ? ", and its downloaded packages are deleted" : ""}.`,
      confirmLabel: `Remove ${row.server.name}`,
      danger: true,
    })) return;
    hideTools(row.server.name);
    if (row.kind === "library") await editRemLibrary({ action: "remove_mcp", name: row.server.name });
    update({ mcpServers: config.mcpServers.filter((item) => item !== row.selected) });
  };
  // mcp-tool steps keep a local server's downloaded packages between starts.
  const clearCache = async (row) => {
    const { cacheCleared = 0 } = await editRemLibrary({ action: "clear_mcp_cache", name: row.server.name });
    setNotice(cacheCleared
      ? `Cleared ${cacheSizeText(cacheCleared)} from ${row.server.name}'s package cache. Its next start in a workflow downloads its packages again.`
      : `${row.server.name}'s package cache is already empty.`);
  };
  // Threads read a skill from its folder, so one that has it on keeps it until removed there.
  const removeSkill = async (row) => {
    if (row.kind === "library" && row.skill.registered && !await confirm({
      message: `Remove ${row.skill.name} from Raticode? Threads can't turn it on any more, and threads that have it on keep it until you remove it there. Its folder and SKILL.md stay on disk.`,
      confirmLabel: `Remove ${row.skill.name}`,
      danger: true,
    })) return;
    if (row.kind === "library" && row.skill.registered) await editRemLibrary({ action: "remove_skill", path: row.skill.path });
    update({ skills: config.skills.filter((item) => item !== row.selected) });
  };
  const run = (action) => (...args) => {
    setFailure("");
    setNotice("");
    return action(...args).catch((error) => {
      if (form) setForm((current) => current && { ...current, error: error.message });
      else setFailure(error.message);
    });
  };

  const enabledSkills = config.skills.filter((skill) => skill.enabled !== false).length;
  const enabledServers = config.mcpServers.filter((server) => server.enabled !== false).length;

  return <div className="rem-tools">
    {issue || failure ? <p role="alert" className="rem-tools__alert">{issue || failure}</p> : null}
    {notice ? <p role="status" className="rem-tools__note">{notice}</p> : null}
    {skills.length + servers.length > SEARCH_THRESHOLD ? <label className="rem-tools__search">
      <Search aria-hidden="true" size={14} />
      <input aria-label="Filter skills and MCP servers" placeholder="Filter skills and servers" value={query} onChange={(event) => setQuery(event.target.value)} />
    </label> : null}

    <ToolSection title="Built-in">
      <ToolRow icon={Terminal} title={RESOURCE_TEXT.commands} detail={RESOURCE_TEXT.commandsHelp} checked={config.shell} onChange={(shell) => update({ shell })} />
      <ToolRow icon={Globe} title={RESOURCE_TEXT.web} detail={RESOURCE_TEXT.webHelp} checked={config.web} onChange={(web) => update({ web })} />
      <ToolRow icon={Network} title={RESOURCE_TEXT.agents} detail={RESOURCE_TEXT.agentsHelp} checked={config.agents} onChange={(agents) => update({ agents })} />
      <ToolRow icon={AppWindow} title={RESOURCE_TEXT.browser} detail={RESOURCE_TEXT.browserHelp} checked={config.browser} onChange={(browser) => update({ browser })} />
      {computerPreview || config.computer ? <ToolRow icon={MousePointerClick} title={RESOURCE_TEXT.computer} detail={RESOURCE_TEXT.computerHelp} checked={Boolean(config.computer)} onChange={(computer) => update({ computer })} /> : null}
    </ToolSection>

    {/* Settings > Memory turns Second Brain on before brains can be chosen here. */}
    {memory?.secondBrainEnabled ? <Suspense fallback={null}><SecondBrainResources resources={config} legacyRoot={memory.secondBrainRoot} onChange={(disabledSecondBrains) => update({ secondBrains: undefined, disabledSecondBrains })} /></Suspense> : null}

    <ToolSection title="Skills" summary={skills.length ? `${enabledSkills} on` : ""} action={<IconAction label="Add skill" icon={Plus} onClick={() => setForm({ type: "skill" })} />}>
      {form?.type === "skill" ? <SkillForm error={form.error} onCancel={() => setForm(null)} onSubmit={run(addSkill)} /> : null}
      {visibleSkills.map((row) => { const on = row.selected ? row.selected.enabled !== false : false; return <ToolRow
        key={`${row.kind}:${row.skill.path}`}
        icon={BookOpen}
        title={row.kind === "library" ? row.skill.name : baseName(row.skill.path) || "Unnamed skill"}
        detail={row.kind === "library" ? (row.skill.available ? row.skill.description || row.skill.path : "SKILL.md is missing") : row.skill.path}
        // An enabled skill belongs to Rem for every provider; off, it shows the folder it came from.
        badge={row.kind !== "library" ? "This thread" : on ? "Rem" : ORIGINS[row.skill.origin]}
        checked={on}
        disabled={row.kind === "library" && !row.skill.available && !row.selected}
        onChange={(on) => setSkill(row, on)}
        actions={row.kind === "thread" || (row.skill.registered && row.skill.origin === "added") ? <IconAction danger label={`Remove skill ${row.kind === "library" ? row.skill.name : baseName(row.skill.path)}`} icon={Trash2} onClick={run(() => removeSkill(row))} /> : null}
      />; })}
      {!skills.length && form?.type !== "skill" ? <li className="rem-tools__empty">No skills yet. Ask Rem to write one, or add a folder that contains a SKILL.md.</li> : null}
    </ToolSection>

    <ToolSection title="MCP servers" summary={servers.length ? `${enabledServers} on` : ""} action={<IconAction label="Add MCP server" icon={Plus} onClick={() => setForm({ type: "server" })} />}>
      {form?.type === "server" && !form.key ? <ServerForm allowSecrets={libraryReady} error={form.error} onCancel={() => setForm(null)} onSubmit={run((server) => saveServer(server))} /> : null}
      {/* Rows are rebuilt on every render, so the edited row is found by its key. */}
      {visibleServers.map((row) => form?.type === "server" && form.key === serverRowKey(row)
        ? <ServerForm key={`edit:${row.server.name}`} initial={row.server} allowSecrets={libraryReady && row.kind === "library"} error={form.error} onCancel={() => setForm(null)} onSubmit={run((server) => saveServer(server, row))} />
        : <Fragment key={serverRowKey(row)}><ToolRow
          icon={Plug}
          title={row.server.name || "Unnamed server"}
          detail={row.kind === "removed" ? "Removed from Raticode. Turn off or remove." : serverDetail(row.server)}
          warning={row.kind === "library" ? [serverKeyWarning(row.server), ...serverSecretWarnings(row.server)] : ""}
          badge={row.kind === "library" ? (row.server.type === "stdio" ? "Local" : "HTTP") : row.kind === "removed" ? "Removed" : "This thread"}
          checked={row.selected ? row.selected.enabled !== false : false}
          disabled={row.kind === "removed" && row.selected?.enabled === false}
          onChange={(on) => setServer(row, on)}
          actions={<>
            {row.kind === "library" && libraryReady ? <ServerToolsAction name={row.server.name} shown={Boolean(toolLists[row.server.name])} onShow={showTools} onHide={hideTools} /> : null}
            {row.kind !== "removed" ? <IconAction label={`Edit server ${row.server.name}`} icon={Pencil} onClick={() => setForm({ type: "server", key: serverRowKey(row) })} /> : null}
            {row.kind === "library" && row.server.type === "stdio" && libraryReady ? <IconAction label={`Clear package cache for ${row.server.name}`} icon={Eraser} onClick={run(() => clearCache(row))} /> : null}
            <IconAction danger label={`Remove server ${row.server.name}`} icon={Trash2} onClick={run(() => removeServer(row))} />
          </>}
        />
        {row.kind === "library" && libraryReady && toolLists[row.server.name] ? <ServerTools name={row.server.name} listing={toolLists[row.server.name]} onRetry={showTools} /> : null}
        </Fragment>)}
      {!servers.length && form?.type !== "server" ? <li className="rem-tools__empty">No MCP servers yet. Ask Rem to connect one, or add an HTTP endpoint or local program.</li> : null}
    </ToolSection>

    {confirmDialog}
    {library.error ? <p className="rem-tools__note">{library.error} Items you add here apply to this selection only.</p> : <p className="rem-tools__note">Rem can set up skills and MCP servers for you. New ones appear here, off until you turn them on.</p>}
  </div>;
}

// Each library server's tool list, by name: tools is null while the server starts.
function useServerTools() {
  const [toolLists, setToolLists] = useState({});
  // A newer request, or hiding the list, makes an older answer stale.
  const requests = useRef({});
  const showTools = (name) => {
    const request = (requests.current[name] || 0) + 1;
    requests.current[name] = request;
    setToolLists((current) => ({ ...current, [name]: { tools: null, error: "" } }));
    // A provider starts a thread's servers with full network, so this check does too.
    // The sandbox stays on.
    listMcpTools(mcpToolsQuery({ server: name, network: "any" }))
      .then((tools) => ({ tools, error: "" }), (error) => ({ tools: null, error: error.message }))
      .then((listing) => {
        if (requests.current[name] === request) setToolLists((current) => ({ ...current, [name]: listing }));
      });
  };
  const hideTools = (name) => {
    requests.current[name] = (requests.current[name] || 0) + 1;
    setToolLists((current) => {
      if (!(name in current)) return current;
      const rest = { ...current };
      delete rest[name];
      return rest;
    });
  };
  return { toolLists, showTools, hideTools };
}

function ServerToolsAction({ name, shown, onShow, onHide }) {
  return <IconAction label={`${shown ? "Hide" : "Show"} tools for ${name}`} icon={Wrench} expanded={shown} onClick={() => (shown ? onHide : onShow)(name)} />;
}

function ServerTools({ name, listing, onRetry }) {
  const { tools, error } = listing;
  return <li className="rem-tools__server-tools" aria-label={`Tools for ${name}`}>
    {error ? <div className="rem-tools__server-tools-error">
      <p role="alert">{error}</p>
      <button type="button" className="rem-tools__link" onClick={() => onRetry(name)}>Try again</button>
    </div> : tools === null ? <p role="status" className="rem-tools__server-tools-status">
      <SteadySpinner size={12} className="animate-spin motion-reduce:animate-none" aria-hidden="true" />
      Starting {name}…
    </p> : <>
      <p className="rem-tools__server-tools-count">{tools.length ? `${tools.length} ${tools.length === 1 ? "tool" : "tools"}` : "This server lists no tools."}</p>
      {tools.length ? <ul className="rem-tools__server-tools-list">
        {tools.map((tool) => <li key={tool.name} title={tool.description || undefined}>
          <span className="rem-tools__tool-name">{tool.name}</span>
          <span className="rem-tools__tool-args">{mcpArgumentSummary(tool)}</span>
        </li>)}
      </ul> : null}
    </>}
    <p className="rem-tools__field-hint">This check starts the server the way a workflow step does. A thread&apos;s provider starts it its own way.</p>
  </li>;
}

function FormError({ message }) {
  return message ? <p role="alert" className="rem-tools__form-error">{message}</p> : null;
}

function SkillForm({ error, onCancel, onSubmit }) {
  const id = useId();
  const [path, setPath] = useState("");
  const [busy, setBusy] = useState(false);
  const selectPath = window.goferDesktop?.workspace?.selectPath;
  const submit = async (event) => {
    event.preventDefault();
    if (!path.trim()) return;
    setBusy(true);
    try { await onSubmit(path.trim()); } finally { setBusy(false); }
  };
  return <li className="rem-tools__form-row"><form className="rem-tools__form" onSubmit={submit}>
    <label className="rem-tools__field" htmlFor={`${id}-path`}>Skill folder</label>
    <div className="rem-tools__field-row">
      <input id={`${id}-path`} aria-label="Skill folder" autoFocus value={path} placeholder="/path/to/skill" onChange={(event) => setPath(event.target.value)} onKeyDown={(event) => { if (event.key === "Escape") onCancel(); }} />
      {selectPath ? <IconAction label="Browse for skill folder" icon={FolderOpen} onClick={async () => { const chosen = await selectPath({ directoryOnly: true, currentPath: path }); if (chosen) setPath(chosen); }} /> : null}
    </div>
    <p className="rem-tools__field-hint">A folder with a SKILL.md. Rem can use it with any provider.</p>
    <FormError message={error} />
    <div className="rem-tools__form-actions">
      <button type="button" className="rem-tools__button" onClick={onCancel}>Cancel</button>
      <button type="submit" className="rem-tools__button is-primary" disabled={busy || !path.trim()}>Add skill</button>
    </div>
  </form></li>;
}

// Names, one per line; commas and spaces also separate them.
export function envNames(text = "") {
  return [...new Set(String(text).split(/[\s,]+/).filter(Boolean))];
}

const CONNECTIONS = [["http", "HTTP endpoint"], ["stdio", "Local program"]];
const CONNECTION_KEYS = CONNECTIONS.map(([type]) => type);
// The field each kind of server takes a workflow secret through.
const SECRET_FIELDS = {
  http: { list: "secretHeaders", key: "header", label: "Header", placeholder: "Authorization", add: "Add header" },
  stdio: { list: "secretEnv", key: "name", label: "Variable", placeholder: "GITHUB_PERSONAL_ACCESS_TOKEN", add: "Add variable" },
};

// Rows the form edits, as { key, secret } whatever the server type; empty rows are dropped.
function secretRows(server = {}, type = server.type || "http") {
  const field = SECRET_FIELDS[type];
  return (server[field.list] || []).map((item) => ({ key: item[field.key] || "", secret: item.secret || "" }));
}

function secretList(rows = [], type = "http") {
  const field = SECRET_FIELDS[type];
  return rows
    .map((row) => ({ key: row.key.trim(), secret: row.secret.trim() }))
    .filter((row) => row.key || row.secret)
    .map((row) => ({ [field.key]: row.key, secret: row.secret }));
}

// Saved workflow secret names to suggest while typing, and where each row's secret would
// be read from ("saved", "secrets folder", "environment" or "missing"). Never a value.
// The first answer comes from the library's secretStatus; a changed name is asked about
// after a pause in typing, and a save asks again at once.
const SECRET_STATUS_PAUSE_MS = 400;
function useSecretStates(enabled, secretNames, initialStatus) {
  const [listing, setListing] = useState(() => ({ names: [], status: initialStatus || {} }));
  const [reloads, setReloads] = useState(0);
  const asked = [...new Set(secretNames.map((name) => name.trim()).filter(Boolean))].sort().join(",");
  const lastAsked = useRef(null);
  useEffect(() => {
    if (!enabled) return undefined;
    let live = true;
    const typed = lastAsked.current !== null && lastAsked.current !== asked;
    lastAsked.current = asked;
    const load = () => apiJson(`/rattish/secrets?names=${encodeURIComponent(asked)}`, { failure: "" })
      .then((payload) => {
        if (!live) return;
        const saved = (payload.secrets || []).map((item) => item.name);
        const folder = (payload.folder || []).map((item) => item.name);
        setListing({ names: [...new Set([...saved, ...folder])].sort(), status: payload.status || {} });
      })
      .catch(() => {});
    const timer = typed ? window.setTimeout(load, SECRET_STATUS_PAUSE_MS) : (load(), 0);
    return () => { live = false; window.clearTimeout(timer); };
  }, [enabled, asked, reloads]);
  // A secret just saved shows Saved at once; the listing then asks again.
  const saved = (name) => {
    setListing((current) => ({ ...current, status: { ...current.status, [name]: "saved" } }));
    setReloads((count) => count + 1);
  };
  return { ...listing, saved };
}

// Saves a missing secret in the keychain from the server form, as Settings > Secrets
// does. The value goes to the backend once; no answer returns it.
function SecretValueEditor({ name, onCancel, onSaved }) {
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const save = async () => {
    if (!value || busy) return;
    setBusy(true);
    setError("");
    try {
      await apiJson("/rattish/secrets", { method: "POST", body: { name, value }, failure: `${name} couldn't be saved.` });
      setValue("");
      onSaved();
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  };
  return <div className="rem-tools__secret-save">
    <div className="rem-tools__field-row">
      <input
        aria-label={`Value for ${name}`}
        autoComplete="off"
        autoFocus
        disabled={busy}
        placeholder="Paste the value"
        spellCheck={false}
        type="password"
        value={value}
        onChange={(event) => setValue(event.target.value)}
        // Enter saves this value, not the server; Escape closes only this field.
        onKeyDown={(event) => {
          if (event.key === "Enter") { event.preventDefault(); void save(); }
          if (event.key === "Escape") { event.stopPropagation(); onCancel(); }
        }}
      />
      <button type="button" className="rem-tools__button" disabled={busy} onClick={onCancel}>Cancel</button>
      <button type="button" className="rem-tools__button is-primary" disabled={busy || !value} onClick={save}>{busy ? "Saving…" : "Save secret"}</button>
    </div>
    <p className="rem-tools__field-hint">Raticode keeps {name} in the system keychain and won&apos;t show it again.</p>
    <FormError message={error} />
  </div>;
}

function SecretRows({ id, type, rows, names, status, onSaved, onChange }) {
  const field = SECRET_FIELDS[type];
  // The row whose Save value field is open, by index.
  const [saving, setSaving] = useState(null);
  const set = (index, patch) => onChange(rows.map((row, at) => at === index ? { ...row, ...patch } : row));
  const noun = type === "http" ? "header" : "variable";
  return <>
    <span className="rem-tools__field" id={`${id}-secrets`}>Keys from workflow secrets <span>optional</span></span>
    {rows.length ? <ul className="rem-tools__secret-rows" aria-labelledby={`${id}-secrets`}>
      {rows.map((row, index) => {
        const secret = row.secret.trim();
        const state = secret ? status[secret] : undefined;
        return <li key={index} className="rem-tools__secret-row">
          <input className="rem-tools__secret-name" aria-label={`${field.label} ${index + 1}`} title={row.key || undefined} value={row.key} placeholder={field.placeholder} spellCheck={false} onChange={(event) => set(index, { key: event.target.value })} />
          <KeyRound aria-hidden="true" size={13} className="rem-tools__secret-icon" />
          <input className="rem-tools__secret-value" aria-label={`Secret for ${noun} ${index + 1}`} title={row.secret || undefined} value={row.secret} placeholder="Secret name" list={`${id}-secret-names`} spellCheck={false} onChange={(event) => set(index, { secret: event.target.value })} />
          <span className="rem-tools__secret-remove"><IconAction label={`Remove ${noun} ${row.key || index + 1}`} icon={X} onClick={() => { setSaving(null); onChange(rows.filter((_, at) => at !== index)); }} /></span>
          {state ? <span className="rem-tools__secret-state">
            <SecretStatusPill status={state} />
            {state === "missing" && saving !== index ? <button type="button" className="rem-tools__link" title={`Save ${secret} in the keychain`} onClick={() => setSaving(index)}>Save value</button> : null}
          </span> : null}
          {state === "missing" && saving === index ? <SecretValueEditor name={secret} onCancel={() => setSaving(null)} onSaved={() => { setSaving(null); onSaved(secret); }} /> : null}
        </li>;
      })}
    </ul> : null}
    <datalist id={`${id}-secret-names`}>{names.map((name) => <option key={name} value={name} />)}</datalist>
    <div><button type="button" className="rem-tools__link" onClick={() => onChange([...rows, { key: "", secret: "" }])}>{field.add}</button></div>
    <p className="rem-tools__field-hint">{type === "http"
      ? "Rem threads send each header with the secret's value. Put a key here instead of in the URL."
      : "Rem threads start the program with each variable set to the secret's value. Put a key here instead of in the arguments."}
      {" "}Save secrets in Settings &gt; Secrets or Workflow settings &gt; Secrets; only their names are kept here.</p>
  </>;
}

function ServerForm({ initial, allowSecrets = false, error, onCancel, onSubmit }) {
  const id = useId();
  const [draft, setDraft] = useState(() => ({
    name: initial?.name || "", type: initial?.type || "http", url: initial?.url || "",
    command: initial?.command || "", args: (initial?.args || []).join("\n"), env: (initial?.env || []).join("\n"), description: initial?.description || "",
    secrets: { http: secretRows(initial, "http"), stdio: secretRows(initial, "stdio") },
  }));
  const [busy, setBusy] = useState(false);
  const secretStates = useSecretStates(allowSecrets, draft.secrets[draft.type].map((row) => row.secret), initial?.secretStatus);
  const set = (patch) => setDraft((current) => ({ ...current, ...patch }));
  const setSecrets = (rows) => setDraft((current) => ({ ...current, secrets: { ...current.secrets, [current.type]: rows } }));
  const connection = useRovingChoice({ keys: CONNECTION_KEYS, selected: draft.type, onSelect: (type) => set({ type }) });
  const submit = async (event) => {
    event.preventDefault();
    setBusy(true);
    const secrets = allowSecrets ? secretList(draft.secrets[draft.type], draft.type) : [];
    const server = draft.type === "stdio"
      ? { name: draft.name.trim(), type: "stdio", command: draft.command.trim(), args: draft.args ? draft.args.split("\n").filter((arg) => arg !== "") : [], env: envNames(draft.env), ...(secrets.length ? { secretEnv: secrets } : {}), description: draft.description.trim() }
      : { name: draft.name.trim(), type: "http", url: draft.url.trim(), ...(secrets.length ? { secretHeaders: secrets } : {}), description: draft.description.trim() };
    try { await onSubmit(server); } finally { setBusy(false); }
  };
  return <li className="rem-tools__form-row"><form className="rem-tools__form" onSubmit={submit} onKeyDown={(event) => { if (event.key === "Escape") onCancel(); }}>
    <label className="rem-tools__field" htmlFor={`${id}-name`}>Name</label>
    <input id={`${id}-name`} aria-label="Server name" autoFocus value={draft.name} placeholder="docs" onChange={(event) => set({ name: event.target.value })} />
    <div className="rem-tools__segmented" role="radiogroup" aria-label="Connection">
      {CONNECTIONS.map(([type, label]) => <button key={type} type="button" role="radio" aria-checked={draft.type === type} className={draft.type === type ? "is-active" : ""} onClick={() => set({ type })} {...connection(type)}>{label}</button>)}
    </div>
    {draft.type === "stdio" ? <>
      <label className="rem-tools__field" htmlFor={`${id}-command`}>Program</label>
      <input id={`${id}-command`} aria-label="Server program" value={draft.command} placeholder="npx" onChange={(event) => set({ command: event.target.value })} />
      <label className="rem-tools__field" htmlFor={`${id}-args`}>Arguments, one per line</label>
      <textarea id={`${id}-args`} aria-label="Server arguments" rows={2} value={draft.args} placeholder={"-y\n@modelcontextprotocol/server-filesystem"} onChange={(event) => set({ args: event.target.value })} />
      <label className="rem-tools__field" htmlFor={`${id}-env`}>Environment variables for workflows <span>optional</span></label>
      <textarea id={`${id}-env`} aria-label="Server environment variables" rows={2} value={draft.env} placeholder="GITHUB_PERSONAL_ACCESS_TOKEN" spellCheck={false} onChange={(event) => set({ env: event.target.value })} />
      <p className="rem-tools__field-hint">Names only, one per line. An mcp-tool workflow step passes these from Raticode&apos;s environment, along with the basics such as PATH and HOME. Rem threads aren&apos;t affected.</p>
    </> : <>
      <label className="rem-tools__field" htmlFor={`${id}-url`}>URL</label>
      <input id={`${id}-url`} aria-label="Server URL" value={draft.url} placeholder="https://example.com/mcp" onChange={(event) => set({ url: event.target.value })} />
    </>}
    {allowSecrets ? <SecretRows id={id} type={draft.type} rows={draft.secrets[draft.type]} names={secretStates.names} status={secretStates.status} onSaved={(name) => { secretStates.saved(name); void refreshRemLibrary(); }} onChange={setSecrets} /> : null}
    <label className="rem-tools__field" htmlFor={`${id}-description`}>Description <span>optional</span></label>
    <input id={`${id}-description`} aria-label="Server description" value={draft.description} placeholder="What this server provides" onChange={(event) => set({ description: event.target.value })} />
    <p className="rem-tools__field-hint">{allowSecrets
      ? "Other credentials come from the program\u2019s environment or the provider\u2019s login. Secret values are never saved with the server."
      : "Credentials come from the program\u2019s environment or the provider\u2019s login, never from here."}</p>
    <FormError message={error} />
    <div className="rem-tools__form-actions">
      <button type="button" className="rem-tools__button" onClick={onCancel}>Cancel</button>
      <button type="submit" className="rem-tools__button is-primary" disabled={busy || !draft.name.trim()}>{initial ? "Save" : "Add server"}</button>
    </div>
  </form></li>;
}
