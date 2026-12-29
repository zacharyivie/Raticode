// RT Computer Use's wake word (Settings > Developer > Feature Preview > RT Computer Use).
// Off by default. While it's on, the microphone stays open and the last few seconds of
// sound wait in memory (PrerollBuffer), so "Computer! Play some music" works in one
// breath: once the wake word is heard, live voice starts from that cached audio, wake
// word and all, instead of from the moment the microphone was ready.
//
// Nothing here is written to disk. Between phrases the audio never leaves this window;
// only while someone is speaking does it go to Raticode's own speech recognizer on this
// computer to look for the wake word, and a phrase without it is dropped there and here.

export const DEFAULT_WAKE_WORD = "computer";
// Settings > Developer > Feature Preview > RT Computer Use.
export const WAKE_WORD_TEXT = {
  title: "Wake word",
  label: "RT Computer Use wake word",
  field: "Word to listen for",
  description: "Say a word such as “computer” to start live voice without clicking, and keep talking in the same breath.",
  on: "The microphone stays on while Raticode is open. Only the last 10 seconds of sound are kept, in memory on this computer, and speech that doesn't start with the wake word is dropped.",
  empty: "Enter a word to listen for.",
};
const WAKE_WORD_MAX_CHARS = 40;
// 16-bit mono PCM at 16 kHz, what the recognizer takes.
const BYTES_PER_SECOND = 32_000;
// The most sound kept in memory at once.
export const PREROLL_SECONDS = 10;
// Sound kept from just before the speech started, so the wake word's first sound isn't cut.
const LEAD_MS = 500;
// How long after speech starts the wake word may still come.
const CHECK_LIMIT_MS = 4_000;
// This much quiet ends a phrase.
const QUIET_END_MS = 1_200;
// Speech is louder than this (RMS, 0 to 1) and than three times the room's noise.
const MIN_SPEECH_LEVEL = 0.02;
// Speech holds its sound for at least this long, as in a syllable's vowel; clicks, taps
// and typing don't. Shorter sounds never go to the recognizer. Measured in 20 ms frames.
const FRAME_BYTES = 640;
const MIN_HELD_MS = 80;
// The recognizer heard this much without a single word: not speech, stop checking.
const NO_WORDS_MS = 3_000;
// Words that may come before the wake word: "Hey computer", "Okay, computer".
const FILLERS = new Set(["hey", "hi", "ok", "okay", "oh", "uh", "um", "so", "yo"]);
const MAX_FILLERS = 2;

const WORD = /[\p{L}\p{N}]+(?:['’][\p{L}\p{N}]+)*/gu;

function fold(word) {
  return word.toLowerCase().normalize("NFKD").replace(/[̀-ͯ]/g, "").replace(/’/g, "'");
}

// The words of a wake word, folded for matching. Settings stores what the user typed.
export function wakeWordTokens(value) {
  return String(value ?? "").match(WORD)?.map(fold) ?? [];
}

// Settings normalization: a short phrase, or the default when empty or unusable.
export function wakeWordValue(value) {
  const text = typeof value === "string" ? value.replace(/\s+/g, " ").trim().slice(0, WAKE_WORD_MAX_CHARS) : "";
  return wakeWordTokens(text).length ? text : DEFAULT_WAKE_WORD;
}

// Whether [text] starts with the wake word, after at most two fillers such as "hey".
// matched: the wake word was heard, and rest is what followed it, as heard.
// possible: not yet, but more words could still make it a match.
export function matchWakeWord(text, wakeWord) {
  const wake = wakeWordTokens(wakeWord);
  const heard = [...String(text ?? "").matchAll(WORD)].map(match => ({ word: fold(match[0]), end: match.index + match[0].length }));
  if (!wake.length) return { matched: false, possible: false, rest: String(text ?? "") };
  let possible = false;
  for (let skip = 0; skip <= MAX_FILLERS; skip++) {
    if (skip && (skip > heard.length || !FILLERS.has(heard[skip - 1].word))) break;
    const after = heard.slice(skip, skip + wake.length);
    if (after.length === wake.length && after.every((item, i) => item.word === wake[i])) {
      const end = after.at(-1).end;
      return { matched: true, possible: true, rest: String(text).slice(end).replace(/^[\s\p{P}]+/u, "") };
    }
    // The last word heard may still be growing: "comp" can become "computer".
    const growing = skip + after.length === heard.length;
    if (growing && after.every((item, i) => item.word === wake[i] || (i === after.length - 1 && wake[i].startsWith(item.word)))) {
      possible = true;
    }
  }
  return { matched: false, possible, rest: String(text ?? "") };
}

// Whether [text] has the wake word later than matchWakeWord accepts, as in "my computer is
// slow": the word was said, but not to wake anything. False when it isn't there at all, since
// the recognizer may have misheard a wake word the phone heard.
export function wakeWordLater(text, wakeWord) {
  const wake = wakeWordTokens(wakeWord);
  const heard = wakeWordTokens(text);
  if (!wake.length || matchWakeWord(text, wakeWord).matched) return false;
  return heard.some((_, start) => wake.every((word, i) => heard[start + i] === word));
}

// [text] without a leading wake word; unchanged when it doesn't start with one.
export function stripWakeWord(text, wakeWord) {
  const match = matchWakeWord(text, wakeWord);
  return match.matched ? match.rest : String(text ?? "");
}

// The last PREROLL_SECONDS of sound, in memory only. Positions count bytes since the
// buffer was made, so a reader can ask for everything after the point it last read
// (since), even while new sound keeps arriving.
export class PrerollBuffer {
  constructor(seconds = PREROLL_SECONDS) {
    this.limit = Math.max(2, Math.floor(seconds * BYTES_PER_SECOND) & ~1);
    this.chunks = [];
    this.start = 0;
    this.end = 0;
  }

  // How many bytes of sound are held now; never more than the limit.
  get size() {
    return this.end - this.start;
  }

  // Where the newest sound ends.
  get position() {
    return this.end;
  }

  push(pcm) {
    const view = pcm instanceof ArrayBuffer ? new Uint8Array(pcm) : new Uint8Array(pcm.buffer, pcm.byteOffset, pcm.byteLength);
    if (!view.length) return;
    this.end += view.length;
    if (view.length >= this.limit) {
      this.chunks = [{ at: this.end - this.limit, bytes: view.slice(view.length - this.limit) }];
      this.start = this.end - this.limit;
      return;
    }
    this.chunks.push({ at: this.end - view.length, bytes: view.slice() });
    while (this.end - this.start > this.limit) {
      const first = this.chunks[0];
      const over = this.end - this.start - this.limit;
      if (over >= first.bytes.length) {
        this.chunks.shift();
        this.start += first.bytes.length;
      } else {
        first.bytes = first.bytes.slice(over);
        first.at += over;
        this.start += over;
      }
    }
  }

  // The sound from [position] to now, as 16-bit PCM; what's already gone is left out.
  since(position) {
    const from = Math.max(this.start, Math.min(this.end, Number(position) || 0));
    const out = new Uint8Array(this.end - from);
    let offset = 0;
    for (const { at, bytes } of this.chunks) {
      if (at + bytes.length <= from) continue;
      const part = at < from ? bytes.subarray(from - at) : bytes;
      out.set(part, offset);
      offset += part.length;
    }
    return out.buffer;
  }

  // Forgets every sound held.
  clear() {
    this.chunks = [];
    this.start = this.end;
  }
}

// How loud a piece of 16-bit PCM is, 0 to 1 (RMS), from byte [start] for [length] bytes.
function pcmLevel(pcm, start = 0, length = pcm.byteLength - start) {
  const view = new DataView(pcm, start, length);
  const samples = Math.floor(length / 2);
  if (!samples) return 0;
  let sum = 0;
  for (let i = 0; i < samples; i++) {
    const value = view.getInt16(i * 2, true) / 0x8000;
    sum += value * value;
  }
  return Math.sqrt(sum / samples);
}

// Listens to a warm microphone (warmMicrophone.js) for the wake word.
// [transcription] is { start, chunk, cancel } (chatAttachments.js's streaming calls);
// start(words) gets the words the check listens for, so the recognizer can listen for them.
// [onWake]({ position, word }) gets where the wake phrase starts in capture.preroll, so live
// voice can transcribe from there, and the word it started with. [onCheck](active) says when
// sound goes to the recognizer.
// [busy]() is true while another recording has the microphone, such as a dictation in
// another chat box: nothing is checked then, and listening resumes after a quiet moment.
// [also]() lists more words that wake it for now, such as "unmute" while live voice is muted
// (spokenControls.js). They are checked in the same sound as the wake word, so nothing more is heard.
export function createWakeListener({
  capture, wakeWord, transcription, onWake, onCheck = () => {}, busy = () => false, also = () => [], now = () => Date.now(),
}) {
  const lead = Math.floor((LEAD_MS / 1000) * BYTES_PER_SECOND) & ~1;
  const noWordsBytes = Math.floor((NO_WORDS_MS / 1000) * BYTES_PER_SECOND) & ~1;
  const heldFrames = Math.ceil(MIN_HELD_MS / ((FRAME_BYTES / BYTES_PER_SECOND) * 1000));
  let state = "idle";
  let noise = 0;
  let quietSince = 0;
  let check = null;
  // Loud 20 ms frames in a row so far, carried from one piece of sound to the next.
  let heldRun = 0;

  // Whether [pcm] holds sound above [threshold] for MIN_HELD_MS in a row, counting
  // the run that ended the piece before.
  function held(pcm, threshold) {
    let found = false;
    for (let at = 0; at + FRAME_BYTES <= pcm.byteLength; at += FRAME_BYTES) {
      heldRun = pcmLevel(pcm, at, FRAME_BYTES) >= threshold ? heldRun + 1 : 0;
      if (heldRun >= heldFrames) found = true;
    }
    return found;
  }

  function endCheck() {
    const current = check;
    check = null;
    if (!current) return;
    current.closed = true;
    if (current.sessionId) void transcription.cancel(current.sessionId).catch(() => {});
    onCheck(false);
  }

  // Speech without the wake word: drop it here and in the recognizer, and wait for quiet.
  function reject() {
    endCheck();
    capture.preroll.clear();
    state = "rejected";
    quietSince = 0;
  }

  function wake(from, word) {
    endCheck();
    state = "woken";
    onWake({ position: from, word });
  }

  // The wake word and the words also() adds for now.
  function words() {
    return [wakeWord, ...also().filter(word => wakeWordTokens(word).length)];
  }

  // [answered]: where the sound the recognizer has now heard ends.
  function heard(current, text, answered) {
    if (check !== current || current.closed) return;
    const matches = words().map(word => ({ word, ...matchWakeWord(text, word) }));
    const match = matches.find(item => item.matched) || { matched: false, possible: matches.some(item => item.possible) };
    if (match.matched) wake(current.from, match.word);
    else if (!match.possible && wakeWordTokens(text).length) reject();
    // Seconds of sound without a single word, such as a fan or a door: not speech.
    else if (!wakeWordTokens(text).length && answered - current.from >= noWordsBytes) reject();
  }

  function send(current) {
    if (check !== current || current.closed || !current.sessionId) return;
    const pcm = capture.preroll.since(current.sent);
    current.sent = capture.preroll.position;
    if (!pcm.byteLength) return;
    const answered = current.sent;
    current.queue = current.queue.then(async () => {
      if (current.closed) return;
      const payload = await transcription.chunk(current.sessionId, pcm);
      heard(current, String(payload?.text || ""), answered);
    }).catch(() => { if (check === current) reject(); });
  }

  function startCheck(chunkBytes) {
    const from = Math.max(capture.preroll.position - chunkBytes - lead, 0);
    const current = { from, sent: from, sessionId: "", startedAt: now(), queue: Promise.resolve(), closed: false };
    check = current;
    state = "checking";
    onCheck(true);
    // The recognizer listens for the words that wake it: said alone, "computer" came out
    // as nothing about a third of the time without that.
    transcription.start(words()).then(({ sessionId }) => {
      if (current.closed) {
        void transcription.cancel(sessionId).catch(() => {});
        return;
      }
      current.sessionId = sessionId;
      send(current);
    }, () => { if (check === current) reject(); });
  }

  const unsubscribe = capture.subscribe(pcm => {
    if (state === "paused" || state === "woken" || state === "closed") return;
    const threshold = Math.max(MIN_SPEECH_LEVEL, noise * 3);
    const level = pcmLevel(pcm);
    const loud = level >= threshold;
    const speech = held(pcm, threshold);
    if (!loud) noise = noise ? noise * 0.9 + level * 0.1 : level;
    if (loud) quietSince = 0;
    else if (!quietSince) quietSince = now();
    const quiet = quietSince && now() - quietSince >= QUIET_END_MS;
    if (busy()) {
      // Another recording has the microphone: what's said there is never a wake phrase.
      reject();
      return;
    }
    if (state === "idle") {
      // Nothing is sent anywhere until someone speaks: a click or a tap doesn't count.
      if (speech) startCheck(pcm.byteLength);
      return;
    }
    if (state === "rejected") {
      if (quiet) state = "idle";
      return;
    }
    const current = check;
    send(current);
    if (now() - current.startedAt > CHECK_LIMIT_MS) return reject();
    // The phrase ended: let the recognizer answer for the last sound, then decide.
    if (quiet) void current.queue.then(() => { if (check === current) reject(); });
  });

  return {
    get state() { return state; },
    // Live voice has the microphone: stop listening for the wake word.
    pause() {
      if (state === "closed") return;
      endCheck();
      state = "paused";
      heldRun = 0;
    },
    // Live voice ended: wait for a quiet moment, then listen for the wake word again.
    resume() {
      if (state !== "paused" && state !== "woken") return;
      capture.preroll.clear();
      state = "rejected";
      quietSince = 0;
    },
    // Live voice was muted: listen again at once, from now. A muted phrase ended just before,
    // and "unmute" said right after it must be heard; waiting for a quiet moment lost it.
    // Nothing heard before now is checked.
    listen() {
      if (state !== "paused" && state !== "woken" && state !== "rejected") return;
      capture.preroll.clear();
      state = "idle";
      quietSince = 0;
      heldRun = 0;
    },
    close() {
      endCheck();
      state = "closed";
      unsubscribe();
    },
  };
}
