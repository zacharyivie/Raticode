import { useCallback, useEffect, useRef, useState } from "react";
import { noticeTriggerItem, triggerFocusRequest, triggersApi } from "./rattishTriggers.js";
import { startTriggerNotices } from "./triggerNotices.js";

// Opening a trigger that isn't starting, from Workflow runs' Open or a desktop notice's
// click: its workflow, with Workflow settings showing at that trigger and its Review
// changes open for an approval. triggerFocus is that request; its seq repeats an Open.
// A Posts notice's click calls openPosts.
export function useTriggerOpens({ findOrOpenWorkflow, openWorkflowGraph, setTopBarNotice, openPosts }) {
  const [triggerFocus, setTriggerFocus] = useState(null);
  const triggerFocusSeqRef = useRef(0);
  // App's functions from its latest render, so an Open uses the workflows open now.
  const latest = useRef(null);
  latest.current = { findOrOpenWorkflow, openWorkflowGraph, setTopBarNotice, openPosts };

  const openTriggerInStudio = useCallback(async (item) => {
    const app = latest.current;
    const target = await app.findOrOpenWorkflow(item.workflowId, item.projectRoot);
    if (!target) { app.setTopBarNotice({ type: "error", message: "This workflow is unavailable. Reopen its project to see its triggers." }); return; }
    app.openWorkflowGraph(target);
    setTriggerFocus({ ...triggerFocusRequest(item), seq: ++triggerFocusSeqRef.current });
  }, []);

  // A trigger that stops starting notifies while Raticode is in the background. The
  // notice's click names its workflow: the trigger Workflow runs would list for it, which
  // also says where its project is, or that workflow's Triggers alone.
  useEffect(() => {
    async function openTriggerFromNotice(request) {
      let state = null;
      try { state = await triggersApi.pauseState(); } catch { /* Open the workflow alone. */ }
      await openTriggerInStudio(noticeTriggerItem(state, request));
    }
    return startTriggerNotices({ open: request => void openTriggerFromNotice(request), openPosts: () => latest.current.openPosts?.() });
  }, [openTriggerInStudio]);

  const clearTriggerFocus = useCallback(() => setTriggerFocus(null), []);
  return { triggerFocus, clearTriggerFocus, openTriggerInStudio };
}
