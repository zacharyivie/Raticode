import { useCallback, useEffect, useId, useState } from "react";
import { apiUrl } from "../lib/api.js";
import { pollWithoutOverlap } from "../lib/statusPolling.js";
import { ModelSuggestions } from "./ModelSuggestions.jsx";
import { useSearchDisclosure } from "./SettingControls.jsx";
import { dateTime } from "../lib/timeText.js";

export const PAIRED_DEVICES_TEXT = {
  title: "Paired devices",
  description: "Chat with Rem from your phone and share work between your computers on the same network.",
  setup: "Use Rem from your phone",
  pair: "Pair a device",
  enable: "Set up device pairing",
  start: "Turn on pairing for this computer.",
  scan: "Scan a QR code with the Raticode app on your phone.",
  check: "Check that the security codes match on both devices.",
  devices: "Your devices",
};

export const PAIRING_SETUP_TEXT = {
  common: {
    title: "What are you pairing?",
    device: "Device to pair",
    name: "Name this computer",
    description: "Shown on the phone or computer you pair with.",
    cancel: "Cancel invitation",
  },
  phone: {
    tab: "Phone",
    description: "Your phone connects only over the same Wi-Fi network as this computer. There is no internet relay.",
    scan: "Scan the QR code with your phone",
    guide: "In the Raticode app, choose Scan QR code.",
    create: "Create QR code",
    renew: "New QR code",
    hint: "Works once. Keep this code private.",
    confirm: "Confirm the security code",
    confirmHelp: "After you scan, your phone appears under Your devices. Check that its code matches the one on your phone, then confirm.",
  },
  phoneLink: {
    title: "Can't scan? Use the link",
    label: "Pairing invitation",
    copy: "Copy link",
  },
  desktop: {
    tab: "Another computer",
    description: "Both computers need Raticode open on the same network. One computer creates an invitation link, and you paste that link on the other. It doesn't matter which goes first. Once paired, either one can run work the other sends.",
  },
  invite: {
    label: "Invite another computer",
    title: "A. Invite from this computer",
    createStep: "Create an invitation link",
    create: "Create invitation link",
    link: "Desktop invitation link",
    copy: "Copy invitation link",
    renew: "New link",
    hint: "Works once. Send it only to your own computer.",
    pasteStep: "Paste it on the other computer",
    instructions: "On the other computer, open Settings, Devices, then Pair a device. Choose Another computer and paste the link under B. Paste an invitation.",
    confirm: "Confirm the request here",
    confirmHelp: "The other computer appears under Your devices. Confirm it when its code matches the code the other computer shows. This computer's code is:",
  },
  paste: {
    label: "Paste an invitation",
    title: "B. Paste an invitation",
    description: "Use this when the other computer created the link (A. on that computer).",
    link: "Invitation link",
    review: "Review identity",
    request: "Identity matches, request pairing",
    cancel: "Cancel pairing",
  },
};

export const TAILSCALE_TEXT = {
  heading: "Away from home with Tailscale",
  prerequisite: "Set up device pairing on this computer before you turn on Tailscale access.",
  description: "Optional. Reach this computer from your phone on mobile data or other Wi-Fi through your own private Tailscale network. Nothing is opened to the internet and no router ports are forwarded.",
  hint: "Turn on after Tailscale is installed and signed in here (steps 1 to 4).",
  steps: "Setup steps",
  check: "Check that it works",
};

export const PEER_TEXT = {
  reconnect: {
    button: "Reconnect",
  },
  unpair: {
    button: "Unpair",
    title: "Confirm unpairing",
    description: "Remove pairing and shared access? You can pair again with a new QR code.",
    confirm: "Unpair device",
    cancel: "Keep paired",
  },
  revoke: {
    button: "Revoke",
    title: "Confirm revocation",
    description: "Block this device from reconnecting or pairing again until you remove it from the revoked list?",
    confirm: "Revoke device",
    cancel: "Keep device",
  },
  pending: {
    button: "Identity matches, confirm pairing",
    status: "Needs your confirmation",
  },
  pendingPhone: {
    question: "Does this code match the one on your phone?",
    hint: "Pairing syncs your desktop threads and projects with your phone. Desktop approvals still apply.",
  },
  pendingDesktop: {
    question: "Does this code match the one on your other desktop?",
  },
  security: {
    title: "Security code",
    description: "Paired means this device is trusted, not that it is connected right now.",
  },
  revoked: {
    title: "Revoked devices",
    description: "Removing a device allows fresh QR pairing. Its old connection and shared access stay disabled.",
    remove: "Remove from revoked list",
  },
  indirect: {
    title: "Through other desktops",
    description: "Paired with another desktop in your fleet, not with this one. Your phone sees them too. Pair directly to send them work from here.",
  },
  connection: {
    title: "Connection and troubleshooting",
    address: "Local address",
    refresh: "Refresh fleet status",
  },
  identity: {
    title: "Desktop identity and security",
  },
  locked: {
    unlock: "Unlock…",
    title: "Confirm unlocking",
    confirm: "Unlock phone",
    confirmDesktop: "Unlock computer",
    status: "Locked",
    cancel: "Keep locked",
  },
  flagged: {
    title: "Flagged requests",
    review: "Review flagged requests",
    refresh: "Refresh flagged requests",
    remove: "Delete these records",
  },
};

export const DESKTOP_WORK_TEXT = {
  overview: {
    title: "Desktop work",
    prerequisite: "Pair another computer to use Desktop work.",
    description: "Grant a project to create conversations from this device.",
    name: "Conversation name",
  },
  identifiers: {
    title: "Advanced thread identifiers",
    thread: "Thread ID",
    project: "Project ID",
  },
  permissions: {
    title: "Project and permissions",
    empty: "Choose a local project",
    choose: "Choose allowed project",
    provider: "Provider",
    model: "Model",
    permission: "Local permission",
    grant: "Grant this thread access",
    hint: "Choose a project to enable conversation creation.",
  },
  delegation: {
    title: "Delegation to other desktops",
    allow: "Allow this thread to delegate work to paired desktops",
    description: "Each desktop requires its own project grant. Revoke thread access to remove delegation permission.",
  },
  conversations: {
    title: "Shared conversations",
    view: "View conversation",
    offer: "Choose and offer a project file",
    delegation: "Fleet delegation",
    revoke: "Revoke thread access",
  },
  send: {
    title: "Send work to this desktop",
    description: "Choose a thread that desktop shared with this one. A queued request has not necessarily run. Retry with the same request ID.",
    thread: "Shared thread",
    choose: "Choose a shared thread",
    empty: "That desktop has not shared a thread with this one yet. Grant one in its Desktop work settings.",
    request: "Request ID",
    message: "Message",
    queue: "Queue work",
    check: "Check result",
    newRequest: "New request",
  },
  address: {
    title: "Set this desktop's address by hand",
    description: "Usually not needed: paired desktops share their addresses when they connect.",
    host: "Private IP address",
    port: "Port",
    save: "Save peer address",
    hint: "The saved identity pin still authenticates the connection.",
  },
};

export const PAIRING_CONTROLS = {
  threads: {
    title: "Run threads from this desktop",
    description: "Let the paired desktop start Rem threads that run on this computer, in the projects open here and with this computer's provider sign-ins. It chooses the provider, model and permissions, and Stop works from there. Off by default.",
    hint: "On that desktop, choose this computer in Run on, next to the permissions menu, when you start a thread. Turning this off ends the threads it started here.",
  },
  share: {
    title: "Sync desktop threads with this phone",
    description: "Sync current and future threads and history, use your desktop projects and start new conversations. Desktop approvals still apply.",
  },
  approve: {
    title: "Allow workflow approvals",
    description: "Answer workflow approvals from this phone.",
  },
  control: {
    title: "Use Raticode from this phone",
    description: "Also talk to Rem and manage its tasks, view, run and stop workflows, check source control, browse and open files in your open projects, check usage and change display settings. This phone counts as you: it can approve what you can approve here, including requests that give agents full access. Work still runs on this computer. Editing files, files that may hold passwords or keys, terminals, the browser and provider sign-ins stay here.",
  },
  wake: {
    title: "Let this phone wake this computer",
    description: "Sends this computer's network card hardware address to the phone over the encrypted link. The phone can then send an unencrypted wake signal on your local network. Needs Wake-on-LAN turned on in this computer's firmware, and doesn't work over Tailscale.",
  },
  guard: {
    title: "Lock a phone that sends a suspicious request",
    description: "Raticode checks every request from a paired phone before Rem or any model sees it. A request for passwords, keys or other credentials, one that reads or sends a file that usually holds them (such as signing keys and certificates), insisting after Rem held such files back, or one carrying something to run (such as a download piped into a shell) is stopped, and that phone is locked until you unlock it here. Rem never sends keys or passwords to a phone, and a phone that asks for them is locked too. Pictures, screenshots, files and shared screens are never checked or blocked. What a paired desktop asks this computer to run is checked the same way: messages in its threads here, tasks it hands over and Desktop work. That desktop is locked too.",
  },
  tailscale: {
    title: "Also listen on this computer's Tailscale address",
    description: "Off by default. The local Wi-Fi connection keeps working. Paired phones still need their security code and this computer's confirmation, and messages stay end-to-end encrypted inside the Tailscale tunnel.",
  },
};

// Use the same compact controls and theme tokens as the surrounding settings.
const button = "rounded border border-line px-3 py-1.5 text-xs hover:bg-slate-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-500 disabled:opacity-50";
const primaryButton = "rounded border border-brand-solid bg-brand-solid px-3 py-1.5 text-xs font-medium text-on-brand hover:bg-indigo-700 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-500 disabled:opacity-50";
const input = "w-full rounded border border-line bg-white px-2 py-1.5 text-xs focus-visible:outline-indigo-500";
const card = "rounded-lg border border-line p-4";
const tones = {
  success: "bg-success-soft text-success",
  warning: "bg-warning-soft text-warning",
  info: "bg-info-soft text-info",
  muted: "bg-surface-muted text-muted",
  danger: "bg-danger-soft text-danger",
};

function Pill({ tone, children }) {
  return <span className={`inline-flex shrink-0 items-center gap-1.5 rounded-full px-2 py-0.5 text-[11px] font-medium ${tones[tone]}`}>
    <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-current" />{children}
  </span>;
}

// Matches the 8-character groups the phone shows, so codes are easy to compare.
function SecurityCode({ value, className = "" }) {
  const groups = String(value || "").match(/.{1,8}/g) || [];
  return <p className={`grid w-fit select-text grid-cols-4 gap-x-3 gap-y-1 font-mono text-[11px] tracking-wide ${className}`} aria-label={`Security code ${value}`}>
    {groups.map((group, index) => <span key={index}>{group}</span>)}
  </p>;
}

function Step({ number, title, children }) {
  return <li className="flex gap-3">
    <span aria-hidden="true" className="grid h-6 w-6 shrink-0 place-items-center rounded-full bg-surface-muted text-[11px] font-semibold">{number}</span>
    <div className="min-w-0 flex-1 space-y-2 pt-0.5"><h5 className="font-semibold">{title}</h5>{children}</div>
  </li>;
}

function Toggle({ checked, disabled, saving = false, title, description, hint, label, onChange }) {
  const descriptionId = useId();
  // relative: keeps the hidden checkbox inside this row. Without it, focusing the
  // switch scrolled the whole Settings panel to reach the checkbox.
  return <label aria-busy={saving} className={`relative flex items-start gap-4 py-3 ${disabled ? "cursor-default" : "cursor-pointer"}`}>
    <span className="min-w-0 flex-1"><span className="block font-medium">{title}</span>
      <span id={descriptionId} className="mt-0.5 block text-muted">{description}
        {saving ? <span role="status" className="mt-1 block text-[11px] font-medium text-info">Saving…</span>
          : hint && <span className="mt-1 block text-[11px] text-muted">{hint}</span>}
      </span>
    </span>
    <input type="checkbox" role="switch" className="peer sr-only" checked={checked} disabled={disabled} onChange={onChange}
      aria-label={label} aria-describedby={label ? descriptionId : undefined} />
    <span aria-hidden="true" className={`relative mt-0.5 h-[18px] w-8 shrink-0 rounded-full border transition-[background-color,border-color] duration-150 peer-focus-visible:ring-2 peer-focus-visible:ring-brand/40 peer-disabled:opacity-50 ${checked ? "border-brand bg-brand" : "border-line bg-slate-100"}`}>
      <span className={`absolute left-0.5 top-0.5 h-3.5 w-3.5 rounded-full bg-white shadow-sm transition-transform duration-150 ease-out motion-reduce:transition-none ${checked ? "translate-x-3.5" : "translate-x-0"}`} />
    </span>
  </label>;
}

const deviceName = peer => peer.role === "controller" ? "Phone" : "Desktop";

function canReconnect(peer) {
  return peer.role === "desktop" && ["active", "outbound_pending"].includes(peer.state);
}

function matchesPeer(peer, search, guard) {
  if (search.reconnect && canReconnect(peer)) return true;
  if (search.unpair || search.revoke) return true;
  if (search.security && peer.state !== "pending") return true;
  if (peer.state === "pending" && (search.pending || (peer.role === "controller" ? search.pendingPhone : search.pendingDesktop))) return true;
  return (search.flagged && guard.flagged?.[peer.device_id]) ||
    ((search.locked || search.flagged) && guard.locked?.some(lock => lock.device_id === peer.device_id));
}

function peerState(peer, lock) {
  if (lock && peer.state === "active") return ["danger", PEER_TEXT.locked.status];
  if (peer.state === "active") return ["success", "Paired"];
  if (peer.state === "confirmed") return ["info", "Finishing pairing"];
  if (peer.state === "pending") return ["warning", PEER_TEXT.pending.status];
  if (peer.state === "outbound_pending") return ["info", "Waiting for desktop"];
  return ["muted", peer.state];
}

function countdown(seconds) {
  const left = Math.max(0, Math.round(seconds));
  return `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
}

export default function PairedDevices({ onAvailabilityChange, tailscaleSearch, setupSearch = {}, workSearch = {}, peerSearch = {} }) {
  const [status, setStatus] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [invitation, setInvitation] = useState(null);
  const [name, setName] = useState("Raticode Desktop");
  const [uri, setUri] = useState("");
  const [preview, setPreview] = useState(null);
  const [revoke, setRevoke] = useState(null);
  const [unpair, setUnpair] = useState(null);
  const [now, setNow] = useState(Date.now());
  const [result, setResult] = useState(null);
  const [syncError, setSyncError] = useState("");
  // Which threads stay on this computer because newer ones filled the phone.
  const [roomNote, setRoomNote] = useState("");
  // Which threads are too long for the phone, so they stay on this computer.
  const [tooLongNote, setTooLongNote] = useState("");
  const { common, phone, phoneLink, desktop } = PAIRING_SETUP_TEXT;
  const [showPairing, setShowPairing] = useSearchDisclosure(setupSearch.query);
  const [pairingMode, setPairingMode] = useState("phone");
  // Both setup tabs have a Cancel button, but only the current invitation can be cancelled.
  const searchMode = setupSearch.cancel && invitation ? invitation.device
    : setupSearch.desktop || setupSearch.invite || setupSearch.paste ? "desktop"
    : setupSearch.phone || setupSearch.phoneLink ? "phone" : null;
  useEffect(() => {
    if (searchMode) setPairingMode(searchMode);
  }, [searchMode, setupSearch.query]);
  const [copied, setCopied] = useState(false);
  // Flagged phone requests the user opened for review, by device ID.
  const [flagged, setFlagged] = useState({});
  const [unlock, setUnlock] = useState(null);
  // The action and device of the change being saved, so its switch can say so.
  const [saving, setSaving] = useState("");
  // The address move the user dismissed, by its time, so a later move shows again.
  const [dismissedMove, setDismissedMove] = useState(null);
  useEffect(() => {
    const update = event => setSyncError(event.detail);
    const room = event => setRoomNote(event.detail);
    const tooLong = event => setTooLongNote(event.detail);
    window.addEventListener("gofer:device-sync-status", update);
    window.addEventListener("gofer:device-phone-room", room);
    window.addEventListener("gofer:device-thread-too-long", tooLong);
    return () => {
      window.removeEventListener("gofer:device-sync-status", update);
      window.removeEventListener("gofer:device-phone-room", room);
      window.removeEventListener("gofer:device-thread-too-long", tooLong);
    };
  }, []);

  const refresh = useCallback(async (signal) => {
    const response = await fetch(apiUrl("/devices"), { signal, cache: "no-store" });
    if (!response.ok) throw new Error("Device settings could not be loaded.");
    setStatus(await response.json());
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    const stop = pollWithoutOverlap(async signal => { setNow(Date.now()); await refresh(signal); },
      { signal: controller.signal, onError: failure => setError(failure.message) });
    return () => { controller.abort(); stop(); };
  }, [refresh]);
  // Tick every second while a QR code is showing so its countdown stays accurate.
  useEffect(() => {
    if (!invitation) return undefined;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [invitation]);
  useEffect(() => {
    if (invitation && (invitation.expires_at * 1000 <= now)) setInvitation(null);
  }, [invitation, now]);
  // The computer moved to another network after this code was made, so the code points
  // at the old address. The backend has already withdrawn it.
  const movedAt = status?.lan_moved?.at || 0;
  useEffect(() => {
    if (invitation && movedAt * 1000 > invitation.created_at) setInvitation(null);
  }, [invitation, movedAt]);

  async function action(body) {
    setBusy(true);
    setSaving(`${body.action}:${body.device_id || ""}`);
    setError("");
    try {
      const response = await fetch(apiUrl("/devices"), {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body), cache: "no-store",
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "Device action failed.");
      if (body.action === "invite") { setInvitation({ ...result, device: body.device, created_at: Date.now() }); setCopied(false); }
      if (body.action === "preview") setPreview(result);
      if (body.action === "pair") { setUri(""); setPreview(null); }
      if (body.action === "cancel_invitation") setInvitation(null);
      if (body.action === "revoke") setRevoke(null);
      if (body.action === "unpair") setUnpair(null);
      if (body.action === "unlock_phone") setUnlock(null);
      if (body.action === "flagged_requests") setFlagged(current => ({ ...current, [body.device_id]: result.requests || [] }));
      if (body.action === "forget_flagged") setFlagged(current => ({ ...current, [body.device_id]: [] }));
      if (["send", "work_status", "fleet_status", "offer_file"].includes(body.action)) setResult(result);
      await refresh();
      return result;
    } catch (failure) { setError(failure.message); }
    finally { setBusy(false); setSaving(""); }
  }

  // The backend keeps one current invitation, bound to the device type requested.
  const invite = invitation?.device === pairingMode ? invitation : null;
  async function copyInvitation() {
    try { await navigator.clipboard.writeText(invite.uri); setCopied(true); }
    catch { setError("The link could not be copied. Select it below and copy it instead."); }
  }

  const peers = status?.peers || [];
  const activePeers = peers.filter(peer => peer.state !== "revoked");
  const revokedPeers = peers.filter(peer => peer.state === "revoked");
  const grants = status?.grants || [];
  const fleet = status?.fleet || [];
  const indirect = fleet.filter(device => device.state === "indirect");
  const guard = status?.phone_guard || { enabled: true, locked: [], flagged: {} };
  // Tell Settings when pairing is off so a search won't leave an empty Devices heading.
  const pairingAvailable = status && Boolean(status.experimental_network);
  useEffect(() => {
    if (pairingAvailable !== null) onAvailabilityChange?.(pairingAvailable);
  }, [pairingAvailable, onAvailabilityChange]);
  if (!pairingAvailable) return null;
  const workOnly = workSearch.only;
  const needsDesktop = workOnly && (!status.enabled || !activePeers.some(peer => peer.role === "desktop" && peer.state === "active"));
  const setupOnly = setupSearch.only;
  const peerOnly = peerSearch.only;
  const showGeneral = !workOnly && !setupOnly && !peerOnly;
  const showConnection = showGeneral || peerSearch.connection || peerSearch.identity;
  const showRevoked = (showGeneral || peerSearch.revoked) && revokedPeers.length > 0;
  const showIndirect = (showGeneral || peerSearch.indirect) && indirect.length > 0;
  // Preserve drafts on hidden peers. Pending devices still need confirmation during setup.
  const showPeer = peer => setupOnly ? peer.state === "pending" : !peerOnly || matchesPeer(peer, peerSearch, guard);
  const hideRegistry = (peerOnly || setupOnly) && !activePeers.some(showPeer);
  const noPeer = peerOnly && hideRegistry && !showRevoked && !showIndirect && !showConnection;
  const canPair = status.enabled && (!workOnly || needsDesktop) && !peerOnly;
  const showPending = !peerOnly || peerSearch.pending || peerSearch.pendingPhone || peerSearch.pendingDesktop;
  const showActions = !workOnly && !setupOnly && (!peerOnly || peerSearch.unpair || peerSearch.revoke || peerSearch.reconnect || peerSearch.security);
  const setupHeading = needsDesktop ? DESKTOP_WORK_TEXT.overview.title
    : tailscaleSearch ? TAILSCALE_TEXT.heading : setupOnly || peerOnly ? PAIRED_DEVICES_TEXT.pair : PAIRED_DEVICES_TEXT.setup;
  const tailscale = <TailscaleAccess search={tailscaleSearch} tailnet={status.tailnet} port={status.port} busy={busy} saving={saving} action={action} />;
  return <section className="space-y-4 pt-4 text-xs leading-5" aria-label={PAIRED_DEVICES_TEXT.title}>
    <div className="flex items-start justify-between gap-3">
      <div><h3 className="text-sm font-semibold">{PAIRED_DEVICES_TEXT.title}</h3>
        {(showGeneral || needsDesktop) && <p className="mt-0.5 text-muted">{needsDesktop ? DESKTOP_WORK_TEXT.overview.prerequisite : PAIRED_DEVICES_TEXT.description}</p>}</div>
      {canPair && <button type="button" className={`${showPairing ? button : primaryButton} shrink-0 whitespace-nowrap`} aria-expanded={showPairing}
        onClick={() => {
          if (needsDesktop && !showPairing) setPairingMode("desktop");
          setShowPairing(!showPairing);
        }}>{showPairing ? "Close setup" : PAIRED_DEVICES_TEXT.pair}</button>}
    </div>
    {status.enabled && showGeneral && <div className="flex flex-wrap gap-2" role="status">
      <Pill tone={status.lan_available ? "success" : "warning"}>{status.lan_available ? "Local network available" : "Local network unavailable"}</Pill>
      <Pill tone={status.rem_ready ? "success" : "warning"}>{status.rem_ready ? "Rem ready" : "Rem unavailable"}</Pill>
    </div>}
    {status.enabled && status.lan_moved?.from && status.lan_moved.at !== dismissedMove && <div role="status" aria-label="Network change" className="flex items-start justify-between gap-3 rounded-md bg-warning-soft px-3 py-2 text-warning">
      <p>This computer moved to another network at {when(status.lan_moved.at)}. Phones on Wi-Fi now reach it at <span className="select-text font-mono">{status.lan_moved.to}:{status.port}</span>. Phones connected through Tailscale pick this up by themselves; on other phones, enter it under More › Connection › Set desktop address.</p>
      <button type="button" className={`${button} shrink-0`} onClick={() => setDismissedMove(status.lan_moved.at)}>Dismiss</button>
    </div>}
    {(error || status.error) && <p role="alert" className="rounded-md bg-danger-soft px-3 py-2 text-danger">{error || status.error}</p>}
    {status.enabled && !status.rem_ready && <p role="alert" className="rounded-md bg-warning-soft px-3 py-2 text-warning">Restart the desktop backend to restore Rem messaging.</p>}
    {syncError && <p role="alert" className="rounded-md bg-danger-soft px-3 py-2 text-danger">Thread sync needs attention: {syncError}</p>}
    {status.enabled && roomNote && <p role="status" aria-label="Phone thread history" className="rounded-md bg-surface-muted px-3 py-2 text-muted">{roomNote}</p>}
    {status.enabled && tooLongNote && <p role="status" aria-label="Threads too long for the phone" className="rounded-md bg-surface-muted px-3 py-2 text-muted">{tooLongNote}</p>}
    {!status.enabled ? <div className={`${card} space-y-3`}>
      <h4 className="font-semibold">{setupHeading}</h4>
      {needsDesktop || setupOnly || peerOnly ? <p className="text-muted">{PAIRED_DEVICES_TEXT.start}</p>
        : tailscaleSearch ? <p className="text-muted">{TAILSCALE_TEXT.prerequisite}</p> : <ol className="list-decimal space-y-1 pl-4 text-muted">
        <li>{PAIRED_DEVICES_TEXT.start}</li>
        <li>{PAIRED_DEVICES_TEXT.scan}</li>
        <li>{PAIRED_DEVICES_TEXT.check}</li>
      </ol>}
      <button type="button" className={primaryButton} disabled={busy} onClick={() => action({ action: "enable" })}>{saving === "enable:" ? "Setting up…" : PAIRED_DEVICES_TEXT.enable}</button>
    </div> : <>
      {tailscaleSearch && tailscale}
      {canPair && showPairing && <section aria-label={PAIRED_DEVICES_TEXT.pair} className={`${card} space-y-4`}>
        <div className="space-y-2">
          <h4 className="text-sm font-semibold">{common.title}</h4>
          <div className="inline-flex rounded-md border border-line p-0.5" role="group" aria-label={common.device}>
            {[["phone", phone.tab], ["desktop", desktop.tab]].map(([value, label]) => <button key={value} type="button" aria-pressed={pairingMode === value}
              className={`rounded px-3 py-1 text-xs font-medium ${pairingMode === value ? "bg-brand-solid text-on-brand" : "text-muted hover:bg-slate-100"}`}
              onClick={() => setPairingMode(value)}>{label}</button>)}
          </div>
        </div>
        <label className="block space-y-1"><span className="font-medium">{common.name}</span>
          <span className="block text-muted">{common.description}</span>
          <input className={input} value={name} maxLength={80} onChange={e => setName(e.target.value)} /></label>
        {!status.lan_available && <p role="status" className="rounded-md bg-warning-soft px-3 py-2 text-warning">This computer has no local network address. Connect it to your Wi-Fi network and Raticode starts listening there within half a minute. To use a fixed address instead, set RATICODE_DEVICE_HOST and restart Raticode.</p>}
        {pairingMode === "phone" ? <>
          <p className="text-muted">{phone.description}</p>
          <ol className="space-y-4">
            <Step number={1} title={phone.scan}>
              {!invite ? <>
                <p className="text-muted">{phone.guide}</p>
                <button type="button" className={primaryButton} disabled={busy || !status.lan_available || Boolean(status.error)} onClick={() => action({ action: "invite", name, device: "phone" })}>{phone.create}</button>
              </> : <div className="flex flex-wrap items-start gap-4">
                {/* Always black on white so phone cameras can read it in dark mode. */}
                <div className="pairing-qr shrink-0 rounded-lg p-2"><img src={invite.qr} width="240" height="240" className="block max-w-full" alt="One-time pairing invitation QR code" /></div>
                <div className="min-w-[12rem] flex-1 space-y-3">
                  <p><span className="font-medium">Expires in {countdown(invite.expires_at - now / 1000)}</span>
                    <span className="block text-muted">{phone.hint}</span></p>
                  <div className="flex flex-wrap gap-2">
                    <button type="button" className={button} disabled={busy} onClick={() => action({ action: "invite", name, device: "phone" })}>{phone.renew}</button>
                    <button type="button" className={button} disabled={busy} onClick={() => action({ action: "cancel_invitation" })}>{common.cancel}</button>
                  </div>
                  <SearchDetails search={setupSearch.phoneLink}><summary className="cursor-pointer text-muted">{phoneLink.title}</summary>
                    <div className="mt-2 space-y-2">
                      <textarea aria-label={phoneLink.label} readOnly className={input} value={invite.uri} rows={3} />
                      <button type="button" className={button} onClick={copyInvitation}>{copied ? "Copied" : phoneLink.copy}</button>
                    </div>
                  </SearchDetails>
                </div>
              </div>}
            </Step>
            <Step number={2} title={phone.confirm}>
              <p className="text-muted">{phone.confirmHelp}</p>
            </Step>
          </ol>
        </> : <DesktopPairing pasteFirst={Boolean(setupSearch.paste)} status={status} invite={invite} now={now} busy={busy} name={name} copied={copied} uri={uri} preview={preview}
          action={action} copyInvitation={copyInvitation} setUri={value => { setUri(value); setPreview(null); }} />}
      </section>}
      {noPeer && <p role="status" className="text-muted">No paired devices match this search.</p>}
      <div className="space-y-2" hidden={hideRegistry}>
        {!workOnly && <h4 className="font-semibold">{PAIRED_DEVICES_TEXT.devices}</h4>}
        {!workOnly && !activePeers.length && <p className={`${card} text-muted`}>No devices paired. Choose Pair a device to connect your phone or another computer.</p>}
        <ul className="space-y-3" aria-label="Device trust registry">
          {activePeers.map((peer, index) => {
            const desktop = peer.state === "active" && peer.role === "desktop";
            // Keep pending desktops reachable when pairing is the prerequisite.
            if (workOnly && !desktop && !(needsDesktop && peer.role === "desktop")) return null;
            const peerName = peer.name || `${deviceName(peer)}${activePeers.length > 1 ? ` ${index + 1}` : ""}`;
            const sharing = (status.workspace_peers || []).includes(peer.device_id);
            const peerGrants = grants.filter(grant => grant.device_id === peer.device_id);
            const canCreate = peerGrants.some(grant => grant.allow_thread_create);
            const desktopControl = (status.desktop_control_peers || []).includes(peer.device_id);
            const canWake = sharing && desktopControl && Boolean(status.wake_computer_available);
            const wakeComputer = canWake && (status.wake_computer_peers || []).includes(peer.device_id);
            const remoteControl = desktopControl || (status.remote_control_peers || []).includes(peer.device_id);
            const evidence = fleet.find(device => device.device_id === peer.device_id) || {};
            const lock = (guard.locked || []).find(item => item.device_id === peer.device_id);
            const [tone, label] = peerState(peer, lock);
            const needsSync = sharing ? "" : "Turn on thread sync first.";
            const flaggedCount = (guard.flagged || {})[peer.device_id] || 0;
            return <li hidden={!showPeer(peer)} className={`${card} space-y-3 ${peer.state === "pending" ? "border-warning/60" : ""}`} key={peer.device_id}>
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0"><h5 className="text-sm font-semibold">{peerName}</h5>
                  <p className="text-[11px] text-muted">{peer.last_seen ? `Last connected ${dateTime(peer.last_seen * 1000)}` : "Not connected yet"}</p></div>
                <Pill tone={tone}>{label}</Pill>
              </div>
              {peer.state === "pending" && showPending && <div className="space-y-3 rounded-md bg-warning-soft p-3">
                <p className="font-medium">{peer.role === "controller" ? PEER_TEXT.pendingPhone.question : PEER_TEXT.pendingDesktop.question}</p>
                <SecurityCode value={peer.fingerprint} className="text-ink" />
                {peer.role === "controller" && <p className="text-muted">{PEER_TEXT.pendingPhone.hint}</p>}
                <button type="button" className={primaryButton} disabled={busy} onClick={() => action({ action: "confirm", device_id: peer.device_id, fingerprint: peer.fingerprint })}>{PEER_TEXT.pending.button}</button>
              </div>}
              {peer.state === "confirmed" && <p className="text-muted">Confirmed, waiting for acknowledgment. Keep the phone open to finish pairing.</p>}
              {(peer.role === "controller" || desktop) && <DeviceLock peer={peer} lock={lock} count={flaggedCount} requests={flagged[peer.device_id]} busy={busy}
                confirming={unlock === peer.device_id} setConfirming={value => setUnlock(value ? peer.device_id : null)} action={action} />}
              {!peerOnly && peer.state === "active" && peer.role === "controller" && <div className="border-t border-line">
                <div className="divide-y divide-line">
                  <Toggle checked={sharing} disabled={busy} saving={saving === `share_workspace:${peer.device_id}`} {...PAIRING_CONTROLS.share}
                    hint={sharing
                      ? `${peerGrants.length} ${peerGrants.length === 1 ? "thread" : "threads"} shared. ${canCreate ? "New conversations allowed." : "No project available for new conversations yet. Raticode finishes syncing your projects while it runs, including in the background."}`
                      : "Thread sync is off. Turn it on to sync your desktop conversations and projects."}
                    onChange={event => action({ action: "share_workspace", device_id: peer.device_id, enabled: event.target.checked })} />
                  <Toggle checked={remoteControl} disabled={busy || !sharing || desktopControl} saving={saving === `remote_control:${peer.device_id}`} {...PAIRING_CONTROLS.approve}
                    hint={needsSync || (desktopControl ? "Included with Use Raticode from this phone." : "")}
                    onChange={event => action({ action: "remote_control", device_id: peer.device_id, enabled: event.target.checked })} />
                  <Toggle checked={desktopControl} disabled={busy || !sharing} saving={saving === `desktop_control:${peer.device_id}`} {...PAIRING_CONTROLS.control}
                    hint={needsSync}
                    onChange={event => action({ action: "desktop_control", device_id: peer.device_id, enabled: event.target.checked })} />
                  <Toggle checked={wakeComputer} disabled={busy || !canWake} saving={saving === `wake_computer:${peer.device_id}`} {...PAIRING_CONTROLS.wake}
                    hint={!status.wake_computer_available ? "Not available on this system yet." : desktopControl && sharing ? "" : "Turn on Use Raticode from this phone first."}
                    onChange={event => action({ action: "wake_computer", device_id: peer.device_id, enabled: event.target.checked })} />
                </div>
              </div>}
              {desktop && !workOnly && !peerOnly && <div className="border-t border-line">
                <Toggle checked={(status.thread_host_peers || []).includes(peer.device_id)} disabled={busy} saving={saving === `host_threads:${peer.device_id}`}
                  {...PAIRING_CONTROLS.threads}
                  label={`${PAIRING_CONTROLS.threads.title} (${peerName})`}
                  onChange={event => action({ action: "host_threads", device_id: peer.device_id, enabled: event.target.checked })} />
              </div>}
              {desktop && !workOnly && !peerOnly && <p role="status" className="text-muted">
                {evidence.reachability === "reachable" ? "Answering now." : "Not answering right now, or not checked yet."}{" "}
                {evidence.endpoint_known ? "Address saved; it updates on its own." : "Address not known yet. It is learned the next time that desktop connects here."}</p>}
              {desktop && <PeerWork hidden={peerOnly} peer={peer} search={workSearch} busy={busy} action={action} grants={peerGrants} shared={(evidence.shared_threads || []).filter(item => item.project_id)} />}
              {showActions && <div className="space-y-3 border-t border-line pt-3">
                <div className="flex flex-wrap items-center gap-2">
                  {canReconnect(peer) && (!peerOnly || peerSearch.reconnect) && <button type="button" className={button} disabled={busy} onClick={() => action({ action: "reconnect", device_id: peer.device_id })}>{PEER_TEXT.reconnect.button}</button>}
                  {(!peerOnly || peerSearch.unpair) && <button type="button" className={button} disabled={busy} onClick={() => { setUnpair(peer.device_id); setRevoke(null); }}>{PEER_TEXT.unpair.button}</button>}
                  {(!peerOnly || peerSearch.revoke) && <button type="button" className={`${button} text-danger`} disabled={busy} onClick={() => { setRevoke(peer.device_id); setUnpair(null); }}>{PEER_TEXT.revoke.button}</button>}
                </div>
                {(!peerOnly || peerSearch.unpair) && unpair === peer.device_id && <div role="group" aria-label={PEER_TEXT.unpair.title} className="space-y-2 rounded-md bg-surface-muted p-3">
                  <p>{PEER_TEXT.unpair.description}</p>
                  <div className="flex flex-wrap gap-2">
                    <button type="button" className={button} disabled={busy} onClick={() => action({ action: "unpair", device_id: peer.device_id })}>{PEER_TEXT.unpair.confirm}</button>
                    <button type="button" className={button} onClick={() => setUnpair(null)}>{PEER_TEXT.unpair.cancel}</button>
                  </div>
                </div>}
                {(!peerOnly || peerSearch.revoke) && revoke === peer.device_id && <div role="group" aria-label={PEER_TEXT.revoke.title} className="space-y-2 rounded-md bg-danger-soft p-3">
                  <p>{PEER_TEXT.revoke.description}</p>
                  <div className="flex flex-wrap gap-2">
                    <button type="button" className={`${button} text-danger`} disabled={busy} onClick={() => action({ action: "revoke", device_id: peer.device_id })}>{PEER_TEXT.revoke.confirm}</button>
                    <button type="button" className={button} onClick={() => setRevoke(null)}>{PEER_TEXT.revoke.cancel}</button>
                  </div>
                </div>}
                {peer.state !== "pending" && (!peerOnly || peerSearch.security) && <SearchDetails search={peerSearch.security} className="text-muted"><summary className="cursor-pointer">{PEER_TEXT.security.title}</summary>
                  <SecurityCode value={peer.fingerprint} className="mt-2" />
                  <p className="mt-2">{PEER_TEXT.security.description}</p>
                </SearchDetails>}
              </div>}
            </li>;
          })}
        </ul>
      </div>
      {showGeneral && <section aria-label="Suspicious phone requests" className="border-t border-line">
        <Toggle checked={guard.enabled !== false} disabled={busy} saving={saving === "phone_guard:"} {...PAIRING_CONTROLS.guard}
          hint={guard.enabled === false ? "Off. Phones and desktops that are already locked stay locked until you unlock them." : "On by default. The check uses fixed rules on this computer, not a model."}
          onChange={event => action({ action: "phone_guard", enabled: event.target.checked })} />
      </section>}
      {showIndirect && <section aria-label={PEER_TEXT.indirect.title} className="space-y-2 border-t border-line pt-3">
        <h4 className="font-semibold">{PEER_TEXT.indirect.title}</h4>
        <p className="text-muted">{PEER_TEXT.indirect.description}</p>
        <ul className="space-y-1">{indirect.map(device => <li key={device.device_id}>
          {device.name || deviceName(device)} <span className="text-muted">via {device.via_name || "a paired desktop"} · {device.reachability === "reachable" ? "answering" : "status unknown"}</span>
        </li>)}</ul>
      </section>}
      {showRevoked && <SearchDetails search={peerSearch.revoked} className="border-t border-line pt-3">
        <summary className="cursor-pointer font-medium">{PEER_TEXT.revoked.title} ({revokedPeers.length})</summary>
        <div className="mt-3 space-y-3">
          <p className="text-muted">{PEER_TEXT.revoked.description}</p>
          <ul className="space-y-3" aria-label={PEER_TEXT.revoked.title}>
            {revokedPeers.map(peer => <li key={peer.device_id} className={`${card} space-y-2`}>
              <p className="font-medium">{deviceName(peer)}</p>
              <SecurityCode value={peer.fingerprint} className="text-muted" />
              <button type="button" className={button} disabled={busy} onClick={() => action({ action: "remove_revoked", device_id: peer.device_id })}>{PEER_TEXT.revoked.remove}</button>
            </li>)}
          </ul>
        </div>
      </SearchDetails>}
      {showGeneral && !tailscaleSearch && tailscale}
      {showConnection && <SearchDetails search={peerSearch.connection || peerSearch.identity} className="border-t border-line pt-3">
        <summary className="cursor-pointer font-medium">{PEER_TEXT.connection.title}</summary>
        <div className="mt-3 space-y-3 text-muted">
          {status.lan_available && status.lan_host ? <>
            <p>{PEER_TEXT.connection.address} <span className="select-text font-mono text-ink">{status.lan_host}:{status.port}</span></p>
            <p>If your phone cannot connect:</p>
            <ul className="list-disc space-y-1 pl-4">
              <li>Check that both devices use the same Wi-Fi network.</li>
              <li>Enter the address above in the phone&apos;s Desktop settings.</li>
              <li>Make sure the firewall allows port {status.port}.</li>
            </ul>
          </> : <p>Direct LAN is unavailable. Check the desktop network address.</p>}
          <p>{status.dispatch_error ? "Rem could not read its message queue. Check desktop storage and restart the backend." : "Project permissions and approvals stay on desktop."}</p>
          <SearchDetails search={peerSearch.identity}><summary className="cursor-pointer">{PEER_TEXT.identity.title}</summary>
            <SecurityCode value={status.fingerprint} className="mt-2" />
            <p className="mt-2">{status.notice || "Independent security review is pending."}</p>
          </SearchDetails>
          <button type="button" className={button} disabled={busy} onClick={() => action({ action: "fleet_status" })}>{PEER_TEXT.connection.refresh}</button>
        </div>
      </SearchDetails>}
      {result && <div aria-label="Fleet result" role="status" className="space-y-2 border-t border-line pt-3">
        {result.state && <p>Request {result.state}</p>}
        <button type="button" className={button} onClick={() => setResult(null)}>Dismiss result</button>
        {result.type === "file.offer" && <p>File offered: {result.payload?.name}. Waiting for the paired device.</p>}
        {result.devices?.map(device => <div key={device.device_id}><p className="break-all">{device.name || device.role}{device.via ? ` (via ${device.via_name || "a paired desktop"})` : ""}: {device.reachability}</p><p>{device.running_jobs == null ? "Running work unknown" : `${device.running_jobs.length} reported running jobs`}</p></div>)}
        {result.events?.map(event => <p key={event.id} className="whitespace-pre-wrap break-words">{event.payload?.text || event.payload?.message || event.payload?.state || event.type}</p>)}
      </div>}
    </>}
  </section>;
}

function when(seconds) {
  return seconds ? dateTime(seconds * 1000) : "";
}

// A phone or desktop the suspicious-request guard locked, and the requests it flagged.
function DeviceLock({ peer, lock, count, requests, busy, confirming, setConfirming, action }) {
  if (!lock && !count) return null;
  const desktop = peer.role === "desktop";
  const name = peer.name || (desktop ? "this desktop" : "this phone");
  return <div className={`space-y-2 rounded-md p-3 ${lock ? "bg-danger-soft" : "bg-surface-muted"}`} aria-label={`Suspicious requests from ${name}`}>
    {lock ? <>
      <p role="alert" className="font-medium text-danger">Locked {when(lock.locked_at)}. Raticode stopped a request from {name} because it {(lock.reasons || []).join(" and ") || "looked suspicious"}.</p>
      <p className="text-muted">{desktop
        ? "Until you unlock it, threads it runs on this computer can't start or take new messages, and this computer refuses the tasks and Desktop work it sends. What it sent earlier waits. If you didn't send that request from that desktop, someone else may be using it: revoke it instead."
        : "Every request from this phone is refused until you unlock it. If you didn't send that request, your phone may be in someone else's hands: revoke this phone instead."}</p>
    </> : <p className="text-muted">{count} flagged {count === 1 ? "request" : "requests"} from {name} kept for review.</p>}
    <div className="flex flex-wrap gap-2">
      {lock && !confirming && <button type="button" className={primaryButton} disabled={busy} onClick={() => setConfirming(true)}>{PEER_TEXT.locked.unlock}</button>}
      <button type="button" className={button} disabled={busy} onClick={() => action({ action: "flagged_requests", device_id: peer.device_id })}>{requests ? PEER_TEXT.flagged.refresh : PEER_TEXT.flagged.review}</button>
    </div>
    {lock && confirming && <div role="group" aria-label={PEER_TEXT.locked.title} className="space-y-2 rounded-md bg-white/60 p-2 dark:bg-black/20">
      <p>Unlock {name}? Only do this if you sent the flagged request yourself. {desktop ? "Its threads, tasks and Desktop work here can run again right away." : "Its requests reach Rem again right away."}</p>
      <div className="flex flex-wrap gap-2">
        <button type="button" className={primaryButton} disabled={busy} onClick={() => action({ action: "unlock_phone", device_id: peer.device_id, confirm: true })}>{desktop ? PEER_TEXT.locked.confirmDesktop : PEER_TEXT.locked.confirm}</button>
        <button type="button" className={button} onClick={() => setConfirming(false)}>{PEER_TEXT.locked.cancel}</button>
      </div>
    </div>}
    {requests && (requests.length ? <ul className="space-y-2" aria-label={PEER_TEXT.flagged.title}>
      {requests.map(item => <li key={item.id} className="space-y-1 rounded border border-line bg-white p-2 dark:bg-transparent">
        <p className="text-[11px] text-muted">{when(item.at)} · {item.op || item.kind} · {(item.reasons || []).join("; ")}</p>
        <pre className="max-h-40 select-text overflow-auto whitespace-pre-wrap break-words font-mono text-[11px] text-ink">{item.text}</pre>
      </li>)}
      <li><button type="button" className={button} disabled={busy} onClick={() => action({ action: "forget_flagged", device_id: peer.device_id })}>{PEER_TEXT.flagged.remove}</button></li>
    </ul> : <p className="text-muted">No flagged requests kept.</p>)}
  </div>;
}

// What the backend found when it last checked this computer's Tailscale.
const TAILNET_STATES = {
  off: ["muted", "Off", ""],
  checking: ["info", "Checking", "Checking Tailscale on this computer…"],
  listening: ["success", "Listening", ""],
  not_installed: ["warning", "Not found", "Raticode can't find Tailscale on this computer. Install it and sign in (steps 2 and 3), then choose Check again."],
  needs_login: ["warning", "Sign in needed", "Tailscale is installed but not signed in. Sign in with your own account (step 2), then choose Check again."],
  needs_approval: ["warning", "Needs approval", "This computer is waiting for approval in your Tailscale admin console. Approve it there, then choose Check again."],
  stopped: ["warning", "Tailscale off", "Tailscale is turned off or not running on this computer. Turn it on, then choose Check again."],
  starting: ["info", "Starting", "Tailscale is starting. Raticode checks again on its own."],
  not_detected: ["warning", "No address", "Tailscale is running, but Raticode found no Tailscale address on this computer."],
  unavailable: ["warning", "Unknown", "Raticode couldn't read Tailscale's status on this computer."],
  invalid_address: ["warning", "Wrong address", "RATICODE_TAILSCALE_HOST must be a Tailscale address (100.64.0.0/10 or fd7a:115c:a1e0::/48)."],
  error: ["danger", "Problem", ""],
};

function tailnetPolicy(host, port) {
  return JSON.stringify({ grants: [{ src: ["PHONE_TAILSCALE_ADDRESS"], dst: [host || "THIS_COMPUTER_TAILSCALE_ADDRESS"], ip: [`tcp:${port || "PORT"}`] }] }, null, 2);
}

// Optional reach away from home through the user's own Tailscale network. Raticode
// never signs in to Tailscale or edits its policy; it only listens on this
// computer's tailnet address after the user opts in.
function TailscaleAccess({ search, tailnet, port, busy, saving, action }) {
  const info = tailnet || { enabled: false, state: "off" };
  const [open, setOpen] = useSearchDisclosure(search, Boolean(info.enabled));
  const [copied, setCopied] = useState(false);
  const [tone, label, guidance] = TAILNET_STATES[info.state] || TAILNET_STATES.unavailable;
  const checking = saving === "tailnet:" || saving === "tailnet_check:";
  const policy = tailnetPolicy(info.host, info.port || port);
  async function copyPolicy() {
    try { await navigator.clipboard.writeText(policy); setCopied(true); }
    catch { setCopied(false); }
  }
  return <section aria-label={TAILSCALE_TEXT.heading} className="space-y-3 border-t border-line pt-3">
    <div className="flex items-start justify-between gap-3">
      <div className="min-w-0"><h4 className="font-semibold">{TAILSCALE_TEXT.heading}</h4>
        <p className="mt-0.5 text-muted">{TAILSCALE_TEXT.description}</p></div>
      {info.enabled ? <Pill tone={tone === "danger" ? "warning" : tone}>{label}</Pill>
        : <button type="button" className={`${button} shrink-0 whitespace-nowrap`} aria-expanded={open} onClick={() => setOpen(!open)}>{open ? "Hide" : "Set up"}</button>}
    </div>
    {(open || info.enabled) && <div className="space-y-3">
      <div className="border-y border-line">
        <Toggle checked={Boolean(info.enabled)} disabled={busy} saving={saving === "tailnet:"} {...PAIRING_CONTROLS.tailscale}
          hint={info.enabled ? "" : TAILSCALE_TEXT.hint}
          onChange={event => action({ action: "tailnet", enabled: event.target.checked })} />
      </div>
      {info.enabled && <div role="status" className="space-y-2">
        {info.state === "listening" ? <p>Listening on <span className="select-text font-mono text-ink">{info.host.includes(":") ? `[${info.host}]` : info.host}:{info.port}</span>
          {info.dns_name && <span className="text-muted"> ({info.dns_name})</span>}. Paired phones with Tailscale turned on in Raticode learn this address the next time they sync.</p>
          : info.state === "error" ? <p className="rounded-md bg-danger-soft px-3 py-2 text-danger">{info.error === "listen_failed" ? `Raticode couldn't listen on the Tailscale address. Another program may already use port ${port} there.` : "Checking Tailscale failed. Choose Check again."}</p>
            : <p className={tone === "warning" ? "rounded-md bg-warning-soft px-3 py-2 text-warning" : "text-muted"}>{checking && info.state !== "checking" ? "Checking Tailscale on this computer…" : guidance}</p>}
        <button type="button" className={button} disabled={busy} onClick={() => action({ action: "tailnet_check" })}>{saving === "tailnet_check:" ? "Checking…" : "Check again"}</button>
      </div>}
      <details open={!info.enabled || info.state !== "listening"}>
        <summary className="cursor-pointer font-medium">{TAILSCALE_TEXT.steps}</summary>
        <p className="mt-2 text-muted">You set these up in your own Tailscale account. Raticode doesn&apos;t sign in to Tailscale, needs no API key or auth key, and never changes your Tailscale settings, access rules, firewall or router.</p>
        <ol className="mt-3 space-y-4">
          <Step number={1} title="Use your own Tailscale account">
            <p className="text-muted">Sign up at tailscale.com with Google, Microsoft, GitHub, Apple or another sign-in you trust, and turn on two-step sign-in there. Anyone who controls that account can add devices to your network.</p>
          </Step>
          <Step number={2} title="Install Tailscale on this computer and sign in">
            <p className="text-muted">On Linux, install Tailscale, run <code className="font-mono text-ink">sudo tailscale up</code> and open the sign-in link it prints. On macOS or Windows, install the Tailscale app and sign in. Raticode reads only this computer&apos;s Tailscale address.</p>
          </Step>
          <Step number={3} title="Install Tailscale on your phone and sign in">
            <p className="text-muted">Use the same account. In Raticode Mobile, turn on its Tailscale option. That needs a Raticode Mobile version with Tailscale support. Pair at home first; pairing still happens on your Wi-Fi.</p>
          </Step>
          <Step number={4} title="Let your phone reach only Raticode's port">
            <p className="text-muted">A new Tailscale network lets every device reach every port on every other device. In the Tailscale admin console, open Access controls, remove the default rule that allows everything (<code className="font-mono">&quot;src&quot;: [&quot;*&quot;], &quot;dst&quot;: [&quot;*:*&quot;]</code>), and add only this grant. Replace PHONE_TAILSCALE_ADDRESS with the address the Tailscale app shows for your phone{info.host ? "" : ", and use the address Tailscale shows for this computer"}. Keep other rules you rely on.</p>
            <pre aria-label="Tailscale access rule" className="select-text overflow-x-auto rounded-md bg-surface-muted p-3 font-mono text-[11px] text-ink">{policy}</pre>
            <button type="button" className={button} onClick={copyPolicy}>{copied ? "Copied" : "Copy access rule"}</button>
          </Step>
          <Step number={5} title="Leave Tailscale's sharing features off here">
            <p className="text-muted">Don&apos;t turn on Funnel, Serve, subnet routes or exit node on this computer. Raticode needs none of them, and each one exposes more than this one port.</p>
          </Step>
        </ol>
      </details>
      <details>
        <summary className="cursor-pointer font-medium">{TAILSCALE_TEXT.check}</summary>
        <ul className="mt-2 list-disc space-y-1 pl-4 text-muted">
          <li>Turn Wi-Fi off on your phone, keep Tailscale on, open Raticode and send Rem a message.</li>
          <li>With Tailscale off on the phone, Raticode Mobile should fail to connect away from home.</li>
          <li>From your phone, only port {info.port || port || "PORT"} on this computer should answer over Tailscale.</li>
          <li>Your router should have no port forwards to this computer.</li>
        </ul>
      </details>
    </div>}
  </section>;
}

const INVITATION_PREFIX = "raticode://pair?v=2&data=";

// Two computers pair with a link: one creates it, the other pastes it. Either can go first.
function DesktopPairing({ pasteFirst, status, invite, now, busy, name, copied, uri, preview, action, copyInvitation, setUri }) {
  const { common, desktop, invite: invitation, paste } = PAIRING_SETUP_TEXT;
  const pasted = uri.trim();
  const looksValid = pasted.startsWith(INVITATION_PREFIX);
  const pasteForm = <section aria-label={paste.label} className="space-y-3 rounded-md border border-line p-3">
    <h5 className="font-semibold">{paste.title}</h5>
    <p className="text-muted">{paste.description}</p>
    <label className="block space-y-1"><span className="font-medium">{paste.link}</span>
      <textarea className={`${input} font-mono`} rows={3} value={uri} onChange={e => setUri(e.target.value)} placeholder={`${INVITATION_PREFIX}…`} /></label>
    {pasted && !looksValid && <p role="status" className="text-warning">This isn&apos;t an invitation link. It starts with {INVITATION_PREFIX.slice(0, 15)}. Copy it again with Copy invitation link on the other computer.</p>}
    <button type="button" className={button} disabled={busy || !looksValid} onClick={() => action({ action: "preview", uri: pasted })}>{paste.review}</button>
    {preview && <div className="space-y-2 rounded-md bg-surface-muted p-3"><p>Check that this code matches the one on {preview.name}, shown in its pairing setup.</p><SecurityCode value={preview.fingerprint} /><button type="button" className={primaryButton} disabled={busy} onClick={() => action({ action: "pair", uri: pasted, fingerprint: preview.fingerprint })}>{paste.request}</button></div>}
    {status.outbound === "awaiting_peer_confirmation" && <div className="space-y-2"><p>Waiting for you to confirm on the other computer, under Your devices.</p><button type="button" className={button} onClick={() => action({ action: "cancel_pairing" })}>{paste.cancel}</button></div>}
    {status.outbound === "trust_saved" && <p role="status" className="text-success">Paired. The other computer is listed under Your devices.</p>}
    {status.outbound === "failed" && <p role="status">Pairing did not finish. The link may have expired or was already used. Create a new link on the other computer and try again.</p>}
  </section>;
  return <div className="space-y-4">
    {pasteFirst && pasteForm}
    <p className="text-muted">{desktop.description}</p>
    <section aria-label={invitation.label} className="space-y-3 rounded-md border border-line p-3">
      <h5 className="font-semibold">{invitation.title}</h5>
      <ol className="space-y-4">
        <Step number={1} title={invitation.createStep}>
          {!invite ? <button type="button" className={primaryButton} disabled={busy || !status.lan_available || Boolean(status.error)}
            onClick={() => action({ action: "invite", name, device: "desktop" })}>{invitation.create}</button>
            : <div className="space-y-2">
              <textarea aria-label={invitation.link} readOnly className={`${input} font-mono`} value={invite.uri} rows={3} onFocus={event => event.target.select()} />
              <div className="flex flex-wrap items-center gap-2">
                <button type="button" className={primaryButton} onClick={copyInvitation}>{copied ? "Copied" : invitation.copy}</button>
                <button type="button" className={button} disabled={busy} onClick={() => action({ action: "invite", name, device: "desktop" })}>{invitation.renew}</button>
                <button type="button" className={button} disabled={busy} onClick={() => action({ action: "cancel_invitation" })}>{common.cancel}</button>
              </div>
              <p className="text-muted">Expires in {countdown(invite.expires_at - now / 1000)}. {invitation.hint}</p>
            </div>}
        </Step>
        <Step number={2} title={invitation.pasteStep}>
          <p className="text-muted">{invitation.instructions}</p>
        </Step>
        <Step number={3} title={invitation.confirm}>
          <p className="text-muted">{invitation.confirmHelp}</p>
          <SecurityCode value={status.fingerprint} />
        </Step>
      </ol>
    </section>
    {!pasteFirst && pasteForm}
  </div>;
}

function SearchDetails({ search, className, hidden, children }) {
  const [open, setOpen] = useSearchDisclosure(search);
  return <details hidden={hidden} className={className} open={open} onToggle={event => {
    // Nested sections can toggle before this section opens for the new query.
    if (event.target === event.currentTarget) setOpen(event.currentTarget.open);
  }}>
    {children}
  </details>;
}

function PeerWork({ hidden, peer, busy, action, grants, shared = [], search }) {
  const { overview, identifiers, permissions, delegation, conversations, send, address } = DESKTOP_WORK_TEXT;
  const showAll = !search.query || search.overview;
  const showGrant = showAll || search.permissions || search.delegation;

  const [thread, setThread] = useState(() => crypto.randomUUID());
  const [title, setTitle] = useState("Mobile conversation");
  const [history, setHistory] = useState(null);
  const [projectId, setProjectId] = useState(() => crypto.randomUUID());
  const [project, setProject] = useState("");
  const [provider, setProvider] = useState("codex");
  const [model, setModel] = useState("cli-default");
  const suggestions = useId();
  const [permission, setPermission] = useState("read-only");
  const [fleetExecute, setFleetExecute] = useState(false);
  const [allowCreate, setAllowCreate] = useState(true);
  const [text, setText] = useState("");
  const [requestId, setRequestId] = useState(() => crypto.randomUUID());
  const [error, setError] = useState("");
  const [target, setTarget] = useState("");
  const [host, setHost] = useState("");
  const [port, setPort] = useState("18766");
  async function chooseProject() {
    try {
      const path = await window.goferDesktop.workspace.selectPath({ directoryOnly: true, currentPath: project });
      if (path) setProject(path);
      setError("");
    } catch (cause) { setError(cause.message); }
  }
  async function offerFile(threadId, projectPath) {
    try {
      const path = await window.goferDesktop.workspace.selectPath({ directoryOnly: false, currentPath: projectPath });
      if (path) await action({ action: "offer_file", device_id: peer.device_id, thread_id: threadId, path });
      setError("");
    } catch (cause) { setError(cause.message); }
  }
  async function grantConversation() {
    const result = await action({ action: "authorize_thread", device_id: peer.device_id, thread_id: thread,
      grantId: window.goferDesktop?.workspace?.pathGrantForApi?.(project),
      context: { title: title.trim(), project_path: project, project_id: projectId, provider, model, permission_mode: permission, fleet_execute: fleetExecute, allow_thread_create: allowCreate } });
    if (result && peer.role === "controller") setThread(crypto.randomUUID());
  }
  // Keep the matched checkbox in view, with the project and grant controls still available below it.
  const delegationOptions = <SearchDetails search={search.delegation}>
    <summary className="cursor-pointer text-muted">{delegation.title}</summary>
    <label className="mt-2 flex items-start gap-2"><input type="checkbox" checked={fleetExecute} onChange={(event) => setFleetExecute(event.target.checked)} disabled={busy} aria-describedby={`fleet-grant-${peer.device_id}`} />{delegation.allow}</label>
    <p id={`fleet-grant-${peer.device_id}`} className="text-muted">{delegation.description}</p>
  </SearchDetails>;
  return <SearchDetails hidden={hidden} search={search.query} className="border-t border-line pt-3">
    <summary className="cursor-pointer font-medium">{overview.title}</summary>
    <div className="mt-3 space-y-2">
      {showAll && <>
        <p className="text-muted">{overview.description}</p>
        <label className="block">{overview.name}<input className={input} value={title} maxLength={160} onChange={(event) => setTitle(event.target.value)} /></label>
      </>}
      {(showAll || search.identifiers) && <SearchDetails search={search.identifiers} className="space-y-2">
        <summary className="cursor-pointer text-muted">{identifiers.title}</summary>
        <label className="block">{identifiers.thread}<input className={input} value={thread} onChange={(event) => setThread(event.target.value)} /></label>
        <label className="block">{identifiers.project}<input className={input} value={projectId} onChange={(event) => setProjectId(event.target.value)} /></label>
      </SearchDetails>}
      {(showGrant || search.conversations) && <fieldset className="space-y-2 border-t border-line pt-2">
        <legend className="pr-2 font-medium">{permissions.title}</legend>
        {search.delegation && delegationOptions}
        {showGrant && <>
          <p className="break-all">{project || permissions.empty}</p>
          <button type="button" className={button} disabled={busy || !window.goferDesktop?.workspace?.selectPath} onClick={chooseProject}>{permissions.choose}</button>
          <label className="block">{permissions.provider}<select className={input} value={provider} onChange={(event) => { setProvider(event.target.value); setModel("cli-default"); setPermission(event.target.value === "codex" ? "read-only" : "plan"); }}><option value="codex">Codex</option><option value="claude_code">Claude Code</option></select></label>
          <label className="block">{permissions.model}<input list={suggestions} className={input} value={model} onChange={(event) => setModel(event.target.value)} /></label>
          <ModelSuggestions id={suggestions} provider={provider} />
          <label className="block">{permissions.permission}<select className={input} value={permission} onChange={(event) => setPermission(event.target.value)}>{(provider === "codex" ? ["read-only", "workspace-write"] : ["plan", "default"]).map((mode) => <option key={mode} value={mode}>{mode}</option>)}</select></label>
          {peer.role === "controller" && <label className="flex items-start gap-2"><input type="checkbox" checked={allowCreate} onChange={(event) => setAllowCreate(event.target.checked)} disabled={busy} />Allow new phone conversations in this project</label>}
          {!search.delegation && delegationOptions}
          <button type="button" className={button} disabled={busy || !project || !thread || !model || !title.trim()} onClick={grantConversation}>{peer.role === "controller" ? "Create conversation for phone" : permissions.grant}</button>
          {!project && <p className="text-muted">{permissions.hint}</p>}
        </>}
        {(showAll || search.permissions || search.conversations) && <SearchDetails search={search.conversations}>
          <summary className="cursor-pointer text-muted">{conversations.title} ({grants.length})</summary>
          <div className="mt-2 space-y-3">
            {grants.map((grant) => <div key={grant.thread_id} className="space-y-2 break-all">
              <p>{grant.title || "Remote Rem"} · {grant.provider} / {grant.model} · {grant.permission_mode}</p>
              <div className="flex flex-wrap gap-2">
                <button type="button" className={button} disabled={busy} onClick={async () => { const result = await action({ action: "thread_history", device_id: peer.device_id, thread_id: grant.thread_id }); if (result) setHistory({ title: grant.title || "Remote Rem", messages: result.messages }); }}>{conversations.view}</button>
                <button type="button" className={button} disabled={busy || !window.goferDesktop?.workspace?.selectPath} onClick={() => offerFile(grant.thread_id, grant.project_path)}>{conversations.offer}</button>
              </div>
              <p>{conversations.delegation}: {grant.fleet_execute === true ? "allowed" : "disabled"}</p>
              <button type="button" className={button} disabled={busy} onClick={() => action({ action: "revoke_thread", device_id: peer.device_id, thread_id: grant.thread_id })}>{conversations.revoke}</button>
            </div>)}
          </div>
        </SearchDetails>}
      </fieldset>}
      {history && <section aria-label="Phone conversation" className="space-y-2 rounded border border-line p-3"><h4 className="font-medium">{history.title}</h4>{history.messages.length ? history.messages.map((message, index) => <p key={index} className="whitespace-pre-wrap break-words"><strong>{message.role === "assistant" ? "Rem" : "You"}</strong><br />{message.content || message.body}</p>) : <p>No messages yet. Open this conversation on your phone and send a message.</p>}<button type="button" className={button} onClick={() => setHistory(null)}>Close conversation</button></section>}
      {peer.role === "desktop" && (showAll || search.send || search.address) && <fieldset className="space-y-2 border-t border-line pt-2">
        <legend className="pr-2 font-medium">{send.title}</legend>
        {(showAll || search.send) && <>
          <p className="text-muted">{send.description}</p>
          {shared.length ? <label className="block">{send.thread}<select className={input} value={target} onChange={(event) => setTarget(event.target.value)}>
            <option value="">{send.choose}</option>
            {shared.map(item => <option key={item.thread_id} value={item.thread_id}>{item.title} · {item.provider} / {item.model}</option>)}
          </select></label> : <p className="text-muted">{send.empty}</p>}
          <label className="block">{send.request}<input className={input} value={requestId} onChange={(event) => setRequestId(event.target.value)} /></label>
          <label className="block">{send.message}<textarea className={input} value={text} maxLength={4000} rows={3} onChange={(event) => setText(event.target.value)} /></label>
          <div className="flex flex-wrap gap-2"><button type="button" className={button} disabled={busy || !text.trim()} onClick={() => { const chosen = shared.find(item => item.thread_id === target); action({ action: "send", kind: "job.submit", device_id: peer.device_id, thread_id: chosen ? chosen.thread_id : thread, project_id: chosen ? chosen.project_id : projectId, request_id: requestId, text }); }}>{send.queue}</button><button type="button" className={button} disabled={busy} onClick={() => action({ action: "work_status", device_id: peer.device_id, request_id: requestId })}>{send.check}</button><button type="button" className={button} disabled={busy} onClick={() => { setRequestId(crypto.randomUUID()); setText(""); }}>{send.newRequest}</button></div>
        </>}
        <SearchDetails search={search.address} className="space-y-2">
          <summary>{address.title}</summary>
          <p className="text-muted">{address.description}</p>
          <label className="block">{address.host}<input className={input} value={host} onChange={(event) => setHost(event.target.value)} /></label>
          <label className="block">{address.port}<input className={input} inputMode="numeric" value={port} onChange={(event) => setPort(event.target.value)} /></label>
          <button type="button" className={button} disabled={busy || !host} onClick={() => action({ action: "set_endpoint", device_id: peer.device_id, endpoint: { host, port: Number(port) } })}>{address.save}</button>
          <p className="text-muted">{address.hint}</p>
        </SearchDetails>
      </fieldset>}
      {error && <p role="alert" className="text-red-700">{error}</p>}
    </div>
  </SearchDetails>;
}
