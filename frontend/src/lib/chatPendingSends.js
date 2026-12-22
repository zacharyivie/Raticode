// A thread message the user sent that isn't in the thread yet: its files are still
// uploading, or the thread's earlier messages are still loading. It shows at the end
// of the chat at once, the message box clears, and it either joins the thread when
// the wait ends or goes back into the message box with the reason.
// It is never saved with the thread, so a window closed mid-upload leaves no message
// that says it is uploading forever.

export const UPLOADING_NOTE = "Uploading files…";
export const WAITING_FOR_HISTORY_NOTE = "Sends when the thread finishes loading";

// The message drawn while it waits. Files still on this computer (`file` set) get an
// upload ring; files already uploaded don't.
export function pendingSendMessage({ id, text, attachments = [], note }) {
  return {
    id,
    role: "user",
    body: text,
    pending: true,
    pendingNote: note,
    attachments: attachments.map(attachment => (attachment?.file ? { ...attachment, uploading: true } : attachment)),
  };
}

// Puts unsent text back in the message box without losing what was typed since.
export function restoreUnsentDraft(current, text) {
  const unsent = String(text ?? "").trim();
  const typed = String(current ?? "");
  if (!unsent) return typed;
  if (!typed.trim()) return unsent;
  if (typed.includes(unsent)) return typed;
  return `${unsent}\n\n${typed}`;
}

// Puts unsent files back before any picked since, once each.
export function restoreUnsentAttachments(current = [], unsent = []) {
  const key = attachment => attachment?.id ?? attachment?.path ?? attachment?.name;
  const seen = new Set();
  return [...unsent, ...current].filter(attachment => {
    const id = key(attachment);
    if (seen.has(id)) return false;
    seen.add(id);
    return true;
  });
}

// Whether a send waits for the thread's history instead of starting: the active
// thread's first page is still loading. A failed load refuses the send, as before,
// since the thread's order can't be known.
export function sendWaitsForHistory({ activeThreadId, historyThreadId, historyLoading, historyError, targetThread, editing }) {
  if (targetThread || editing || !activeThreadId || historyThreadId !== activeThreadId) return false;
  return Boolean(historyLoading) && !historyError;
}

// What happens to a send that waited for history, once the active thread or its
// history state changes: "send" when its thread finished loading, "restore" when
// loading failed, "elsewhere" when the user moved to another thread (it then goes
// to its own thread in the background), else "wait".
export function queuedSendOutcome(queued, { activeThreadId, historyThreadId, historyLoading, historyError }) {
  if (!queued) return "wait";
  if (queued.threadId !== activeThreadId) return "elsewhere";
  if (historyThreadId !== activeThreadId || historyLoading) return "wait";
  return historyError ? "restore" : "send";
}
