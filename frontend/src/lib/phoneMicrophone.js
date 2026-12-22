import { levelFromSamples } from "./voiceDots.js";
import { PrerollBuffer } from "./wakeWord.js";

// The paired phone's microphone as a live voice source. The phone streams 16 kHz 16-bit
// mono PCM over its paired connection; the backend hands each piece to this window
// (IPC "gofer:computer-phone"), and push() feeds it here. It has the same shape as
// openWarmMicrophone's capture, so live voice and the wake word listen to it the same
// way: the last few seconds wait in memory (preroll) and each new piece goes to every
// subscriber. Nothing is written to disk. close() drops the buffered sound.
export function createPhoneMicrophone() {
  const preroll = new PrerollBuffer();
  const listeners = new Set();
  const levels = new Set();
  let closed = false;
  return {
    deviceId: "phone",
    preroll,
    // A piece of the phone's sound, as base64url text (what the phone sent) or bytes.
    push(data) {
      if (closed) return;
      const pcm = typeof data === "string" ? base64UrlToPcm(data) : data;
      if (!pcm?.byteLength) return;
      const even = pcm.byteLength & ~1;
      const sound = even === pcm.byteLength ? pcm : pcm.slice(0, even);
      if (!sound.byteLength) return;
      preroll.push(sound);
      if (levels.size) {
        const level = levelFromSamples(pcmToFloats(sound));
        for (const listener of [...levels]) listener(level);
      }
      for (const listener of [...listeners]) listener(sound);
    },
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    watchLevel(listener) {
      levels.add(listener);
      return () => levels.delete(listener);
    },
    get closed() { return closed; },
    close() {
      if (closed) return;
      closed = true;
      listeners.clear();
      levels.clear();
      preroll.clear();
    },
  };
}

// Unpadded base64url, as the phone protocol sends it, to an ArrayBuffer.
function base64UrlToPcm(text) {
  const plain = String(text || "").replace(/-/g, "+").replace(/_/g, "/");
  if (!plain) return new ArrayBuffer(0);
  const padded = plain + "=".repeat((4 - (plain.length % 4)) % 4);
  let binary;
  try {
    binary = atob(padded);
  } catch {
    return new ArrayBuffer(0);
  }
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
  return bytes.buffer;
}

function pcmToFloats(pcm) {
  const view = new DataView(pcm);
  const samples = new Float32Array(Math.floor(pcm.byteLength / 2));
  for (let index = 0; index < samples.length; index += 1) samples[index] = view.getInt16(index * 2, true) / 0x8000;
  return samples;
}
