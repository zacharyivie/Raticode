import { useCallback, useEffect, useId, useImperativeHandle, useLayoutEffect, useRef, useState } from "react";
import { AudioLines, ChevronUp, LayoutGrid, Loader2, Mic, Paperclip, Send, Square, X } from "lucide-react";

import { AttachmentChip, AttachmentRow, AttachmentThumb, AttachmentTile, GoneAttachments, isGoneAttachment } from "./AttachmentTiles.jsx";
import { HtmlFileRow, isHtmlFile } from "./HtmlPreview.jsx";
import ComputerVoice from "./ComputerVoice.jsx";
import VoiceDots from "./VoiceDots.jsx";
import { computerVoiceSession, screenPhonePhrase, updateInstructionQueue } from "../lib/computerVoice.js";
import { createPhoneMicrophone } from "../lib/phoneMicrophone.js";
import { apiUrl } from "../lib/api.js";
import { noteHearing, noteLiveVoice, sendRemVoiceMessage } from "../lib/remHomeStore.js";

import {
  appendTranscription,
  cancelStreamingTranscription,
  finishStreamingTranscription,
  startStreamingTranscription,
  streamTranscriptionChunk,
} from "../lib/chatAttachments.js";
import { PROVIDER_PERMISSIONS, defaultPermissionMode } from "../lib/providerPermissions.js";
import { audioInputConstraints, createSilenceWatch, microphoneMayReturn, silentInputMessage, watchForMicrophone } from "../lib/audioDevices.js";
import { loadVoiceTidy, tidyTranscript } from "../lib/voiceTidy.js";
import { fileKind } from "../lib/fileKinds.js";
import { computerQuietMs, computerSilenceMessage } from "../lib/computerQuiet.js";
import { ANYWHERE_QUIET_AFTER_WORDS_MS, ANYWHERE_QUIET_BEFORE_WORDS_MS, DictationText, QUIET_MS } from "../lib/dictation.js";
import { ProgressiveTidy, TIDY_PAUSE_MS, hasVoice } from "../lib/progressiveTidy.js";
import { addRound, closeDictation, holdStop } from "../lib/dictationPunctuation.js";
import { DotMood, levelFromSamples } from "../lib/voiceDots.js";
import { openMicrophoneTap } from "../lib/microphoneTap.js";
import { openWarmMicrophone, pcmChunksToPcm16 } from "../lib/warmMicrophone.js";
import { createMicWatchdog, pcmHasSound } from "../lib/micWatchdog.js";
import { PrerollBuffer, createWakeListener } from "../lib/wakeWord.js";
import { UNMUTE_WORDS } from "../lib/spokenControls.js";
import { VoiceStage, atStage, reportQuietRecording, reportSilentInput, reportVoiceProblem, trackState } from "../lib/voiceDiagnostics.js";
import { announceVoicePhase, ariaKeyshortcuts, recordingInProgress, registerVoiceComposer, useDictationAutoSend, useDictationMode, useVoiceBinding, voiceShortcutLabel } from "../lib/voiceShortcut.js";

const menuClass = "ml-1 h-8 min-w-0 max-w-40 rounded-md border border-line bg-transparent px-1.5 text-xs text-ink outline-none hover:bg-slate-100 focus-visible:ring-2 focus-visible:ring-brand disabled:cursor-not-allowed disabled:opacity-50";

// A dictation started from another app tells the desktop's listening overlay how it went.
// Only the phase and a short status line go; never the words.
function announce(dictation, phase, { message = "", sent = false } = {}) {
  if (!dictation?.anywhere || dictation.announced) return;
  if (phase === "done" || phase === "error" || phase === "idle") dictation.announced = true;
  announceVoicePhase({ phase, global: true, message, sent });
}

const NO_ACTIVITY = () => {};
const ACTIVITY_HEARTBEAT_MS = 2000;

export default function ChatComposer({
  inputLabel,
  placeholder,
  sendLabel = "Send message",
  attachments = [],
  attachmentError = "",
  attachmentWarning = "",
  audioInputDeviceId = "default",
  contextKey = "",
  draft,
  focusRequest = 0,
  onAddAttachments = () => {},
  onAttachmentErrorChange = () => {},
  onAttachmentsChange,
  onDraftChange,
  // Called when the user changes the box themselves (typing, pasting, dictated words), and
  // every ACTIVITY_HEARTBEAT_MS with { dictating: true } while dictation listens. Never on
  // focus or when the box is filled or cleared for them. Rem's chat waits for it to stop.
  onActivity = NO_ACTIVITY,
  onSend,
  onStop,
  onSteer,
  computerVoice = null,
  backgroundVoice = null,
  onStartComputer = null,
  steeringPending = false,
  sending = false,
  sendDisabled = false,
  shortcutHint = "Enter to send · Shift+Enter for a new line",
  provider = "codex",
  permissionMode = defaultPermissionMode(provider),
  permissionOptions = PROVIDER_PERMISSIONS[provider] || [["default", "CLI default"]],
  onPermissionModeChange = () => {},
  machine = "",
  machines = [],
  machineLocked = false,
  onMachineChange = () => {},
  // Rem's own message box: dictation started from another app comes here.
  rem = false,
  // More buttons beside Attach, and more tiles beside the attachments (Rem's screenshot).
  tools = null,
  extraTiles = null,
  // Something besides the words and attachments to send, such as a screenshot.
  extraContent = false,
  // A status line under the box about what goes with the message.
  extraNote = "",
  // Send after dictation waits instead, such as while a screenshot is attached.
  holdAutoSend = false,
  // A key in the message box goes here first; returning true means it was handled (Rem's
  // "@" suggestions take Enter, Tab and the arrows while they show).
  onTextareaKeyDown = null,
  // Where the caret is after each change or move in the message box.
  onCaretChange = null,
  // { position, id }: put the caret there, such as after a completed "@" name.
  caretRequest = null,
  // More attributes for the message box, such as the suggestions' ARIA wiring.
  textareaProps = null,
  // Up arrow in an empty box: put the newest message you can still change back in it (Rem's
  // chat). Returns whether it did; otherwise the key does what it always does.
  onEditLast = null,
}) {
  const errorId = useId();
  const fileInputRef = useRef(null);
  const textareaRef = useRef(null);
  // The dictation in progress: the words already in the box, the words heard, and the
  // open recording session. In Press to start and stop, listening runs until the mic is
  // pressed again (or Enter); tapping the dotted line pauses and resumes without losing
  // words. In Hold to talk it runs while the mic or shortcut is held. Stopping either way
  // goes straight on to the words.
  const dictationRef = useRef(null);
  const levelRef = useRef(0);
  const draftRef = useRef(draft);
  draftRef.current = draft;
  const [voice, setVoice] = useState(null);
  const [transcriptionError, setTranscriptionError] = useState("");
  const [voiceNotice, setVoiceNotice] = useState("");

  const voicePhase = voice?.phase ?? "";
  const background = Boolean(voice?.background);
  const live = Boolean(voice?.live) && !background;
  const dictating = Boolean(voice) && !voice.live;
  const voiceTarget = background ? backgroundVoice : computerVoice;
  const voiceSending = background ? backgroundVoice?.sending : sending;
  const voiceBusy = useRef(false);
  voiceBusy.current = Boolean(voiceSending || sendDisabled && !background);
  useEffect(() => {
    if (!voiceBusy.current) void dictationRef.current?.live?.wake();
  }, [voiceSending, sendDisabled, background]);
  const computerRef = useRef(computerVoice);
  computerRef.current = voiceTarget;
  const listening = voicePhase === "listening";
  const dictationMode = useDictationMode();
  const dictationAutoSend = useDictationAutoSend();
  // With Send after dictation on: the words a finished dictation put in the box, waiting
  // for the box to show them so the send uses them. Anything else changing the box first
  // (typing, another chat) cancels it, and the words simply wait to be sent by hand.
  const autoSendRef = useRef(null);
  // Bumped when a finished dictation hands over its words, so the send happens even when the
  // box already showed them all (every word was tidied while listening).
  const [autoSendTick, setAutoSendTick] = useState(0);
  // This dictation listens while held: hold mode, unless it was started from the menu.
  const held = Boolean(voice?.held);

  function endDictation(dictation) {
    if (dictationRef.current !== dictation) return;
    dictation.stopWaitingForMic?.();
    dictation.stopWaitingForMic = null;
    dictation.stopOpeningMic?.();
    announce(dictation, "idle");
    dictation.session?.cancel();
    dictation.session = null;
    dictation.abort?.abort();
    window.clearTimeout(dictation.pauseTimer);
    window.clearTimeout(dictation.gapTimer);
    dictation.round?.abort.abort();
    dictationRef.current = null;
    levelRef.current = 0;
    setVoice(null);
  }

  useEffect(() => () => {
    const dictation = dictationRef.current;
    if (dictation?.live) return dictation.live.end();
    dictation?.stopOpeningMic?.();
    announce(dictation, "idle");
    dictation?.session?.cancel();
    dictation?.abort?.abort();
    dictationRef.current = null;
  }, []);

  useLayoutEffect(() => {
    const dictation = dictationRef.current;
    if (dictation?.live) {
      if (!computerRef.current || dictation.device !== audioInputDeviceId
        || (!dictation.background && dictation.context !== contextKey && dictation.live.threadId !== contextKey)) dictation.live.end();
      else dictation.context = contextKey;
      return;
    }
    if (dictation) endDictation(dictation);
    autoSendRef.current = null;
    setTranscriptionError("");
    setVoiceNotice("");
  }, [audioInputDeviceId, contextKey]);

  const computerEnabled = Boolean(voiceTarget);
  const computerScope = voiceTarget?.scope;
  useLayoutEffect(() => {
    const current = dictationRef.current;
    if (!computerEnabled || current?.scope !== computerScope) current?.live?.end();
  }, [computerEnabled, computerScope]);

  // A long silence stops listening, so the microphone isn't left on, and goes on to the
  // words as stopping does. The words stay.
  useEffect(() => {
    if (!listening) return undefined;
    const timer = window.setInterval(() => {
      const dictation = dictationRef.current;
      if (dictation?.live) {
        // Live voice uses the quiet timeout from Settings (15 minutes unless changed). Muted,
        // it waits to be unmuted however long that takes, and without its microphone, for the
        // microphone to come back.
        if (voiceSending || dictation.muted || dictation.live.away) dictation.lastWordsAt = Date.now();
        else if (Date.now() - dictation.lastWordsAt >= computerQuietMs(computerRef.current?.quiet)) {
          dictation.silenced = true;
          dictation.live.end(computerSilenceMessage(computerRef.current?.quiet));
        }
        return;
      }
      // Started from another app, it ends like a phone assistant: soon after you stop talking.
      const quiet = !dictation?.anywhere ? QUIET_MS
        : dictation.words.text ? ANYWHERE_QUIET_AFTER_WORDS_MS : ANYWHERE_QUIET_BEFORE_WORDS_MS;
      if (dictation?.session && Date.now() - dictation.lastWordsAt >= quiet) stopRef.current();
    }, 1000);
    return () => window.clearInterval(timer);
  }, [listening, voiceSending]);

  // M mutes or unmutes live voice, wherever Raticode's window has the keyboard except where
  // you type. The RT Computer Use bar never takes the keyboard, so it doesn't take keys from
  // the app Rem is using.
  const liveVoiceOn = Boolean(voice?.live);
  useEffect(() => {
    if (!liveVoiceOn) return undefined;
    function muteKey(event) {
      if (event.defaultPrevented || event.repeat || event.isComposing || event.ctrlKey || event.metaKey || event.altKey) return;
      if (event.key !== "m" && event.key !== "M") return;
      if (typingTarget(event.target)) return;
      const liveVoice = dictationRef.current?.live;
      if (!liveVoice || liveVoice.closed) return;
      event.preventDefault();
      liveVoice.toggleMute();
    }
    window.addEventListener("keydown", muteKey);
    return () => window.removeEventListener("keydown", muteKey);
  }, [liveVoiceOn]);

  // Listening counts as writing the message, even through a pause between words.
  useEffect(() => {
    if (!listening) return undefined;
    onActivity({ dictating: true });
    const timer = window.setInterval(() => onActivity({ dictating: true }), ACTIVITY_HEARTBEAT_MS);
    return () => window.clearInterval(timer);
  }, [listening, onActivity]);

  // Holding the mic: switching away from the window counts as letting go.
  const releaseRef = useRef(() => {});
  const stopRef = useRef(() => {});
  useEffect(() => {
    if (!held) return undefined;
    const release = () => releaseRef.current();
    window.addEventListener("blur", release);
    return () => window.removeEventListener("blur", release);
  }, [held]);

  useEffect(() => {
    const pending = autoSendRef.current;
    if (!pending) return;
    if (draft === pending.text) {
      autoSendRef.current = null;
      if (!sending && !sendDisabled && draft.trim()) onSend();
    } else if (draft !== pending.before) {
      autoSendRef.current = null;
    }
  }, [draft, sending, sendDisabled, onSend, autoSendTick]);

  useEffect(() => {
    if (!dictating || !textareaRef.current) return;
    textareaRef.current.scrollTop = textareaRef.current.scrollHeight;
  }, [draft, dictating]);

  useLayoutEffect(() => {
    resizeChatComposerTextarea(textareaRef.current);
  }, [draft]);

  useEffect(() => {
    if (!focusRequest) return;
    textareaRef.current?.focus();
  }, [focusRequest]);

  useEffect(() => {
    if (!caretRequest) return;
    const box = textareaRef.current;
    box?.focus();
    box?.setSelectionRange?.(caretRequest.position, caretRequest.position);
  }, [caretRequest]);

  function attachFiles(event) {
    const input = event.target;
    onAddAttachments(input.files);
    input.value = "";
  }

  // With tidying on, heard words stay out of the box until they are tidied; words that
  // were already there still show.
  function showWords(dictation) {
    if (dictationRef.current !== dictation || dictation.tidyOn) return;
    onDraftChange(appendTranscription(dictation.base, dictation.words.text));
    onActivity({ dictating: true });
  }

  // With tidying on, the box as this dictation last left it, unless something else changed
  // it since (the parent may not have re-rendered between two of its own changes yet).
  function boxText(dictation) {
    return dictation.wrote !== null && draftRef.current === dictation.wroteOver ? dictation.wrote : draftRef.current;
  }

  // With tidying on, words are only ever added to the end of the box: text already tidied,
  // and anything else in the box, stays as it is. A round while talking (hold) keeps its
  // closing full stop back until the next words show whether the sentence goes on; words
  // that couldn't be tidied (tidied: false) go in with basic capitals.
  function addToBox(dictation, words, { tidied = true, hold = false } = {}) {
    const box = boxText(dictation);
    const held = dictation.heldStop && dictation.wrote !== null && box === dictation.wrote;
    const round = hold && tidied ? holdStop(words) : { text: words, held: false };
    dictation.heldStop = round.held;
    return writeBox(dictation, addRound(box, round.text, { held, tidied }));
  }

  function writeBox(dictation, text) {
    dictation.wroteOver = draftRef.current;
    dictation.wrote = text;
    onDraftChange(text);
    onActivity({ dictating: true });
    return text;
  }

  // The dictation is over: its last sentence ends with a full stop, held back or missing.
  function closeBox(dictation) {
    if (dictation.wrote === null) return;
    const box = boxText(dictation);
    const closed = closeDictation(box);
    if (closed !== box) writeBox(dictation, closed);
  }

  // Recording or transcription can't go on: keep what was heard, as heard, with the reason.
  function dictationFailed(dictation, error) {
    if (dictationRef.current !== dictation) return;
    if (dictation.live) return dictation.live.end(microphoneErrorMessage(error));
    dictation.words.interrupted();
    const heard = dictation.words.text;
    // With tidying on, words already tidied are in the box; the rest goes after them as heard.
    const rest = dictation.tidyOn ? dictation.progress.tail(heard) : heard;
    const message = error instanceof Error ? error.message : "Live transcription stopped.";
    reportVoiceProblem(error?.voiceStage || VoiceStage.STREAM, error);
    announce(dictation, heard ? "done" : "error", { message: heard ? "Recording stopped early; your words so far are kept." : message });
    endDictation(dictation);
    if (heard) {
      if (!dictation.tidyOn) onDraftChange(appendTranscription(dictation.base, heard));
      else {
        if (rest) addToBox(dictation, rest, { tidied: false });
        closeBox(dictation);
      }
      setVoiceNotice(`${message} Your words so far are kept${dictation.tidyOn && rest ? ", untidied" : ""}.`);
    } else {
      setTranscriptionError(message);
    }
  }

  // The streaming recognizer for a dictation or live voice, once its session started.
  function newTranscriber(dictation, started) {
    if (started.notice) setVoiceNotice(started.notice);
    const transcriber = createStreamingTranscriber(
      started.sessionId,
      (text, phrase, capturedAt, endpoint, pauses) => {
        if (dictationRef.current !== dictation || dictation.session?.transcriber !== transcriber) return;
        if (dictation.live) return dictation.live.heard(text, phrase, capturedAt, endpoint, pauses);
        // Only new words count as speech: the recognizer answers every chunk, with the same
        // words during a pause, and those answers mustn't keep postponing the pause round.
        const newWords = Boolean(text.trim()) && text.trim() !== dictation.words.current;
        if (newWords) dictation.lastWordsAt = Date.now();
        dictation.words.partial(text);
        showWords(dictation);
        if (dictation.tidyOn && newWords) heardMore(dictation);
      },
      (error) => {
        if (dictation.session?.transcriber === transcriber) dictationFailed(dictation, error);
      },
      (notice) => setVoiceNotice(notice),
      dictation.live,
    );
    return transcriber;
  }

  // Live voice on the microphone the wake word keeps open: no microphone to start. It
  // transcribes the sound cached since dictation.from first (the wake phrase, when the
  // wake word started it), then each new piece as it arrives.
  // [current]: whether this session is still wanted (see openSession).
  async function openWarmSession(dictation, current) {
    const { capture, wakeWord: word } = dictation.warm;
    let started;
    try {
      // It hears the wake word again, at the start of the wake phrase and in "Stop, computer".
      started = await startStreamingTranscription(fetch, { listenFor: word ? [word] : [] });
    } catch (error) {
      throw atStage(error, VoiceStage.START);
    }
    if (!current()) {
      void cancelStreamingTranscription(started.sessionId).catch(() => {});
      return null;
    }
    const transcriber = newTranscriber(dictation, started);
    let closed = false;
    // This session's own microphone, once the wake word's one stopped sending sound.
    let own = null;
    let position = dictation.from;
    // The paired phone's microphone can only be restarted on the phone: the bar says so.
    const phone = capture.deviceId === "phone";
    const watch = createMicWatchdog({
      report: problem => dictation.live.micProblem(problem),
      fail: () => waitForLiveMicrophone(dictation),
      reopen: phone ? null : async () => {
        detach();
        own?.cancel();
        own = null;
        let next;
        try {
          next = await openLiveRecorder(transcriber, watch);
        } catch (error) {
          // Gone, not just slow: wait for it to come back rather than trying again at once.
          if (!closed && microphoneGone(error)) return waitForLiveMicrophone(dictation);
          throw error;
        }
        if (closed) next.cancel();
        else own = next;
      },
    });
    const feed = () => {
      const pcm = capture.preroll.since(position);
      position = capture.preroll.position;
      if (!pcm.byteLength) return;
      transcriber.push(pcm);
      watch.heard(pcmHasSound(pcm), pcm.byteLength / 32);
    };
    feed();
    let unsubscribe = capture.subscribe(feed);
    let unwatch = capture.watchLevel(level => { levelRef.current = level; });
    function detach() {
      unsubscribe();
      unwatch();
      unsubscribe = unwatch = () => {};
    }
    const ticker = window.setInterval(() => void watch.check(), MIC_CHECK_MS);
    function close() {
      closed = true;
      window.clearInterval(ticker);
      watch.close();
      detach();
      own?.cancel();
    }
    return {
      transcriber,
      micEnded: phone ? null : () => {
        detach();
        void watch.ended();
      },
      async stop() {
        close();
        return transcriber.finish();
      },
      cancel() {
        close();
        transcriber.cancel();
      },
    };
  }

  // A fresh microphone feeding live voice's [transcriber], for its microphone [watch]
  // to switch to when the one it had stopped sending sound.
  async function openLiveRecorder(transcriber, watch) {
    const AudioContextConstructor = window.AudioContext || window.webkitAudioContext;
    const tap = openMicrophoneTap(AudioContextConstructor);
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia(audioInputConstraints(audioInputDeviceId));
    } catch (error) {
      void tap.close();
      throw error;
    }
    let stopped = false;
    const stopMicrophone = () => {
      if (stopped) return;
      stopped = true;
      stream.getTracks?.().forEach(track => track.stop());
    };
    try {
      stream.getAudioTracks?.()[0]?.addEventListener?.("ended", () => void watch.ended(), { once: true });
      return await createLocalPcmRecorder({ stream, stopMicrophone }, tap,
        pcm => transcriber.push(pcm), level => { levelRef.current = level; }, () => {},
        (hasSound, durationMs) => watch.heard(hasSound, durationMs));
    } catch (error) {
      stopMicrophone();
      throw error;
    }
  }

  // [wanted]: whether live voice still wants this microphone. A mute that comes while it is
  // opening ends it: the microphone closes as soon as it opens, or the recorder or recognizer
  // as soon as it starts, and no sound reaches the recognizer.
  async function openSession(dictation, { wanted = null } = {}) {
    const current = () => dictationRef.current === dictation && (!wanted || wanted());
    if (dictation.warm) return openWarmSession(dictation, current);
    const AudioContextConstructor = window.AudioContext || window.webkitAudioContext;
    if (!navigator.mediaDevices?.getUserMedia || !AudioContextConstructor) {
      throw atStage(new Error("Audio recording is not available in this desktop build."), VoiceStage.MICROPHONE);
    }
    // Ready to record by the time the microphone opens, so its first sound isn't missed.
    const tap = openMicrophoneTap(AudioContextConstructor);
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia(audioInputConstraints(audioInputDeviceId));
    } catch (error) {
      void tap.close();
      throw atStage(error, VoiceStage.MICROPHONE);
    }
    // The mic is live before transcription or the audio context is ready. Both
    // startup cancellation and recorder cleanup can reach the same stream.
    let stopped = false;
    function stopMicrophone() {
      if (stopped) return;
      stopped = true;
      stream.getTracks?.().forEach((track) => track.stop());
      void tap.close();
    }
    if (!current()) {
      stopMicrophone();
      return null;
    }
    dictation.stopOpeningMic = stopMicrophone;
    // Live voice's microphone watch, once recording runs: it reopens a microphone that
    // ended or stopped sending sound, and the bar says so meanwhile. One that ends while
    // recording starts is handed to the watch as soon as there is one.
    let watch = null;
    let endedEarly = false;
    if (dictation.live) {
      stream.getAudioTracks?.()[0]?.addEventListener?.("ended", () => {
        if (watch) void watch.ended();
        else endedEarly = true;
      }, { once: true });
    }
    // Record from the moment the microphone is open. Starting the speech recognizer takes
    // a moment, and words said meanwhile wait here (in memory) until it can take them.
    const early = new PrerollBuffer(EARLY_SOUND_SECONDS);
    let transcriber = null;
    // A muted or switched-off microphone sends only zeros, so the line stays flat.
    // Say so while listening, naming the device, and keep listening for it to come back.
    const inputLabel = stream.getAudioTracks?.()[0]?.label || "";
    const noSoundNotice = silentInputMessage(inputLabel);
    dictation.inputLabel = inputLabel;
    let loggedSilence = false;
    let recorder;
    try {
      recorder = await createLocalPcmRecorder(
        { stream, stopMicrophone },
        tap,
        (pcm) => (transcriber ? transcriber.push(pcm) : early.push(pcm)),
        (level) => { levelRef.current = level; },
        (signal) => {
          if (dictationRef.current !== dictation) return;
          if (signal === "silent" && !loggedSilence) {
            loggedSilence = true;
            reportSilentInput(inputLabel, stream);
          }
          if (signal === "silent") setVoiceNotice(noSoundNotice);
          else setVoiceNotice((current) => (current === noSoundNotice ? "" : current));
        },
        (hasSound, durationMs) => watch?.heard(hasSound, durationMs),
      );
    } catch (error) {
      stopMicrophone();
      throw atStage(error, VoiceStage.RECORDER);
    }
    if (!current()) {
      recorder.cancel();
      return null;
    }
    dictation.stopOpeningMic = () => recorder.cancel();
    let started;
    try {
      started = await startStreamingTranscription();
    } catch (error) {
      recorder.cancel();
      throw atStage(error, VoiceStage.START);
    }
    if (!current()) {
      recorder.cancel();
      void cancelStreamingTranscription(started.sessionId).catch(() => {});
      return null;
    }
    transcriber = newTranscriber(dictation, started);
    const waiting = early.since(0);
    early.clear();
    if (waiting.byteLength) transcriber.push(waiting);
    dictation.stopOpeningMic = null;
    let closed = false;
    let ticker = 0;
    if (dictation.live) {
      watch = createMicWatchdog({
        report: problem => dictation.live.micProblem(problem, inputLabel),
        fail: () => waitForLiveMicrophone(dictation),
        async reopen() {
          recorder.cancel();
          let next;
          try {
            next = await openLiveRecorder(transcriber, watch);
          } catch (error) {
            // Gone, not just slow: wait for it to come back rather than trying again at once.
            if (!closed && microphoneGone(error)) return waitForLiveMicrophone(dictation);
            throw error;
          }
          if (closed) next.cancel();
          else recorder = next;
        },
      });
      ticker = window.setInterval(() => void watch.check(), MIC_CHECK_MS);
      if (endedEarly) void watch.ended();
    }
    function close() {
      closed = true;
      window.clearInterval(ticker);
      watch?.close();
    }
    return {
      transcriber,
      // Resolves to the session's words; a session that heard nothing gives "".
      async stop() {
        close();
        const { recorded, signal, stats } = await recorder.stop();
        dictation.noSignal = !signal;
        if (!recorded) {
          // A silent stretch was already reported while listening.
          if (!loggedSilence || stats?.anySound) reportQuietRecording({ ...stats, label: inputLabel, track: trackState(stream) });
          transcriber.cancel();
          dictation.silent = true;
          return "";
        }
        try {
          return await transcriber.finish();
        } catch (error) {
          if (NO_SPEECH.test(error?.message || "")) return "";
          throw atStage(error, error?.voiceStage || VoiceStage.FINISH);
        }
      },
      cancel() {
        close();
        recorder.cancel();
        transcriber.cancel();
      },
    };
  }

  // Live voice's microphone went away (unplugged, or switched to another computer through a
  // KVM switch) and couldn't be reopened. Live voice goes on without it: Rem keeps working
  // through the queue, Stop and the bar still work, and the bar says the microphone is away.
  // The chosen microphone is looked for (watchForMicrophone) and listened to again once it is
  // back, with a fresh recognizer. Muted, it waits for the unmute instead, which opens it.
  // Only Stop and the other endings end live voice: a missing microphone never does, so it
  // can't stop Rem using the computer.
  function waitForLiveMicrophone(dictation) {
    if (dictationRef.current !== dictation || !dictation.live || dictation.live.closed) return;
    dictation.stopOpeningMic?.();
    dictation.stopOpeningMic = null;
    dictation.session?.cancel();
    dictation.session = null;
    levelRef.current = 0;
    // The wake word's microphone went with it: live voice opens its own once it is back.
    if (dictation.warm?.capture?.deviceId !== "phone") dictation.warm = null;
    dictation.live.micAway(dictation.inputLabel || "");
    setVoice(current => current && { ...current, phase: "listening" });
    if (dictation.muted || dictation.stopWaitingForMic) return;
    dictation.stopWaitingForMic = watchForMicrophone({
      deviceId: dictation.device,
      onBack() {
        dictation.stopWaitingForMic = null;
        void listenAgain(dictation);
      },
    });
  }

  // The chosen microphone is listed again: open it and hear it with a fresh recognizer. A
  // microphone that still won't open is waited for again.
  async function listenAgain(dictation) {
    const wanted = () => dictationRef.current === dictation && !dictation.live.closed && !dictation.muted && !dictation.session;
    if (!wanted()) return;
    try {
      const session = await openSession(dictation, { wanted });
      if (!session) return;
      if (!wanted()) return session.cancel();
      dictation.session = session;
      dictation.lastWordsAt = Date.now();
      dictation.live.micBack();
    } catch (error) {
      if (!wanted()) return;
      if (microphoneCanReturn(error, true)) waitForLiveMicrophone(dictation);
      else dictation.live.end(microphoneErrorMessage(error));
    }
  }

  // Ends the open session and keeps its words. Used by pause, Done and the quiet timer.
  function closeSession(dictation) {
    const session = dictation.session;
    if (!session) return dictation.closing ?? Promise.resolve();
    dictation.session = null;
    levelRef.current = 0;
    const closing = (async () => {
      try {
        dictation.words.result(await session.stop());
        showWords(dictation);
      } catch (error) {
        session.cancel();
        dictationFailed(dictation, error);
      }
    })();
    dictation.closing = closing.finally(() => {
      if (dictation.closing === closing) dictation.closing = null;
    });
    return closing;
  }

  // The thread composer stays mounted when Rem fills either pane. Reuse its
  // recorder, but never route a background session through the visible draft.
  // [resume]: Continue on an ended session's banner brings back its unfinished instructions.
  useImperativeHandle(backgroundVoice?.startRef, () => (threadId, { resume = [] } = {}) =>
    startLiveVoice(backgroundVoice, threadId, null, null, resume));

  // RT Computer Use's wake word, when it's on: the microphone stays open, its last few
  // seconds wait in memory, and saying the wake word starts background live voice from
  // the start of that phrase. Regular dictation and live voice pause the listening.
  const warmRef = useRef(null);
  const wakeWord = backgroundVoice?.wakeWord || "";
  const backgroundRef = useRef(backgroundVoice);
  backgroundRef.current = backgroundVoice;
  const wakeStartRef = useRef(null);
  wakeStartRef.current = wake => startLiveVoice(backgroundRef.current, undefined, wake);
  // A dictation or live voice in any chat box has the microphone: no wake word checks then.
  // Live voice here that is muted leaves the microphone to the wake word, which may unmute it.
  function wakeBusy() {
    return !dictationRef.current?.muted && recordingInProgress();
  }
  // While live voice on [listener]'s microphone is muted, "unmute" wakes it too.
  function unmuteWords(listener) {
    const dictation = dictationRef.current;
    return dictation?.muted && listener && dictation.warm?.listener === listener ? UNMUTE_WORDS : [];
  }
  // The wake word or "unmute" heard while live voice on [listener]'s microphone is muted:
  // unmute from the start of that phrase. Returns whether it did.
  const unmuteRef = useRef(null);
  unmuteRef.current = (listener, wake) => {
    const dictation = dictationRef.current;
    if (!dictation?.muted || !dictation.live || dictation.live.closed || dictation.warm?.listener !== listener) return false;
    dictation.wakeFrom = wake.position;
    dictation.live.unmute({ wakeWord: UNMUTE_WORDS.includes(wake.word) ? "" : wake.word || "" });
    return true;
  };
  useEffect(() => {
    if (!wakeWord) return undefined;
    let closed = false;
    let warm = null;
    const report = state => backgroundRef.current?.onWakeState?.(state);
    function shut(message = "", { reopenLive = false } = {}) {
      if (!warm) return;
      const current = warm;
      warm = null;
      if (warmRef.current === current) warmRef.current = null;
      const live = dictationRef.current?.warm === current ? dictationRef.current : null;
      // Live voice on this microphone opens its own one when it can. Muted, or between
      // sessions, it waits for the microphone like live voice on its own one does.
      if (reopenLive && live?.session?.micEnded) live.session.micEnded();
      else if (reopenLive && live?.live && !live.live.closed) {
        live.warm = null;
        if (!live.muted) waitForLiveMicrophone(live);
      } else live?.live?.end(message);
      current.listener.close();
      current.capture.close();
    }
    // A microphone that went away (unplugged, or switched to another computer through a
    // KVM switch) is looked for until it is back, then opened again: the same one, as
    // chosen in Settings > Devices. Until then the toolbar says the wake word is paused.
    let stopWaiting = null;
    function waitForMicrophone() {
      if (closed || stopWaiting) return;
      stopWaiting = watchForMicrophone({
        deviceId: audioInputDeviceId,
        onBack() {
          stopWaiting = null;
          if (!closed) open();
        },
      });
    }
    function open() {
      // A microphone that ends before it is listened to is not listened to.
      let gone = false;
      openWarmMicrophone({
        deviceId: audioInputDeviceId,
        onEnded() {
          gone = true;
          shut("The microphone disconnected.", { reopenLive: true });
          report({ wakeWord, error: MICROPHONE_GONE_MESSAGE });
          waitForMicrophone();
        },
      }).then(capture => (gone ? capture.close() : listen(capture)), error => {
        if (closed) return;
        const returns = microphoneMayReturn(error);
        report({ wakeWord, error: returns && ["NotFoundError", "OverconstrainedError"].includes(error?.name) ? MICROPHONE_GONE_MESSAGE : microphoneErrorMessage(error) });
        if (returns) waitForMicrophone();
      });
    }
    function listen(capture) {
      if (closed) return capture.close();
      const current = { capture, deviceId: audioInputDeviceId, wakeWord };
      current.listener = createWakeListener({
        capture, wakeWord, transcription: WAKE_TRANSCRIPTION, busy: wakeBusy,
        also: () => unmuteWords(current.listener),
        onWake(wake) {
          if (unmuteRef.current?.(current.listener, wake)) return;
          void Promise.resolve(wakeStartRef.current?.(wake)).finally(() => {
            if (!dictationRef.current) current.listener.resume();
          });
        },
      });
      warm = current;
      warmRef.current = current;
      // Muted live voice that lost this microphone hears "unmute" through it again.
      const live = dictationRef.current;
      if (live?.live && !live.live.closed && live.muted && !live.warm && live.background && live.device === current.deviceId) {
        live.warm = current;
        current.listener.listen();
      } else if (live) current.listener.pause();
      report({ wakeWord, listening: true });
    }
    open();
    return () => {
      closed = true;
      stopWaiting?.();
      stopWaiting = null;
      shut();
      report(null);
    };
  }, [wakeWord, audioInputDeviceId]);
  const voiceActive = Boolean(voice);
  // The paired phone's microphone and wake word, while this composer runs background voice.
  const phoneRef = useRef(null);
  useEffect(() => {
    for (const listener of [warmRef.current?.listener, phoneRef.current?.wake]) {
      if (!listener) continue;
      if (voiceActive) listener.pause();
      else listener.resume();
    }
  }, [voiceActive]);

  // The paired phone's microphone (phoneMicrophone.js), relayed by the backend. Talk on
  // the phone starts background live voice from the phone's sound, as Ctrl+Alt+U does
  // from this computer's; its wake word listens to the phone with this computer's word.
  // One microphone at a time: this computer's wake word pauses while it runs.
  const phoneStartRef = useRef(null);
  phoneStartRef.current = (phone, wake) => startLiveVoice(backgroundRef.current, undefined, wake, phone);
  const hasBackground = Boolean(backgroundVoice?.startRef);
  function reportPhoneReady() {
    const phone = phoneRef.current;
    void window.goferDesktop?.computerVoice?.phoneReady?.({
      canStart: Boolean(phone && backgroundRef.current) && !dictationRef.current && !recordingInProgress(),
      wakeWord: phone ? backgroundRef.current?.wakeWord || "" : "",
      phoneWake: Boolean(phone?.wake),
    })?.catch?.(() => {});
  }
  useEffect(() => {
    const bridge = window.goferDesktop?.computerVoice;
    if (!hasBackground || !bridge?.onPhone) return undefined;
    const phone = { capture: null, wake: null, wakeWord: "", endTimer: 0 };
    phoneRef.current = phone;
    const capture = () => {
      if (!phone.capture || phone.capture.closed) phone.capture = createPhoneMicrophone();
      return phone.capture;
    };
    const phoneLive = () => (dictationRef.current?.warm?.capture?.deviceId === "phone" ? dictationRef.current : null);
    const start = wake => phoneStartRef.current?.({ capture: capture(), wakeWord: phone.wakeWord, listener: phone.wake }, wake);
    function closeWake() {
      phone.wake?.close();
      phone.wake = null;
    }
    function openWake() {
      const word = backgroundRef.current?.wakeWord || "";
      if (phone.wake && phone.wakeWord === word) return;
      closeWake();
      if (!word) return;
      phone.wakeWord = word;
      const listener = createWakeListener({
        capture: capture(), wakeWord: word, transcription: WAKE_TRANSCRIPTION, busy: wakeBusy,
        also: () => unmuteWords(listener),
        onWake(wake) {
          if (unmuteRef.current?.(listener, wake)) return;
          void Promise.resolve(start(wake)).finally(() => { if (!dictationRef.current) listener.resume(); });
        },
      });
      phone.wake = listener;
      if (dictationRef.current) listener.pause();
    }
    phone.openWake = openWake;
    const unsubscribe = bridge.onPhone(event => {
      if (event?.event === "audio") {
        window.clearTimeout(phone.endTimer);
        capture().push(event.data);
        // The phone's microphone stopped and no new sound came: end its live voice.
        if (event.end && event.purpose !== "wake") {
          phone.endTimer = window.setTimeout(() => phoneLive()?.live?.end("Your phone's microphone stopped."), PHONE_SILENT_MS);
        }
        return;
      }
      if (event?.event === "start") {
        // The phone heard the wake word itself: the sound it sends next starts with it.
        const word = event.wake ? backgroundRef.current?.wakeWord || "" : "";
        const position = capture().preroll.position;
        const live = phoneLive();
        if (event.wake && live?.muted && live.live && !live.live.closed) {
          live.wakeFrom = position;
          live.live.unmute({ wakeWord: word });
        } else {
          if (word) phone.wakeWord = word;
          void start(word ? { position, fromPhone: true } : null);
        }
      }
      // A dropped connection isn't Stop: like a lost microphone, it leaves Rem's goal going.
      else if (event?.event === "stop") phoneLive()?.live?.end(event.lost ? "Your phone disconnected." : "", false, true, false);
      else if (event?.event === "wake") {
        if (event.on) openWake();
        else closeWake();
      }
      reportPhoneReady();
    });
    reportPhoneReady();
    return () => {
      unsubscribe();
      window.clearTimeout(phone.endTimer);
      phoneLive()?.live?.end();
      closeWake();
      phone.capture?.close();
      phoneRef.current = null;
      reportPhoneReady();
    };
  }, [hasBackground]);
  // A changed or removed wake word replaces the phone's listener too.
  useEffect(() => {
    const phone = phoneRef.current;
    if (phone?.wake && phone.wakeWord !== wakeWord) {
      if (wakeWord) phone.openWake();
      else {
        phone.wake.close();
        phone.wake = null;
      }
    }
    reportPhoneReady();
  }, [wakeWord, voiceActive, hasBackground]);

  // [wake]: the wake word started it; { position } is where its phrase starts in the
  // warm microphone's cached sound, { fromPhone } that the phone heard it. [phone]: { capture, wakeWord, listener }, the paired
  // phone's microphone (phoneMicrophone.js) instead of this computer's.
  // [resume]: instructions left from a session that ended, queued again as it starts.
  async function startLiveVoice(target, threadId, wake = null, phone = null, resume = []) {
    if (!target) return;
    if (dictationRef.current || recordingInProgress()) {
      const message = "Stop the current recording first.";
      return target.notice ? target.notice({ message, threadId }) : setVoiceNotice(message);
    }
    const identifiers = target.start(threadId);
    if (!identifiers) return;
    // With the wake word on, the microphone is already open: use it, from the wake
    // phrase or from this click.
    const warm = phone ? { capture: phone.capture, deviceId: "phone", wakeWord: phone.wakeWord, listener: phone.listener }
      : target.startRef && warmRef.current?.deviceId === audioInputDeviceId ? warmRef.current : null;
    warm?.listener?.pause();
    const dictation = { device: audioInputDeviceId, context: contextKey, scope: target.scope,
      background: Boolean(target.startRef), lastWordsAt: Date.now(),
      warm, from: wake ? wake.position : warm?.capture.preroll.position };
    dictation.live = computerVoiceSession({
      ...identifiers,
      resume,
      wakeWord: wake && warm ? warm.wakeWord : "",
      checkWake: Boolean(wake?.fromPhone),
      // Words heard from the phone pass the phone guard's rules before they go anywhere.
      ...(phone ? { source: "phone", screen: screenPhonePhrase } : {}),
      bridge: window.goferDesktop.computerVoice,
      onChange(patch) {
        if (dictationRef.current !== dictation) return;
        if (patch.partial !== undefined) dictation.lastWordsAt = Date.now();
        setVoice(current => ({ ...current, ...patch }));
      },
      onMessage: (text, instruction) => computerRef.current?.send(text, instruction, identifiers.selection),
      // Background live voice talks to Rem: every phrase goes to Rem's chat, which answers,
      // hands screen work to the queue or starts a task, and its reply shows on the bar.
      talkToRem: dictation.background,
      // In a thread, only development and project work goes to Rem's chat, marked as said
      // aloud, so it can't approve setup or change decisions. Every phrase of this session
      // goes in one conversation in Rem's chat.
      onRem: dictation.background ? (text, extra) => sendRemVoiceMessage(text, { ...extra, session: identifiers.id })
        : (text, extra) => sendRemVoiceMessage(text, { ...extra, replyTimeoutMs: 0, session: identifiers.id }).then(sent => sent !== false),
      // Rem reads ahead for words said while live voice waits for the phrase to end.
      onHearing: (words, interruption) => noteHearing(words, identifiers.id, interruption),
      // The thread's own provider restructures the queue with its fast model.
      onUpdate: (queue, heard) => updateInstructionQueue(queue, heard, {
        provider: identifiers.provider || provider, model: identifiers.model || "",
      }),
      busy: () => voiceBusy.current,
      onMute: muted => setLiveMuted(dictation, muted),
      // "Unmute" is heard while muted only through the wake word's listener.
      spokenUnmute: () => Boolean(wake?.fromPhone || muteListener(dictation)),
      onEnd(message, cancelPending, unfinished = [], started = false) {
        // Rem drops reads it made early for this session's phrases.
        if (started) noteLiveVoice("stopped", identifiers.id);
        if (dictationRef.current !== dictation) return;
        endDictation(dictation);
        // The banner's Continue picks up in the same thread with what was left to do.
        const latest = computerRef.current?.startRef ? computerRef.current : target;
        if (dictation.background && message) {
          if (dictation.silenced) latest.onSilence?.(message, unfinished);
          else if (started && latest.onEnded) latest.onEnded(message, unfinished);
          // It never started: the banner offers Try again.
          else target.notice?.({ message, threadId });
        } else setVoiceNotice(message);
        void target.stop(dictation.live.threadId, { cancelPending });
      },
    });
    dictationRef.current = dictation;
    setVoice({ phase: "starting", live: true, background: dictation.background });
    setTranscriptionError("");
    setVoiceNotice("");
    try {
      if (!await dictation.live.start()) return;
      // In any window, with or without the wake word: Rem warms the reads its reply to the
      // first phrase needs while the user starts speaking.
      noteLiveVoice("started", identifiers.id);
      // Populate the same executable/model cache used by turn validation while
      // speech starts. No prompt, grant, screen capture or account is needed.
      dictation.abort = new AbortController();
      void fetch(apiUrl(`/provider/capabilities?provider=${encodeURIComponent(identifiers.provider || provider)}`),
        { signal: dictation.abort.signal }).catch(() => {});
      const session = await openSession(dictation);
      if (!session) return;
      if (dictation.live.closed) return session.cancel();
      dictation.session = session;
      if (!await dictation.live.listening()) return;
      dictation.lastWordsAt = Date.now();
      setVoice(current => ({ ...current, phase: "listening" }));
    } catch (error) {
      // A chosen microphone that is away now (a KVM switched to the other computer) is
      // waited for, as when it goes away later.
      if (microphoneCanReturn(error, false) && !dictation.live.closed) waitForLiveMicrophone(dictation);
      else dictation.live.end(microphoneErrorMessage(error));
    }
  }

  // The wake word's listener that hears "unmute" while [dictation]'s live voice is muted: the
  // one on its microphone, or this computer's for background live voice on its own one.
  function muteListener(dictation) {
    if (dictation.warm) return dictation.warm.listener || null;
    const warm = warmRef.current;
    return dictation.background && warm?.deviceId === dictation.device ? warm.listener : null;
  }

  // Muting live voice stops listening: its microphone closes, or, on the wake word's
  // microphone, the sound goes back to the wake word's listener, which drops all but the
  // wake word and "unmute". Unmuting opens the microphone again, or carries on from the
  // wake phrase (dictation.wakeFrom) on the wake word's.
  //
  // Fast mute, unmute, mute: each change ends what the one before started. A microphone still
  // opening for an unmute that came before a mute closes as soon as it opens, and none of its
  // sound reaches the recognizer. Muting hands the wake word's listener the microphone at once,
  // so an "unmute" said right after a mute is heard.
  function setLiveMuted(dictation, muted) {
    if (dictationRef.current !== dictation) return;
    dictation.muted = muted;
    const turn = (dictation.muteTurn || 0) + 1;
    dictation.muteTurn = turn;
    if (muted) {
      dictation.stopOpeningMic?.();
      dictation.stopOpeningMic = null;
      dictation.session?.cancel();
      dictation.session = null;
      levelRef.current = 0;
      if (!dictation.warm) {
        const listener = muteListener(dictation);
        if (listener) dictation.warm = warmRef.current;
      }
      dictation.warm?.listener?.listen();
      return;
    }
    dictation.warm?.listener?.pause();
    if (dictation.warm) dictation.from = dictation.wakeFrom ?? dictation.warm.capture.preroll.position;
    dictation.wakeFrom = null;
    dictation.lastWordsAt = Date.now();
    const wanted = () => dictationRef.current === dictation && !dictation.live.closed && dictation.muteTurn === turn;
    void (async () => {
      try {
        const session = await openSession(dictation, { wanted });
        if (!session) return;
        if (!wanted()) return session.cancel();
        dictation.session = session;
        // A microphone that went away while live voice was on, and came back while muted
        // (by the button, M, or "unmute" heard through the wake word's returned microphone),
        // is heard again: the bar's warning clears and the quiet timeout applies again.
        dictation.live.micBack();
      } catch (error) {
        if (!wanted()) return;
        if (microphoneCanReturn(error, true)) waitForLiveMicrophone(dictation);
        else dictation.live.end(microphoneErrorMessage(error));
      }
    })();
  }

  async function startDictation({ hold = false, anywhere = false } = {}) {
    if (dictationRef.current) return;
    if (recordingInProgress(true)) return setVoiceNotice("Stop live voice before dictating.");
    const dictation = {
      // Started with the system-wide shortcut while Raticode may be in the background.
      anywhere,
      announced: false,
      base: draftRef.current,
      words: new DictationText(),
      tidyOn: false,
      session: null,
      closing: null,
      abort: null,
      lastWordsAt: Date.now(),
      silent: false,
      hold,
      pressedAt: Date.now(),
      starting: true,
      stopRequested: false,
      // Tidy rounds while listening, with tidying on: what came back, and the request out.
      progress: new ProgressiveTidy(Date.now()),
      round: null,
      // The last round's closing full stop, held back until the next words show whether the
      // sentence goes on.
      heldStop: false,
      // What this dictation last put in the box, and what the box held just before.
      wrote: null,
      wroteOver: null,
      pauseTimer: null,
      gapTimer: null,
    };
    dictationRef.current = dictation;
    setTranscriptionError("");
    setVoiceNotice("");
    setVoice({ phase: "starting", held: hold });
    announce(dictation, "starting");
    // Keyboard control follows the dictation: Space, Enter and Esc work from here. A held
    // mic or key keeps focus, so letting go of it is seen. From another app, focus stays put.
    if (!hold && !anywhere) textareaRef.current?.focus();
    // A failed check leaves tidying off, so the words show as they are heard.
    dictation.tidyOn = await loadVoiceTidy({ resolve: false }).then((payload) => payload.enabled === true, () => false);
    if (dictationRef.current !== dictation) return;
    try {
      const session = await openSession(dictation);
      if (!session) return;
      if (dictationRef.current !== dictation) {
        session.cancel();
        return;
      }
      dictation.session = session;
      dictation.starting = false;
      dictation.lastWordsAt = Date.now();
      setVoice({ phase: "listening", held: hold });
      announce(dictation, "listening");
      // Stopped while the microphone was opening: go straight on to the words.
      if (dictation.stopRequested) void finishDictation();
    } catch (error) {
      if (dictationRef.current !== dictation) return;
      reportVoiceProblem(error?.voiceStage, error);
      announce(dictation, "error", { message: microphoneErrorMessage(error) });
      endDictation(dictation);
      setTranscriptionError(microphoneErrorMessage(error));
    }
  }

  async function pauseListening() {
    const dictation = dictationRef.current;
    if (!dictation?.session) return;
    setVoice({ phase: "paused", held: dictation.hold });
    await closeSession(dictation);
    // A pause is a good moment to tidy what was said so far.
    if (dictation.tidyOn) tidyRound(dictation);
  }

  async function resumeListening() {
    const dictation = dictationRef.current;
    if (!dictation || dictation.session || dictation.opening) return;
    dictation.opening = true;
    dictation.starting = true;
    setVoice({ phase: "starting", held: dictation.hold });
    try {
      await dictation.closing;
      if (dictationRef.current !== dictation) return;
      const session = await openSession(dictation);
      if (!session) return;
      if (dictationRef.current !== dictation || dictation.finishing) {
        session.cancel();
        return;
      }
      if (dictation.stopRequested) {
        // Stopped while the microphone reopened: keep the earlier words and go on.
        session.cancel();
        dictation.starting = false;
        void finishDictation();
        return;
      }
      dictation.session = session;
      dictation.lastWordsAt = Date.now();
      setVoice({ phase: "listening", held: dictation.hold });
    } catch (error) {
      if (dictationRef.current !== dictation) return;
      reportVoiceProblem(error?.voiceStage, error);
      setVoice({ phase: "paused", held: dictation.hold });
      setTranscriptionError(microphoneErrorMessage(error));
    } finally {
      dictation.opening = false;
      dictation.starting = false;
    }
  }

  function toggleListening() {
    if (voicePhase === "listening") void pauseListening();
    else if (voicePhase === "paused") void resumeListening();
  }

  // Stopped: wait for the last words, then tidy them when tidying is on.
  async function finishDictation() {
    const dictation = dictationRef.current;
    if (!dictation || dictation.finishing || dictation.starting) return;
    dictation.finishing = true;
    setVoice({ phase: "finishing" });
    announce(dictation, "finishing");
    await closeSession(dictation);
    if (dictationRef.current !== dictation) return;
    const heard = dictation.words.text;
    if (!heard) {
      const problem = dictation.noSignal
        ? silentInputMessage(dictation.inputLabel)
        : dictation.silent
        ? "No microphone signal was recorded. Test the input in Settings > Devices."
        : "No speech was detected. Test the microphone in Settings > Devices, then speak closer to the selected input.";
      announce(dictation, "error", { message: problem });
      endDictation(dictation);
      onDraftChange(dictation.base);
      setVoiceNotice("");
      setTranscriptionError(problem);
      return;
    }
    if (!dictation.tidyOn) {
      putDictatedWords(appendTranscription(dictation.base, heard), true);
      announce(dictation, "done", { sent: Boolean(autoSendRef.current), message: heldMessage() });
      endDictation(dictation);
      if (!dictation.anywhere) textareaRef.current?.focus();
      return;
    }
    setVoice({ phase: "tidying" });
    announce(dictation, "tidying");
    window.clearTimeout(dictation.pauseTimer);
    window.clearTimeout(dictation.gapTimer);
    // A round that is out adds its words first, so the rest goes after them.
    if (dictation.round) await dictation.round.settled;
    if (dictationRef.current !== dictation) return;
    const progress = dictation.progress;
    const rest = progress.tail(heard);
    let reason = "";
    if (hasVoice(rest)) {
      const request = { upto: heard.trim(), words: rest };
      const abort = new AbortController();
      dictation.abort = abort;
      let result;
      try {
        result = await tidyTranscript(rest, { before: tidyContext(dictation), signal: abort.signal });
      } catch (error) {
        if (error?.name === "AbortError") return;
        result = { text: rest, tidied: false, reason: "Tidying isn't available right now." };
      }
      if (dictationRef.current !== dictation) return;
      const tidied = result.tidied && String(result.text ?? "").trim();
      // Words that couldn't be tidied go in as heard, with basic capitals, never dropped.
      addToBox(dictation, tidied ? result.text : rest, { tidied: Boolean(tidied) });
      progress.kept(request);
      if (!tidied) reason = result.reason || "Tidying isn't available right now.";
    }
    closeBox(dictation);
    // Words that couldn't be tidied wait in the box even with Send after dictation on.
    putDictatedWords(boxText(dictation), !reason && dictation.wrote !== null);
    if (reason) setVoiceNotice(`Not tidied: ${reason} ${UNTIDIED_NOTE}`);
    else setVoiceNotice((current) => (current.startsWith(BEHIND_PREFIX) ? "" : current));
    announce(dictation, "done", { sent: Boolean(autoSendRef.current), message: reason ? `Not tidied: ${reason}` : heldMessage() });
    endDictation(dictation);
    if (!dictation.anywhere) textareaRef.current?.focus();
  }

  // New words while listening, with tidying on: tidy what was said so far once enough new
  // words and time have passed, or once the speaker has been quiet for a moment.
  function heardMore(dictation) {
    window.clearTimeout(dictation.pauseTimer);
    dictation.pauseTimer = window.setTimeout(() => {
      dictation.pauseTimer = null;
      tidyRound(dictation);
    }, TIDY_PAUSE_MS);
    considerRound(dictation);
  }

  // A round now if enough words and time have passed; with the words in but not the time, a
  // round when it has.
  function considerRound(dictation) {
    if (dictationRef.current !== dictation || dictation.finishing) return;
    const wait = dictation.progress.waitMs(dictation.words.text, Date.now());
    if (wait === null) return;
    window.clearTimeout(dictation.gapTimer);
    if (wait === 0) tidyRound(dictation);
    else dictation.gapTimer = window.setTimeout(() => {
      dictation.gapTimer = null;
      considerRound(dictation);
    }, wait);
  }

  // The end of the box, sent with a round once this dictation has added tidied words, so the
  // next words read on from them.
  function tidyContext(dictation) {
    return dictation.wrote === null ? "" : boxText(dictation).slice(-TIDY_CONTEXT_CHARS);
  }

  // One tidy round while listening: the words said since the last tidied round go, and the
  // answer is added to the end of the (read-only) box. A failure adds nothing; its words go
  // with the next round, and stopping adds whatever is left, so no words are lost.
  function tidyRound(dictation) {
    if (dictationRef.current !== dictation || dictation.finishing || !dictation.tidyOn) return;
    window.clearTimeout(dictation.pauseTimer);
    window.clearTimeout(dictation.gapTimer);
    const progress = dictation.progress;
    const request = progress.next(dictation.words.text, Date.now());
    if (!request) return;
    const abort = new AbortController();
    const answer = tidyTranscript(request.words, { before: tidyContext(dictation), signal: abort.signal }).catch((error) => (
      error?.name === "AbortError" ? null : { text: request.words, tidied: false, reason: "Tidying isn't available right now." }
    ));
    const round = { request, abort };
    round.settled = answer.then((result) => {
      if (dictation.round === round) dictation.round = null;
      if (!result || dictationRef.current !== dictation) {
        progress.dropped(request);
        return;
      }
      const text = progress.answered(request, result);
      if (text) {
        addToBox(dictation, text, { hold: true });
        setVoiceNotice((current) => (current.startsWith(BEHIND_PREFIX) ? "" : current));
      } else if (result.tidied !== true) {
        // Said while listening, not only when it ends, so the wait for tidied words is explained.
        setVoiceNotice(`${BEHIND_PREFIX} ${result.reason || "Tidying isn't available right now."} Your words are kept and tidied again with the next ones.`);
      }
      if (dictation.finishing) return;
      // Words said while it was out: a round now if it has gone quiet, otherwise when enough
      // words and time have passed.
      if (Date.now() - dictation.lastWordsAt >= TIDY_PAUSE_MS) tidyRound(dictation);
      else considerRound(dictation);
    });
    dictation.round = round;
  }

  // The finished words go in the box to edit; with Send after dictation on, and words fit
  // to send, they are sent once the box shows them.
  function putDictatedWords(text, sendable) {
    autoSendRef.current = dictationAutoSend && !holdAutoSendRef.current && sendable && text.trim() ? { text, before: draftRef.current } : null;
    onDraftChange(text);
    onActivity({ dictating: true });
    if (autoSendRef.current) setAutoSendTick((tick) => tick + 1);
  }

  // Throws away only what was said in this dictation; the words already in the box stay.
  function discardDictation() {
    const dictation = dictationRef.current;
    if (!dictation) return;
    endDictation(dictation);
    onDraftChange(dictation.base);
    setVoiceNotice("");
  }

  // Stop listening and go straight on to the words; there is no Done step.
  function stopDictation() {
    const dictation = dictationRef.current;
    if (!dictation || dictation.finishing) return;
    if (dictation.live) return dictation.live.stop();
    if (dictation.starting) {
      // Stopped before listening began. Nothing new was heard, so a first start just ends;
      // a restart after a pause keeps the earlier words and goes on once it can.
      if (!dictation.words.text) discardDictation();
      else dictation.stopRequested = true;
      return;
    }
    void finishDictation();
  }

  // Press to start and stop: the mic button, the menu and, in that mode, the shortcut.
  // From another app ({ anywhere: true }) it always works this way: a system-wide key can't
  // tell when it is let go.
  function toggleDictation({ anywhere = false } = {}) {
    if (!dictationRef.current) {
      if (!sending) void startDictation({ anywhere });
      return;
    }
    stopDictation();
  }

  // Hold to talk: listening starts as the mic or the shortcut goes down...
  function pressDictation() {
    const current = dictationRef.current;
    if (current) {
      if (!current.hold) stopDictation();
      return;
    }
    if (!sending) void startDictation({ hold: true });
  }

  // ...and stops as it comes up. A quick tap, or letting go before the microphone opened,
  // says how holding works instead of reporting that nothing was heard.
  function releaseDictation() {
    const dictation = dictationRef.current;
    if (!dictation?.hold || dictation.released) return;
    dictation.released = true;
    if (!dictation.words.text && (dictation.starting || Date.now() - dictation.pressedAt < HOLD_TAP_MS)) {
      discardDictation();
      setVoiceNotice(HOLD_HINT);
      return;
    }
    stopDictation();
  }
  releaseRef.current = releaseDictation;
  stopRef.current = stopDictation;

  const holdAutoSendRef = useRef(holdAutoSend);
  holdAutoSendRef.current = holdAutoSend;
  // A screenshot always waits to be checked, so the panel says where it is.
  function heldMessage() {
    return holdAutoSendRef.current ? "Open Raticode to check the screenshot, then send." : "";
  }

  const voiceApiRef = useRef(null);
  const remRef = useRef(rem);
  remRef.current = rem;
  voiceApiRef.current = {
    toggle: toggleDictation,
    press: dictationMode === "hold" ? pressDictation : toggleDictation,
    release: releaseDictation,
    available: () => !sending || Boolean(dictationRef.current),
  };
  const composerRef = useRef(null);
  const composerEntryRef = useRef(null);
  useEffect(() => {
    const entry = {
      root: () => composerRef.current,
      toggle: (options) => voiceApiRef.current.toggle(options),
      press: () => voiceApiRef.current.press(),
      release: () => voiceApiRef.current.release(),
      available: () => voiceApiRef.current.available(),
      dictating: () => Boolean(dictationRef.current),
      live: () => Boolean(dictationRef.current?.live),
      anywhere: () => Boolean(dictationRef.current?.anywhere),
      rem: () => remRef.current === true,
      lastUsed: 0,
    };
    composerEntryRef.current = entry;
    return registerVoiceComposer(entry);
  }, []);

  // While dictating: Space pauses or resumes, Esc discards what was just said. Enter
  // (handled by the message box) stops and goes on to the words. Returns whether it used the key.
  // The message box calls this itself; the composer's onKeyDown covers its other controls.
  function handleDictationKeys(event) {
    if (!dictationRef.current || dictationRef.current.live || event.nativeEvent?.isComposing) return false;
    const plain = !event.ctrlKey && !event.metaKey && !event.altKey && !event.shiftKey;
    if (event.key === "Escape" && plain) {
      event.preventDefault();
      event.stopPropagation();
      discardDictation();
      textareaRef.current?.focus();
      return true;
    }
    if ((event.key === " " || event.code === "Space") && plain && event.target === textareaRef.current && !dictationRef.current.hold) {
      event.preventDefault();
      toggleListening();
      return true;
    }
    return false;
  }

  const voiceBinding = useVoiceBinding();
  const voiceKeys = voiceShortcutLabel(voiceBinding);
  const voiceAriaKeys = ariaKeyshortcuts(voiceBinding);
  const error = attachmentError || transcriptionError;
  const hasContent = Boolean(draft.trim() || attachments.length || extraContent);
  const busyVoice = dictating && (voicePhase === "starting" || voicePhase === "finishing" || voicePhase === "tidying");
  const holdMode = dictationMode === "hold";
  const micLabel = !dictating ? "Dictate a message"
    : busyVoice && voicePhase !== "starting" ? "Working on your words"
    : held ? "Let go to stop dictating" : "Stop dictating";
  const micTitle = !dictating
    ? (holdMode ? `Hold to dictate${voiceKeys ? ` (or hold ${voiceKeys})` : ""}` : voiceKeys ? `Dictate (${voiceKeys})` : "Dictate")
    : held ? "Let go to stop and use what you said"
    : `Stop and use what you said (Enter${voiceKeys ? ` or ${voiceKeys}` : ""})`;
  const dictationHint = busyVoice ? "Esc discards what you said"
    : held ? "Let go to finish · Esc discards"
    : `Space ${voicePhase === "paused" ? "keeps talking" : "pauses"} · Enter finishes · Esc discards`;
  const idleHint = voiceKeys ? `${shortcutHint} · ${holdMode ? `hold ${voiceKeys}` : voiceKeys} to dictate` : shortcutHint;
  return (
    <>
      <div
        ref={composerRef}
        data-chat-composer
        onFocus={() => { if (composerEntryRef.current) composerEntryRef.current.lastUsed = Date.now(); }}
        onKeyDown={(event) => { if (event.target !== textareaRef.current) handleDictationKeys(event); }}
        className="overflow-hidden rounded-[14px] border border-line bg-white transition focus-within:border-indigo-500 focus-within:ring-2 focus-within:ring-indigo-500/10"
      >
        {live ? (
          <ComputerVoice voice={voice} sending={sending} disabled={sendDisabled}
            onStop={stopDictation} onMute={() => dictationRef.current?.live?.toggleMute()} level={() => levelRef.current} />
        ) : null}
        {attachmentWarning ? <p role="status" className="px-2.5 pt-2.5 text-[11px] text-amber-700 dark:text-amber-300">{attachmentWarning}</p> : null}
        {attachments.length || extraTiles ? (
          <div className="flex flex-wrap gap-1.5 px-2.5 pt-2.5">
            {extraTiles}
            {attachments.map((attachment) => (
              <AttachmentTile
                key={attachment.id}
                attachment={attachment}
                variant="composer"
                onRemove={() => {
                  onAttachmentsChange(attachments.filter((item) => item.id !== attachment.id));
                  onAttachmentErrorChange("");
                }}
              />
            ))}
          </div>
        ) : null}
        <textarea
          {...textareaProps}
          ref={textareaRef}
          aria-label={inputLabel}
          aria-describedby={error ? errorId : undefined}
          className="block min-h-14 max-h-32 w-full resize-none bg-transparent px-3 pb-1 pt-3 text-sm leading-5 outline-none placeholder:text-slate-400 disabled:cursor-not-allowed disabled:text-muted"
          readOnly={dictating}
          placeholder={dictating ? "" : placeholder ?? (sending ? "Steer Rem while it works" : attachments.length ? "Add a note about the attached file" : computerVoice ? "Message Rem" : "Message this workflow")}
          rows={2}
          value={draft}
          onChange={(event) => { setVoiceNotice(""); autoSendRef.current = null; onDraftChange(event.target.value); onCaretChange?.(event.target.selectionStart); onActivity({ dictating: false }); }}
          onSelect={onCaretChange ? (event) => onCaretChange(event.currentTarget.selectionStart) : undefined}
          onKeyDown={(event) => {
            if (handleDictationKeys(event)) return;
            if (!dictating && onTextareaKeyDown?.(event)) return;
            if (onEditLast && !dictating && editLastKey(event, draft, attachments.length || extraContent)) {
              if (onEditLast()) event.preventDefault();
              return;
            }
            if (event.key !== "Enter" || event.shiftKey || event.nativeEvent?.isComposing || event.isComposing) return;
            event.preventDefault();
            // While dictating, Enter stops listening and goes on to the words.
            if (dictating) {
              if (listening || voicePhase === "paused") stopDictation();
              return;
            }
            if (sending) {
              if (hasContent && !steeringPending) onSteer?.();
            } else if (!sendDisabled && hasContent) onSend(null, live ? { threadId: dictationRef.current.live.threadId } : { background: event.ctrlKey });
          }}
        />
        {dictating ? (
          <div className="px-2.5 pt-1" data-dictation={voicePhase}>
            {held && listening ? (
              <VoiceDots mood={DotMood.LISTENING} level={() => levelRef.current} height={48} />
            ) : voicePhase === "listening" || voicePhase === "paused" ? (
              <VoiceDots
                mood={listening ? DotMood.LISTENING : DotMood.PAUSED}
                level={() => levelRef.current}
                label={listening ? "Pause listening" : "Keep talking"}
                title={`${listening ? "Pause listening" : "Keep talking"} (Space)`}
                keyshortcuts="Space"
                onToggle={toggleListening}
                height={48}
              />
            ) : (
              <VoiceDots mood={DotMood.THINKING} height={48} />
            )}
            {/* The line says what is happening; screen readers hear it here. */}
            <p role="status" className="sr-only">{VOICE_STATUS[voicePhase]}</p>
          </div>
        ) : null}
        <div className="flex items-center justify-between px-1.5 pb-1.5 pt-0.5">
          <div className="flex min-w-0 flex-1 items-center gap-0.5">
            <button
              aria-disabled={busyVoice && voicePhase !== "starting" ? "true" : undefined}
              aria-keyshortcuts={dictating && !held ? (voiceAriaKeys ? `Enter ${voiceAriaKeys}` : "Enter") : voiceAriaKeys}
              aria-label={micLabel}
              aria-pressed={dictating}
              className={`grid h-8 w-8 touch-none select-none place-items-center rounded-lg transition disabled:cursor-not-allowed disabled:opacity-50 ${
                dictating ? "bg-brand-solid text-on-brand hover:bg-indigo-700" : "text-muted hover:bg-slate-100 hover:text-ink"
              }`}
              data-dictation-mode={dictationMode}
              disabled={live || background || (sending && !dictating)}
              title={micTitle}
              type="button"
              onClick={(event) => {
                // Holding starts and stops on press and release, not on click.
                if (dictationMode === "hold" || (busyVoice && voicePhase !== "starting")) return;
                event.preventDefault();
                toggleDictation();
              }}
              onKeyDown={(event) => {
                if (dictationMode !== "hold" || (event.key !== " " && event.key !== "Enter")) return;
                event.preventDefault();
                if (!event.repeat) pressDictation();
              }}
              onKeyUp={(event) => {
                if (dictationMode !== "hold" || (event.key !== " " && event.key !== "Enter")) return;
                event.preventDefault();
                releaseDictation();
              }}
              onPointerDown={(event) => {
                if (dictationMode !== "hold" || event.button !== 0 || (busyVoice && voicePhase !== "starting")) return;
                event.preventDefault();
                // Keeps the release coming here even if the pointer slides off the button.
                event.currentTarget.setPointerCapture?.(event.pointerId);
                pressDictation();
              }}
              onPointerUp={() => { if (dictationMode === "hold") releaseDictation(); }}
              onPointerCancel={() => { if (dictationMode === "hold") releaseDictation(); }}
              onLostPointerCapture={() => { if (dictationMode === "hold") releaseDictation(); }}
            >
              {busyVoice && voicePhase !== "starting" ? <Loader2 aria-hidden="true" className="animate-spin motion-reduce:animate-none" size={15} /> : <Mic aria-hidden="true" size={16} />}
            </button>
            {dictating ? (
              <button
                aria-keyshortcuts="Escape"
                aria-label="Discard dictation"
                className="grid h-8 w-8 place-items-center rounded-lg text-muted transition hover:bg-slate-100 hover:text-ink"
                title="Discard what you said and keep the rest of the message (Esc)"
                type="button"
                onClick={discardDictation}
              >
                <X aria-hidden="true" size={16} />
              </button>
            ) : null}
            <button
              aria-label="Attach files"
              className="grid h-8 w-8 place-items-center rounded-lg text-muted transition hover:bg-slate-100 hover:text-ink disabled:cursor-not-allowed disabled:opacity-50"
              disabled={steeringPending || dictating}
              title="Attach files"
              type="button"
              onClick={() => fileInputRef.current?.click()}
            >
              <Paperclip aria-hidden="true" size={16} />
            </button>
            {(computerVoice || onStartComputer) && !live ? (
              <button type="button" aria-label="Start RT Computer Use" title="Start RT Computer Use"
                className="grid h-8 w-8 shrink-0 place-items-center rounded-lg text-muted transition hover:bg-slate-100 hover:text-ink focus-visible:ring-2 focus-visible:ring-brand disabled:cursor-not-allowed disabled:opacity-50"
                disabled={dictating || background || (!onStartComputer && (sendDisabled || sending || (contextKey === "new-thread" && hasContent)))}
                onClick={onStartComputer || (() => startLiveVoice(computerVoice))}>
                <AudioLines aria-hidden="true" size={16} />
              </button>
            ) : null}
            {tools}
            {permissionOptions.length ? (
              <select
                aria-label="Rem permissions"
                className={menuClass}
                disabled={sending}
                value={permissionMode}
                title={permissionOptions.find(([id]) => id === permissionMode)?.[2]}
                onChange={(event) => onPermissionModeChange(event.target.value)}
              >
                {permissionOptions.map(([id, label]) => (
                  <option key={id} value={id}>{label}</option>
                ))}
              </select>
            ) : null}
            {machines.length ? (
              <select
                aria-label="Run on"
                className={menuClass}
                disabled={sending || machineLocked}
                value={machine}
                title={machineLocked ? "This thread keeps running on the computer it started on" : "Computer that runs this thread"}
                onChange={(event) => onMachineChange(event.target.value)}
              >
                <option value="">This computer</option>
                {machines.map(({ id, name }) => <option key={id} value={id}>{name}</option>)}
                {machine && !machines.some(({ id }) => id === machine) ? <option value={machine}>Unpaired computer</option> : null}
              </select>
            ) : null}
            <input
              ref={fileInputRef}
              className="sr-only"
              multiple
              tabIndex={-1}
              type="file"
              onChange={attachFiles}
            />
          </div>
          <>
              {sending ? <button
                aria-label="Steer Rem"
                className="mr-2 rounded-lg bg-brand-solid px-3 py-2 text-xs text-on-brand disabled:opacity-50"
                disabled={!hasContent || steeringPending}
                type="button"
                onClick={onSteer}
              >{steeringPending ? "Submitting…" : "Steer"}</button> : null}
              {!live || !sending ? <button
                aria-label={sending ? "Stop Rem" : sendLabel}
                className={`grid h-9 w-9 place-items-center rounded-[10px] transition disabled:cursor-not-allowed disabled:opacity-60 ${
                  sending
                    ? "border border-line bg-white text-red-600 hover:border-red-200 hover:bg-red-50"
                    : "bg-brand-solid text-on-brand hover:bg-indigo-700"
                }`}
                disabled={!sending && (dictating || sendDisabled || !hasContent)}
                title={sending ? "Stop Rem" : sendLabel}
                type="button"
                onClick={sending ? onStop : live ? () => onSend(null, { threadId: dictationRef.current.live.threadId }) : onSend}
              >
                {sending ? (
                  <Square aria-hidden="true" fill="currentColor" size={13} strokeWidth={1.7} />
                ) : (
                  <Send aria-hidden="true" size={15} />
                )}
              </button> : null}
          </>
        </div>
      </div>
      {error ? <p id={errorId} className={`${COMPOSER_LINE} text-red-600`}>{error}</p> : null}
      {voiceNotice ? <p role="status" className={`${COMPOSER_LINE} text-amber-700 dark:text-amber-300`}>{voiceNotice}</p> : null}
      {extraNote ? <p role="status" className={`${COMPOSER_LINE} text-muted`} data-composer-note>{extraNote}</p> : null}
      <p className={`${COMPOSER_LINE} whitespace-normal break-words leading-snug text-muted`} data-composer-hint>
        {dictating ? dictationHint : live ? "Stop ends live voice and the current response" : sending ? "Enter to steer · Stop cancels the response" : idleHint}
      </p>
    </>
  );
}

// No sound from the phone this long after its microphone stopped ends its live voice.
const PHONE_SILENT_MS = 5000;
// How often live voice's microphone watch checks that sound still arrives.
const MIC_CHECK_MS = 1000;

// Where a key types text: a text field, a list box, an editor or a terminal.
function typingTarget(target) {
  if (typeof target?.tagName !== "string") return false;
  if (target.isContentEditable || target.closest?.("[contenteditable=''],[contenteditable='true'],[role='textbox']")) return true;
  const tag = target.tagName;
  if (tag === "TEXTAREA" || tag === "SELECT") return true;
  return tag === "INPUT" && !["button", "checkbox", "radio", "range", "reset", "submit", "color", "file", "image"].includes(target.type);
}

// The wake word listener's calls to the recognizer: only while someone is speaking. They
// say they are wake word checks, so the log doesn't list each one as a dictation, and
// name the words to listen for.
const WAKE_TRANSCRIPTION = {
  start: words => startStreamingTranscription(fetch, { purpose: "wake", listenFor: words }),
  chunk: (sessionId, pcm) => streamTranscriptionChunk(sessionId, pcm),
  cancel: sessionId => cancelStreamingTranscription(sessionId),
};
// The error, notice and key-hint lines under the composer: DESIGN.md's 11px supporting text.
const COMPOSER_LINE = "mt-1.5 px-1 text-[11px]";
const VOICE_STATUS = {
  starting: "Starting the microphone",
  listening: "Listening",
  paused: "Paused",
  finishing: "Finishing",
  tidying: "Tidying your words",
};
const NO_SPEECH = /No speech was detected/;
// The most sound a microphone keeps while the speech recognizer starts (see openSession).
const EARLY_SOUND_SECONDS = 30;
// How much of the end of the box goes with a tidy round as the text it continues.
const TIDY_CONTEXT_CHARS = 300;
// Notices about tidying: a round that failed while listening, and words added untidied.
const BEHIND_PREFIX = "Not tidied yet:";
const UNTIDIED_NOTE = "Those words were added as heard, with basic capitals and a full stop.";

// In Hold to talk, a press shorter than this with nothing heard is a tap, not a dictation.
const HOLD_TAP_MS = 400;
const HOLD_HINT = "Hold to talk: keep the mic pressed while you speak, and let go when you're done.";

// A plain Up arrow, not mid-composition, in a box with no words or files and the caret at the start.
function editLastKey(event, draft, hasFiles) {
  if (event.key !== "ArrowUp" || event.shiftKey || event.ctrlKey || event.metaKey || event.altKey) return false;
  if (event.nativeEvent?.isComposing || event.isComposing || draft || hasFiles) return false;
  const box = event.currentTarget;
  return !box?.selectionStart && !box?.selectionEnd;
}

function resizeChatComposerTextarea(textarea) {
  if (!textarea) return;
  textarea.style.height = "auto";
  const contentHeight = Number(textarea.scrollHeight);
  if (!Number.isFinite(contentHeight)) return;
  const height = Math.min(Math.max(contentHeight, 56), 128);
  textarea.style.height = `${height}px`;
  textarea.style.overflowY = contentHeight > 128 ? "auto" : "hidden";
}

// Files sent with a message: thumbnails for pictures and videos, file-type tiles for
// the rest, each opening a preview. With `htmlRows`, as for the files a Rem reply links
// to, each HTML file is instead one row with Preview and Open (HtmlPreview.jsx).
// A message's files, grouped so they read at a glance: pictures and videos as a grid of
// equal thumbnails, then every other file as one compact row each (HTML pages with
// Preview and Open when `htmlRows`), then the files that have gone, together in one quiet
// line. Each group keeps the order the files came in.
// [compact] shows the files as one wrapping row of small chips, as a conversation's files
// show in Rem's chat; Show previews beside them opens the full tiles, and Hide previews
// folds them back to chips.
// A parent that shows Show previews itself, as a conversation's row under its first message
// does, passes [previews] and [onPreviews] (it then owns whether previews show) and hears
// through [onPreviewable] whether the toggle has anything to show; the files then show no
// toggle of their own.
export function MessageAttachments({ attachments = [], inverse = false, onOpenLink, htmlRows = false, compact = false, previews: shownPreviews, onPreviews, onPreviewable }) {
  const [gone, setGone] = useState(() => new Set());
  const [ownPreviews, setOwnPreviews] = useState(false);
  const markGone = useCallback(attachment => setGone(current => current.has(attachment) ? current : new Set(current).add(attachment)), []);
  const outside = typeof onPreviews === "function";
  const previews = outside ? Boolean(shownPreviews) : ownPreviews;
  const isGone = attachment => gone.has(attachment) || isGoneAttachment(attachment);
  const keyOf = attachment => attachment.id ?? attachment.path ?? attachment.name;
  const visual = attachment => ["image", "video"].includes(fileKind(attachment.name, attachment.type).kind);
  const available = attachments.filter(attachment => !isGone(attachment));
  // Previews show more than the chip only for pictures, videos and pages.
  const previewable = compact && available.some(attachment => visual(attachment) || (htmlRows && isHtmlFile(attachment)));
  // Told before paint, so the parent's toggle shows with the chips.
  useLayoutEffect(() => { onPreviewable?.(previewable); }, [previewable, onPreviewable]);
  if (!attachments.length) return null;
  const toggle = previewable && !outside ? <AttachmentPreviewsToggle previews={previews} onToggle={() => setOwnPreviews(value => !value)} /> : null;
  if (compact && !previews) {
    return <div className="mt-1.5 flex min-w-0 flex-col gap-1.5" data-message-attachments="" data-attachments-compact="">
      {available.length ? <div className="flex min-w-0 max-w-[592px] flex-wrap items-center gap-1.5" data-attachment-chips="">
        {available.map(attachment => <AttachmentChip key={keyOf(attachment)} attachment={attachment} onOpenLink={onOpenLink} onGone={markGone} />)}
        {toggle}
      </div> : null}
      <GoneAttachments files={attachments.filter(isGone)} inverse={inverse} />
    </div>;
  }
  const pictures = available.filter(visual);
  const pages = htmlRows ? available.filter(attachment => !visual(attachment) && isHtmlFile(attachment)) : [];
  const files = available.filter(attachment => !visual(attachment) && !pages.includes(attachment));
  return <div className={`flex min-w-0 flex-col gap-1.5 ${inverse ? "mb-2" : "mt-2"}`} data-message-attachments="">
    {pictures.length ? <div className="flex min-w-0 max-w-[592px] flex-wrap gap-1.5" data-attachment-grid="" aria-label="Pictures and videos" role="group">
      {pictures.map(attachment => <AttachmentThumb key={keyOf(attachment)} attachment={attachment} inverse={inverse} onOpenLink={onOpenLink} onGone={markGone} />)}
    </div> : null}
    {pages.length || files.length ? <div className="grid min-w-0 max-w-[560px] gap-1.5" data-attachment-rows="">
      {pages.map(attachment => <HtmlFileRow key={keyOf(attachment)} file={attachment} onOpenLink={onOpenLink} />)}
      {files.map(attachment => <AttachmentRow key={keyOf(attachment)} attachment={attachment} inverse={inverse} onOpenLink={onOpenLink} onGone={markGone} />)}
    </div> : null}
    <GoneAttachments files={attachments.filter(isGone)} inverse={inverse} />
    {toggle ? <div className="flex">{toggle}</div> : null}
  </div>;
}

// Show previews (Hide previews while they show) for a message's file chips. [className]
// replaces its own look, for a row of buttons that share one.
export function AttachmentPreviewsToggle({ previews, onToggle, className = "" }) {
  return <button type="button" className={className || "attachment-previews-toggle inline-flex h-7 shrink-0 items-center gap-1 rounded-md px-2 text-xs font-medium text-indigo-600 hover:bg-indigo-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-500 dark:text-indigo-300 dark:hover:bg-white/10"}
    aria-expanded={previews} onClick={onToggle}>
    {previews ? <ChevronUp aria-hidden="true" size={13} /> : <LayoutGrid aria-hidden="true" size={13} />}{previews ? "Hide previews" : "Show previews"}
  </button>;
}

// The wake word's microphone went away. It is looked for until it is back (watchForMicrophone).
const MICROPHONE_GONE_MESSAGE = "The microphone is disconnected. Listening resumes when it reconnects.";

// The chosen microphone isn't there: unplugged, or switched to another computer.
function microphoneGone(error) {
  return ["NotFoundError", "OverconstrainedError"].includes(error?.name);
}

// Whether live voice waits for the microphone after [error] instead of ending. Once it has
// been listening ([listened]), any failure to open the microphone or its recorder waits, so
// the microphone can never end live voice and stop Rem. Before that, only a microphone that
// may come back does; refused access or a build without recording ends it with the reason.
function microphoneCanReturn(error, listened) {
  if (error?.voiceStage === VoiceStage.MICROPHONE) return listened || microphoneMayReturn(error);
  return listened && error?.voiceStage === VoiceStage.RECORDER;
}

function microphoneErrorMessage(error) {
  if (error?.name === "NotAllowedError" || error?.name === "SecurityError") {
    return "Microphone access was denied. Allow microphone access to transcribe a message. On Mac, enable Raticode in System Settings > Privacy & Security > Microphone, then restart Raticode.";
  }
  if (error?.name === "NotFoundError") return "No microphone is available.";
  if (error?.name === "OverconstrainedError") {
    return "The selected microphone is unavailable. Choose another input in Settings > Devices.";
  }
  return error instanceof Error ? error.message : "Audio recording could not start.";
}

function createStreamingTranscriber(sessionId, onText, onError, onNotice = () => {}, liveVoice = null) {
  let closed = false;
  let cancelled = false;
  let failure = null;
  let queue = Promise.resolve();

  return {
    push(pcm) {
      if (closed || failure) return;
      const capturedAt = liveVoice?.revision;
      queue = queue.then(async () => {
        if (cancelled || failure) return;
        try {
          const payload = await streamTranscriptionChunk(sessionId, pcm, fetch, liveVoice);
          if (cancelled) return;
          // The OS recognizer failed and Raticode's offline model took over.
          if (payload.notice) onNotice(String(payload.notice));
          onText(String(payload.text || ""), String(payload.phrase || "").trim(), capturedAt, payload.endpoint,
            Array.isArray(payload.pauses) ? payload.pauses : null);
        } catch (error) {
          failure = atStage(error, VoiceStage.STREAM);
          onError(failure);
        }
      });
    },
    async finish() {
      closed = true;
      await queue;
      if (failure) {
        await cancelStreamingTranscription(sessionId).catch(() => {});
        throw failure;
      }
      const payload = await finishStreamingTranscription(sessionId);
      if (payload.notice) onNotice(String(payload.notice));
      const text = String(payload.text || "");
      onText(text);
      return text;
    },
    cancel() {
      cancelled = true;
      closed = true;
      void cancelStreamingTranscription(sessionId).catch(() => {});
    },
  };
}

// [onBuffer](hasSound, durationMs) hears every buffer the microphone delivers, for live
// voice's microphone watch.
async function createLocalPcmRecorder({ stream, stopMicrophone }, tap, onPcmChunk, onLevel = () => {}, onSignal = () => {}, onBuffer = () => {}) {
  let chunks = [];
  let bufferedSamples = 0;
  let recordedSamples = 0;
  let peakLevel = 0;
  let anySound = false;
  const watchSilence = createSilenceWatch();

  function flushChunks() {
    if (!bufferedSamples) return;
    onPcmChunk(pcmChunksToPcm16(chunks, tap.sampleRate));
    chunks = [];
    bufferedSamples = 0;
  }

  try {
    await tap.listen(stream, (chunk, sampleRate) => {
      chunks.push(chunk);
      bufferedSamples += chunk.length;
      recordedSamples += chunk.length;
      let hasSound = false;
      for (const sample of chunk) {
        if (sample !== 0) hasSound = true;
        peakLevel = Math.max(peakLevel, Math.abs(sample));
      }
      anySound ||= hasSound;
      onLevel(levelFromSamples(chunk));
      const signal = watchSilence(hasSound, (chunk.length * 1000) / sampleRate);
      if (signal) onSignal(signal);
      onBuffer(hasSound, (chunk.length * 1000) / sampleRate);
      if (bufferedSamples >= Math.max(1, Math.floor(sampleRate / 4))) flushChunks();
    });
  } catch (error) {
    void tap.close();
    throw error;
  }

  let closed = false;
  async function close() {
    if (closed) return;
    closed = true;
    const released = tap.close();
    stopMicrophone();
    await released;
  }

  return {
    state: "recording",
    // recorded is false when nothing, or only silence, reached the microphone.
    async stop() {
      // When stop comes, up to one buffer of audio (4096 samples, about 85 ms), and more while
      // the window is busy, is still on its way: often the end of the last word, especially
      // when letting go of a held mic. Let it arrive before closing; a stuck or closed audio
      // context never delays stop.
      // For the log, should nothing usable have arrived: closing changes the state.
      const { state: contextState, sampleRate } = tap;
      if (!closed) await tap.flush();
      await close();
      // signal is false when the microphone sent only zeros: muted or switched off.
      if (!recordedSamples || peakLevel < 0.003) {
        const stats = { samples: recordedSamples, sampleRate, peak: peakLevel, anySound, contextState };
        return { recorded: false, signal: anySound || !recordedSamples, stats };
      }
      flushChunks();
      return { recorded: true, signal: true };
    },
    cancel() {
      void close();
    },
  };
}
