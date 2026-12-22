import { audioInputConstraints } from "./audioDevices.js";
import { levelFromSamples } from "./voiceDots.js";
import { PrerollBuffer } from "./wakeWord.js";

// A microphone kept open for RT Computer Use's wake word, so live voice starts without
// waiting for it. Every quarter second of sound goes into an in-memory PrerollBuffer
// (the last few seconds only) and to each subscriber, as 16 kHz 16-bit PCM.
// close() stops the microphone and drops the buffered sound.
export async function openWarmMicrophone({
  deviceId = "default",
  mediaDevices = globalThis.navigator?.mediaDevices,
  AudioContextConstructor = globalThis.window?.AudioContext || globalThis.window?.webkitAudioContext,
  onEnded = () => {},
} = {}) {
  if (!mediaDevices?.getUserMedia || !AudioContextConstructor) throw new Error("Audio recording is not available in this desktop build.");
  const stream = await mediaDevices.getUserMedia(audioInputConstraints(deviceId));
  const stopTracks = () => stream.getTracks?.().forEach(track => track.stop());
  let context;
  try {
    context = new AudioContextConstructor();
    await context.resume?.();
  } catch (error) {
    stopTracks();
    throw error;
  }
  const preroll = new PrerollBuffer();
  const listeners = new Set();
  const levels = new Set();
  const source = context.createMediaStreamSource(stream);
  const processor = context.createScriptProcessor(4096, 1, 1);
  const sink = context.createGain();
  sink.gain.value = 0;
  const chunkSamples = Math.max(1, Math.floor(context.sampleRate / 4));
  let chunks = [];
  let buffered = 0;
  processor.onaudioprocess = (event) => {
    const chunk = new Float32Array(event.inputBuffer.getChannelData(0));
    const level = levelFromSamples(chunk);
    for (const listener of levels) listener(level);
    chunks.push(chunk);
    buffered += chunk.length;
    if (buffered < chunkSamples) return;
    const pcm = pcmChunksToPcm16(chunks, context.sampleRate);
    chunks = [];
    buffered = 0;
    preroll.push(pcm);
    for (const listener of [...listeners]) listener(pcm);
  };
  source.connect(processor);
  processor.connect(sink);
  sink.connect(context.destination);
  let closed = false;
  const track = stream.getAudioTracks?.()[0];
  const ended = () => { if (!closed) onEnded(); };
  track?.addEventListener?.("ended", ended, { once: true });
  return {
    deviceId,
    preroll,
    // Each new quarter second of sound, after it has joined the preroll.
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    // How loud each buffer is, for the listening dots.
    watchLevel(listener) {
      levels.add(listener);
      return () => levels.delete(listener);
    },
    close() {
      if (closed) return;
      closed = true;
      track?.removeEventListener?.("ended", ended);
      listeners.clear();
      levels.clear();
      processor.onaudioprocess = null;
      source.disconnect();
      processor.disconnect();
      sink.disconnect();
      stopTracks();
      preroll.clear();
      void context.close?.();
    },
  };
}

// Float samples at the input's rate, as 16 kHz 16-bit little-endian PCM.
export function pcmChunksToPcm16(chunks, inputSampleRate) {
  const inputLength = chunks.reduce((total, chunk) => total + chunk.length, 0);
  const input = new Float32Array(inputLength);
  let inputOffset = 0;
  for (const chunk of chunks) {
    input.set(chunk, inputOffset);
    inputOffset += chunk.length;
  }
  const outputSampleRate = 16_000;
  const ratio = inputSampleRate / outputSampleRate;
  const outputLength = Math.max(1, Math.floor(input.length / ratio));
  const pcm = new ArrayBuffer(outputLength * 2);
  const view = new DataView(pcm);
  for (let index = 0; index < outputLength; index += 1) {
    const start = Math.floor(index * ratio);
    const end = Math.max(start + 1, Math.floor((index + 1) * ratio));
    let sum = 0;
    for (let sample = start; sample < end && sample < input.length; sample += 1) {
      sum += input[sample];
    }
    const value = Math.max(-1, Math.min(1, sum / (end - start)));
    view.setInt16(index * 2, value < 0 ? value * 0x8000 : value * 0x7fff, true);
  }
  return pcm;
}
