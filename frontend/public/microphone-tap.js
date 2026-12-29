/* global AudioWorkletProcessor, registerProcessor */
// Runs on the browser's audio thread (lib/microphoneTap.js): hands the microphone's sound
// to the window in order. The window may be busy; the messages wait for it, so no sound
// is lost. "flush" sends what has not filled a buffer yet, then "flushed".
const BUFFER_SAMPLES = 4096;

class MicrophoneTap extends AudioWorkletProcessor {
  constructor() {
    super();
    this.buffer = new Float32Array(BUFFER_SAMPLES);
    this.filled = 0;
    this.port.onmessage = () => {
      this.send();
      this.port.postMessage("flushed");
    };
  }

  send() {
    if (!this.filled) return;
    const samples = this.buffer.slice(0, this.filled);
    this.filled = 0;
    this.port.postMessage(samples, [samples.buffer]);
  }

  process(inputs, outputs) {
    // A microphone that ended has no channel: silence, as before it ended without sound.
    const input = inputs[0]?.[0];
    const length = input?.length ?? outputs[0][0].length;
    for (let index = 0; index < length; index += 1) {
      this.buffer[this.filled] = input ? input[index] : 0;
      this.filled += 1;
      if (this.filled === BUFFER_SAMPLES) this.send();
    }
    return true;
  }
}

registerProcessor("microphone-tap", MicrophoneTap);
