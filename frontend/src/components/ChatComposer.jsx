import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { Loader2, Mic, Paperclip, Send, Square, X } from "lucide-react";

import { AttachmentRow, AttachmentThumb, AttachmentTile, GoneAttachments, isGoneAttachment } from "./AttachmentTiles.jsx";
import { HtmlFileRow, isHtmlFile } from "./HtmlPreview.jsx";
import VoiceDots from "./VoiceDots.jsx";

import {
  appendTranscription,
  cancelStreamingTranscription,
  finishStreamingTranscription,
  startStreamingTranscription,
  streamTranscriptionChunk,
} from "../lib/chatAttachments.js";
import { PROVIDER_PERMISSIONS, defaultPermissionMode } from "../lib/providerPermissions.js";
import { audioInputConstraints, createSilenceWatch, silentInputMessage } from "../lib/audioDevices.js";
import { loadVoiceTidy, tidyTranscript } from "../lib/voiceTidy.js";
import { fileKind } from "../lib/fileKinds.js";
import { ANYWHERE_QUIET_AFTER_WORDS_MS, ANYWHERE_QUIET_BEFORE_WORDS_MS, DictationText, QUIET_MS } from "../lib/dictation.js";
import { ProgressiveTidy, TIDY_PAUSE_MS, hasVoice } from "../lib/progressiveTidy.js";
import { addRound, closeDictation, holdStop } from "../lib/dictationPunctuation.js";
import { DotMood, levelFromSamples } from "../lib/voiceDots.js";
import { VoiceStage, atStage, reportQuietRecording, reportSilentInput, reportVoiceProblem, trackState } from "../lib/voiceDiagnostics.js";
import { announceVoicePhase, ariaKeyshortcuts, registerVoiceComposer, useDictationAutoSend, useDictationMode, useVoiceBinding, voiceShortcutLabel } from "../lib/voiceShortcut.js";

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
  const dictating = Boolean(voice);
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
    announce(dictation, "idle");
    dictation?.session?.cancel();
    dictation?.abort?.abort();
    dictationRef.current = null;
  }, []);

  useEffect(() => {
    const dictation = dictationRef.current;
    if (dictation) endDictation(dictation);
    autoSendRef.current = null;
    setTranscriptionError("");
    setVoiceNotice("");
  }, [audioInputDeviceId, contextKey]);

  // A long silence stops listening, so the microphone isn't left on, and goes on to the
  // words as stopping does. The words stay.
  useEffect(() => {
    if (!listening) return undefined;
    const timer = window.setInterval(() => {
      const dictation = dictationRef.current;
      // Started from another app, it ends like a phone assistant: soon after you stop talking.
      const quiet = !dictation?.anywhere ? QUIET_MS
        : dictation.words.text ? ANYWHERE_QUIET_AFTER_WORDS_MS : ANYWHERE_QUIET_BEFORE_WORDS_MS;
      if (dictation?.session && Date.now() - dictation.lastWordsAt >= quiet) stopRef.current();
    }, 1000);
    return () => window.clearInterval(timer);
  }, [listening]);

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

  async function openSession(dictation) {
    const AudioContextConstructor = window.AudioContext || window.webkitAudioContext;
    if (!navigator.mediaDevices?.getUserMedia || !AudioContextConstructor) {
      throw atStage(new Error("Audio recording is not available in this desktop build."), VoiceStage.MICROPHONE);
    }
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia(audioInputConstraints(audioInputDeviceId));
    } catch (error) {
      throw atStage(error, VoiceStage.MICROPHONE);
    }
    let started;
    try {
      started = await startStreamingTranscription();
    } catch (error) {
      stream.getTracks?.().forEach((track) => track.stop());
      throw atStage(error, VoiceStage.START);
    }
    if (started.notice) setVoiceNotice(started.notice);
    const transcriber = createStreamingTranscriber(
      started.sessionId,
      (text) => {
        if (dictationRef.current !== dictation || dictation.session?.transcriber !== transcriber) return;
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
    );
    // A muted or switched-off microphone sends only zeros, so the line stays flat.
    // Say so while listening, naming the device, and keep listening for it to come back.
    const inputLabel = stream.getAudioTracks?.()[0]?.label || "";
    const noSoundNotice = silentInputMessage(inputLabel);
    dictation.inputLabel = inputLabel;
    let loggedSilence = false;
    let recorder;
    try {
      recorder = await createLocalPcmRecorder(
        stream,
        AudioContextConstructor,
        (pcm) => transcriber.push(pcm),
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
      );
    } catch (error) {
      stream.getTracks?.().forEach((track) => track.stop());
      transcriber.cancel();
      throw atStage(error, VoiceStage.RECORDER);
    }
    return {
      transcriber,
      // Resolves to the session's words; a session that heard nothing gives "".
      async stop() {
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
        recorder.cancel();
        transcriber.cancel();
      },
    };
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

  async function startDictation({ hold = false, anywhere = false } = {}) {
    if (dictationRef.current) return;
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
    try {
      const session = await openSession(dictation);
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
    if (!dictationRef.current || event.nativeEvent?.isComposing) return false;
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
  const busyVoice = voicePhase === "starting" || voicePhase === "finishing" || voicePhase === "tidying";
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
          placeholder={dictating ? "" : placeholder ?? (sending ? "Steer Rem while it works" : attachments.length ? "Add a note about the attached file" : "Message this workflow")}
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
            } else if (!sendDisabled && hasContent) onSend(null, { background: event.ctrlKey });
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
              disabled={sending && !dictating}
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
              <button
                aria-label={sending ? "Stop Rem" : sendLabel}
                className={`grid h-9 w-9 place-items-center rounded-[10px] transition disabled:cursor-not-allowed disabled:opacity-60 ${
                  sending
                    ? "border border-line bg-white text-red-600 hover:border-red-200 hover:bg-red-50"
                    : "bg-brand-solid text-on-brand hover:bg-indigo-700"
                }`}
                disabled={!sending && (dictating || sendDisabled || !hasContent)}
                title={sending ? "Stop Rem" : sendLabel}
                type="button"
                onClick={sending ? onStop : onSend}
              >
                {sending ? (
                  <Square aria-hidden="true" fill="currentColor" size={13} strokeWidth={1.7} />
                ) : (
                  <Send aria-hidden="true" size={15} />
                )}
              </button>
          </>
        </div>
      </div>
      {error ? <p id={errorId} className={`${COMPOSER_LINE} text-red-600`}>{error}</p> : null}
      {voiceNotice ? <p role="status" className={`${COMPOSER_LINE} text-amber-700 dark:text-amber-300`}>{voiceNotice}</p> : null}
      {extraNote ? <p role="status" className={`${COMPOSER_LINE} text-muted`} data-composer-note>{extraNote}</p> : null}
      <p className={`${COMPOSER_LINE} whitespace-normal break-words leading-snug text-muted`} data-composer-hint>
        {dictating ? dictationHint : sending ? "Enter to steer · Stop cancels the response" : idleHint}
      </p>
    </>
  );
}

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
// How long stopping waits for the last buffer of audio to arrive: one buffer period plus margin.
const RECORDER_TAIL_MS = 150;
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
export function MessageAttachments({ attachments = [], inverse = false, onOpenLink, htmlRows = false }) {
  const [gone, setGone] = useState(() => new Set());
  const markGone = useCallback(attachment => setGone(current => current.has(attachment) ? current : new Set(current).add(attachment)), []);
  if (!attachments.length) return null;
  const isGone = attachment => gone.has(attachment) || isGoneAttachment(attachment);
  const keyOf = attachment => attachment.id ?? attachment.path ?? attachment.name;
  const visual = attachment => ["image", "video"].includes(fileKind(attachment.name, attachment.type).kind);
  const available = attachments.filter(attachment => !isGone(attachment));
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
  </div>;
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

function createStreamingTranscriber(sessionId, onText, onError, onNotice = () => {}) {
  let closed = false;
  let failure = null;
  let queue = Promise.resolve();

  return {
    push(pcm) {
      if (closed || failure) return;
      queue = queue.then(async () => {
        try {
          const payload = await streamTranscriptionChunk(sessionId, pcm);
          // The OS recognizer failed and Raticode's offline model took over.
          if (payload.notice) onNotice(String(payload.notice));
          onText(String(payload.text || ""));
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
      closed = true;
      void cancelStreamingTranscription(sessionId).catch(() => {});
    },
  };
}

async function createLocalPcmRecorder(stream, AudioContextConstructor, onPcmChunk, onLevel = () => {}, onSignal = () => {}) {
  const context = new AudioContextConstructor();
  await context.resume?.();
  const source = context.createMediaStreamSource(stream);
  const processor = context.createScriptProcessor(4096, 1, 1);
  const sink = context.createGain();
  let chunks = [];
  let bufferedSamples = 0;
  let recordedSamples = 0;
  let peakLevel = 0;
  let anySound = false;
  // Stop is waiting for the audio still on its way (see stop()).
  let tail = null;
  const watchSilence = createSilenceWatch();
  const streamChunkSamples = Math.max(1, Math.floor(context.sampleRate / 4));
  sink.gain.value = 0;

  function flushChunks() {
    if (!bufferedSamples) return;
    onPcmChunk(pcmChunksToPcm16(chunks, context.sampleRate));
    chunks = [];
    bufferedSamples = 0;
  }

  processor.onaudioprocess = (event) => {
    const chunk = new Float32Array(event.inputBuffer.getChannelData(0));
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
    const signal = watchSilence(hasSound, (chunk.length * 1000) / context.sampleRate);
    if (signal) onSignal(signal);
    if (bufferedSamples >= streamChunkSamples) flushChunks();
    if (tail) {
      const arrived = tail;
      tail = null;
      arrived();
    }
  };
  source.connect(processor);
  processor.connect(sink);
  sink.connect(context.destination);

  let closed = false;
  async function close() {
    if (closed) return;
    closed = true;
    processor.onaudioprocess = null;
    source.disconnect();
    processor.disconnect();
    sink.disconnect();
    stream.getTracks().forEach((track) => track.stop());
    await context.close();
  }

  return {
    state: "recording",
    // recorded is false when nothing, or only silence, reached the microphone.
    async stop() {
      // When stop comes, up to one buffer of audio (4096 samples, about 85 ms) is still on its
      // way to the processor, often the end of the last word, especially when letting go of a
      // held mic. Let it arrive before closing; a stuck or closed audio context never delays stop.
      // For the log, should nothing usable have arrived: closing changes the state.
      const contextState = context.state;
      if (!closed && context.state === "running") {
        await new Promise((resolve) => {
          tail = resolve;
          setTimeout(resolve, RECORDER_TAIL_MS);
        });
        tail = null;
      }
      await close();
      // signal is false when the microphone sent only zeros: muted or switched off.
      if (!recordedSamples || peakLevel < 0.003) {
        const stats = { samples: recordedSamples, sampleRate: context.sampleRate, peak: peakLevel, anySound, contextState };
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

function pcmChunksToPcm16(chunks, inputSampleRate) {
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
