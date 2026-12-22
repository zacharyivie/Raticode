import { useEffect, useState } from "react";
import { AudioLines, Mic, MicOff, Square, Volume2, VolumeX, X } from "lucide-react";
import { DotMood } from "../lib/voiceDots.js";
import VoiceDots from "./VoiceDots.jsx";

// Background voice can start from any view, even when both composers are hidden.
// [silence] or [ended]: live voice ended or stopped, and Continue resumes it with the work it
// had left. Otherwise it couldn't start, and Try again tries once more.
export function ComputerVoiceNotice({ message, silence, ended, onRetry, onDismiss }) {
  return <div className="ui-notice ui-notice--banner flex shrink-0 items-center gap-3 px-3 py-1.5 text-xs"
    data-tone={silence ? "neutral" : "warning"} role={silence ? "status" : "alert"}>
    <AudioLines className="ui-notice-icon shrink-0" size={16} aria-hidden="true" />
    <p className="min-w-0 flex-1 break-words leading-5"><strong className="ui-notice-title mr-2">RT Computer Use</strong>{message}</p>
    <button type="button" className="shrink-0 rounded-md border border-line bg-surface px-2.5 py-1 font-semibold hover:bg-raised focus-visible:ring-2 focus-visible:ring-brand" onClick={onRetry}>
      {silence || ended ? "Continue" : "Try again"}
    </button>
    <button type="button" aria-label="Dismiss notification" title="Dismiss" onClick={onDismiss}
      className="grid h-7 w-7 shrink-0 place-items-center rounded-md text-muted hover:bg-raised hover:text-ink focus-visible:ring-2 focus-visible:ring-brand">
      <X aria-hidden="true" size={15} />
    </button>
  </div>;
}

// In the toolbar while the wake word keeps the microphone on, so it's never on unseen.
// Opens the wake word's setting, where it can be turned off. Listening is the normal
// state, so it wears the brand colour; only a paused wake word looks like a warning.
export function ComputerWakeChip({ state, onOpenSettings }) {
  const failed = Boolean(state.error);
  const text = failed ? `Wake word paused: ${state.error}` : `Listening for “${state.wakeWord}”`;
  return <button type="button" role="status" data-computer-wake={failed ? "error" : "listening"} onClick={onOpenSettings}
    title={failed ? text : `RT Computer Use's microphone is on. Say “${state.wakeWord}” and your request in one breath. Sound stays in memory on this computer. Click to change the wake word.`}
    className={`mr-1 flex h-6 min-w-0 max-w-[min(22rem,30vw)] items-center gap-1.5 rounded-md border px-2 text-xs transition-colors focus-visible:ring-2 focus-visible:ring-brand ${failed
      ? "border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-400/40 dark:bg-amber-400/10 dark:text-amber-200"
      : "border-brand/30 bg-brand/10 text-ink hover:bg-brand/15"}`}>
    {failed ? <MicOff aria-hidden="true" size={13} className="shrink-0" /> : <Mic aria-hidden="true" size={13} className="shrink-0 text-brand" />}
    <span className="truncate">{text}</span>
  </button>;
}

// Only speak fixed cues while ordinary voice commands are blocked. Never read
// screen text, prompts, replies or transcripts through a speech service.
function SpokenStatus({ blocked, partial }) {
  const [speaker, setSpeaker] = useState(null);
  const [enabled, setEnabled] = useState(false);
  useEffect(() => {
    const speech = window.speechSynthesis;
    if (!speech || !window.SpeechSynthesisUtterance) return;
    const refresh = () => setSpeaker(speech.getVoices().find(item => item.localService && /^en(?:-|$)/i.test(item.lang)));
    refresh();
    speech.addEventListener("voiceschanged", refresh);
    return () => speech.removeEventListener("voiceschanged", refresh);
  }, []);
  useEffect(() => {
    if (!enabled || !blocked || !speaker) return;
    const cue = new window.SpeechSynthesisUtterance(blocked === "You have control" ? blocked : "Rem needs your answer.");
    cue.voice = speaker;
    window.speechSynthesis.speak(cue);
    return () => window.speechSynthesis.cancel();
  }, [enabled, speaker, blocked]);
  useEffect(() => {
    if (enabled && partial) window.speechSynthesis.cancel();
  }, [enabled, partial]);
  if (!speaker) return null;
  const Icon = enabled ? Volume2 : VolumeX;
  return <button type="button" aria-label="Speak status" aria-pressed={enabled}
    title="Speak when Rem needs an answer or you take control" onClick={() => setEnabled(!enabled)}
    className="grid h-8 w-8 place-items-center rounded-lg text-muted hover:bg-slate-100 focus-visible:ring-2 focus-visible:ring-brand">
    <Icon size={16} aria-hidden="true" />
  </button>;
}

// [onMute]: the microphone button, which mutes and unmutes live voice (M does too).
export default function ComputerVoice({ voice, sending, disabled, onStop, onMute, level }) {
  const listening = voice.phase === "listening";
  const muted = Boolean(voice.muted);
  const count = voice.queued?.length || 0;
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (!count) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [count]);
  const age = Math.max(0, Math.floor((now - voice.queuedAt) / 1000));
  const status = muted ? "Muted" : voice.blocked || (voice.waitingForSilence
    ? "Pause before speaking" : voice.correcting ? "Input held" : listening ? "Listening" : "Starting microphone…");
  const hint = muted ? "Rem isn't listening. Click the microphone or press M."
    : voice.blocked === "You have control" ? "Say “continue” to give control back, or “Stop”"
    : voice.blocked ? "Say “yes” or “no” to answer, or “Stop”"
      : voice.waitingForSilence || disabled ? "Only “Stop” works by voice"
    : voice.missed || (voice.correcting ? "Finish your correction or say “Stop”"
      : voice.updating ? "Updating the queue…"
        : sending ? "Say “actually” to change course" : "Say “Stop” to end live voice");
  return (
    <div className="border-b border-line bg-raised px-2.5 py-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0 flex-1 text-xs">
          <div className="flex items-center gap-1.5 font-semibold text-ink" role="status">
            <AudioLines className="shrink-0 text-brand" size={16} aria-hidden="true" />
            {status}
          </div>
          <p className="mt-0.5 text-[11px] leading-snug text-muted">{hint}</p>
        </div>
        <SpokenStatus blocked={voice.blocked} partial={voice.partial} />
        {listening ? <button type="button" aria-label="Mute microphone" aria-pressed={muted} onClick={onMute}
          title={muted ? "Unmute (M)" : "Mute (M)"}
          className={`grid h-8 w-8 place-items-center rounded-lg focus-visible:ring-2 focus-visible:ring-brand ${muted
            ? "bg-red-50 text-red-700 hover:bg-red-100 dark:bg-red-400/10 dark:text-red-300"
            : "text-muted hover:bg-slate-100 hover:text-ink"}`}>
          {muted ? <MicOff size={16} aria-hidden="true" /> : <Mic size={16} aria-hidden="true" />}
        </button> : null}
        <button type="button" aria-label="Stop live voice and Rem" onClick={onStop}
          className="flex h-8 items-center gap-1.5 rounded-lg bg-red-700 px-3 text-xs font-semibold text-white hover:bg-red-800 focus-visible:ring-2 focus-visible:ring-brand">
          <Square size={11} fill="currentColor" aria-hidden="true" /> Stop
        </button>
      </div>
      {/* Muted, there's no sound to show. */}
      {muted ? null : <div className="mt-1.5"><VoiceDots mood={listening ? DotMood.LISTENING : DotMood.THINKING} level={level} height={32} /></div>}
      {voice.partial ? <p className="max-h-16 overflow-auto break-words text-sm text-ink" dir="auto">{voice.partial}</p> : null}
      {count ? <div className="mt-2 border-t border-line pt-1.5 text-xs">
        <div className="flex items-center justify-between gap-2 text-muted">
          <span>{count} queued{age >= 5 ? ` · ${age}s waiting` : ""}</span>
          <button type="button" className="rounded px-1 py-0.5 font-semibold text-brand hover:underline focus-visible:ring-2"
            onClick={voice.clearQueued}>Clear queue</button>
        </div>
        <ol className="mt-1 max-h-20 list-decimal space-y-1 overflow-auto pl-5 text-ink marker:text-muted">
          {voice.queued.map((item, i) => <li key={i} dir="auto" className="break-words">
            {item.running ? <span className="mr-1 font-semibold text-brand">Now</span> : null}{item.text}
          </li>)}
        </ol>
      </div> : null}
    </div>
  );
}
