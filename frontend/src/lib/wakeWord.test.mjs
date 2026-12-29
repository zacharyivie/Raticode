import assert from "node:assert/strict";
import test from "node:test";

import { PREROLL_SECONDS, PrerollBuffer, createWakeListener, matchWakeWord, stripWakeWord, wakeWordLater, wakeWordValue } from "./wakeWord.js";

const QUARTER = 8000; // bytes in a quarter second of 16 kHz 16-bit PCM

// A quarter second of PCM: a quiet room, or speech, each chunk tagged with its number
// in the first sample so a test can tell which chunks reached the recognizer.
function chunk(index, loud) {
  const pcm = new ArrayBuffer(QUARTER);
  const view = new DataView(pcm);
  const level = loud ? 9000 : 30;
  for (let i = 1; i < QUARTER / 2; i++) view.setInt16(i * 2, i % 2 ? level : -level, true);
  view.setInt16(0, index, true);
  return pcm;
}

function chunkNumbers(pcm) {
  const view = new DataView(pcm);
  const numbers = [];
  for (let offset = 0; offset < pcm.byteLength; offset += QUARTER) numbers.push(view.getInt16(offset, true));
  return numbers;
}

function fakeCapture() {
  const listeners = new Set();
  const preroll = new PrerollBuffer();
  let count = 0;
  return {
    preroll,
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    say(loud) {
      const pcm = chunk(++count, loud);
      preroll.push(pcm);
      for (const listener of [...listeners]) listener(pcm);
      return count;
    },
  };
}

// The recognizer: answers each chunk with the next words of [script] (one entry per
// chunk it hears).
function fakeTranscription(script) {
  const calls = { started: 0, cancelled: [], chunks: [], words: [] };
  let heard = 0;
  return {
    calls,
    async start(words) {
      calls.started++;
      calls.words.push(words);
      return { sessionId: `check-${calls.started}` };
    },
    async chunk(sessionId, pcm) {
      calls.chunks.push({ sessionId, numbers: chunkNumbers(pcm) });
      heard += pcm.byteLength / QUARTER;
      return { text: script.slice(0, heard).join(" ") };
    },
    async cancel(sessionId) {
      calls.cancelled.push(sessionId);
    },
  };
}

const settle = () => new Promise(resolve => setTimeout(resolve, 0));

test("the wake word matches at the start of a phrase, after a filler, in any case and punctuation", () => {
  assert.deepEqual(matchWakeWord("Computer! Play me some tunes on YouTube Music!", "computer"),
    { matched: true, possible: true, rest: "Play me some tunes on YouTube Music!" });
  assert.equal(matchWakeWord("Hey, computer, open my email", "Computer").rest, "open my email");
  assert.equal(matchWakeWord("ok hey rat code play music", "Rat Code").matched, true);
  assert.equal(matchWakeWord("Café, play jazz", "cafe").rest, "play jazz");
  assert.equal(matchWakeWord("My computer is slow", "computer").matched, false);
  assert.equal(matchWakeWord("My computer is slow", "computer").possible, false);
  // Still growing: "comp" can become "computer".
  assert.equal(matchWakeWord("comp", "computer").possible, true);
  assert.equal(matchWakeWord("hey", "computer").possible, true);
  assert.equal(stripWakeWord("Computer play music", "computer"), "play music");
  assert.equal(stripWakeWord("play music", "computer"), "play music");
});

test("an empty or unusable wake word falls back to the default", () => {
  assert.equal(wakeWordValue(""), "computer");
  assert.equal(wakeWordValue("  !!  "), "computer");
  assert.equal(wakeWordValue("  Hey   Rem  "), "Hey Rem");
  assert.equal(wakeWordValue("x".repeat(80)).length, 40);
});

test("the pre-roll cache keeps only the last few seconds, in memory", () => {
  const buffer = new PrerollBuffer();
  const limit = PREROLL_SECONDS * 32_000;
  for (let i = 1; i <= PREROLL_SECONDS * 4 + 12; i++) buffer.push(chunk(i, true));
  assert.equal(buffer.size, limit, "never more than PREROLL_SECONDS of sound");
  assert.equal(buffer.position, (PREROLL_SECONDS * 4 + 12) * QUARTER);
  // What's gone is left out: reading from the start gives only the newest seconds.
  const kept = chunkNumbers(buffer.since(0));
  assert.equal(kept.length, PREROLL_SECONDS * 4);
  assert.equal(kept[0], 13);
  assert.deepEqual(chunkNumbers(buffer.since(buffer.position - 2 * QUARTER)), [PREROLL_SECONDS * 4 + 11, PREROLL_SECONDS * 4 + 12]);
  buffer.clear();
  assert.equal(buffer.size, 0);
  assert.equal(buffer.since(0).byteLength, 0);
});

test("one breath: the wake word starts live voice from the cached audio before it was recognized", async () => {
  const capture = fakeCapture();
  const transcription = fakeTranscription(["", "Computer", "play me", "some tunes"]);
  const woken = [];
  let now = 0;
  const listener = createWakeListener({ capture, wakeWord: "computer", transcription, now: () => now, onWake: wake => woken.push(wake) });
  // A quiet room: nothing goes to the recognizer.
  for (let i = 0; i < 6; i++) { now += 250; capture.say(false); }
  await settle();
  assert.equal(transcription.calls.started, 0, "silence never leaves the window");
  // "Computer! Play me some tunes" in one breath.
  now += 250; const first = capture.say(true);
  await settle();
  now += 250; capture.say(true);
  await settle();
  assert.equal(woken.length, 1, "the wake word was heard");
  assert.equal(listener.state, "woken");
  assert.deepEqual(transcription.calls.cancelled, ["check-1"], "the wake check's recognizer session ends");
  // Live voice reads the cache from the wake phrase on, including what was said
  // while the wake word was still being recognized, and what comes after.
  now += 250; const later = capture.say(true);
  const cached = chunkNumbers(capture.preroll.since(woken[0].position));
  assert.ok(cached.includes(first - 1) || cached[0] === first, "a little lead before the speech is kept");
  assert.deepEqual(cached.slice(-3), [first, first + 1, later]);
});

test("speech without the wake word is dropped from the cache and the recognizer", async () => {
  const capture = fakeCapture();
  const transcription = fakeTranscription(["My computer", "is slow today"]);
  const woken = [];
  let now = 0;
  const listener = createWakeListener({ capture, wakeWord: "computer", transcription, now: () => now, onWake: wake => woken.push(wake) });
  now += 250; capture.say(true);
  await settle();
  assert.equal(woken.length, 0);
  assert.equal(listener.state, "rejected");
  assert.deepEqual(transcription.calls.cancelled, ["check-1"]);
  assert.equal(capture.preroll.size, 0, "the cached phrase is forgotten");
  // The rest of that sentence isn't checked; after a pause it listens again.
  for (let i = 0; i < 3; i++) { now += 250; capture.say(true); }
  await settle();
  assert.equal(transcription.calls.started, 1);
  for (let i = 0; i < 6; i++) { now += 250; capture.say(false); }
  assert.equal(listener.state, "idle");
});

test("live voice pauses the wake word, and it listens again only after a quiet moment", async () => {
  const capture = fakeCapture();
  const transcription = fakeTranscription(["Computer"]);
  let now = 0;
  const listener = createWakeListener({ capture, wakeWord: "computer", transcription, now: () => now, onWake() {} });
  listener.pause();
  now += 250; capture.say(true);
  await settle();
  assert.equal(transcription.calls.started, 0, "nothing is checked while live voice has the microphone");
  listener.resume();
  now += 250; capture.say(true);
  await settle();
  assert.equal(transcription.calls.started, 0, "the end of the last request isn't a new wake phrase");
  for (let i = 0; i < 6; i++) { now += 250; capture.say(false); }
  now += 250; capture.say(true);
  await settle();
  assert.equal(transcription.calls.started, 1);
  listener.close();
  now += 250; capture.say(true);
  await settle();
  assert.deepEqual(transcription.calls.cancelled, ["check-1"]);
});

// A quarter second with sound only in the 20 ms frames listed in [frames] (0 to 11),
// such as a key press or a click; loud enough on average to pass the old loudness check.
function burst(frames) {
  const pcm = new ArrayBuffer(QUARTER);
  const view = new DataView(pcm);
  for (const frame of frames) {
    for (let i = frame * 320; i < (frame + 1) * 320; i++) view.setInt16(i * 2, i % 2 ? 12000 : -12000, true);
  }
  return pcm;
}

function sayPcm(capture, pcm) {
  capture.preroll.push(pcm);
  capture.listeners.forEach(listener => listener(pcm));
}

function rawCapture() {
  const listeners = new Set();
  return {
    listeners,
    preroll: new PrerollBuffer(),
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}

test("clicks, taps and typing never start a wake word check", async () => {
  const capture = rawCapture();
  const transcription = fakeTranscription(["Computer"]);
  let now = 0;
  createWakeListener({ capture, wakeWord: "computer", transcription, now: () => now, onWake() {} });
  const quiet = burst([]);
  for (let i = 0; i < 4; i++) { now += 250; sayPcm(capture, quiet); }
  // One click, then a run of typing: short sounds with gaps, loud on average.
  now += 250; sayPcm(capture, burst([5]));
  for (let i = 0; i < 12; i++) { now += 250; sayPcm(capture, burst([0, 1, 4, 7, 8, 11])); }
  await settle();
  assert.equal(transcription.calls.started, 0, "no recognizer session for sounds shorter than a syllable");
});

test("a held sound starts a check even when it straddles two pieces of sound", async () => {
  const capture = rawCapture();
  const transcription = fakeTranscription(["Computer"]);
  const woken = [];
  let now = 0;
  createWakeListener({ capture, wakeWord: "computer", transcription, now: () => now, onWake: wake => woken.push(wake) });
  // 60 ms at the end of one quarter second and 60 ms at the start of the next.
  now += 250; sayPcm(capture, burst([9, 10, 11]));
  await settle();
  assert.equal(transcription.calls.started, 0);
  now += 250; sayPcm(capture, burst([0, 1, 2]));
  await settle();
  assert.equal(transcription.calls.started, 1);
  assert.equal(woken.length, 1);
});

test("sound the recognizer finds no words in stops being checked after three seconds", async () => {
  const capture = fakeCapture();
  const transcription = fakeTranscription(Array(40).fill(""));
  let now = 0;
  const listener = createWakeListener({ capture, wakeWord: "computer", transcription, now: () => now, onWake() {} });
  for (let i = 0; i < 4; i++) { now += 250; capture.say(false); }
  // A fan or a hum: loud, steady, wordless. Half a second of lead plus 2.5 s of it.
  for (let i = 0; i < 10; i++) { now += 250; capture.say(true); await settle(); }
  assert.equal(listener.state, "rejected", "no words in three seconds of sound: not speech");
  assert.deepEqual(transcription.calls.cancelled, ["check-1"]);
  assert.equal(capture.preroll.size, 0);
  // It doesn't start again until a quiet moment.
  for (let i = 0; i < 4; i++) { now += 250; capture.say(true); await settle(); }
  assert.equal(transcription.calls.started, 1);
});

test("a dictation in another chat box keeps the wake word from checking what is said", async () => {
  const capture = fakeCapture();
  const transcription = fakeTranscription(["Computer"]);
  const woken = [];
  let now = 0;
  let dictating = true;
  const listener = createWakeListener({ capture, wakeWord: "computer", transcription, busy: () => dictating, now: () => now, onWake: wake => woken.push(wake) });
  for (let i = 0; i < 6; i++) { now += 250; capture.say(true); await settle(); }
  assert.equal(transcription.calls.started, 0, "no recognizer session while another recording runs");
  assert.equal(capture.preroll.size, 0, "the dictated words aren't kept for the wake word");
  // A check already running when a dictation starts is ended.
  dictating = false;
  for (let i = 0; i < 6; i++) { now += 250; capture.say(false); }
  now += 250; capture.say(true);
  assert.equal(listener.state, "checking");
  dictating = true;
  now += 250; capture.say(true);
  await settle();
  assert.equal(listener.state, "rejected");
  assert.deepEqual(transcription.calls.cancelled, ["check-1"]);
  assert.equal(woken.length, 0);
  // Once it ends, the wake word listens again after a quiet moment.
  dictating = false;
  now += 250; capture.say(true);
  await settle();
  assert.equal(transcription.calls.started, 1, "the end of the dictation isn't a wake phrase");
  for (let i = 0; i < 6; i++) { now += 250; capture.say(false); }
  now += 250; capture.say(true);
  await settle();
  assert.equal(transcription.calls.started, 2);
  assert.equal(woken.length, 1);
});

test("while live voice is muted, the listener also wakes for “unmute”, in the same sound it checks for the wake word", async () => {
  const capture = fakeCapture();
  // Each check hears one phrase of its own.
  const phrases = ["Unmute and play", "Play some music", "Okay, unmute"];
  const transcription = fakeTranscription([]);
  transcription.chunk = async sessionId => ({ text: phrases[Number(sessionId.slice("check-".length)) - 1] });
  const woken = [];
  let also = [];
  let now = 0;
  const listener = createWakeListener({
    capture, wakeWord: "computer", transcription, also: () => also, now: () => now, onWake: wake => woken.push(wake),
  });
  // Not muted: "unmute" is just speech without the wake word, and it's dropped.
  now += 250; capture.say(true);
  await settle();
  assert.equal(woken.length, 0);
  assert.equal(listener.state, "rejected");
  for (let i = 0; i < 6; i++) { now += 250; capture.say(false); }
  // Muted: other speech is still dropped...
  also = ["unmute", "un mute"];
  now += 250; capture.say(true);
  await settle();
  assert.equal(woken.length, 0);
  assert.equal(listener.state, "rejected");
  assert.equal(capture.preroll.size, 0, "the dropped phrase is forgotten");
  for (let i = 0; i < 6; i++) { now += 250; capture.say(false); }
  // ...and "unmute" wakes it from the start of that phrase, saying which word did.
  now += 250; capture.say(true);
  await settle();
  assert.equal(woken.length, 1);
  assert.equal(woken[0].word, "unmute");
  assert.equal(typeof woken[0].position, "number");
  assert.equal(transcription.calls.started, 3, "one recognizer check per phrase, as for the wake word alone");
  // Each check tells the recognizer the words that wake it then.
  assert.deepEqual(transcription.calls.words, [["computer"], ["computer", "unmute", "un mute"], ["computer", "unmute", "un mute"]]);
});

test("muting listens for “unmute” at once, so an unmute said right after a mute is heard", async () => {
  const capture = fakeCapture();
  const transcription = fakeTranscription(["Unmute"]);
  const woken = [];
  let now = 0;
  const listener = createWakeListener({
    capture, wakeWord: "computer", transcription, also: () => ["unmute", "un mute"], now: () => now, onWake: wake => woken.push(wake),
  });
  // Live voice has the microphone; "…then mute" ends its phrase.
  listener.pause();
  for (let i = 0; i < 4; i++) { now += 250; capture.say(true); }
  // Muted at the end of that phrase, and "unmute" comes a quarter second later.
  listener.listen();
  assert.equal(listener.state, "idle");
  assert.equal(capture.preroll.size, 0, "nothing said before the mute is checked");
  now += 250; capture.say(false);
  now += 250; const first = capture.say(true);
  await settle();
  assert.equal(woken.length, 1, "no quiet moment needed first");
  assert.equal(woken[0].word, "unmute");
  assert.equal(transcription.calls.chunks[0].numbers[0], first - 1, "the check starts just before the word, not in the muted phrase");
  // A listener checking or rejecting a phrase starts over from now too.
  listener.pause();
  listener.listen();
  assert.equal(listener.state, "idle");
  listener.close();
  listener.listen();
  assert.equal(listener.state, "closed");
});

test("each check asks the recognizer to listen for the wake word", async () => {
  // Said alone, "computer" came out of the offline model as nothing about a third of the
  // time; the recognizer listens for it harder when it knows the word.
  const capture = fakeCapture();
  const transcription = fakeTranscription(["", "Computer"]);
  const woken = [];
  let now = 0;
  createWakeListener({ capture, wakeWord: "Hey Rem", transcription, now: () => now, onWake: wake => woken.push(wake) });
  now += 250; capture.say(true);
  await settle();
  assert.deepEqual(transcription.calls.words, [["Hey Rem"]]);
});

test("the wake word still wakes the listener while “unmute” does too", async () => {
  const capture = fakeCapture();
  const transcription = fakeTranscription(["Computer, open Mail"]);
  const woken = [];
  let now = 0;
  createWakeListener({ capture, wakeWord: "computer", transcription, also: () => ["unmute"], now: () => now, onWake: wake => woken.push(wake) });
  now += 250; capture.say(true);
  await settle();
  assert.deepEqual(woken.map(wake => wake.word), ["computer"]);
});

test("a wake word later in the sentence wasn't said to wake anything, but one misheard or left out may have been", () => {
  assert.equal(wakeWordLater("My computer is slow today", "computer"), true);
  assert.equal(wakeWordLater("I told Hey Rem about it", "hey rem"), true);
  assert.equal(wakeWordLater("Computer, open Mail", "computer"), false);
  assert.equal(wakeWordLater("Okay, hey computer, open Mail", "computer"), false);
  // The phone heard the word and the recognizer didn't: the request still counts.
  assert.equal(wakeWordLater("Commuter open Mail", "computer"), false);
  assert.equal(wakeWordLater("open Mail", "computer"), false);
  assert.equal(wakeWordLater("", "computer"), false);
});
