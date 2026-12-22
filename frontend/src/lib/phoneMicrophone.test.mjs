import assert from "node:assert/strict";
import test from "node:test";
import { createPhoneMicrophone } from "./phoneMicrophone.js";
import { createWakeListener } from "./wakeWord.js";

// 16-bit little-endian samples as the phone's base64url text.
function phoneText(samples) {
  const bytes = Buffer.alloc(samples.length * 2);
  samples.forEach((value, index) => bytes.writeInt16LE(value, index * 2));
  return bytes.toString("base64url");
}

test("the phone's sound is kept in memory and handed to every listener, like the desktop microphone", () => {
  const phone = createPhoneMicrophone();
  const heard = [];
  const levels = [];
  const unsubscribe = phone.subscribe(pcm => heard.push(new Int16Array(pcm)));
  phone.watchLevel(level => levels.push(level));
  assert.equal(phone.deviceId, "phone");
  const start = phone.preroll.position;
  phone.push(phoneText([0, 1000, -1000]));
  phone.push(phoneText([16000, -16000]));
  assert.deepEqual(heard.map(pcm => [...pcm]), [[0, 1000, -1000], [16000, -16000]]);
  assert.equal(levels.length, 2);
  assert.ok(levels[1] > levels[0], "louder sound shows a higher level");
  assert.deepEqual([...new Int16Array(phone.preroll.since(start))], [0, 1000, -1000, 16000, -16000]);
  unsubscribe();
  // Empty, odd-length and malformed pieces never reach a listener.
  phone.subscribe(pcm => heard.push(new Int16Array(pcm)));
  phone.push("");
  phone.push("%%%");
  phone.push(Buffer.from([1]).toString("base64url"));
  assert.equal(heard.length, 2);
  phone.close();
  phone.push(phoneText([5]));
  assert.equal(heard.length, 2, "a closed microphone takes no more sound");
  assert.equal(phone.preroll.size, 0, "closing drops the buffered sound");
});

test("base64url text from the phone decodes without padding, including - and _", () => {
  const phone = createPhoneMicrophone();
  const heard = [];
  phone.subscribe(pcm => heard.push([...new Uint8Array(pcm)]));
  phone.push("AAH_-w");
  assert.deepEqual(heard, [[0, 1, 255, 251]]);
});

test("the wake word listens to the phone the same way it listens to this computer", async () => {
  const phone = createPhoneMicrophone();
  const sent = [];
  const woke = [];
  const listener = createWakeListener({
    capture: phone,
    wakeWord: "computer",
    transcription: {
      start: async () => ({ sessionId: "s" }),
      chunk: async (_id, pcm) => { sent.push(pcm.byteLength); return { text: "computer open mail" }; },
      cancel: async () => {},
    },
    onWake: wake => woke.push(wake),
  });
  const loud = Array.from({ length: 4000 }, (_, index) => (index % 2 ? 12000 : -12000));
  phone.push(phoneText(loud));
  for (let i = 0; i < 5 && !woke.length; i++) await new Promise(resolve => setImmediate(resolve));
  assert.equal(woke.length, 1);
  assert.ok(sent.length > 0, "the phone's sound went to the recognizer");
  listener.close();
  phone.close();
});
