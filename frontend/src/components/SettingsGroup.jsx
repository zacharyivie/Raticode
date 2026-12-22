import { createContext, useCallback, useContext, useEffect, useId, useMemo, useState } from "react";
import { ChevronRight } from "lucide-react";
import { groupOpen, toggledGroup, withGroupsOpen } from "../lib/settingsGroups.js";

// Which folding groups are open, shared by one Settings panel. While searching, every group
// is shown open so a match is never hidden behind a fold.
const SettingsGroupsContext = createContext(null);

export function useSettingsGroupsState() {
  const [state, setState] = useState({});
  const toggle = useCallback((id, fallback) => setState(current => toggledGroup(current, id, fallback)), []);
  const open = useCallback(ids => setState(current => withGroupsOpen(current, ids)), []);
  return useMemo(() => ({ state, toggle, open }), [state, toggle, open]);
}

export function SettingsGroupsProvider({ value, searching = false, children }) {
  const shared = useMemo(() => ({ ...value, searching }), [value, searching]);
  return <SettingsGroupsContext.Provider value={shared}>{children}</SettingsGroupsContext.Provider>;
}

// Open state for a part that folds with its own look, such as Settings › Providers' Not
// installed, kept with the groups' so a Settings link into it opens it like a group. Its
// section needs data-settings-group={id} and data-open. `search` holds it open while a
// search matches inside. `defaultOpen` is how it starts until someone folds or opens it.
// Outside Settings it keeps its own state.
export function useSettingsFold(id, search = false, defaultOpen = false) {
  const shared = useContext(SettingsGroupsContext);
  const [ownState, setOwnState] = useState({});
  const state = shared?.state ?? ownState;
  const sharedToggle = shared?.toggle;
  const toggle = useCallback(() => (sharedToggle ? sharedToggle(id, defaultOpen) : setOwnState(current => toggledGroup(current, id, defaultOpen))), [sharedToggle, id, defaultOpen]);
  return [Boolean(search) || groupOpen(state, id, defaultOpen), toggle];
}

// A labeled group that folds. The header names it and says what it holds or its current
// value; `trailing` puts a control beside the header, such as Self-work's switch, so the
// commonest change needs no unfolding. The content stays mounted while folded, so it can
// keep loading, and links and search can still find the setting inside. The section is
// named by its title's text, not aria-label, so a switch inside can share the name.
// `openRequest` opens the group each time it changes to a new truthy value, such as a
// banner's button that asks for this group; the person can still fold it afterwards.
export function SettingsGroup({ id, title, summary = null, trailing = null, defaultOpen = false, nested = false, sectionId, testId, openRequest = 0, children }) {
  const shared = useContext(SettingsGroupsContext);
  const [ownState, setOwnState] = useState({});
  const state = shared?.state ?? ownState;
  const open = Boolean(shared?.searching) || groupOpen(state, id, defaultOpen);
  const toggle = () => (shared?.toggle ? shared.toggle(id, defaultOpen) : setOwnState(current => toggledGroup(current, id, defaultOpen)));
  const openShared = shared?.open;
  useEffect(() => {
    if (!openRequest) return;
    if (openShared) openShared([id]);
    else setOwnState(current => withGroupsOpen(current, [id]));
  }, [openRequest, openShared, id]);
  const bodyId = useId();
  const titleId = useId();
  const Heading = nested ? "h4" : "h3";
  return (
    <section id={sectionId} aria-labelledby={titleId} className={nested ? "settings-group settings-group--nested" : "settings-group"}
      data-settings-group={id} data-open={open ? "true" : "false"} data-testid={testId}>
      <div className="settings-group-header">
        <Heading className="min-w-0 flex-1">
          <button type="button" className="settings-group-toggle" aria-expanded={open} aria-controls={bodyId} onClick={toggle} data-settings-group-toggle={id}>
            <ChevronRight aria-hidden="true" className="settings-group-chevron" size={14} />
            <span className="min-w-0 flex-1">
              <span id={titleId} className="settings-group-title">{title}</span>
              {summary ? <span className="settings-group-summary">{summary}</span> : null}
            </span>
          </button>
        </Heading>
        {trailing ? <div className="settings-group-trailing">{trailing}</div> : null}
      </div>
      <div id={bodyId} className="settings-group-body" hidden={!open}>{children}</div>
    </section>
  );
}
