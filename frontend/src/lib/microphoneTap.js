// A microphone's sound for the speech recognizer, with nothing missing.
//
// Sound is read on the browser's audio thread (public/microphone-tap.js) and waits for the
// window when the window is busy. A ScriptProcessorNode, used before, calls the window for
// each buffer and drops the sound of every call it misses. Drawing Rem's chat after a phrase
// kept the window busy for a few hundred milliseconds, just as the next phrase began, so
// live voice lost "Stop", "Mute" and the first words of sentences. It stays as the fallback
// for a browser without audio worklets.

const TAP_MODULE = "microphone-tap.js";
const BUFFER_SAMPLES = 4096;
// How long stopping waits for sound still on its way. A stuck audio context sends none.
const FLUSH_MS = 150;

/**
 * Starts an audio context and loads the tap. Call it just before getUserMedia, so it is
 * ready to read the first sound once the microphone opens. Returns
 * { listen(stream, onSamples), flush(), state, sampleRate, close() }; a context that can't
 * start rejects listen(). onSamples(samples, sampleRate) gets each buffer in order.
 */
export function openMicrophoneTap(AudioContextConstructor) {
  let context = null;
  let source = null;
  let node = null;
  let sink = null;
  let worklet = false;
  let flushed = null;
  let closed = false;
  const ready = (async () => {
    context = new AudioContextConstructor();
    const [loaded] = await Promise.all([loadTap(context), context.resume?.()]);
    worklet = loaded;
  })();
  // listen() reports a failure; one that comes when nobody listens any more is not an error.
  ready.catch(() => {});

  function delivered() {
    const done = flushed;
    flushed = null;
    done?.();
  }

  return {
    get state() { return context?.state; },
    get sampleRate() { return context?.sampleRate ?? 0; },
    async listen(stream, onSamples) {
      await ready;
      if (closed) return;
      source = context.createMediaStreamSource(stream);
      if (worklet) {
        node = new AudioWorkletNode(context, "microphone-tap", {
          numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [1], channelCount: 1, channelCountMode: "explicit",
        });
        node.port.onmessage = ({ data }) => {
          if (closed) return;
          if (data === "flushed") delivered();
          else onSamples(data, context.sampleRate);
        };
      } else {
        node = context.createScriptProcessor(BUFFER_SAMPLES, 1, 1);
        node.onaudioprocess = (event) => {
          onSamples(new Float32Array(event.inputBuffer.getChannelData(0)), context.sampleRate);
          delivered();
        };
      }
      sink = context.createGain();
      sink.gain.value = 0;
      source.connect(node);
      node.connect(sink);
      sink.connect(context.destination);
    },
    // Resolves once the sound the microphone delivered so far has reached onSamples. A
    // stopped or stuck context delivers none, so it never waits longer than FLUSH_MS.
    async flush() {
      if (closed || !node || context.state !== "running") return;
      await new Promise((resolve) => {
        flushed = resolve;
        if (worklet) node.port.postMessage("flush");
        setTimeout(resolve, FLUSH_MS);
      });
      flushed = null;
    },
    async close() {
      if (closed) return;
      closed = true;
      if (node && worklet) node.port.onmessage = null;
      else if (node) node.onaudioprocess = null;
      source?.disconnect();
      node?.disconnect();
      sink?.disconnect();
      await context?.close?.();
    },
  };
}

async function loadTap(context) {
  if (!context.audioWorklet?.addModule || typeof globalThis.AudioWorkletNode !== "function") return false;
  try {
    await context.audioWorklet.addModule(new URL(TAP_MODULE, document.baseURI).href);
    return true;
  } catch (error) {
    console.warn("The microphone tap couldn't load; busy moments may lose sound.", error);
    return false;
  }
}
