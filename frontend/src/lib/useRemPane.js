import { useEffect, useRef, useState } from "react";
import { createRemHost } from "../components/RemSlot.jsx";
import { useComputerPreview } from "./useComputerPreview.js";
import { pluginEnabled } from "./plugins.js";
import { prepareStreamingTranscription } from "./chatAttachments.js";

// While RT Computer Use is on, the backend keeps the offline speech model loaded, so
// clicking RT Computer Use doesn't wait seconds on "Starting the microphone". Renewed
// well before the backend's 15 minutes run out; a closed window lets it lapse.
const SPEECH_READY_RENEW_MS = 5 * 60_000;
function useSpeechReady(enabled, prepare = prepareStreamingTranscription) {
  useEffect(() => {
    if (!enabled) return undefined;
    const renew = () => void prepare().catch(() => {});
    renew();
    const timer = window.setInterval(renew, SPEECH_READY_RENEW_MS);
    return () => window.clearInterval(timer);
  }, [enabled, prepare]);
}

// Where Rem's chat, Rem's settings and the threads show: the side pane's state and
// the window events that open Rem, a thread, a task or one Rem's settings.
export function useRemPane({ settings, setSettingsCategory, setSettingsReveal, remHomeOpen, showMainContent, setMainContent, setSidebarActivity, setAssistantPaneVisible, setProjectPaneVisible, setSettingsOpen, setRemFilter, showRemGroup }) {
  const [assistantFocusRequest, setAssistantFocusRequest] = useState(0);
  // With Rem's chat in the side pane, asking about code or opening a thread
  // brings threads forward until the person goes back to Rem.
  const [threadsRequested, setThreadsRequested] = useState(false);
  // One Rem's settings, opened with the gear at the top of Rem's chat: they take the threads'
  // place in the side pane while the Rem plugin is open, until the back arrow.
  const [remSettingsOpen, setRemSettingsOpen] = useState(false);
  useEffect(() => {
    const openRem = () => { setRemSettingsOpen(false); setThreadsRequested(true); setAssistantPaneVisible(true); setAssistantFocusRequest(current => current + 1); };
    const showThread = () => { setRemSettingsOpen(false); setThreadsRequested(true); setAssistantPaneVisible(true); };
    const showTask = () => { setThreadsRequested(false); setAssistantPaneVisible(true); };
    window.addEventListener("gofer:rem-context", openRem);
    window.addEventListener("gofer:rem-open-thread", showThread);
    window.addEventListener("gofer:rem-show-task", showTask);
    return () => { window.removeEventListener("gofer:rem-context", openRem); window.removeEventListener("gofer:rem-open-thread", showThread); window.removeEventListener("gofer:rem-show-task", showTask); };
  }, [setAssistantPaneVisible]);
  // "Ask Rem about this" attaches files to Rem's chat when the Rem plugin is on,
  // otherwise to the open thread in the Rem pane.
  const remPluginOn = pluginEnabled(settings.plugins, "rem");
  // Settings > Layout can show Rem's chat in the side pane in place of threads.
  // Rem's chat is shown in one place at a time, so while it fills the main area
  // (the Rem plugin) the side pane shows threads.
  const remPaneLayout = settings.layout.assistantPaneContent === "rem" && remPluginOn;
  const sidePaneShowsRem = remPaneLayout && !remHomeOpen && !threadsRequested;
  // Rem's chat mounts the first time it is shown and then stays mounted, moving
  // between the main area and the side pane without re-rendering its history.
  const [remHost] = useState(() => (typeof document === "undefined" ? null : createRemHost()));
  const [remMounted, setRemMounted] = useState(false);
  if ((remHomeOpen || sidePaneShowsRem) && !remMounted) setRemMounted(true);
  // An opened task shows in the Rem sidebar, so opening one from the chat brings
  // that sidebar forward. "View in conversation" there shows Rem's chat if it is
  // hidden: in the side pane with that layout, otherwise in the main area.
  const remChatRef = useRef({});
  remChatRef.current = { visible: remHomeOpen || sidePaneShowsRem, sidePane: remPaneLayout, showMain: () => showMainContent("rem") };
  // The tray's Open what needs you (background-tray.cjs): Rem's home, with the side
  // pane's task list on its Needs you group.
  const openRemNeedsYouRef = useRef(null);
  // The gear in Rem's chat, a Rem's row in Settings › Rem › Rems, the board's Self-work
  // settings or the Providers page's self-work Change: the Rem plugin with that Rem's settings
  // in the side pane. A Rem named here is picked for the chat and the side pane too, as
  // clicking its picture does. With the Rem plugin off, self-work still runs, so the settings
  // still open in the side pane, beside whatever the main area shows.
  const openRemSettingsRef = useRef(null);
  openRemSettingsRef.current = remId => {
    if (typeof remId === "string" && remId) setRemFilter(remId);
    setSettingsOpen(false);
    if (remPluginOn) showMainContent("rem");
    setRemSettingsOpen(true);
    setAssistantPaneVisible(true);
  };
  useEffect(() => {
    const open = event => openRemSettingsRef.current?.(event?.detail?.remId);
    window.addEventListener("raticode:open-rem-settings", open);
    return () => window.removeEventListener("raticode:open-rem-settings", open);
  }, []);
  // Leaving the Rem plugin puts the threads back. With the plugin off, the pane stays until
  // its back arrow or a thread opens.
  useEffect(() => { if (remPluginOn && !remHomeOpen) setRemSettingsOpen(false); }, [remHomeOpen, remPluginOn]);
  const remSettingsShown = remSettingsOpen && (remHomeOpen || !remPluginOn);
  // While the Rem plugin fills the main area, the side pane lists the conversation threads of
  // its chat, until the person asks for Rem threads (opening a thread or the Rem threads
  // button there) and again each time Rem is opened.
  const sidePaneShowsConversations = remHomeOpen && remPluginOn && !threadsRequested && !remSettingsShown;
  openRemNeedsYouRef.current = () => {
    if (!remPluginOn) return;
    setSettingsOpen(false);
    setSidebarActivity("rem");
    setProjectPaneVisible(true);
    showMainContent("rem");
    showRemGroup("attention");
  };
  useEffect(() => {
    const showTask = () => { setSidebarActivity("rem"); setProjectPaneVisible(true); };
    const showMessage = () => {
      const rem = remChatRef.current;
      if (rem.sidePane) { setThreadsRequested(false); setAssistantPaneVisible(true); return; }
      if (!rem.visible) rem.showMain();
    };
    window.addEventListener("gofer:rem-task-sheet", showTask);
    window.addEventListener("gofer:rem-show-message", showMessage);
    return () => { window.removeEventListener("gofer:rem-task-sheet", showTask); window.removeEventListener("gofer:rem-show-message", showMessage); };
  }, [setProjectPaneVisible, setAssistantPaneVisible, setSidebarActivity]);
  useEffect(() => {
    const receive = event => {
      const paths = event.detail?.paths || [];
      // Files made in the app, such as selected log entries, arrive ready to attach.
      const files = event.detail?.files || [];
      const draft = event.detail?.draft || "";
      if (!paths.length && !files.length) return;
      // Asking from Settings (the Developer log) shows Rem instead of the popover.
      setSettingsOpen(false);
      if (!remPluginOn) {
        setAssistantPaneVisible(true);
        setAssistantFocusRequest(current => current + 1);
        window.dispatchEvent(new CustomEvent("gofer:rem-thread-attach-files", { detail: { paths, files, draft } }));
        return;
      }
      setSidebarActivity("rem");
      setMainContent("rem");
      setThreadsRequested(false);
      void import("./remComposer.js").then(({ attachPathsToRemComposer, attachFilesToRemComposer }) => {
        if (files.length) attachFilesToRemComposer(files, draft);
        if (paths.length) void attachPathsToRemComposer(paths);
      });
    };
    window.addEventListener("gofer:rem-attach-files", receive);
    return () => window.removeEventListener("gofer:rem-attach-files", receive);
  }, [remPluginOn, setAssistantPaneVisible, setSettingsOpen, setSidebarActivity, setMainContent]);
  // Rem uses the same composer in the main area and the side pane. The
  // thread composer owns the recorder, including when that pane is hidden.
  const computerStartRef = useRef(null);
  const [notice, setComputerNotice] = useState(null);
  const computerEnabled = useComputerPreview(remPluginOn && settings.assistant.resources?.computer === true
    && Boolean(globalThis.window?.goferDesktop?.computerVoice));
  useSpeechReady(computerEnabled);
  const computerNotice = computerEnabled && notice ? {
    message: notice.message,
    silence: notice.silence,
    ended: notice.ended,
    // Continue on an ended session resumes the work: same thread, unfinished instructions queued.
    onRetry: () => computerStartRef.current?.(notice.threadId, { resume: notice.resume || [] }),
    onDismiss: () => setComputerNotice(null),
  } : null;
  // RT Computer Use's wake word, reported by the thread composer that keeps its microphone
  // open, for the toolbar's Listening chip, which opens the wake word's setting.
  const [wakeState, setComputerWakeState] = useState(null);
  const remChatProps = {
    onStartComputer: computerEnabled ? () => computerStartRef.current?.() : null,
    onOpenSettings(target) {
      setSettingsCategory(typeof target?.category === "string" ? target.category : "assistant");
      setSettingsReveal(Array.isArray(target?.selectors) ? target.selectors : null);
      setSettingsOpen(true);
    },
    remProvider: { provider: settings.assistant.provider, chatProvider: settings.assistant.chatProvider },
    avatar: { enabled: settings.assistant.avatarEnabled, animated: settings.assistant.avatarAnimated, reducedMotion: settings.appearance.reducedMotion },
  };
  const computerWakeToolbar = {
    wakeState: computerEnabled ? wakeState : null,
    onOpenWakeSettings: () => remChatProps.onOpenSettings({ category: "developer", selectors: ['[data-setting-row="computerWakeWord"] [role="switch"]'] }),
  };
  return { computerEnabled, computerStartRef, computerNotice, setComputerNotice, computerWakeToolbar, setComputerWakeState, remChatProps, assistantFocusRequest, setAssistantFocusRequest, threadsRequested, setThreadsRequested, setRemSettingsOpen, remHost, remMounted, setRemMounted, openRemNeedsYouRef, remPluginOn, remPaneLayout, sidePaneShowsRem, remSettingsShown, sidePaneShowsConversations };
}
