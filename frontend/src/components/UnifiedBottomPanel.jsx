import { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";
import { Activity, AlertCircle, AlertTriangle, ChevronDown, FlaskConical, GitBranch, History, Info, Terminal as TerminalIcon, Wand2 } from "lucide-react";

const RunTimelinePanel = lazy(() => import("./RunTimelinePanel.jsx").then(module => ({ default: module.RunTimelinePanel })));
import { DEFAULT_APP_SETTINGS, formatKeybinding, matchesCommand, settingBinding } from "../lib/settings.js";

import RunSummary from "./RunSummary.jsx";
import AskRemButton from "./AskRemButton.jsx";
import { workflowRunSummary } from "../lib/workflowRuns.js";
import { diagnosticFixes } from "../lib/rattishQuickFixes.js";

const TerminalWorkspace = lazy(() => import("./TerminalWorkspace.jsx"));
const WorkflowTestsPanel = lazy(() => import("./WorkflowTestsPanel.jsx"));
const RunChangesPanel = lazy(() => import("./RunChangesPanel.jsx"));
import { bottomPanelTabForShortcut, hasSavedTerminalTabs } from "../lib/terminalWorkspace.js";
import { clamp } from "../lib/numbers.js";
import { trackPointerDrag } from "../lib/paneResize.js";
import { useRovingChoice } from "../lib/useRovingChoice.js";
import { bottomPanelStartState, NEW_TERMINAL_EVENT, newTerminalRequest, openTerminalTab, terminalInEditor } from "../lib/workspaceLayout.js";
import { ViewSkeleton } from "./ViewSkeleton.jsx";
export * from "../lib/terminalWorkspace.js";

const PANEL_MIN_HEIGHT = 140;
const PANEL_MAX_HEIGHT = 480;

export default function UnifiedBottomPanel({
  diagnostics = [],
  // The Rattish text the problems were found in, so a fix can name what it changes.
  diagnosticSource,
  onApplyReplacement,
  onAskRemAboutDiagnostic,
  onRevealDiagnostic,
  onSettingChange,
  projectRoot = "",
  settings = DEFAULT_APP_SETTINGS,
  theme = "light",
  timelineProps,
  runsProps = {},
  testsProps = {},
  changesProps = {},
}) {
  const [startState] = useState(() => bottomPanelStartState(settings.layout));
  const hasExplicitPanelSelectionRef = useRef(startState.explicit);
  const [activeTab, setActiveTab] = useState(startState.tab);
  const [collapsed, setCollapsed] = useState(startState.collapsed);
  const [height, setHeight] = useState(settings.layout.bottomPanelHeight);
  // Each new-terminal request in order, as { folder, project }; the terminal workspace
  // starts one terminal for each it hasn't seen.
  const [newTerminalRequests, setNewTerminalRequests] = useState([]);
  const [terminalMounted, setTerminalMounted] = useState(startState.tab === "terminal");
  const [runsMounted, setRunsMounted] = useState(startState.tab === "runs");
  const [testsMounted, setTestsMounted] = useState(startState.tab === "tests");
  // The Changes tab belongs to a run of a workspace: worktree workflow.
  const hasChanges = Boolean(changesProps.worktree);
  useEffect(() => {
    if (!hasChanges) setActiveTab((current) => current === "changes" ? "timeline" : current);
  }, [hasChanges]);
  // Settings > Layout can move terminals into an editor tab.
  const editorTerminal = terminalInEditor(settings);
  const [timelineMounted, setTimelineMounted] = useState(false);
  useEffect(() => { if (activeTab === "timeline" && !collapsed) setTimelineMounted(true); }, [activeTab, collapsed]);

  // After a Terminal location switch, the terminals the old place saved show in the new one.
  const editorTerminalRef = useRef(editorTerminal);
  useEffect(() => {
    const showSaved = editorTerminalRef.current !== editorTerminal && hasSavedTerminalTabs();
    editorTerminalRef.current = editorTerminal;
    if (editorTerminal) {
      setTerminalMounted(false);
      // A workspace mounted here later starts no terminals for requests made before.
      setNewTerminalRequests([]);
      setActiveTab((current) => current === "terminal" ? "timeline" : current);
      if (showSaved) openTerminalTab();
    } else if (showSaved) {
      hasExplicitPanelSelectionRef.current = true;
      setActiveTab("terminal");
      setCollapsed(false);
      setTerminalMounted(true);
    }
  }, [editorTerminal]);

  const selectTab = useCallback((tab) => {
    if (tab === "terminal" && editorTerminal) {
      openTerminalTab();
      return;
    }
    hasExplicitPanelSelectionRef.current = true;
    setActiveTab(tab);
    setCollapsed(false);
    if (tab === "runs") setRunsMounted(true);
    if (tab === "tests") setTestsMounted(true);
    if (tab === "terminal") setTerminalMounted(true);
  }, [editorTerminal]);

  // Arrow keys pick the next view without the click's collapse-when-open toggle.
  const panelTab = useRovingChoice({
    keys: ["problems", "timeline", "runs", ...(hasChanges ? ["changes"] : []), "tests", ...(editorTerminal ? [] : ["terminal"])],
    selected: activeTab,
    onSelect: selectTab,
    orientation: "horizontal",
  });

  const handleTabClick = useCallback((tab) => {
    if (tab === activeTab && !collapsed) {
      setCollapsed(true);
      return;
    }
    selectTab(tab);
  }, [activeTab, collapsed, selectTab]);

  useEffect(() => {
    function togglePanel() {
      if (collapsed) {
        const shortcutTab = bottomPanelTabForShortcut(
          activeTab,
          hasExplicitPanelSelectionRef.current,
        );
        const targetTab = editorTerminal && shortcutTab === "terminal" ? "timeline" : shortcutTab;
        setActiveTab(targetTab);
        if (targetTab === "terminal") setTerminalMounted(true);
      }
      setCollapsed((current) => !current);
    }

    // event.detail may name the folder the shell starts in and the project it belongs to.
    function newTerminal(event) {
      const request = newTerminalRequest(event?.detail);
      if (editorTerminal) {
        openTerminalTab({ newTerminal: true, ...request });
        return;
      }
      selectTab("terminal");
      setNewTerminalRequests((current) => [...current, request]);
    }

    function handleKeyDown(event) {
      if (matchesCommand(event, settings, "terminal.new") && !event.repeat) {
        event.preventDefault();
        event.stopPropagation();
        newTerminal(null);
        return;
      }
      if (!matchesCommand(event, settings, "panel.toggle") || event.repeat) return;
      event.preventDefault();
      event.stopPropagation();
      togglePanel();
    }

    function handleExternalToggle(event) {
      if (event.detail?.tab) {
        if (activeTab === event.detail.tab && !collapsed && !event.detail.open) {
          setCollapsed(true);
        } else {
          selectTab(event.detail.tab);
        }
        return;
      }
      togglePanel();
    }

    window.addEventListener(NEW_TERMINAL_EVENT, newTerminal);
    window.addEventListener("keydown", handleKeyDown, true);
    window.addEventListener("gofer:toggle-bottom-panel", handleExternalToggle);
    return () => {
      window.removeEventListener(NEW_TERMINAL_EVENT, newTerminal);
      window.removeEventListener("keydown", handleKeyDown, true);
      window.removeEventListener("gofer:toggle-bottom-panel", handleExternalToggle);
    };
  }, [activeTab, collapsed, editorTerminal, selectTab, settings]);

  useEffect(() => {
    setHeight(settings.layout.bottomPanelHeight);
  }, [settings.layout.bottomPanelHeight]);

  // Size the panel directly while dragging. The open/close height animation is
  // paused so each frame lands immediately instead of chasing the pointer.
  function startResize(event) {
    if (collapsed) return;
    const handle = event.currentTarget;
    const panel = handle.parentElement;
    const startY = event.clientY;
    const startHeight = height;
    let nextHeight = startHeight;
    const started = trackPointerDrag(event, {
      cursor: "row-resize",
      onMove({ clientY }) {
        nextHeight = clamp(startHeight + startY - clientY, PANEL_MIN_HEIGHT, PANEL_MAX_HEIGHT);
        panel.style.height = `${nextHeight}px`;
        handle.setAttribute("aria-valuenow", String(nextHeight));
      },
      onEnd() {
        panel.style.transition = "";
        if (nextHeight === startHeight) return;
        setHeight(nextHeight);
        onSettingChange?.("layout.bottomPanelHeight", nextHeight);
      },
    });
    if (started) panel.style.transition = "none";
  }

  function resizeWithKeyboard(event) {
    if (!["ArrowUp", "ArrowDown", "Home", "End", "Enter"].includes(event.key)) return;
    event.preventDefault();
    if (event.key === "Home") {
      setHeight(PANEL_MIN_HEIGHT);
      onSettingChange?.("layout.bottomPanelHeight", PANEL_MIN_HEIGHT);
      return;
    }
    if (event.key === "End") {
      setHeight(PANEL_MAX_HEIGHT);
      onSettingChange?.("layout.bottomPanelHeight", PANEL_MAX_HEIGHT);
      return;
    }
    if (event.key === "Enter") {
      setHeight(DEFAULT_APP_SETTINGS.layout.bottomPanelHeight);
      onSettingChange?.("layout.bottomPanelHeight", DEFAULT_APP_SETTINGS.layout.bottomPanelHeight);
      return;
    }
    const step = event.shiftKey ? 40 : 10;
    const nextHeight = clamp(
      height + (event.key === "ArrowUp" ? step : -step),
      PANEL_MIN_HEIGHT,
      PANEL_MAX_HEIGHT,
    );
    setHeight(nextHeight);
    onSettingChange?.("layout.bottomPanelHeight", nextHeight);
  }

  const runSummary = workflowRunSummary(runsProps.records ?? []);
  const errorCount = diagnostics.filter((diagnostic) => diagnostic.severity === "error").length;

  return (
    <section
      aria-label="Bottom panel"
      className="relative z-30 shrink-0 overflow-hidden border-t border-line bg-white text-ink transition-[height] duration-150 ease-out"
      style={{ height: collapsed ? 36 : height }}
    >
      {!collapsed ? (
        <div
          aria-label="Resize bottom panel"
          aria-orientation="horizontal"
          aria-valuemax={PANEL_MAX_HEIGHT}
          aria-valuemin={PANEL_MIN_HEIGHT}
          aria-valuenow={height}
          className="absolute left-0 top-[-3px] z-30 h-1.5 w-full cursor-row-resize transition-colors hover:bg-brand/40"
          role="separator"
          tabIndex={0}
          title="Resize bottom panel"
          onKeyDown={resizeWithKeyboard}
          onPointerDown={startResize}
        />
      ) : null}

      <div
        aria-label="Bottom panel views"
        className="flex h-9 cursor-pointer items-stretch border-b border-line bg-[#f9fbfd]"
        role="tablist"
        title={`${collapsed ? "Expand" : "Collapse"} bottom panel`}
        onClick={(event) => {
          if (event.target.closest?.("button")) return;
          setCollapsed((current) => !current);
        }}
      >
        <PanelTab
          active={activeTab === "problems"}
          icon={AlertTriangle}
          label="Problems"
          onClick={() => handleTabClick("problems")}
          roving={panelTab("problems")}
        >
          {diagnostics.length ? (
            <span className={errorCount ? "text-red-700" : "text-amber-700"}>
              {diagnostics.length}
            </span>
          ) : null}
        </PanelTab>
        <PanelTab
          active={activeTab === "timeline"}
          icon={History}
          label="Run Timeline"
          onClick={() => handleTabClick("timeline")}
          roving={panelTab("timeline")}
        />
        <PanelTab
          active={activeTab === "runs"}
          icon={Activity}
          label="Runs"
          onClick={() => handleTabClick("runs")}
          roving={panelTab("runs")}
        >
          {runSummary.active.length ? <span>{runSummary.active.length} active</span> : null}
          {runSummary.unread.length ? <span className="text-brand">· {runSummary.unread.length} unread</span> : null}
          {runSummary.disconnected.length ? <span aria-label="Some run status is out of date" title="Some run status is out of date">!</span> : null}
        </PanelTab>
        {hasChanges ? <PanelTab
          active={activeTab === "changes"}
          icon={GitBranch}
          label="Changes"
          onClick={() => handleTabClick("changes")}
          roving={panelTab("changes")}
        >
          {changesProps.worktree.state === "pending" ? <span className="text-brand" title="Changes waiting to be landed or discarded">· to review</span> : null}
        </PanelTab> : null}
        <PanelTab
          active={activeTab === "tests"}
          icon={FlaskConical}
          label="Tests"
          onClick={() => handleTabClick("tests")}
          roving={panelTab("tests")}
        />
        {editorTerminal ? null : <PanelTab
          active={activeTab === "terminal"}
          icon={TerminalIcon}
          label="Terminal"
          onClick={() => handleTabClick("terminal")}
          roving={panelTab("terminal")}
        />}
        <div className="flex-1" />
        <button
          aria-label={collapsed ? "Expand bottom panel" : "Collapse bottom panel"}
          className="grid w-9 place-items-center text-muted transition hover:bg-slate-100 hover:text-ink"
          title={`${collapsed ? "Expand" : "Collapse"} bottom panel (${formatKeybinding(settingBinding(settings, "panel.toggle"))})`}
          type="button"
          onClick={() => setCollapsed((current) => !current)}
        >
          <ChevronDown className={`transition-transform ${collapsed ? "rotate-180" : ""}`} size={15} />
        </button>
      </div>

      <div className="h-[calc(100%-36px)] min-h-0">
        <div className={activeTab === "problems" ? "h-full" : "hidden"} role="tabpanel">
          <ProblemsPanel diagnostics={diagnostics} onApplyReplacement={onApplyReplacement} onAskRem={onAskRemAboutDiagnostic} onRevealDiagnostic={onRevealDiagnostic} source={diagnosticSource} />
        </div>
        <div className={activeTab === "timeline" ? "h-full" : "hidden"} role="tabpanel">
          {timelineMounted ? <Suspense fallback={<ViewSkeleton label="Loading run history" shape="lines" />}><RunTimelinePanel {...timelineProps} collapsed={false} embedded height={height - 36} /></Suspense> : null}
        </div>
        {runsMounted ? <div className={activeTab === "runs" ? "h-full" : "hidden"} role="tabpanel" aria-label="Runs">
          <RunSummary {...runsProps} embedded onClose={() => setCollapsed(true)} />
        </div> : null}
        {hasChanges && activeTab === "changes" && !collapsed ? (
          <div className="h-full" role="tabpanel" aria-label="Changes">
            <Suspense fallback={<ViewSkeleton label="Loading changes" shape="lines" />}>
              <RunChangesPanel {...changesProps} theme={theme} />
            </Suspense>
          </div>
        ) : null}
        {testsMounted ? (
          <div className={activeTab === "tests" ? "h-full" : "hidden"} role="tabpanel" aria-label="Tests">
            <Suspense fallback={<ViewSkeleton label="Loading tests" shape="lines" />}>
              <WorkflowTestsPanel {...testsProps} active={!collapsed && activeTab === "tests"} />
            </Suspense>
          </div>
        ) : null}
        {terminalMounted ? (
          <div className={activeTab === "terminal" ? "h-full" : "hidden"} role="tabpanel">
            <Suspense fallback={<ViewSkeleton label="Loading the terminal" shape="lines" />}><TerminalWorkspace
              active={!collapsed && activeTab === "terminal"}
              projectRoot={projectRoot}
              newTerminalRequests={newTerminalRequests}
              settings={settings}
              theme={theme}
            /></Suspense>
          </div>
        ) : null}
      </div>
    </section>
  );
}

function PanelTab({ active, children, icon: Icon, label, onClick, roving }) {
  return (
    <button
      aria-selected={active}
      className={`relative flex h-9 items-center gap-1.5 px-3 text-[11px] font-semibold transition-colors ${active ? "bg-white text-ink" : "text-muted hover:bg-slate-50 hover:text-ink"}`}
      role="tab"
      type="button"
      onClick={onClick}
      {...roving}
    >
      <Icon aria-hidden="true" size={13} />
      {label}
      {children}
      {active ? <span className="absolute inset-x-2 top-0 h-0.5 bg-brand" /> : null}
    </button>
  );
}

function ProblemsPanel({ diagnostics, onApplyReplacement, onAskRem, onRevealDiagnostic, source }) {
  if (!diagnostics.length) {
    return (
      <div className="grid h-full place-items-center px-6 text-xs text-muted">
        No workflow or run problems.
      </div>
    );
  }

  return (
    <div className="workflow-scrollbar h-full overflow-y-auto py-1">
      {diagnostics.map((diagnostic, index) => {
        const warning = diagnostic.severity === "warning";
        // An info note, such as a preflight check that was skipped, isn't a problem to fix.
        const info = diagnostic.severity === "info";
        const Icon = info ? Info : warning ? AlertTriangle : AlertCircle;
        const iconColor = info ? "text-sky-700" : warning ? "text-amber-600" : "text-red-600";
        const line = diagnostic.span?.start?.line ?? 1;
        const fixes = onApplyReplacement ? diagnosticFixes(diagnostic, source) : [];
        return (
          <div
            key={`${diagnostic.code}-${diagnostic.span?.start?.offset ?? 0}-${index}`}
            className="group flex w-full items-start gap-2 px-3 text-[11px] leading-4 transition hover:bg-slate-50"
          >
            <button
              className="flex min-w-0 flex-1 items-start gap-2 py-2 text-left"
              type="button"
              onClick={() => onRevealDiagnostic?.(diagnostic)}
            >
              <Icon aria-hidden="true" className={`mt-0.5 shrink-0 ${iconColor}`} size={13} />
              <span className="min-w-0 flex-1 text-ink">
                {diagnostic.runtime ? `${diagnostic.nodeId}: ` : ""}{diagnostic.message}
                {diagnostic.code ? <span className="ml-2 font-mono text-[10px] text-muted">{diagnostic.code}</span> : null}
              </span>
              <span className="shrink-0 font-mono text-[10px] text-muted">{diagnostic.runtime ? "Run failure" : `workflow.rattish:${line}`}</span>
            </button>
            {fixes.map(({ current, replacement, title }) => (
              <button
                key={replacement}
                className="my-1.5 inline-flex min-w-0 max-w-[16rem] shrink-0 items-center gap-1 rounded-md border border-line px-1.5 py-0.5 font-sans text-[11px] font-medium text-ink transition hover:border-brand/50 hover:text-brand focus-visible:outline focus-visible:outline-2 focus-visible:outline-brand"
                title={`${title}: one undoable edit in the workflow file`}
                type="button"
                onClick={() => onApplyReplacement(diagnostic, replacement, current)}
              >
                <Wand2 aria-hidden="true" className="shrink-0" size={12} />
                <span className="truncate">{title}</span>
              </button>
            ))}
            {onAskRem ? <AskRemButton className="my-1.5" label={`Ask Rem about this failure: ${diagnostic.runtime ? `${diagnostic.nodeId}: ` : ""}${diagnostic.code || diagnostic.message}`} onAsk={() => onAskRem(diagnostic)} /> : null}
          </div>
        );
      })}
    </div>
  );
}
