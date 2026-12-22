// An instruction Rem handed to RT Computer Use while no live voice session holds a queue
// (instructRequest in electron/computer-desktop.cjs). The window starts RT Computer Use's
// own background thread with it and answers whether that worked, and why not, so Rem's
// reply never says it handed over work that went nowhere.
export const COMPUTER_OFF = "Computer is off in Settings › Rem › Chat and threads › Rem resources.";
export const REM_PLUGIN_OFF = "RT Computer Use starts from Rem, and the Rem plugin is off.";
export const VOICE_THREAD_BUSY = "RT Computer Use's thread is busy. Try again when it finishes.";
const NOT_STARTED = "RT Computer Use couldn't start its thread.";

// Why the window has no background voice to start: [computer] is Computer in Rem
// resources, [plugin] whether the Rem plugin can start RT Computer Use.
export function instructionUnavailable({ computer, plugin }) {
  if (!computer) return COMPUTER_OFF;
  return plugin ? VOICE_THREAD_BUSY : REM_PLUGIN_OFF;
}

// [voice]: ChatPane's background voice, or null with [unavailable] saying why. Its
// start(null, { problem }) runs the same provider, permission, resource and model checks
// as live voice and passes the reason to problem instead of a notice; run(identifiers,
// text) sends the instruction to the new thread. [thread]: the thread Rem's goal worked in
// before (rem_computer_goals.py), which voice.resume(thread, text) goes on in when it can;
// otherwise a new thread starts. Returns { ok, detail, threadId }: the thread's ID lets the
// desktop send its questions to Rem first.
export function startInstruction(voice, text, unavailable = COMPUTER_OFF, { thread = "" } = {}) {
  if (!voice) return { ok: false, detail: unavailable || COMPUTER_OFF };
  let reason = "";
  try {
    if (thread && voice.resume?.(thread, text)) return { ok: true, detail: "", threadId: thread };
    const identifiers = voice.start(null, {
      problem(message) {
        if (!reason) reason = typeof message === "string" ? message : "";
      },
    });
    if (!identifiers) return { ok: false, detail: reason || NOT_STARTED };
    voice.run(identifiers, text);
    return { ok: true, detail: "", threadId: identifiers.threadId };
  } catch (error) {
    return { ok: false, detail: error?.message || NOT_STARTED };
  }
}

// Runs RT Computer Use's thread for Rem's goal turn after turn. After each turn the desktop
// hears how it went ([turnEnded](reply, how) → { outcome, message }, how: { stopped,
// failed, error, taken }) and Rem settles the goal it keeps (rem_computer_goals.py): when it
// isn't done and may go on now, the thread goes back to work with [message], as often as
// that takes. Anything else ends the loop here; the backend starts the goal again itself
// after a wait. [send](text, { onReply, onError }) → true when the turn finished, calling
// onReply with its final words, or onError with a failed turn's error. [busy]: the user
// sent the thread a message of their own. Resolves with the last outcome.
export async function followThrough(text, { send, turnEnded, busy = () => false }) {
  const ended = (reply, how) => Promise.resolve().then(() => turnEnded(reply, how)).catch(() => null);
  let message = text;
  for (;;) {
    let reply = "";
    let error = "";
    const finished = await Promise.resolve()
      .then(() => send(message, {
        onReply: (words) => { reply = typeof words === "string" ? words : ""; },
        onError: (words) => { error = typeof words === "string" && words.trim() ? words : "The turn failed."; },
      }))
      .catch((failure) => {
        error ||= failure?.message || "The turn failed.";
        return false;
      });
    if (finished !== true) {
      // A failed turn waits and tries again from the backend; a stopped one ends the goal.
      await ended(reply, error ? { failed: true, error } : { stopped: true });
      return error ? "failed" : "stopped";
    }
    const answer = await ended(reply, error ? { failed: true, error } : {});
    const next = typeof answer?.message === "string" ? answer.message.trim() : "";
    if (answer?.outcome !== "continue" || !next) return answer?.outcome || "unknown";
    if (busy()) {
      // The user took the thread over: the goal waits for them to tell Rem to go on.
      await ended("", { taken: true });
      return "paused";
    }
    message = next;
  }
}
