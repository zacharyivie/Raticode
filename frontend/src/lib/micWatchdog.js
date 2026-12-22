import { SILENT_INPUT_MS, createSilenceWatch } from "./audioDevices.js";

// Live voice's microphone watch. A microphone can stop without an error: the audio
// system suspends it, a Bluetooth headset switches profile, or the device goes away and
// its track ends. Live voice then heard nothing while the bar still said Listening, so
// it seemed to ignore the user. The watch notices, reopens the microphone and tells the
// bar what is wrong.
//
// Feed heard() each buffer of sound, call check() about once a second and ended() when
// the track ends. report(problem) gets "" (sound is arriving), "no-sound" (only exact
// zeros: muted or switched off) or "reconnecting". Without [reopen] (the paired phone's
// microphone, which only the phone can restart) a stall reports "no-sound" and waits.
// After [attempts] reopens in a row bring no sound, fail() is called once: live voice then
// waits for the microphone to come back (ChatComposer's waitForLiveMicrophone). It never
// ends live voice, so a lost microphone can't stop Rem using the computer.
const MIC_STALL_MS = 3000;
const MIC_REOPEN_ATTEMPTS = 3;

export function createMicWatchdog({
  reopen = null, report, fail, now = () => Date.now(),
  stallMs = MIC_STALL_MS, attempts = MIC_REOPEN_ATTEMPTS, silentMs = SILENT_INPUT_MS,
}) {
  let lastAudio = now();
  let tries = 0;
  let reopening = false;
  let closed = false;
  let problem = "";
  let silence = createSilenceWatch(silentMs);

  function set(next) {
    if (closed || next === problem) return;
    problem = next;
    report(next);
  }

  async function check() {
    if (closed || reopening || now() - lastAudio < stallMs) return;
    if (!reopen) return set("no-sound");
    if (tries >= attempts) {
      closed = true;
      fail();
      return;
    }
    tries++;
    reopening = true;
    set("reconnecting");
    try {
      await reopen();
    } catch {
      // Counted as a try: the next check tries again or gives up.
    } finally {
      reopening = false;
      // The new microphone gets the same time to deliver sound.
      lastAudio = now();
      silence = createSilenceWatch(silentMs);
    }
  }

  return {
    heard(hasSound, durationMs) {
      if (closed) return;
      lastAudio = now();
      if (reopening) return;
      tries = 0;
      const signal = silence(hasSound, durationMs);
      if (signal === "silent") set("no-sound");
      else if (hasSound) set("");
    },
    check,
    ended() {
      lastAudio = -Infinity;
      return check();
    },
    close() {
      closed = true;
    },
    get problem() {
      return problem;
    },
  };
}

// Whether PCM (an ArrayBuffer or a typed array) holds anything but exact zeros. A sample
// isn't zero exactly when one of its bytes isn't.
export function pcmHasSound(pcm) {
  const bytes = pcm instanceof ArrayBuffer ? new Uint8Array(pcm) : new Uint8Array(pcm.buffer, pcm.byteOffset, pcm.byteLength);
  return bytes.some(byte => byte !== 0);
}
