import { useSyncExternalStore } from "react";
import { readChatAttachments } from "./chatAttachments.js";
import { getChatDraft, REM_CHAT_DRAFT_KEY, setChatDraft } from "./chatDrafts.js";
import { readFileAttachments } from "./fileAttachments.js";
import { focusRemComposer } from "./remHomeStore.js";

// Rem's unsent message lives here, not in its view, so it survives switching
// to another plugin. It stays out of the Rem store so typing doesn't re-render
// the sidebar, and out of App's chunk because only Rem's view needs it.
// replyTo is the preview of the message being replied to, sent as refers_to.
// screen is a screenshot for this one message (screenContext.js), kept only in memory.
// replaces is the ID of the user's message they are editing: one whose reply they cancelled,
// or one Rem hasn't read yet (unreadEdit). It is sent with the edit, which takes its place.
// The draft's text is also saved on this computer (chatDrafts.js) so it survives a restart.
const emptyComposer = () => ({ draft: "", attachments: [], error: "", replyTo: null, screen: null, replaces: null, unreadEdit: false });
let composer = emptyComposer();
let appliedRequest = 0;
const listeners = new Set();

function subscribe(listener) { listeners.add(listener); return () => listeners.delete(listener); }
export const getRemComposer = () => composer;
export function useRemComposerState() { return useSyncExternalStore(subscribe, getRemComposer, getRemComposer); }
export function updateRemComposer(next) {
  const previousDraft = composer.draft;
  composer = { ...composer, ...(typeof next === "function" ? next(composer) : next) };
  if (composer.draft !== previousDraft) setChatDraft(REM_CHAT_DRAFT_KEY, composer.draft);
  for (const listener of listeners) listener();
}
export function resetRemComposer() { appliedRequest = 0; updateRemComposer(emptyComposer()); }

// When Rem's chat loads after a restart, the composer starts empty; bring back the saved text.
export function restoreRemComposerDraft() {
  if (composer.draft) return;
  const saved = getChatDraft(REM_CHAT_DRAFT_KEY);
  if (saved) updateRemComposer({ draft: saved });
}

export function attachToRemComposer(files) {
  updateRemComposer(current => {
    const result = readChatAttachments(Array.from(files || []), current.attachments);
    return { attachments: result.attachments, error: result.error };
  });
}

// "Ask Rem about this" reads the files and focuses the composer, even when Rem's view isn't open yet.
export async function attachPathsToRemComposer(paths) {
  try { attachToRemComposer(await readFileAttachments(paths)); }
  catch (error) { updateRemComposer({ error: error.message || "Could not attach the file." }); }
  focusRemComposer();
}

// Attaches files made in the app (such as selected log entries) and offers a
// starting question without replacing anything the person already typed.
export function attachFilesToRemComposer(files, draft = "") {
  attachToRemComposer(files);
  if (draft && !composer.draft.trim()) updateRemComposer({ draft });
  focusRemComposer();
}

// Applies a store request (a suggestion, an edited message, a cleared history)
// once. Returns whether it is new, so returning to Rem doesn't replay it. With `keep`, words
// and files already in the box stay, after the ones the request puts back.
export function applyRemComposerRequest(request) {
  if (!request || request.id === appliedRequest) return false;
  appliedRequest = request.id;
  const keep = request.keep === true;
  if (typeof request.text === "string") updateRemComposer({ draft: keep ? [request.text, composer.draft].filter(text => text.trim()).join("\n") : request.text });
  if (request.attachments?.length) {
    updateRemComposer({ attachments: keep ? [...request.attachments, ...composer.attachments.filter(file => !request.attachments.some(back => back.id && back.id === file.id))] : request.attachments });
  }
  if (request.screen) updateRemComposer({ screen: request.screen });
  if ("replyTo" in request) updateRemComposer({ replyTo: request.replyTo || null });
  if ("replaces" in request) updateRemComposer({ replaces: request.replaces || null, unreadEdit: Boolean(request.replaces && request.unreadEdit) });
  return true;
}

// Reply links the next message to this one and puts the cursor in the message box.
export function replyToRemMessage(reference) {
  updateRemComposer({ replyTo: reference });
  focusRemComposer();
}

// A screenshot for the next message replaces any earlier one: one picture per message.
export function setRemScreen(screen) {
  updateRemComposer({ screen: screen || null, error: "" });
}
