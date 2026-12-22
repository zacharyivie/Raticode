import assert from "node:assert/strict";
import test from "node:test";

import { MICROPHONE_RETURN_CHECK_MS, SILENT_INPUT_MS, audioInputConstraints, createSilenceWatch, microphoneListed, microphoneMayReturn, silentInputMessage, watchForMicrophone } from "./audioDevices.js";

test("a microphone sending only zeros is reported after two seconds, and again live once sound returns", () => {
  const watch = createSilenceWatch();
  // 341 ms buffers, as 16384 samples at 48 kHz arrive.
  const buffer = (16384 * 1000) / 48_000;
  const seen = [];
  for (let elapsed = 0; elapsed < SILENT_INPUT_MS + buffer; elapsed += buffer) seen.push(watch(false, buffer));
  assert.deepEqual(seen.filter(Boolean), ["silent"]);
  assert.equal(watch(false, buffer), "", "it says so once, not on every buffer");
  assert.equal(watch(true, buffer), "live");
  assert.equal(watch(true, buffer), "");
});

test("any sound at all restarts the count, so a quiet room is never taken for a muted microphone", () => {
  const watch = createSilenceWatch(1000);
  assert.equal(watch(false, 900), "");
  assert.equal(watch(true, 10), "");
  assert.equal(watch(false, 900), "");
  assert.equal(watch(false, 100), "silent");
});

test("the no-sound message names the microphone, except Chromium's generic Default", () => {
  assert.match(silentInputMessage("Stealth 600P Gen 2 USB Analog Stereo"), /^Stealth 600P Gen 2 USB Analog Stereo is sending no sound\. .*muted on the device or in your system's sound settings, or switched off\. .*Settings > Devices\.$/);
  assert.match(silentInputMessage("Default"), /^Your microphone is sending no sound\./);
  assert.match(silentInputMessage(""), /^Your microphone is sending no sound\./);
  assert.match(silentInputMessage("Default - Headset Microphone (Jabra Evolve2)"), /^Headset Microphone \(Jabra Evolve2\) is sending no sound\./);
  assert.match(silentInputMessage("Defaulted USB mic"), /^Defaulted USB mic is sending no sound\./);
});

test("the system default microphone is opened without pinning a device", () => {
  assert.equal(audioInputConstraints("default").audio.deviceId, undefined);
  assert.deepEqual(audioInputConstraints("usb-mic").audio.deviceId, { exact: "usb-mic" });
});

// A fake device list whose microphones come and go, with a timer the test fires by hand.
function kvmDesk(listed = []) {
  const handlers = new Set();
  const desk = {
    listed,
    enumerations: 0,
    timers: new Map(),
    nextTimer: 0,
    mediaDevices: {
      async enumerateDevices() {
        desk.enumerations++;
        return desk.listed.map(deviceId => ({ deviceId, kind: "audioinput", label: deviceId }));
      },
      addEventListener(type, handler) { if (type === "devicechange") handlers.add(handler); },
      removeEventListener(type, handler) { if (type === "devicechange") handlers.delete(handler); },
    },
    setTimer(callback, ms) { const id = ++desk.nextTimer; desk.timers.set(id, { callback, ms }); return id; },
    clearTimer(id) { desk.timers.delete(id); },
    async tick() { for (const { callback } of [...desk.timers.values()]) callback(); await new Promise(resolve => setImmediate(resolve)); },
    async deviceChange() { for (const handler of [...handlers]) handler(); await new Promise(resolve => setImmediate(resolve)); },
    get listening() { return handlers.size; },
  };
  return desk;
}

test("a chosen microphone switched away through a KVM is looked for on a timer until it is back, then reported once", async () => {
  const desk = kvmDesk(["webcam-mic"]);
  const back = [];
  const stop = watchForMicrophone({ deviceId: "kvm-mic", onBack: () => back.push("kvm-mic"), ...desk });
  assert.equal([...desk.timers.values()][0].ms, MICROPHONE_RETURN_CHECK_MS);
  assert.equal(desk.enumerations, 0, "the first check waits a full interval, so a failed reopen never loops");
  await desk.tick();
  await desk.tick();
  assert.equal(desk.enumerations, 2);
  assert.deepEqual(back, [], "another microphone being there doesn't count");
  // The KVM switches back. No devicechange comes: the timer finds it.
  desk.listed = ["webcam-mic", "kvm-mic"];
  await desk.tick();
  assert.deepEqual(back, ["kvm-mic"]);
  assert.equal(desk.timers.size, 0, "it stops looking once the microphone is back");
  assert.equal(desk.listening, 0);
  await desk.tick();
  assert.deepEqual(back, ["kvm-mic"]);
  stop();
});

test("a devicechange finds a returned microphone without waiting for the timer, and stop() ends the watch", async () => {
  const desk = kvmDesk([]);
  const back = [];
  watchForMicrophone({ deviceId: "kvm-mic", onBack: () => back.push(1), ...desk });
  desk.listed = ["kvm-mic"];
  await desk.deviceChange();
  assert.deepEqual(back, [1]);

  const later = kvmDesk([]);
  const stop = watchForMicrophone({ deviceId: "kvm-mic", onBack: () => back.push(2), ...later });
  stop();
  later.listed = ["kvm-mic"];
  await later.tick();
  await later.deviceChange();
  assert.deepEqual(back, [1], "a stopped watch never reports");
  assert.equal(later.enumerations, 0);
});

test("the system default is back when any microphone is, and errors that waiting can't fix aren't waited on", () => {
  assert.equal(microphoneListed([], "default"), false);
  assert.equal(microphoneListed([{ deviceId: "x", kind: "audiooutput" }], "default"), false);
  assert.equal(microphoneListed([{ deviceId: "x", kind: "audioinput" }], "default"), true);
  assert.equal(microphoneListed([{ deviceId: "x", kind: "audioinput" }], "kvm-mic"), false);
  assert.equal(microphoneMayReturn(Object.assign(new Error("gone"), { name: "OverconstrainedError" })), true);
  assert.equal(microphoneMayReturn(Object.assign(new Error("none"), { name: "NotFoundError" })), true);
  assert.equal(microphoneMayReturn(Object.assign(new Error("busy"), { name: "NotReadableError" })), true);
  assert.equal(microphoneMayReturn(Object.assign(new Error("no"), { name: "NotAllowedError" })), false);
  assert.equal(microphoneMayReturn(new Error("Audio recording is not available in this desktop build.")), false);
});
