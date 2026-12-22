import { useState } from "react";
import { settingsReadKey, useSettingsRead } from "../lib/settingsReads.js";
import SettingsSkeleton from "./SettingsSkeleton.jsx";
import { Check, ShieldCheck, TriangleAlert, Wrench, X } from "lucide-react";
import { accessChangedNote, commandWarning, needsReview, setupCandidate, setupTitle, setupTone, stepLabel, worktreeSetupApi } from "../lib/worktreeSetup.js";
import { SourceDiff } from "./SourceDiff.jsx";
import "./WorktreeSetup.css";

// What the project's worktree setup did for one Rem task run, with the review that approves a waiting version.
export function WorktreeSetupNotice({ setup, api = worktreeSetupApi }) {
  const [reviewing, setReviewing] = useState(false);
  if (!setup || typeof setup !== "object") return null;
  const tone = setupTone(setup);
  const Icon = tone === "success" ? Check : tone === "danger" ? X : TriangleAlert;
  const steps = Array.isArray(setup.steps) ? setup.steps : [];
  return <section className="wt-setup" data-tone={tone} aria-label="Project setup">
    <div className="wt-setup-line"><Icon size={14} aria-hidden="true" /><strong>{setupTitle(setup)}</strong></div>
    <p className="wt-setup-summary">{setup.summary}</p>
    {steps.length ? <details className="wt-setup-steps">
      <summary>{steps.length === 1 ? "1 step" : `${steps.length} steps`}</summary>
      <ol>{steps.map((step, index) => <li key={index} data-ok={step.ok ? "true" : "false"}>
        <span className="wt-setup-step"><span className="wt-setup-mark">{step.ok ? (step.skipped ? "Skipped" : "Done") : "Failed"}</span><code>{stepLabel(step)}</code></span>
        {step.detail ? <span className="wt-setup-detail">{step.detail}</span> : null}
        {step.output ? <pre className="wt-setup-output" tabIndex={0} aria-label="Command output">{step.output}</pre> : null}
      </li>)}</ol>
    </details> : null}
    {needsReview(setup) && setup.projectPath ? (reviewing
      ? <WorktreeSetupReview project={setup.projectPath} api={api} onClose={() => setReviewing(false)} />
      : <button type="button" className="wt-setup-button" onClick={() => setReviewing(true)}><ShieldCheck size={13} aria-hidden="true" />Review setup</button>) : null}
  </section>;
}

function Effective({ effective }) {
  if (!effective) return null;
  const rows = [
    ["Runs", effective.setup],
    ["Links", effective.link],
    ["Copies", effective.copy],
  ].filter(([, items]) => items?.length);
  if (!rows.length) return <p className="wt-setup-summary">Does nothing on this computer.</p>;
  return <dl className="wt-setup-effective">{rows.map(([label, items]) => <div key={label}>
    <dt>{label}</dt>
    <dd>{items.map(item => <code key={item}>{item}</code>)}</dd>
  </div>)}</dl>;
}

// What changed since the version the user approved (backend:
// worktree_setup.changes_since_approval), shown before the full texts so a small edit to
// a long file is easy to see. None for a first setup or the same text approved again.
function ChangesSinceApproval({ changes }) {
  if (!changes?.diff) return null;
  return <section className="wt-setup-changes" aria-label="Changes since you approved it">
    <h4 className="wt-setup-heading">Changes since you approved it</h4>
    <SourceDiff className="wt-setup-diff" diff={changes.diff} label="Setup file changes since you approved it" />
    {changes.truncated ? <p className="wt-setup-summary">The diff was cut short. The full versions are below.</p> : null}
  </section>;
}

// Copies are kept per API, so a review given another API never shows this one's answers.
const apiNames = new WeakMap();
let apiCount = 0;
function apiName(api) {
  if (!apiNames.has(api)) apiNames.set(api, String(++apiCount));
  return apiNames.get(api);
}

// The project's setup and its approval. Setup runs commands as the user in every new
// worktree, outside agent sandboxes (write-limited where bubblewrap runs), so the exact
// text is shown before approving.
function WorktreeSetupReview({ project, api = worktreeSetupApi, onClose }) {
  const [status, setStatus] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  // The review shows its last answer for this project at once and refreshes behind it.
  const read = useSettingsRead(settingsReadKey("worktree-setup", apiName(api), project), () => api.load(project), setStatus, { saving: busy, shown: status });
  async function act(work) {
    setBusy(true);
    setError("");
    try { setStatus(await work()); } catch (failure) { setError(failure.message); } finally { setBusy(false); }
  }
  const candidate = setupCandidate(status);
  const again = accessChangedNote(status);
  const sameText = Boolean(candidate && status?.approved && candidate.sha256 === status.approved.sha256);
  return <div className="wt-setup-review" role="group" aria-label="Review project setup">
    {!status && !error && !read.error ? <SettingsSkeleton label="Loading the project’s setup…" rows={2} rowHeight={18} /> : null}
    {status ? <>
      <p className="wt-setup-summary"><code>{status.configPath}</code> in {status.project}</p>
      {status.state === "invalid" && !candidate ? <p className="wt-setup-error" role="alert">{status.file?.error}</p> : null}
      {candidate ? <>
        {again ? <p className="wt-setup-warning" role="status">{again}</p> : null}
        <p className="wt-setup-warning">{commandWarning(status)}</p>
        <Effective effective={candidate.effective} />
        <ChangesSinceApproval changes={status.changes} />
        <details className="wt-setup-steps" open={!status.approved}>
          <summary>{status.approved && !sameText ? "The new version" : "The full setup file"}</summary>
          <pre className="wt-setup-output" tabIndex={0} aria-label="Setup file waiting for approval">{candidate.text}</pre>
        </details>
        {status.approved && !sameText ? <details className="wt-setup-steps">
          <summary>The version you approved {String(status.approved.approvedAt || "").slice(0, 10)}</summary>
          <pre className="wt-setup-output" tabIndex={0} aria-label="Approved setup file">{status.approved.text}</pre>
        </details> : null}
      </> : status.state === "approved" ? <p className="wt-setup-ok"><Check size={13} aria-hidden="true" />Approved. New worktrees of this project run this setup.</p>
        : status.state === "none" ? <p className="wt-setup-summary">This project has no setup file.</p> : null}
    </> : null}
    {error || read.error ? <p className="wt-setup-error" role="alert">{error || read.error}</p> : null}
    <div className="wt-setup-actions">
      {candidate ? <button type="button" className="wt-setup-button" data-variant="primary" disabled={busy} onClick={() => act(() => api.approve(project, candidate.sha256))}><ShieldCheck size={13} aria-hidden="true" />Approve this setup</button> : null}
      {status?.approved ? <button type="button" className="wt-setup-button" disabled={busy} onClick={() => act(() => api.revoke(project))}><Wrench size={13} aria-hidden="true" />Stop running setup</button> : null}
      {onClose ? <button type="button" className="wt-setup-button" onClick={onClose}>Close</button> : null}
    </div>
  </div>;
}
