import { readChatAttachments } from "./chatAttachments.js";
import { remComposerFor } from "./remComposerState.js";
import { readFileAttachments } from "./fileAttachments.js";
import { focusRemComposer, takeFailedRemMessage } from "./remHomeStore.js";

export { resetRemComposer } from "./remComposerState.js";

let appliedRequest = 0;
export const getRemComposer = () => remComposerFor().read();
export const updateRemComposer = next => remComposerFor().update(next);

export function attachToRemComposer(files, composer = remComposerFor()) {
  composer.update(current => {
    const result = readChatAttachments(Array.from(files || []), current.attachments);
    return { attachments: result.attachments, error: result.error };
  });
}

// "Ask Rem about this" reads the files and focuses the composer, even when Rem's view isn't open yet.
export async function attachPathsToRemComposer(paths) {
  const composer = remComposerFor();
  try { attachToRemComposer(await readFileAttachments(paths), composer); }
  catch (error) { composer.update({ error: error.message || "Could not attach the file." }); }
  if (composer === remComposerFor()) focusRemComposer(composer.rootId);
}

// Attaches files made in the app (such as selected log entries) and offers a
// starting question without replacing anything the person already typed.
export function attachFilesToRemComposer(files, draft = "") {
  attachToRemComposer(files);
  if (draft && !getRemComposer().draft.trim()) updateRemComposer({ draft });
  focusRemComposer(remComposerFor().rootId);
}

// Applies a store request (a suggestion or an edited message)
// once. Returns whether it is new, so returning to Rem doesn't replay it.
export function applyRemComposerRequest(request) {
  if (!request || request.id === appliedRequest) return false;
  if ("rootId" in request && request.rootId !== remComposerFor().rootId) return false;
  appliedRequest = request.id;
  // Edits put words into the normal draft. Switch to it before
  // reading what to keep, so the unfinished answer stays with its question.
  if ("replyTo" in request && getRemComposer().replyTo?.taskQuestion) {
    remComposerFor().reply(request.replyTo || null);
    if (request.replaces && request.replaces === getRemComposer().replaces) return true;
  }
  const composer = getRemComposer();
  if (request.failedId) {
    const { draft, attachments, screen, replyTo, replaces } = composer;
    const message = takeFailedRemMessage(request.failedId, Boolean(draft || attachments.length || screen || replyTo || replaces));
    if (!message) return false;
    updateRemComposer({ draft: message.body, attachments: message.attachments || [], screen: message.screen || null,
      replyTo: message.referenced || null, replaces: message.replaces || null, unreadEdit: Boolean(message.unreadEdit), error: "" });
    return true;
  }
  if (typeof request.text === "string") updateRemComposer({ draft: request.text });
  if (request.attachments?.length) updateRemComposer({ attachments: request.attachments });
  if ("replyTo" in request) updateRemComposer({ replyTo: request.replyTo || null });
  if ("replaces" in request) updateRemComposer({ replaces: request.replaces || null, unreadEdit: Boolean(request.replaces && request.unreadEdit) });
  return true;
}

// Reply links the next message to this one and puts the cursor in the message box.
export function replyToRemMessage(reference, rootId) {
  // A pane reply names its conversation. An inline reply uses the visible box.
  const target = remComposerFor(rootId);
  target.reply(reference);
  focusRemComposer(target.rootId);
}

// A screenshot for the next message replaces any earlier one: one picture per message.
export function setRemScreen(screen, composer = remComposerFor()) {
  composer.update({ screen: screen || null, error: "" });
}
