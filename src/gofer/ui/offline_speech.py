"""Raticode's offline speech model: sherpa-onnx running NVIDIA's Nemotron 3.5 ASR Streaming.

The model is a cache-aware streaming transducer (Nemotron 3.5 ASR Streaming 0.6B, int8,
560 ms chunks, OpenMDW-1.1) exported for sherpa-onnx. It is multilingual: streams leave
sherpa-onnx's per-stream "language" option unset, which detects the spoken language
(English measured 4.63% WER this way against 5.02% pinned to "en"). It is downloaded only from
Settings > Devices (see ``chat_media.start_offline_model_download``) into the data
folder's ``speech-models``; it is never part of the installer.

``OfflineRecognizer`` maps the model onto the dictation events Raticode already uses:
each chunk of 16 kHz 16-bit mono PCM returns the phrases finished since the last chunk
and the words of the current phrase so far (the partial). The desktop window shows
finished phrases plus the partial, so the append-only voice tidy keeps working.

Three details keep the model from dropping words. Measured on 80 clips before this was
written: half a second of silence is fed before the first audio (and after each finished
phrase), and a phrase is only finished after 2.4 s of silence, never at short pauses. And
the next phrase's stream hears the last second again (``CARRY_OVER_SAMPLES``), so
speaking again just as a phrase ends keeps its first words.

RT Computer Use's live voice also listens to how loud the sound is. The model's own
endpoint counts silence as time without a new word, so a TV or people talking nearby
kept a spoken command open for most of a minute, or for good. Live voice ends a phrase
2.4 s after the speaker's own voice stops, drops the background words the model timed
after it, and never holds a phrase longer than ``LIVE_MAX_PHRASE_SECONDS``.

Live voice also listens for its spoken controls. Said alone, a short word such as "No" or
"Stop" often came out of the model as nothing at all: on 60 recordings each of people
saying one word (Google Speech Commands), plain decoding returned no words for 54 of 60
"no", 29 of 60 "yes" and 29 of 60 "stop". Live voice streams pass those words to the
model as hotwords (``LIVE_COMMANDS``), which needs beam search, and got 51, 59 and 59 of
60 right, with no word heard in noise; long dictation scored the same (4.16% WER on 60
LibriSpeech utterances, against 4.25% before) and gained no command word. While Rem
waits for an answer, a phrase also ends after a shorter pause (``ANSWER_SILENCE_SECONDS``),
so "yes" answers sooner. The wake word had the same problem: said alone, "computer" came
out as nothing for 49 of 143 people. Wake word checks and live voice name the words they
listen for (``listen_for``), and their streams have them as hotwords too.

Nothing here logs audio or recognized words.
"""

from __future__ import annotations

import ctypes
import importlib.util
import math
import re
import sys
import threading
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from gofer.utils.logging import get_logger

log = get_logger(__name__)

SAMPLE_RATE = 16_000
# Silence fed before the first audio and after each finished phrase. Without it the
# model dropped first words ("To avert the tendency" became "The tendency").
LEAD_IN_SAMPLES = SAMPLE_RATE // 2
# Silence fed at the end, so the last words leave the model's 560 ms look-ahead.
TAIL_SAMPLES = SAMPLE_RATE * 3 // 2
# A phrase ends after this much silence. Shorter endpoints (resets at every pause)
# cost words around each reset in the benchmark.
ENDPOINT_SILENCE_SECONDS = 2.4
# A phrase is also finished after this long, so a long dictation's committed text grows
# in pieces. Resets happen at the next silence-free chunk boundary.
ENDPOINT_MAX_PHRASE_SECONDS = 60.0
# Sound heard again by the stream that starts after a finished phrase. The model ends a
# phrase once it has decoded 2.4 s of silence, but up to about half a second more is still
# waiting in its look-ahead: the start of the next phrase when someone speaks again right
# away. Resetting the stream lost it ("God, as a direct" became "As a direct" in 10 of 28
# pause lengths measured on two LibriSpeech clips); a new stream that hears the last second
# again lost none and repeated no word of the phrase before. The second is all silence the
# model already decoded, plus that look-ahead.
CARRY_OVER_SAMPLES = SAMPLE_RATE
# Live voice measures loudness in 100 ms frames. The speaker's level is the loud end
# (95th percentile) of the last 10 s, so a click or a cough doesn't set it but a spoken
# command of half a second does. A frame more than about 15 dB below it, or below the
# floor, is quiet: background talk from across the room, hiss or a pause.
LIVE_FRAME_SAMPLES = SAMPLE_RATE // 10
LIVE_LEVEL_FRAMES = 100
LIVE_LEVEL_PERCENTILE = 0.95
LIVE_QUIET_RATIO = 0.18
LIVE_SPEECH_FLOOR = 0.003
# When the speaker's quiet ends a phrase, words the model timed this long after their
# last loud frame are background and are left out. The margin covers a soft last
# syllable and the model's timing.
LIVE_TRIM_MARGIN_SECONDS = 0.6
# Live voice never holds a phrase longer than this, even when sound never stops, such
# as a loud TV. The instruction queue joins a command that runs on into the next phrase.
LIVE_MAX_PHRASE_SECONDS = 15.0
# After a takeover or prompt, live voice waits for a pause before it listens again.
# Background sound can't make that wait longer than this.
LIVE_MAX_DISCARD_SECONDS = 8.0
# That wait ends once the speaker has been quiet this long: the phrase the takeover or
# prompt interrupted is over. Waiting the full 2.4 s dropped whole sentences begun sooner.
# When nobody had spoken for this long before it, there is no such phrase, and nothing said
# after it is dropped. Sound after this much quiet is new speech: the stream that starts
# when the wait ends hears it again from its start.
LIVE_FRESH_QUIET_SECONDS = 1.2
# Heard again from just before that new speech, whose first sound can be soft.
LIVE_FRESH_LEAD_SAMPLES = SAMPLE_RATE * 3 // 10
# While Rem waits on an answer, speech begun sooner than this after the question isn't one.
LIVE_ANSWER_AFTER_SECONDS = 1.0
# While Rem waits on the user (a question, an approval or a takeover), a phrase of up to
# ANSWER_MAX_WORDS words ends this long after the speaker's voice stops, not 2.4 s: an
# answer is short, and the user is waiting to see it taken.
ANSWER_SILENCE_SECONDS = 1.2
ANSWER_MAX_WORDS = 8
# A phrase whose last word is "mute" or "unmute" (RT Computer Use's spoken mute) ends this
# long after the speaker's voice stops, not 2.4 s, so live voice mutes about a second after
# "mute" is said. Only a pause this long after the word splits "mute ... the video" in two.
MUTE_SILENCE_SECONDS = 0.6
# The model sometimes writes "mute" as "nute", which isn't a word (spokenControls.js).
_ENDS_WITH_MUTE = re.compile(
    r"(?:^|[^\w'’])(?:un[\s-]?)?[mn]ute(?:[\s,]+please)?[\s.,!?]*$", re.IGNORECASE
)
# A phrase that ends with "pause" also ends sooner, like an answer (ANSWER_SILENCE_SECONDS):
# input is already held, and the user is waiting to see Rem pause. Longer than for "mute",
# since "pause... the video" is a common request.
_ENDS_WITH_PAUSE = re.compile(r"(?:^|[^\w'’])pause(?:[\s,]+please)?[\s.,!?]*$", re.IGNORECASE)
# Gaps at least this long between two words are passed on with the phrase. The window decides
# which are pauses between sentences (spokenControls.js).
SPOKEN_PAUSE_SECONDS = 0.4
# Live voice's spoken controls, spelled in the model's tokens (tokens.txt), with how much
# each is boosted. "Stop" has two spellings: the model writes it "▁ S to p" more often
# than "▁St op". Its boost is lower, because at 3 five of 60 people saying "go" became
# "Stop", which ends live voice; at 2 none did. "No" needs more boost than the others to be
# heard (51 of 60 at 4, 37 at 3), and at 4 no "go", "up", "down", "on", "off" or "left"
# became "No". Only spellings the loaded model's tokens.txt has are used.
LIVE_COMMANDS: tuple[tuple[str, float], ...] = (
    ("▁Y es", 3.0),
    ("▁y es", 3.0),
    ("▁No", 4.0),
    ("▁no", 4.0),
    ("▁St op", 2.0),
    ("▁st op", 2.0),
    ("▁ S to p", 2.0),
    ("▁ s to p", 2.0),
    ("▁Con tin u e", 3.0),
    ("▁con tin u e", 3.0),
    ("▁Re s um e", 3.0),
    ("▁res um e", 3.0),
    ("▁Re s u me", 3.0),
    ("▁res u me", 3.0),
    ("▁pa u se", 1.5),
    ("▁ P aus e", 1.5),
    ("▁mu te", 2.0),
    ("▁M u te", 2.0),
    ("▁M ut e", 2.0),
    ("▁un mu te", 2.0),
    ("▁Un mu te", 2.0),
)
# RT Computer Use's wake word, and other words a stream listens for (``listen_for``), are
# boosted this much. A word the user typed has no fixed spelling in the model's tokens, so
# ``word_hotwords`` spells it in the fewest tokens tokens.txt allows, as typed and
# capitalized; for "computer" that is the model's own "▁Com pu ter". On 143 people saying
# "computer" (Mozilla Common Voice), wake word checks heard it 88 times without the boost,
# 123 at 2, 126 at 3. At 2 no start of 300 LibriSpeech sentences woke it, and only words
# that sound almost the same did ("computed", "computation", one "composer"); at 3 a
# "company", "come" and "compete" did too.
LISTEN_FOR_BOOST = 2.0
# At most this many words, each of at most this many characters, and this many spellings
# of each.
LISTEN_FOR_MAX_WORDS = 4
LISTEN_FOR_MAX_CHARS = 40
LISTEN_FOR_MAX_SPELLINGS = 4
# The longest token in tokens.txt has fewer characters than this.
_MAX_TOKEN_CHARS = 24
# Beam search, which hotwords need, follows this many paths.
BEAM_PATHS = 4
NUM_THREADS = 2
# The loaded model takes about 1 GB, so it is dropped after this long without a dictation.
IDLE_UNLOAD_SECONDS = 10 * 60

MODEL_FILES_ENCODER = "encoder.int8.onnx"
MODEL_FILES_DECODER = "decoder.int8.onnx"
MODEL_FILES_JOINER = "joiner.int8.onnx"
MODEL_FILES_TOKENS = "tokens.txt"


class OfflineSpeechUnavailable(RuntimeError):
    """sherpa-onnx can't be imported in this copy of Raticode."""


def import_sherpa_onnx(
    platform: str | None = None,
    *,
    find_spec: Callable[[str], Any] = importlib.util.find_spec,
    load_library: Callable[[str], Any] | None = None,
    loaded_path: Callable[[str], str] | None = None,
) -> Any:
    """Imports sherpa-onnx, on Windows pinning its own ONNX Runtime DLL first.

    sherpa-onnx's native module imports ``onnxruntime.dll`` by name. Raticode also ships
    ONNX Runtime for its embeddings, as ``onnxruntime/capi/onnxruntime.dll``, and
    Windows binds a by-name import to any DLL of that name already in the process. The
    two are different versions (sherpa-onnx 2.0.3 bundles 1.28.2, Raticode uses 1.30),
    so sherpa-onnx's copy is loaded by its full path before the import. Raticode's
    embeddings don't load ``onnxruntime.dll`` by name (their Python module links ONNX
    Runtime statically), so the pinned copy is the only one the import can find.
    """
    platform = platform or sys.platform
    if platform == "win32":
        _pin_windows_onnxruntime(
            find_spec=find_spec,
            load_library=load_library or _win_dll,
            loaded_path=loaded_path or _loaded_module_path,
        )
    try:
        import sherpa_onnx
    except ImportError as exc:
        log.warning("The sherpa-onnx speech library can't be imported", exc_info=True)
        raise OfflineSpeechUnavailable(
            "Offline speech support is missing from this copy of Raticode. Reinstall Raticode."
        ) from exc
    return sherpa_onnx


def sherpa_onnxruntime_dll(find_spec: Callable[[str], Any]) -> Path | None:
    """Where sherpa-onnx's own ``onnxruntime.dll`` is, or None when it can't be found."""
    try:
        spec = find_spec("sherpa_onnx")
    except (ImportError, ValueError):
        return None
    locations = list(getattr(spec, "submodule_search_locations", None) or [])
    if not locations and getattr(spec, "origin", None):
        locations = [str(Path(spec.origin).parent)]
    for location in locations:
        candidate = Path(location) / "lib" / "onnxruntime.dll"
        if candidate.is_file():
            return candidate
    return None


def _pin_windows_onnxruntime(
    *,
    find_spec: Callable[[str], Any],
    load_library: Callable[[str], Any],
    loaded_path: Callable[[str], str],
) -> None:
    dll = sherpa_onnxruntime_dll(find_spec)
    if dll is None:
        log.warning("sherpa-onnx's onnxruntime.dll wasn't found; the import may fail")
        return
    already = loaded_path("onnxruntime.dll")
    if already and Path(already).resolve() != dll.resolve():
        # Another ONNX Runtime with the same name is loaded: sherpa-onnx may bind to it.
        log.warning(
            "Another onnxruntime.dll is already loaded (%s); sherpa-onnx expects %s",
            already,
            dll,
        )
    try:
        load_library(str(dll))
    except OSError:
        log.warning("Couldn't load sherpa-onnx's onnxruntime.dll from %s", dll, exc_info=True)


def _win_dll(path: str) -> Any:
    return ctypes.WinDLL(path)  # type: ignore[attr-defined,unused-ignore]


def _loaded_module_path(name: str) -> str:
    """The full path of a DLL loaded in this process under ``name``, or ""."""
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined,unused-ignore]
        handle = kernel32.GetModuleHandleW(ctypes.c_wchar_p(name))
        if not handle:
            return ""
        buffer = ctypes.create_unicode_buffer(32_768)
        length = kernel32.GetModuleFileNameW(ctypes.c_void_p(handle), buffer, len(buffer))
        return str(buffer.value[:length]) if length else ""
    except (AttributeError, OSError):
        return ""


def new_engine(model_dir: Path, sherpa_onnx: Any) -> Any:
    """Loads the model into a sherpa-onnx recognizer. Takes a couple of seconds."""
    return sherpa_onnx.OnlineRecognizer.from_transducer(
        tokens=str(model_dir / MODEL_FILES_TOKENS),
        encoder=str(model_dir / MODEL_FILES_ENCODER),
        decoder=str(model_dir / MODEL_FILES_DECODER),
        joiner=str(model_dir / MODEL_FILES_JOINER),
        num_threads=NUM_THREADS,
        sample_rate=SAMPLE_RATE,
        enable_endpoint_detection=True,
        rule1_min_trailing_silence=ENDPOINT_SILENCE_SECONDS,
        rule2_min_trailing_silence=ENDPOINT_SILENCE_SECONDS,
        rule3_min_utterance_length=ENDPOINT_MAX_PHRASE_SECONDS,
        decoding_method="modified_beam_search",
        max_active_paths=BEAM_PATHS,
    )


def command_hotwords(model_dir: Path) -> str:
    """``LIVE_COMMANDS`` as sherpa-onnx hotwords for a live voice stream, or "".

    A spelling with a token the model's tokens.txt lacks is left out: sherpa-onnx drops
    every hotword when it can't spell one.
    """
    vocabulary = _vocabulary(model_dir)
    kept = [
        f"{tokens} :{boost:g}"
        for tokens, boost in LIVE_COMMANDS
        if all(token in vocabulary for token in tokens.split())
    ]
    return "/".join(kept)


def word_hotwords(model_dir: Path, words: Sequence[str]) -> str:
    """Words a stream listens for, such as the wake word, as sherpa-onnx hotwords, or "".

    Each word or phrase is spelled as typed in lower case and with a capital first letter,
    in the fewest tokens the model's tokens.txt allows (up to ``LISTEN_FOR_MAX_SPELLINGS``
    of them). Text it can't spell is left out.
    """
    vocabulary = _vocabulary(model_dir)
    if not vocabulary:
        return ""
    spellings: list[str] = []
    for word in list(words)[:LISTEN_FOR_MAX_WORDS]:
        text = " ".join(str(word).split())[:LISTEN_FOR_MAX_CHARS].lower()
        if not text:
            continue
        for variant in dict.fromkeys((text, text[:1].upper() + text[1:])):
            for tokens in _spellings("▁" + variant.replace(" ", "▁"), vocabulary):
                spelled = f"{' '.join(tokens)} :{LISTEN_FOR_BOOST:g}"
                if spelled not in spellings:
                    spellings.append(spelled)
    return "/".join(spellings)


def _vocabulary(model_dir: Path) -> set[str]:
    """The model's tokens (tokens.txt), or none when it can't be read."""
    try:
        lines = (model_dir / MODEL_FILES_TOKENS).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return set()
    return {line.rsplit(" ", 1)[0] for line in lines if " " in line}


def _spellings(text: str, vocabulary: set[str]) -> list[list[str]]:
    """The ways to write ``text`` in the fewest tokens, at most LISTEN_FOR_MAX_SPELLINGS."""
    # best[i]: the fewest tokens that write text[:i], and those spellings.
    best: list[tuple[int, list[list[str]]] | None] = [None] * (len(text) + 1)
    best[0] = (0, [[]])
    for end in range(1, len(text) + 1):
        found: tuple[int, list[list[str]]] | None = None
        for start in range(max(0, end - _MAX_TOKEN_CHARS), end):
            before = best[start]
            token = text[start:end]
            if before is None or token not in vocabulary:
                continue
            count = before[0] + 1
            ways = [[*way, token] for way in before[1]]
            if found is None or count < found[0]:
                found = (count, ways)
            elif count == found[0]:
                found[1].extend(ways)
        if found is not None:
            best[end] = (found[0], found[1][:LISTEN_FOR_MAX_SPELLINGS])
    last = best[-1]
    return last[1] if last is not None and last[0] else []


_ENGINE_LOCKS: dict[int, tuple[Any, threading.Lock]] = {}
_ENGINE_LOCKS_GUARD = threading.Lock()


def engine_lock(engine: Any) -> threading.Lock:
    """The one lock every dictation on ``engine`` shares.

    sherpa-onnx's recognizer isn't documented as safe to decode from two threads, and
    up to 8 dictations can share it. The entry keeps the engine, so an id is never reused
    for another engine while its lock is listed. A model is reloaded only after it sat
    idle, so older entries have no dictation left and can be dropped.
    """
    with _ENGINE_LOCKS_GUARD:
        entry = _ENGINE_LOCKS.get(id(engine))
        if entry is None or entry[0] is not engine:
            if len(_ENGINE_LOCKS) >= 4:
                _ENGINE_LOCKS.clear()
            entry = (engine, threading.Lock())
            _ENGINE_LOCKS[id(engine)] = entry
        return entry[1]


@dataclass
class OfflineRecognizer:
    """One dictation on the offline model: finished phrases and a partial per chunk.

    ``engine`` is a sherpa-onnx ``OnlineRecognizer`` (or a test double with the same
    calls). One engine serves every dictation; ``lock`` keeps two dictations from
    decoding at the same moment.
    """

    engine: Any
    # command_hotwords() for the engine's model: live voice streams listen for them.
    commands: str = ""
    # word_hotwords() for words every stream of this dictation listens for, such as the
    # wake word in RT Computer Use's wake word checks and live voice.
    listen_for: str = ""
    lock: threading.Lock = field(init=False)
    stream: Any = None
    # Set by the first live voice chunk: from then on every stream gets the commands.
    live: bool = False
    finished: bool = False
    phrase_samples: int = 0
    # The last CARRY_OVER_SAMPLES of sound fed, for the stream after a finished phrase.
    recent: Any = None
    # Live voice only. Positions count samples fed to the current stream: its lead-in
    # silence, the second carried over from the phrase before, then new sound.
    stream_samples: int = 0
    phrase_start: int = 0
    # The end of the current phrase's last loud frame, or None before one.
    last_loud: int | None = None
    # Live voice only, in samples heard since the dictation began: how many so far, where
    # the speaker's last sound ended, and where the sound after the last pause
    # (LIVE_FRESH_QUIET_SECONDS) began.
    heard: int = 0
    sound_end: int | None = None
    sound_start: int | None = None
    # Where the current interruption's discarding began (samples heard), or None outside one.
    discard_start: int | None = None
    # The current phrase's words after the last chunk.
    partial: str = ""
    # Where the user paused in the phrase finished last: the offset of each word said after a
    # pause (SPOKEN_PAUSE_SECONDS), with its seconds. None without word timings. Live voice only.
    pauses: list[tuple[int, float]] | None = None
    levels: deque[float] = field(default_factory=lambda: deque(maxlen=LIVE_LEVEL_FRAMES))
    frame_carry: list[float] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.lock = engine_lock(self.engine)
        self.stream = self._new_stream()
        self._silence(LEAD_IN_SAMPLES)
        self.recent = _zeros(0)

    def accept(
        self,
        pcm: bytes,
        *,
        discard_on_endpoint: bool = False,
        live_voice: bool = False,
        answering: bool = False,
    ) -> tuple[list[str], str]:
        """Feeds 16-bit PCM; returns phrases finished by this chunk and the current partial.

        ``answering``: live voice waits on the user's answer, so a short phrase ends after
        ``ANSWER_SILENCE_SECONDS`` of the speaker's quiet.
        """
        if self.finished:
            return [], ""
        samples = _float_samples(pcm)
        finals: list[str] = []
        with self.lock:
            if live_voice and not self.live:
                self.live = True
                if self.commands and not len(self.recent):
                    # Nothing but the lead-in silence was fed: start over with the commands.
                    self.stream = self._new_stream()
                    self.stream_samples = 0
                    self._silence(LEAD_IN_SAMPLES)
            # Nobody was speaking when the takeover or prompt came: nothing to drop. While Rem
            # waits on an answer, words said that soon aren't one, so the wait stays.
            nothing_unfinished = (
                live_voice
                and discard_on_endpoint
                and not answering
                and self.discard_start is None
                and not self.partial
                and self.heard - (self.sound_end or 0) >= LIVE_FRESH_QUIET_SECONDS * SAMPLE_RATE
            )
            if nothing_unfinished:
                discard_on_endpoint = False
            self.stream.accept_waveform(SAMPLE_RATE, samples)
            self.recent = _last(self.recent, samples, CARRY_OVER_SAMPLES)
            self.phrase_samples += len(samples)
            self.stream_samples += len(samples)
            self.heard += len(samples)
            if live_voice:
                self._listen(samples, discard_on_endpoint)
            self._decode()
            text = _text(self.engine.get_result(self.stream))
            model_endpoint = self.engine.is_endpoint(self.stream)
            # An answer is short: it ends after a shorter pause than an instruction.
            pause = (
                ANSWER_SILENCE_SECONDS
                if answering and len(text.split()) <= ANSWER_MAX_WORDS
                else ENDPOINT_SILENCE_SECONDS
            )
            if discard_on_endpoint:
                pause = LIVE_FRESH_QUIET_SECONDS
            # "Mute" or "unmute" said last: live voice acts on it after a short pause.
            if live_voice and _ENDS_WITH_MUTE.search(text):
                pause = MUTE_SILENCE_SECONDS
            elif live_voice and _ENDS_WITH_PAUSE.search(text):
                pause = min(pause, ANSWER_SILENCE_SECONDS)
            ended = model_endpoint or (
                live_voice and self._phrase_over(text, discard_on_endpoint, pause)
            )
            if ended:
                if not model_endpoint and self._speaker_quiet(pause) and not discard_on_endpoint:
                    text = self._words_before_quiet(text)
                self.pauses = self._pauses(text) if live_voice else None
                self.phrase_samples = 0
                if text or discard_on_endpoint:
                    finals.append(text)
                text = ""
                # The next phrase may already have started (CARRY_OVER_SAMPLES). Stop is
                # recognized through an interruption; at the next endpoint, even a silent
                # one, all look-ahead audio is dropped too, except speech begun since.
                carried = self._fresh_sound(answering) if discard_on_endpoint else self.recent
                # A phrase that ended sooner than that second (on "mute") had its last word in
                # it: heard again, "Put the TV on mute" was followed by a "Mute" of its own. The
                # sound since the user's voice stopped is enough.
                if not model_endpoint and not discard_on_endpoint and self._speaker_quiet(pause):
                    carried = carried[max(0, len(carried) - self._quiet_samples()) :]
                self.stream = self._new_stream()
                self.stream_samples = 0
                self._silence(LEAD_IN_SAMPLES)
                if len(carried):
                    self.stream.accept_waveform(SAMPLE_RATE, carried)
                self._phrase_begins()
                self.stream_samples += len(carried)
                self.phrase_samples = len(carried)
                if live_voice:
                    self._listen_again(carried)
            self.partial = text
            if nothing_unfinished and not finals:
                # The endpoint the window waits for after an interruption, at once.
                finals.append("")
        return finals, text

    def _fresh_sound(self, answering: bool) -> Any:
        """The end of ``recent`` that holds speech begun after the interruption being
        discarded and after a pause, so it isn't part of the interrupted phrase."""
        start = self.sound_start
        since = self.discard_start
        if start is None or since is None:
            return _zeros(0)
        if answering:
            since += int(LIVE_ANSWER_AFTER_SECONDS * SAMPLE_RATE)
        if start < since:
            return _zeros(0)
        count = self.heard - start + LIVE_FRESH_LEAD_SAMPLES
        return self.recent[-count:]

    def _phrase_begins(self) -> None:
        """A new phrase starts at the stream's current position."""
        self.phrase_start = self.stream_samples
        self.last_loud = None
        self.discard_start = None
        self.frame_carry = []

    def _listen_again(self, carried: Any) -> None:
        """Marks the loud frames of the second carried into a new phrase's stream.

        That sound is already in the speaker's level, so it only places the new phrase's
        last loud frame: a next instruction that began in it counts as speech.
        """
        if not self.levels:
            return
        values = _as_floats(carried)
        threshold = max(LIVE_SPEECH_FLOOR, _percentile(self.levels) * LIVE_QUIET_RATIO)
        for offset in range(0, len(values), LIVE_FRAME_SAMPLES):
            frame = values[offset : offset + LIVE_FRAME_SAMPLES]
            if _rms(frame) >= threshold:
                self.last_loud = self.phrase_start + offset + len(frame)

    def _listen(self, samples: Any, discarding: bool) -> None:
        """Marks the loud frames of a live voice chunk against the speaker's level."""
        start = self.stream_samples - len(samples) - len(self.frame_carry)
        heard = self.heard - len(samples) - len(self.frame_carry)
        if discarding and self.discard_start is None:
            self.discard_start = self.heard - len(samples)
        values = [*self.frame_carry, *_as_floats(samples)]
        whole = len(values) - len(values) % LIVE_FRAME_SAMPLES
        for offset in range(0, whole, LIVE_FRAME_SAMPLES):
            level = _rms(values[offset : offset + LIVE_FRAME_SAMPLES])
            self.levels.append(level)
            threshold = max(LIVE_SPEECH_FLOOR, _percentile(self.levels) * LIVE_QUIET_RATIO)
            if level >= threshold:
                self.last_loud = start + offset + LIVE_FRAME_SAMPLES
                quiet = heard + offset - (self.sound_end or 0)
                if self.sound_start is None or quiet >= LIVE_FRESH_QUIET_SECONDS * SAMPLE_RATE:
                    self.sound_start = heard + offset
                self.sound_end = heard + offset + LIVE_FRAME_SAMPLES
        self.frame_carry = values[whole:]

    def _quiet_samples(self) -> int:
        return self.stream_samples - max(self.last_loud or 0, self.phrase_start)

    def _new_stream(self) -> Any:
        """A fresh stream; a live voice one listens for the spoken controls."""
        hotwords = "/".join(
            words for words in (self.commands if self.live else "", self.listen_for) if words
        )
        if hotwords:
            return self.engine.create_stream(hotwords)
        return self.engine.create_stream()

    def _speaker_quiet(self, pause: float = ENDPOINT_SILENCE_SECONDS) -> bool:
        return self._quiet_samples() >= pause * SAMPLE_RATE

    def _phrase_over(
        self, text: str, discarding: bool, pause: float = ENDPOINT_SILENCE_SECONDS
    ) -> bool:
        """Whether live voice ends the phrase though the model hears it going on.

        ``pause`` is how long the speaker must be quiet first.
        """
        if discarding:
            waited = 0 if self.discard_start is None else self.heard - self.discard_start
            return self._speaker_quiet(pause) or waited >= LIVE_MAX_DISCARD_SECONDS * SAMPLE_RATE
        if not text:
            return False
        if self.phrase_samples >= LIVE_MAX_PHRASE_SECONDS * SAMPLE_RATE:
            return True
        # Words with no loud frame at all wait for the model's endpoint or the limit:
        # they may be the speaker talking softly.
        return self.last_loud is not None and self._speaker_quiet(pause)

    def _timed_tokens(self) -> list[tuple[str, float]]:
        """The phrase's tokens with when the model heard each, in seconds into the stream."""
        result_all = getattr(self.engine, "get_result_all", None)
        if result_all is None:
            return []
        result = result_all(self.stream)
        tokens = list(getattr(result, "tokens", None) or [])
        times = list(getattr(result, "timestamps", None) or [])
        if len(tokens) != len(times):
            return []
        # Token times count from the start of the stream's current segment.
        offset = float(getattr(result, "start_time", 0.0) or 0.0)
        return [(str(token), offset + time) for token, time in zip(tokens, times, strict=True)]

    def _pauses(self, text: str) -> list[tuple[int, float]] | None:
        """Where the user paused in ``text``: the offset of each word said after a pause, with
        the pause's seconds, or None when the model gave no word timings.

        The model often leaves out the punctuation between "how many rats are in Raticode"
        and "Mute", so the window finds a spoken control in a longer phrase by the pause
        before it (spokenControls.js). Nothing here changes the words.
        """
        # When each word began and when its last token was heard. The model writes a full stop
        # or a comma during the pause after a word, so that is no part of the word's time.
        timed = self._timed_tokens()
        if not timed:
            return None
        spoken: list[tuple[str, float, float]] = []
        for token, time in timed:
            letters = any(character.isalnum() for character in token)
            if token[:1] in (" ", "▁") or not spoken:
                spoken.append((token.strip(" ▁"), time, time))
            else:
                word, start, end = spoken[-1]
                # A space of its own starts the word its next token writes.
                began = start if word else time
                spoken[-1] = (word + token, began, time if letters else end)
        # A space with no word of its own, which the model writes after a full stop.
        spoken = [item for item in spoken if item[0]]
        pauses: list[tuple[int, float]] = []
        at = 0
        for index, (word, start, _) in enumerate(spoken):
            found = text.find(word, at)
            if found < 0:
                # The words after the user's voice were left out, or are written otherwise.
                break
            at = found + len(word)
            seconds = round(start - spoken[index - 1][2], 2) if index else 0.0
            if seconds >= SPOKEN_PAUSE_SECONDS:
                pauses.append((found, seconds))
        return pauses

    def _words_before_quiet(self, text: str) -> str:
        """The phrase's words up to shortly after the speaker's last loud frame."""
        timed = self._timed_tokens()
        if not timed or self.last_loud is None:
            return text
        cutoff = self.last_loud / SAMPLE_RATE + LIVE_TRIM_MARGIN_SECONDS
        kept = [token for token, time in timed if time <= cutoff]
        count = len("".join(kept).split())
        words = text.split()
        # Never return nothing for a phrase that had words: they may be the speaker's.
        if not count or count >= len(words):
            return text
        return " ".join(words[:count])

    def finish(self) -> str:
        """Ends the dictation and returns the words of the last phrase."""
        if self.finished:
            return ""
        self.finished = True
        with self.lock:
            self._silence(TAIL_SAMPLES)
            self.stream.input_finished()
            self._decode()
            return _text(self.engine.get_result(self.stream))

    def _decode(self) -> None:
        while self.engine.is_ready(self.stream):
            self.engine.decode_stream(self.stream)

    def _silence(self, samples: int) -> None:
        self.stream.accept_waveform(SAMPLE_RATE, _zeros(samples))
        self.stream_samples += samples


def _as_floats(samples: Any) -> list[float]:
    tolist = getattr(samples, "tolist", None)
    return list(tolist() if callable(tolist) else samples)


def _rms(frame: Sequence[float]) -> float:
    return math.sqrt(sum(value * value for value in frame) / len(frame)) if frame else 0.0


def _percentile(levels: deque[float]) -> float:
    ordered = sorted(levels)
    return ordered[min(len(ordered) - 1, int(len(ordered) * LIVE_LEVEL_PERCENTILE))]


def _float_samples(pcm: bytes) -> Any:
    """16-bit little-endian PCM as floats in [-1, 1], which sherpa-onnx expects."""
    try:
        import numpy as np
    except ImportError:  # pragma: no cover - numpy ships with Raticode
        count = len(pcm) // 2
        values = memoryview(pcm[: count * 2]).cast("h")
        return [value / 32768.0 for value in values]
    return np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0


def _last(kept: Any, samples: Any, limit: int) -> Any:
    """The newest [limit] samples of [kept] followed by [samples]."""
    try:
        import numpy as np
    except ImportError:  # pragma: no cover - numpy ships with Raticode
        return (list(kept) + list(samples))[-limit:]
    return np.concatenate([np.asarray(kept, dtype=np.float32), samples])[-limit:]


def _zeros(samples: int) -> Any:
    try:
        import numpy as np
    except ImportError:  # pragma: no cover - numpy ships with Raticode
        return [0.0] * samples
    return np.zeros(samples, dtype=np.float32)


def _text(value: Any) -> str:
    # get_result returns a str; older sherpa-onnx versions returned an object with .text.
    text = value if isinstance(value, str) else getattr(value, "text", "")
    return str(text or "").strip()
