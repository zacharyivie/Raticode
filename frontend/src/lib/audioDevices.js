export function audioInputConstraints(deviceId = "default") {
  const selectedDevice = String(deviceId || "default");
  return {
    audio: {
      autoGainControl: true,
      channelCount: 1,
      echoCancellation: true,
      noiseSuppression: true,
      ...(selectedDevice === "default" ? {} : { deviceId: { exact: selectedDevice } }),
    },
  };
}

// A microphone muted on the device (a headset's flip-up boom), muted in the system's
// sound settings, or switched off with its receiver still plugged in opens normally but
// sends nothing but exact zeros. A live microphone never does, even in a silent room.
export const SILENT_INPUT_MS = 2000;

/**
 * Watches for that. Feed it each stretch of audio as (hasSound, durationMs); it returns
 * "silent" once the input has sent only zeros for SILENT_INPUT_MS, "live" when sound
 * comes back after that, and "" otherwise.
 */
export function createSilenceWatch(limitMs = SILENT_INPUT_MS) {
  let quietMs = 0;
  let silent = false;
  return (hasSound, durationMs) => {
    if (hasSound) {
      quietMs = 0;
      if (!silent) return "";
      silent = false;
      return "live";
    }
    quietMs += durationMs;
    if (silent || quietMs < limitMs) return "";
    silent = true;
    return "silent";
  };
}

/** What to tell someone whose microphone is sending no sound. */
export function silentInputMessage(label = "") {
  // Chromium calls the system default "Default" on Linux and "Default - <name>" on Windows.
  const named = String(label || "").trim().replace(/^default(\s*-\s*|$)/i, "").trim();
  const name = named || "Your microphone";
  return `${name} is sending no sound. It may be muted on the device or in your system's sound settings, or switched off. Unmute it, or choose another microphone in Settings > Devices.`;
}

// How often a microphone that went away is looked for. A microphone switched to another
// computer through a KVM switch, or unplugged, comes back with the same device ID, but not
// every system tells Chromium with a devicechange event, so this checks on a timer too.
export const MICROPHONE_RETURN_CHECK_MS = 2000;

// Errors no waiting fixes: access refused, or no audio recording in this build. Anything
// else (NotFoundError, OverconstrainedError for a chosen microphone that is gone,
// NotReadableError for one that is busy) can clear up once the microphone is back.
export function microphoneMayReturn(error) {
  return !["NotAllowedError", "SecurityError"].includes(error?.name)
    && !/not available in this desktop build/.test(error?.message || "");
}

// Whether [deviceId] (the choice in Settings > Devices) is among [devices]. The system
// default is there when any microphone is.
export function microphoneListed(devices, deviceId = "default") {
  const inputs = (devices || []).filter((device) => device.kind === "audioinput");
  const selected = String(deviceId || "default");
  return selected === "default" ? inputs.length > 0 : inputs.some((device) => device.deviceId === selected);
}

/**
 * Looks for the chosen microphone every [intervalMs] and on each devicechange, and calls
 * onBack() once when it is listed again. The choice itself never changes: the caller opens
 * the same [deviceId]. The first timed check waits a full interval, so a microphone that
 * fails to open while still listed is tried again then, not in a tight loop.
 * Returns stop().
 */
export function watchForMicrophone({
  deviceId = "default",
  onBack,
  mediaDevices = globalThis.navigator?.mediaDevices,
  intervalMs = MICROPHONE_RETURN_CHECK_MS,
  setTimer = (callback, ms) => globalThis.setInterval(callback, ms),
  clearTimer = (timer) => globalThis.clearInterval(timer),
}) {
  let stopped = false;
  let checking = false;
  async function check() {
    if (stopped || checking) return;
    checking = true;
    try {
      // Without a device list there is nothing to wait on: try the microphone again.
      const back = mediaDevices?.enumerateDevices
        ? microphoneListed(await mediaDevices.enumerateDevices(), deviceId)
        : true;
      if (!back || stopped) return;
      stop();
      onBack();
    } catch {
      // The next check tries again.
    } finally {
      checking = false;
    }
  }
  const onDeviceChange = () => { void check(); };
  const timer = setTimer(onDeviceChange, intervalMs);
  mediaDevices?.addEventListener?.("devicechange", onDeviceChange);
  function stop() {
    if (stopped) return;
    stopped = true;
    clearTimer(timer);
    mediaDevices?.removeEventListener?.("devicechange", onDeviceChange);
  }
  return stop;
}

export async function listAudioInputDevices(mediaDevices = globalThis.navigator?.mediaDevices) {
  if (!mediaDevices?.enumerateDevices) return [];
  const devices = await mediaDevices.enumerateDevices();
  let fallbackIndex = 0;
  return devices
    .filter((device) => device.kind === "audioinput")
    .map((device) => {
      fallbackIndex += 1;
      return {
        id: device.deviceId,
        label: device.label || `Microphone ${fallbackIndex}`,
      };
    });
}
