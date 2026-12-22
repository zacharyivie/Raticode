import { apiUrl } from "./api.js";
import { ipcErrorMessage } from "./ipcError.js";
import { spokenReply, voiceControl } from "./computerVoiceInstructions.js";
import { muteCommands } from "./voiceMute.js";
import { stripWakeWord } from "./wakeWord.js";

// The desktop keeps the instruction queue (computer-instructions.cjs). Each
// finished phrase becomes one queue update, sent in the order it was heard:
// onUpdate asks a fast model to rewrite the whole queue, then the desktop
// applies it. One worker turn at a time works through the queue with
// next_instruction and is woken again whenever instructions are waiting.
// Words the update call names as Rem's work (code, research, project work) go
// to Rem's chat through onRem instead, so nothing drives the screen for them.
//
// [talkToRem]: the user talks to Rem itself (background live voice, the wake word and the
// paired phone). Every finished phrase goes to Rem's chat through onRem, which resolves
// with Rem's reply, and Rem answers it, hands what is for the screen to the queue
// (rem_computer_use.hand_over) or starts a task. Rem's chat keeps the whole conversation,
// so it remembers what was asked and what RT Computer Use is doing. Stop, the hold words
// and spoken answers to the bar stay here and act at once, as without it.
export const MAX_INSTRUCTIONS = 32;
// A turn that took no instruction while some were waiting won't be retried.
const IDLE_TURNS = 1;
const STALE_MS = 120000;

// [wakeWord]: the session was started by the wake word, and its audio starts with it.
// It is taken off the front of the first phrase, so "Computer! Play some music" queues
// "Play some music".
// [source] "phone": the paired phone's microphone feeds it; the bar says so.
// [resume]: instructions left from a session that ended, queued again at the start.
// [onEnd](message, cancelPending, unfinished, started): unfinished lists the instructions still
// queued, so Continue on the ended session's banner can bring them back; started is false when
// the desktop never accepted the start.
// [onMute](muted): live voice was muted or unmuted, by the bar's microphone button, M or a
// spoken "mute" or "unmute". Muted, the caller stops sending sound: the microphone closes, or
// only the wake word listener hears it. Phrases already on their way are dropped.
// [spokenUnmute]() says whether "unmute" can be heard while muted (the wake word is on), for
// the bar's hint.
// [screen](words) → { allowed, detail }: checks each finished phrase before it reaches the
// queue update or Rem (the phone guard's rules, for words heard from the phone). A phrase
// it refuses ends live voice and goes nowhere.
const SCREEN_FAILED = "Couldn't check your phone's words. Live voice stopped.";
// A phrase with a stop word whose queue update failed: what it would have cancelled is
// unknown, so everything stops rather than the words joining the queue as heard.
const STOP_UNSURE = "You said stop and the queue couldn't be updated, so Rem stopped. Start live voice again.";
// While Rem waits on the user, a short spoken answer goes to the bar instead of the queue.
const PAUSED = "You have control";
const ASKING = "Answer on the bar";
const NOT_AN_ANSWER = {
  [PAUSED]: "Rem is paused. Say “continue” to give control back, or “Stop”.",
  [ASKING]: "Rem is waiting for your answer. Say “yes”, “no” or a choice, or answer on the bar.",
};
// Muted, "Computer" alone keeps listening this long for the phrase it starts.
const WAKE_ONCE_MS = 8000;
const NEEDS_CLICK = "This one needs a click on the bar. Say “no” to refuse it.";

export function computerVoiceSession({
  bridge, id, threadId, onChange, onUpdate, onMessage, onRem, onEnd, busy = () => false, wakeWord = "", source = "", screen = null,
  resume = [], talkToRem = false, onMute = () => {}, spokenUnmute = () => false,
}) {
  let closed = false;
  // The desktop accepted the start: an ending after this stopped a session that ran.
  let started = false;
  let blocked = "";
  let revision = 0;
  let interruption = 0;
  let desktopEvents = 0;
  let discardPhrase = false;
  let partial = "";
  let sequence = 0;
  let holding = 0;
  // The hold is soft (a weak word such as "no" or "I mean": only new batches wait) and the
  // phrase it was made for, counted by finished phrases.
  let holdSoft = false;
  let holdPhrase = 0;
  let phrases = 0;
  // Times for the phrase being heard (phrase trace): numbers only, never words.
  let heardAt = 0;
  let changedAt = 0;
  // Record-only guess: the partial words that stayed the same over one more decode, and
  // when. Nothing acts on it; the trace says whether the finished phrase matched it.
  let stableText = "";
  let stableAt = 0;
  // Talking to Rem: phrases sent and not yet answered, by marker, and the newest marker
  // whose reply reached the bar (an older reply never replaces a newer one).
  const asking = new Map();
  let shownReply = 0;
  let working = false;
  let idleTurns = 0;
  let updating = 0;
  let updates = Promise.resolve();
  let answers = Promise.resolve();
  let queue = { instructions: [], finished: [] };
  let heardSinceTurn = [];
  let muted = false;
  // The microphone went away (unplugged, or switched to another computer through a KVM
  // switch): nothing is heard until it is back (micAway, micBack).
  let away = false;
  // Unmuted by the wake word: only the phrase it starts is heard, then live voice mutes again.
  let wakeOnce = false;
  let onceTimer = 0;
  // The wake word is only taken off the first phrase, but "Stop, <wake word>" stops later too.
  const names = wakeWord ? [wakeWord] : [];
  const update = (action, message) => bridge.update(action, id, threadId, interruption, message);
  function report(action, message) {
    if (!closed) void update(action, message).catch(error => end(ipcErrorMessage(error)));
  }

  function showQueue() {
    if (closed) return;
    const waiting = queue.instructions.filter(item => item.state !== "running");
    onChange({
      queued: queue.instructions.map(({ text, state }) => ({ text, running: state === "running" })),
      queuedAt: waiting[0]?.at, correcting: Boolean(holding), updating: updating > 0, clearQueued,
    });
  }

  function clearQueued() {
    report("clear");
  }

  function stateChanged(state) {
    if (closed || state.id !== id) return;
    if (!state.active) {
      stop();
      return;
    }
    if (state.queue) {
      queue = state.queue;
      showQueue();
    }
    const next = state.waiting ? ASKING : state.paused ? PAUSED : "";
    if (next === blocked && (state.interruption ?? interruption) === interruption && !state.denied) return;
    blocked = next;
    interruption = state.interruption ?? interruption;
    revision++;
    // A prompt or a takeover invalidates the unfinished audio. A refusal also
    // clears the waiting instructions on the desktop; a takeover keeps them.
    // Muted or without a microphone, no audio is unfinished: waiting for a pause in
    // speech nobody can hear would hold Rem's next instruction forever.
    discardPhrase = !deaf();
    onChange({ blocked, waitingForSilence: !blocked && discardPhrase, missed: "", partial: "" });
    partial = "";
    if (holding) release(holding);
    if (!discardPhrase && !blocked) markReady();
  }

  // Nothing is being heard: muted, or the microphone is away.
  function deaf() {
    return muted || away;
  }

  // The desktop may start Rem's next instruction: no unfinished speech can change it.
  function markReady() {
    void check("ready").then(() => wake());
  }

  // Live voice stopped hearing (muted, or the microphone went away). Speech cut off then
  // never finishes: input held for it is let go, and Rem doesn't wait for a pause in it.
  function stopHearing() {
    if (partial) {
      partial = "";
      onChange({ partial: "" });
    }
    if (holding) release(holding);
    if (!discardPhrase) return;
    discardPhrase = false;
    onChange({ waitingForSilence: false });
    if (!blocked) markReady();
  }
  const unsubscribe = bridge.onState(state => {
    if (state.id !== id) return;
    if (state.openThread && !closed) {
      window.dispatchEvent(new CustomEvent("gofer:rem-open-thread", { detail: { threadId } }));
      return;
    }
    // The bar's microphone button. Every request is answered with its number, even when
    // nothing changes, so the bar knows which of its clicks the answer is for.
    if (typeof state.muteRequest === "boolean") {
      const ask = Number.isSafeInteger(state.muteAsk) ? state.muteAsk : 0;
      if (!setMuted(state.muteRequest, ask) && ask) report("mute", { muted, spoken: Boolean(spokenUnmute()), ask });
      return;
    }
    desktopEvents++;
    stateChanged(state);
    void wake();
  });

  // [carry]: Continue on the ended session's banner may bring back what was left to do.
  // Not after a stop the queue couldn't apply or words the phone guard refused.
  function end(message = "", cancelPending = false, carry = true) {
    if (closed) return;
    closed = true;
    clearTimeout(onceTimer);
    unsubscribe();
    // An ending with a reason (the quiet timeout, an error) isn't the user's stop: Rem's goal
    // for RT Computer Use goes on without live voice. Stop, a stop word and words the phone
    // guard refused end it.
    void update("stop", message && carry ? { lost: true } : undefined).catch(() => {});
    onEnd(message, cancelPending, carry ? queue.instructions.map(item => item.text) : [], started);
  }

  function stop(message = "", carry = true) {
    end(message, true, carry);
  }

  async function check(action, message) {
    if (closed) return false;
    try {
      const requestedAt = desktopEvents;
      const state = await update(action, message);
      if (desktopEvents === requestedAt) {
        if (!state.active || state.id !== id) stop();
        else stateChanged(state);
      }
      return !closed && state.active && state.id === id && state.accepted !== false && state;
    } catch (error) {
      end(ipcErrorMessage(error));
      return false;
    }
  }

  // A correction is being spoken: the desktop stops input under way and holds
  // Rem's next Computer call until this phrase's queue update lands. [soft]: only weak
  // words so far, so held controls under way keep moving and only new batches wait. A
  // strong word later in the same phrase makes it a hard hold; a later phrase gets a hold
  // of its own, so the reply to an earlier phrase doesn't let it go.
  function hold(soft = false) {
    if (holding && holdPhrase === phrases && (soft || !holdSoft)) return;
    holding = ++sequence;
    holdSoft = soft;
    holdPhrase = phrases;
    report("hold", soft ? { sequence: holding, soft: true } : holding);
    showQueue();
  }

  // [reason], for the phrase trace: "decided" (Rem's reply or the queue update landed),
  // "no-control-word" (the finished phrase lost the weak word that held it) or "" for a
  // prompt, a takeover, a pause or a mute.
  function release(sequenceHeld, reason = "") {
    if (holding && sequenceHeld >= holding) holding = 0;
    report("release", reason ? { sequence: sequenceHeld, reason } : sequenceHeld);
    showQueue();
  }

  // One phrase's times through the stages, in ms from when it was first heard, to the
  // desktop's action log: numbers only, never words.
  function sendTrace(trace) {
    const at = time => time ? Math.round(time - trace.heard) : null;
    report("trace", {
      phrase: trace.phrase, speechEnd: at(trace.speechEnd), final: at(trace.final), sent: at(trace.sent),
      reply: at(trace.reply), hold: trace.hold || "", guess: trace.guess || "none", guessLead: trace.guessLead ?? null,
    });
  }

  // Rem's chat gets the words as a normal message and starts or continues a task
  // there. The bar says where they went. A takeover or prompt doesn't change
  // where they belong; Stop ends the session before anything is sent.
  async function sendToRem(text) {
    report("reply", `Sent to Rem: ${quoted(text)}`);
    const sent = await Promise.resolve().then(() => onRem?.(text)).then(Boolean, () => false);
    if (!sent && !closed) {
      const missed = `Rem didn't get ${quoted(text)}. Say it again or type it in Rem's chat.`;
      report("failure", missed);
      onChange({ missed });
    }
  }

  // Talking to Rem: the phrase goes to Rem's chat at once, in the order heard, and Rem's
  // reply shows on the bar. The next phrase doesn't wait for this one's reply: Rem reads
  // phrases that arrive while it replies together, oldest first, so a reply to a later
  // phrase answers the earlier ones too. Input held for a correction ("wait", "actually")
  // stays held until Rem has replied to its phrase; by then any change to the queue is in.
  // A phrase with a stop word Rem didn't get stops everything, as a failed queue update does.
  function askRem(words, stopWord, marker, trace) {
    let asked = false;
    // Takeovers and questions so far: Rem's early reads for these words carry it.
    const heardIn = interruption;
    updates = updates.then(async () => {
      if (closed) return;
      if (screen) {
        const verdict = await Promise.resolve().then(() => screen(words)).catch(() => null);
        if (closed) return;
        if (verdict?.allowed !== true) {
          stop(verdict?.detail || SCREEN_FAILED, false);
          return;
        }
      }
      // Started here, in order: Rem's chat sends its messages one at a time as called.
      asked = true;
      asking.set(marker, true);
      const sent = () => { trace.sent = now(); };
      const reply = Promise.resolve().then(() => onRem?.(words, { onSent: sent, interruption: heardIn })).catch(() => false);
      answers = Promise.all([answers, reply.then(answer => answered(marker, answer, stopWord, words, trace))]);
    }).catch(error => end(ipcErrorMessage(error))).finally(() => {
      if (asked) return;
      updating--;
      showQueue();
    });
    return updates;
  }

  // Rem's answer to the phrase [marker]: its reply, "" when none came in time, or false
  // when Rem didn't get the words.
  function answered(marker, reply, stopWord, words, trace) {
    const open = asking.delete(marker);
    if (open) {
      updating--;
      // Rem read every earlier phrase before or with this one, so they are answered too.
      if (reply !== false) {
        for (const earlier of [...asking.keys()]) {
          if (earlier < marker) {
            asking.delete(earlier);
            updating--;
          }
        }
      }
    }
    if (closed) return;
    if (open || reply === false) release(marker, "decided");
    if (reply === false || reply === null || reply === undefined) {
      if (stopWord) return stop(STOP_UNSURE, false);
      const missed = `Rem didn't get ${quoted(words)}. Say it again or type it in Rem's chat.`;
      report("failure", missed);
      onChange({ missed });
    } else if (typeof reply === "string" && reply.trim() && marker > shownReply) {
      shownReply = marker;
      report("reply", reply.trim());
    }
    if (open && reply !== false) {
      trace.reply = now();
      sendTrace(trace);
    }
    showQueue();
    void wake();
  }

  // One update per phrase, in order. A failed call still adds the words as heard,
  // unless they had a stop word: then live voice stops.
  function queueUpdate(words, stopWord = false, trace = { heard: now() }) {
    const marker = ++sequence;
    trace.phrase = marker;
    if (talkToRem) {
      updating++;
      showQueue();
      return askRem(words, stopWord, marker, trace);
    }
    const capture = revision;
    // Phone words reach the worker's message only once the phone guard allowed them:
    // a turn that ends while they're still being checked must not quote them.
    if (!screen) heardSinceTurn.push(words);
    updating++;
    showQueue();
    updates = updates.then(async () => {
      if (closed) return;
      if (screen) {
        const verdict = await Promise.resolve().then(() => screen(words)).catch(() => null);
        if (closed) return;
        if (verdict?.allowed !== true) {
          stop(verdict?.detail || SCREEN_FAILED, false);
          return;
        }
        heardSinceTurn.push(words);
      }
      let result;
      try {
        result = await onUpdate(queue, words);
      } catch (error) {
        result = { instructions: null, reason: ipcErrorMessage(error) };
      }
      if (closed) return;
      // The update call heard a stop the stop words missed, such as "quit it". A stop
      // counts even after a takeover or prompt.
      if (result?.stop) return stop();
      if (stopWord && !result?.instructions && !result?.rem) return stop(STOP_UNSURE, false);
      if (result?.rem) {
        // The worker's message never quotes words meant for Rem; any part left for
        // the screen reaches it through the queue.
        const said = heardSinceTurn.indexOf(words);
        if (said !== -1) heardSinceTurn.splice(said, 1);
        void sendToRem(result.rem);
      }
      if (capture !== revision) {
        // A takeover or prompt came first: the words no longer apply.
        release(marker);
        return;
      }
      const state = await check("update-queue", { items: result?.instructions ?? null, heard: words, release: marker });
      if (holding && marker >= holding) holding = 0;
      if (!state) return;
      trace.reply = now();
      sendTrace(trace);
      if ((state.queue?.instructions.length ?? 0) > MAX_INSTRUCTIONS) {
        stop("Too many queued instructions. Start live voice again.");
        return;
      }
      if (result && !result.instructions && result.reason) onChange({ missed: `Added as heard: ${result.reason}` });
    }).catch(error => end(ipcErrorMessage(error))).finally(() => {
      updating--;
      showQueue();
      void wake();
    });
    return updates;
  }

  // Rem waits on a question, an approval or a takeover: "continue", "yes", "no" or a
  // choice's name answers it, as the bar's buttons do. Phone words pass the phone guard first.
  async function answerAloud(words) {
    const asked = blocked;
    if (screen) {
      const verdict = await Promise.resolve().then(() => screen(words)).catch(() => null);
      if (closed) return;
      if (verdict?.allowed !== true) return stop(verdict?.detail || SCREEN_FAILED, false);
    }
    const reply = spokenReply(words, { names });
    const state = await check("answer", { reply: reply || "", words });
    if (!state || state.answered) return;
    onChange({ missed: state.needsClick ? NEEDS_CLICK : NOT_AN_ANSWER[asked] || NOT_AN_ANSWER[ASKING] });
  }

  function workerMessage() {
    const said = heardSinceTurn.splice(0).map(text => `“${text}”`).join(" ");
    return said ? `Live voice: ${said}` : "Live voice: continue with the instruction queue.";
  }

  async function wake() {
    const waiting = queue.instructions.some(item => item.state !== "running");
    if (closed || working || blocked || discardPhrase || busy() || !waiting || idleTurns > IDLE_TURNS) return;
    working = true;
    const turn = ++sequence;
    const capture = revision;
    try {
      // A queue nobody spoke to or worked on for two minutes is stale.
      if (queue.touchedAt && Date.now() - queue.touchedAt > STALE_MS) {
        return stop("Queued speech expired. Start live voice again.");
      }
      // A status from before a takeover or prompt says nothing about now: the
      // next fresh endpoint wakes the worker again.
      if (!await check("status") || busy() || capture !== revision || blocked || discardPhrase) return;
      if (!await check("dispatch", { sequence: turn })) {
        if (!closed && capture === revision) stop("Computer couldn't start the next instruction safely.");
        return;
      }
      // The worker's last words, for Rem's check of its goal (computer-control.cjs).
      let reply = "";
      const result = await onMessage(workerMessage(), {
        threadId, plan: id + ":" + turn,
        get cancelled() { return closed; },
        report(action, message) {
          if (action === "reply" && typeof message === "string") reply = message;
          report(action, message);
        },
      });
      if (closed) return;
      const ended = await check("finished", { sequence: turn, reply: reply.slice(0, 4000) });
      if (!ended) return;
      idleTurns = ended.taken ? 0 : idleTurns + 1;
      const left = ended.queue?.instructions.length ?? 0;
      let missed = "";
      if (!result) {
        // Never retry an uncertain delivery or run the rest of a failed plan.
        if (left) clearQueued();
        missed = left ? "Rem couldn't finish. Repeat the remaining instructions."
          : result === false ? "Rem was busy. Please repeat that." : "";
      } else if (ended.dropped) missed = `Rem stopped before finishing “${ended.dropped}”.`;
      else if (idleTurns > IDLE_TURNS && left) {
        clearQueued();
        missed = "Rem didn't take the queued instructions. Repeat them.";
      }
      if (missed) {
        report("failure", missed);
        onChange({ missed });
      }
    } catch (error) {
      stop(ipcErrorMessage(error));
    } finally {
      working = false;
      if (!closed) void wake();
    }
  }

  // [ask]: the bar's request this answers (see the bar's microphone button above). Returns
  // whether anything changed.
  function setMuted(next, ask = 0) {
    if (closed || next === muted) return false;
    muted = next;
    wakeOnce = false;
    clearTimeout(onceTimer);
    if (muted) partial = "";
    onMute(muted);
    report("mute", { muted, spoken: Boolean(spokenUnmute()), ...(ask ? { ask } : {}) });
    onChange(muted ? { muted, partial: "" } : { muted });
    if (muted) stopHearing();
    return true;
  }

  // A phrase with "mute" or "unmute" in it: each part in the order it was said. Words said
  // while muted go nowhere.
  function heardInOrder(parts, capturedAt) {
    let said = false;
    for (const part of parts) {
      if (closed) return;
      if (typeof part.muted === "boolean") setMuted(part.muted);
      else if (!muted) {
        said = true;
        act(part.words, part.words, part.words, true, capturedAt);
      }
    }
    if (!said && holding) release(holding);
    if (partial) {
      partial = "";
      onChange({ partial: "" });
    }
  }

  function heard(text, phrase, capturedAt = revision, endpoint = false) {
    if (closed) return;
    const final = Boolean(phrase || endpoint);
    const once = final && wakeOnce;
    if (once) wakeOnce = false;
    if (wakeWord) {
      const said = phrase;
      text = stripWakeWord(text, wakeWord);
      phrase = phrase && stripWakeWord(phrase, wakeWord);
      if (final) wakeWord = "";
      // Only the wake word was said in that phrase: there's nothing to do yet.
      if (said && !phrase.trim()) {
        partial = "";
        onChange({ partial: "" });
        // "Computer…" and a pause: the next phrase is the one heard, if it comes soon.
        if (once) {
          wakeOnce = true;
          clearTimeout(onceTimer);
          onceTimer = setTimeout(() => { if (wakeOnce && !partial) setMuted(true); }, WAKE_ONCE_MS);
        }
        return;
      }
    }
    const words = (phrase || text).trim();
    if (voiceControl(words, final, { names })?.stop || (phrase && text && voiceControl(text, false, { names })?.stop)) return stop();
    const parts = final && words ? muteCommands(words, { names }) : null;
    if (parts) heardInOrder(parts, capturedAt);
    else if (!muted && final && !blocked && capturedAt === revision && voiceControl(words, true, { names })?.pause) pauseAloud();
    else if (!muted) act(text, phrase, words, final, capturedAt);
    else if (partial) {
      partial = "";
      onChange({ partial: "" });
    }
    // The wake word's one phrase is done and it didn't say "unmute": muted again.
    if (once && !parts) setMuted(true);
  }

  // "Pause": Rem pauses, as with Pause on the bar, and the words go nowhere else. The desktop
  // pauses before the input held while it was said is let go.
  function pauseAloud() {
    report("pause");
    partial = "";
    idleTurns = 0;
    onChange({ partial: "", missed: "" });
    if (holding) release(holding);
  }

  function act(text, phrase, words, final, capturedAt) {
    const control = voiceControl(words, final, { names });
    // Only a boundary from the current capture period can clear the discard.
    const stale = capturedAt !== revision;
    // Words said after Rem started waiting on the user answer it; they never join the queue.
    if (blocked && final && !stale) {
      // The phrase the prompt interrupted is over. Listen normally until the answer:
      // discarding restarts the recognizer at every pause without the sound before it,
      // which cut the start off a "yes" said just then.
      discardPhrase = false;
      if (words) void answerAloud(words);
      return;
    }
    if (stale && !discardPhrase) {
      discardPhrase = true;
      onChange({ waitingForSilence: true });
      void check("waiting-for-silence");
    }
    if (discardPhrase || blocked) {
      if (final && !stale && !blocked) {
        discardPhrase = false;
        onChange({ waitingForSilence: false });
        void check("ready").then(() => wake());
      }
      return;
    }
    const at = now();
    if (!final && partial === text) {
      // The same words after one more decode: the guess a decision could start from.
      if (text && stableText !== text) {
        stableText = text;
        stableAt = at;
      }
      return;
    }
    if (!heardAt) heardAt = at;
    if (text && text !== partial) changedAt = at;
    partial = text;
    onChange({ partial: text, missed: "" });
    // Words like "wait", "actually" or "don't" may change the running work. Weak words
    // alone ("no", "I mean") hold softly: held controls keep moving.
    if (control && (working || queue.instructions.length)) hold(Boolean(control.soft));
    if (!final) return;
    const trace = { heard: heardAt || at, speechEnd: changedAt || at, final: at, hold: "" };
    if (stableText) {
      trace.guess = guessKey(stableText) === guessKey(words) ? "match" : "changed";
      trace.guessLead = Math.round(at - stableAt);
    } else trace.guess = "none";
    heardAt = changedAt = stableAt = 0;
    stableText = "";
    partial = "";
    idleTurns = 0;
    phrases++;
    if (holding && holdPhrase === phrases - 1) trace.hold = holdSoft ? "soft" : "hard";
    // The finished phrase has no control word left: a soft hold made for it is let go.
    if (holding && holdSoft && holdPhrase === phrases - 1 && !control) release(holding, "no-control-word");
    if (words) void queueUpdate(words, Boolean(control?.stopWord), trace);
    else if (holding) release(holding);
  }

  return {
    threadId, stop, end, heard, wake,
    mute: () => setMuted(true),
    // [wakeWord]: the wake word unmuted it, and the phrase starts with that word. Then only
    // that phrase is heard, unless it says "unmute".
    unmute({ wakeWord: word = "" } = {}) {
      if (closed || !muted) return;
      setMuted(false);
      if (word) {
        wakeWord = word;
        wakeOnce = true;
        if (!names.includes(word)) names.push(word);
      }
    },
    toggleMute: () => setMuted(!muted),
    get muted() { return muted; },
    // Settles once every update heard so far has been applied and Rem has answered it.
    get settled() { return updates.then(() => answers); },
    get revision() { return revision; },
    get discardPhrase() { return discardPhrase; },
    // Rem waits on the user's answer: the recognizer ends a short phrase after a short pause.
    get answering() { return Boolean(blocked); },
    // Instructions brought back by Continue start as soon as the session does.
    async start() {
      const state = await check("start", source || resume.length || talkToRem
        ? { ...(source ? { source } : {}), ...(resume.length ? { resume } : {}), ...(talkToRem ? { talkToRem } : {}) } : undefined);
      if (state) started = true;
      if (state && resume.length) void wake();
      return state;
    },
    listening: () => check("listening"),
    // The microphone's trouble, for the bar (micWatchdog.js): "", "no-sound" or
    // "reconnecting", with the device's name.
    micProblem: (problem, label = "") => report("mic", { problem, label }),
    // The microphone went away and couldn't be reopened. Live voice goes on without it: the
    // queue and Rem's work carry on, Stop and the bar still work, and the bar says the
    // microphone is away until micBack(). A missing microphone never ends live voice, so it
    // can't stop Rem using the computer.
    micAway(label = "") {
      if (closed) return;
      away = true;
      report("mic", { problem: "away", label });
      onChange({ micAway: true });
      stopHearing();
    },
    // The chosen microphone is open again and its sound reaches the recognizer.
    micBack() {
      if (closed || !away) return;
      away = false;
      report("mic", { problem: "" });
      onChange({ micAway: false });
    },
    get away() { return away; },
    get blocked() { return Boolean(blocked); },
    get closed() { return closed; },
  };
}

function quoted(text) {
  return `“${text}”`;
}

function now() {
  return globalThis.performance?.now?.() ?? Date.now();
}

// Words compared for the record-only guess: case and punctuation don't count.
function guessKey(text) {
  return text.toLowerCase().replace(/[^\p{L}\p{N}\s']+/gu, " ").replace(/\s+/g, " ").trim();
}

// Asks the backend's fast model for the new queue. Always resolves: a failed
// request gives instructions null, and the desktop adds the words as heard.
export async function updateInstructionQueue(queue, heard, { provider, model = "" }) {
  try {
    const response = await fetch(apiUrl("/chat/computer-queue"), {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ heard, queue, provider, model }),
    });
    const payload = await response.json();
    if (!response.ok) return { instructions: null, reason: payload.error || "The queue update failed." };
    return {
      instructions: Array.isArray(payload.instructions) ? payload.instructions : null, reason: payload.reason || "",
      rem: typeof payload.rem === "string" ? payload.rem : "", stop: payload.stop === true, ms: payload.ms,
    };
  } catch {
    return { instructions: null, reason: "Couldn't reach the queue service." };
  }
}

// The phone guard's check of a phrase heard from the paired phone. Resolves to
// { allowed, detail }; a failed check counts as refused, so live voice stops.
export async function screenPhonePhrase(text) {
  try {
    const response = await fetch(apiUrl("/computer/phone-phrase"), {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) return { allowed: false, detail: SCREEN_FAILED };
    return { allowed: payload.allowed === true, detail: typeof payload.detail === "string" ? payload.detail : "" };
  } catch {
    return { allowed: false, detail: SCREEN_FAILED };
  }
}
