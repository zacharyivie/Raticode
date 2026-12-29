from __future__ import annotations

import base64
import io
import wave
from pathlib import Path
from typing import Any

import pytest

from gofer.ui import chat_media, offline_speech
from gofer.ui.chat_media import (
    ChatMediaError,
    locate_chat_attachment,
    resolve_chat_attachment,
    store_chat_attachments,
    transcribe_chat_audio,
)
from tests.helpers.fake_speech import FakeRecognizerEngine


def test_store_chat_attachments_preserves_binary_files_and_confines_paths(tmp_path) -> None:
    payload = store_chat_attachments(
        {
            "threadId": "thread/../one",
            "files": [
                {
                    "name": "../screen.png",
                    "type": "image/png",
                    "data": base64.b64encode(b"\x89PNG\x00binary").decode(),
                }
            ],
        },
        tmp_path,
    )
    attachment = payload["attachments"][0]
    path = resolve_chat_attachment(
        attachment,
        data_dir=tmp_path,
        thread_id="thread/../one",
    )

    assert path.read_bytes() == b"\x89PNG\x00binary"
    assert path.is_relative_to(tmp_path / "chat-attachments")
    assert attachment["name"] == "screen.png"
    assert attachment["type"] == "image/png"


def test_transcribe_chat_audio_runs_local_recognizer(monkeypatch, tmp_path) -> None:
    wav = _wav_bytes(b"\x01\x00" * 1600)
    captured: dict[str, object] = {}

    def fake_local(audio, data_dir):
        captured.update(audio=audio, data_dir=data_dir)
        return "build the workflow"

    monkeypatch.setattr(chat_media, "_transcribe_wav_locally", fake_local)
    result = transcribe_chat_audio(
        {"data": base64.b64encode(wav).decode()},
        data_dir=tmp_path,
    )

    assert result == {"text": "build the workflow"}
    assert captured == {"audio": wav, "data_dir": tmp_path}


def test_transcribe_chat_audio_points_silent_input_to_device_settings(
    monkeypatch,
    tmp_path,
) -> None:
    monkeypatch.setattr(chat_media, "_transcribe_wav_locally", lambda _audio, _data_dir: "")

    with pytest.raises(ChatMediaError, match="Settings > Devices"):
        transcribe_chat_audio(
            {"data": base64.b64encode(_wav_bytes(b"\x00\x00" * 1600)).decode()},
            data_dir=tmp_path,
        )


def test_streaming_transcription_returns_partial_and_final_text(monkeypatch, tmp_path) -> None:
    engine = FakeRecognizerEngine(
        script=[("Build the", False), ("Build the workflow", True)], final="Now."
    )
    chat_media._transcription_sessions.clear()
    monkeypatch.setattr(chat_media, "_load_offline_model", lambda _data_dir: engine)
    session_id = chat_media.start_chat_transcription(data_dir=tmp_path, engine="offline")[
        "sessionId"
    ]
    chunk = {
        "data": base64.b64encode(b"\x01\x00\x02\x00").decode(),
        "sessionId": session_id,
    }

    # A partial, then a phrase the model finished after a long pause, then the end.
    assert chat_media.stream_chat_transcription(chunk) == {"text": "Build the"}
    assert chat_media.stream_chat_transcription(chunk) == {"text": "Build the workflow"}
    assert chat_media.finish_chat_transcription({"sessionId": session_id}) == {
        "text": "Build the workflow Now."
    }
    assert session_id not in chat_media._transcription_sessions
    # Half a second of silence before the first audio and before the next phrase, whose
    # stream hears the last second again, and 1.5 s at the end, so the model doesn't drop
    # first or last words.
    assert engine.calls == [
        "create_stream",
        "silence:8000",
        "audio:2",
        "audio:2",
        "create_stream",
        "silence:8000",
        "carry:4",
        "silence:24000",
        "input_finished",
    ]
    # 16-bit PCM arrives as floats in [-1, 1].
    assert engine.fake.streams[0].samples[1] == [1 / 32768, 2 / 32768]


def test_live_voice_returns_each_finished_phrase_once(monkeypatch, tmp_path) -> None:
    engine = FakeRecognizerEngine(
        script=[("Open", False), ("Open Mail", True), ("No", False), ("No, Calendar", True)]
    )
    monkeypatch.setattr(chat_media, "_load_offline_model", lambda _data_dir: engine)
    started = chat_media.start_chat_transcription(data_dir=tmp_path, engine="offline")
    chunk = {
        "data": base64.b64encode(b"\x05\x00" * 4000).decode(),
        "sessionId": started["sessionId"],
        "liveVoice": True,
    }
    try:
        assert [chat_media.stream_chat_transcription(chunk) for _ in range(4)] == [
            {"text": "Open", "phrase": ""},
            {"text": "", "phrase": "Open Mail"},
            {"text": "No", "phrase": ""},
            {"text": "", "phrase": "No, Calendar"},
        ]
    finally:
        chat_media.cancel_chat_transcription(started)


def test_live_voice_keeps_the_start_of_a_phrase_said_as_the_last_one_ended(
    monkeypatch, tmp_path
) -> None:
    """The model ends a phrase once it has decoded 2.4 s of silence, with up to half a
    second more still in its look-ahead: the next phrase's first sound when someone speaks
    again right away. The next phrase's stream hears it, after its lead-in silence."""
    engine = FakeRecognizerEngine(
        script=[
            ("Open Mail", False),
            ("Open Mail", False),
            ("Open Mail", True),
            ("And Calendar", False),
        ]
    )
    monkeypatch.setattr(chat_media, "_load_offline_model", lambda _data_dir: engine)
    started = chat_media.start_chat_transcription(data_dir=tmp_path, engine="offline")

    def chunk(sample: bytes) -> dict[str, Any]:
        return {
            "data": base64.b64encode(sample * 4000).decode(),
            "sessionId": started["sessionId"],
            "liveVoice": True,
        }

    try:
        assert chat_media.stream_chat_transcription(chunk(b"\x00\x20")) == {
            "text": "Open Mail",
            "phrase": "",
        }
        assert chat_media.stream_chat_transcription(chunk(b"\x01\x00"))["phrase"] == ""
        # The phrase ends in the chunk where the next one starts ("And …").
        assert chat_media.stream_chat_transcription(chunk(b"\x00\x10")) == {
            "text": "",
            "phrase": "Open Mail",
        }
        following = engine.fake.streams[-1]
        assert len(engine.fake.streams) == 2
        lead_in, carried = following.samples
        assert lead_in == [0.0] * offline_speech.LEAD_IN_SAMPLES
        # The last second heard, ending with the next phrase's first sound.
        assert len(carried) == 12_000
        assert carried[-4000:] == [0x1000 / 32768] * 4000
        assert chat_media.stream_chat_transcription(chunk(b"\x00\x10"))["text"] == "And Calendar"
    finally:
        chat_media.cancel_chat_transcription(started)


def test_live_voice_discards_buffered_audio_at_a_silent_endpoint(monkeypatch, tmp_path) -> None:
    engine = FakeRecognizerEngine(script=[("", False), ("", True), ("Open Calendar", True)])
    monkeypatch.setattr(chat_media, "_load_offline_model", lambda _data_dir: engine)
    started = chat_media.start_chat_transcription(data_dir=tmp_path, engine="offline")
    chunk = {
        "data": base64.b64encode(b"\x05\x00" * 4000).decode(),
        "sessionId": started["sessionId"],
        "liveVoice": True,
    }
    try:
        blocked = {**chunk, "discardPhrase": True}
        assert chat_media.stream_chat_transcription(blocked) == {"text": "", "phrase": ""}
        assert chat_media.stream_chat_transcription(blocked) == {
            "text": "",
            "phrase": "",
            "endpoint": True,
        }
        assert len(engine.fake.streams) == 2
        assert chat_media.stream_chat_transcription(chunk)["phrase"] == "Open Calendar"
    finally:
        chat_media.cancel_chat_transcription(started)


def test_the_offline_model_only_revises_its_partial_never_finished_phrases(
    monkeypatch, tmp_path
) -> None:
    """The voice tidy only rewrites what follows text it already kept, so finished
    phrases must stay as they were while the partial changes."""
    engine = FakeRecognizerEngine(
        script=[("So", False), ("So we", False), ("So we ship it", True), ("Then", False)],
        final="Then test it",
    )
    chat_media._transcription_sessions.clear()
    monkeypatch.setattr(chat_media, "_load_offline_model", lambda _data_dir: engine)
    session_id = chat_media.start_chat_transcription(data_dir=tmp_path, engine="offline")[
        "sessionId"
    ]
    chunk = {"data": base64.b64encode(b"\x05\x00" * 4000).decode(), "sessionId": session_id}
    shown = [chat_media.stream_chat_transcription(chunk)["text"] for _ in range(4)]
    assert shown == ["So", "So we", "So we ship it", "So we ship it Then"]
    assert all(later.startswith(earlier) for earlier, later in zip(shown, shown[1:], strict=False))
    final = chat_media.finish_chat_transcription({"sessionId": session_id})["text"]
    assert final == "So we ship it Then test it"


def test_local_offline_recognizer_accepts_pcm_wav(monkeypatch, tmp_path) -> None:
    engine = FakeRecognizerEngine(script=[("Local", False)], final="Local words.")
    monkeypatch.setattr(chat_media, "_load_offline_model", lambda _data_dir: engine)

    result = chat_media._transcribe_wav_locally(_wav_bytes(b"\x01\x00" * 1600), tmp_path)

    assert result == "Local words."


def test_local_offline_recognizer_rejects_compressed_audio(tmp_path) -> None:
    with pytest.raises(ChatMediaError, match="valid WAV"):
        chat_media._transcribe_wav_locally(b"webm audio", tmp_path)


def test_the_offline_model_is_nemotron_3_5_streaming_from_a_pinned_archive() -> None:
    assert chat_media.OFFLINE_MODEL_NAME == (
        "nemotron-3.5-asr-streaming-0.6b-560ms-int8-2026-06-11"
    )
    assert chat_media.OFFLINE_MODEL_URL == (
        "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
        "sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-560ms-int8-2026-06-11.tar.bz2"
    )
    assert (
        chat_media.OFFLINE_MODEL_DOWNLOAD_BYTES
        < chat_media.OFFLINE_MODEL_DOWNLOAD_MAX_BYTES
        < 2 * chat_media.OFFLINE_MODEL_DOWNLOAD_BYTES
    )
    assert round(chat_media.OFFLINE_MODEL_DOWNLOAD_BYTES / 1e6) == (
        chat_media.OFFLINE_MODEL_DOWNLOAD_MB
    )
    assert set(chat_media.OFFLINE_MODEL_FILES) == {
        "encoder.int8.onnx",
        "decoder.int8.onnx",
        "joiner.int8.onnx",
        "tokens.txt",
    }
    # OpenMDW-1.1 asks that copies keep the license and the notices of origin.
    notice = chat_media.OFFLINE_MODEL_NOTICE
    assert "OpenMDW License Agreement, version 1.1" in notice
    assert "https://openmdw.ai/license/1-1/" in notice
    assert "NVIDIA" in notice and "sherpa-onnx" in notice
    assert "NVIDIA Open Model License" not in notice
    # The English-only model local dev builds used is cleaned up like Vosk's.
    assert "nemotron-speech-streaming-en-0.6b-560ms-int8-2026-04-25" in (
        chat_media.LEGACY_MODEL_NAMES
    )


def test_model_download_limit_error_reports_configured_size() -> None:
    source = io.BytesIO(b"0" * (1024 * 1024 + 1))
    target = io.BytesIO()

    with pytest.raises(ChatMediaError, match="exceeded 1 MiB"):
        chat_media._copy_limited(source, target, 1024 * 1024)


def _wav_bytes(pcm: bytes) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(16_000)
        target.writeframes(pcm)
    return output.getvalue()


def test_offline_model_canonicalizes_data_root_alias(monkeypatch, tmp_path):
    real = tmp_path / "private" / "var"
    real.mkdir(parents=True)
    alias = tmp_path / "var"
    alias.symlink_to(real, target_is_directory=True)
    paths: list[Path] = []
    monkeypatch.setattr(chat_media, "_offline_engine", None)
    monkeypatch.setattr(chat_media, "_offline_engine_path", None)
    monkeypatch.setattr(chat_media, "_require_offline_model", paths.append)
    monkeypatch.setattr(chat_media.offline_speech, "import_sherpa_onnx", lambda: "sherpa")
    monkeypatch.setattr(
        chat_media.offline_speech, "new_engine", lambda path, sherpa: (path, sherpa)
    )
    expected = real / "speech-models" / chat_media.OFFLINE_MODEL_NAME
    assert chat_media._load_offline_model(alias) == (expected, "sherpa")
    assert paths == [expected]
    # Loaded once and shared by later dictations.
    assert chat_media._load_offline_model(alias) == (expected, "sherpa")
    assert paths == [expected]


def test_fork_copies_attachments_independently(tmp_path) -> None:
    import shutil

    from gofer.ui.chat_media import copy_chat_attachments, resolve_chat_attachment

    attachments = store_chat_attachments(
        {
            "threadId": "original",
            "files": [
                {
                    "name": "evidence.txt",
                    "type": "text/plain",
                    "data": base64.b64encode(b"original evidence").decode(),
                }
            ],
        },
        tmp_path,
    )["attachments"]
    copy_chat_attachments(
        {"sourceThreadId": "original", "threadId": "fork", "attachments": attachments}, tmp_path
    )
    shutil.rmtree(tmp_path / "chat-attachments" / "original")
    copied = resolve_chat_attachment(attachments[0], data_dir=tmp_path, thread_id="fork")
    assert copied.read_bytes() == b"original evidence"


def test_fork_attachment_copy_rejects_traversal_and_missing_sources(tmp_path) -> None:
    from gofer.ui.chat_media import copy_chat_attachments

    for source, target, name in [
        ("../outside", "fork", "a" * 32 + "-test"),
        ("original", "../outside", "a" * 32 + "-test"),
        ("original", "fork", "../../secret"),
        ("original", "fork", "a" * 32 + "-missing"),
    ]:
        with pytest.raises(ChatMediaError):
            copy_chat_attachments(
                {
                    "sourceThreadId": source,
                    "threadId": target,
                    "attachments": [{"storageName": name}],
                },
                tmp_path,
            )


def test_locate_chat_attachment_finds_uploads_and_refuses_anything_else(tmp_path) -> None:
    note = {"name": "notes.txt", "type": "text/plain", "data": base64.b64encode(b"hi").decode()}
    stored = store_chat_attachments({"threadId": "thread-one", "files": [note]}, tmp_path)
    name = stored["attachments"][0]["storageName"]
    expected = (tmp_path / "chat-attachments" / "thread-one" / name).resolve()
    # With or without the thread that uploaded it (a forked thread may not know it).
    assert locate_chat_attachment(name, data_dir=tmp_path, thread_id="thread-one") == expected
    assert locate_chat_attachment(name, data_dir=tmp_path) == expected
    assert locate_chat_attachment(name, data_dir=tmp_path, thread_id="other") == expected
    for bad in ("", "notes.txt", "../" + name, name + "/x", "0" * 32 + "-a\\b"):
        with pytest.raises(ChatMediaError, match="invalid"):
            locate_chat_attachment(bad, data_dir=tmp_path)
    missing = "f" * 32 + "-gone.png"
    with pytest.raises(ChatMediaError, match="no longer available"):
        locate_chat_attachment(missing, data_dir=tmp_path)
    # A link planted under an upload's name is not followed.
    outside = tmp_path / "secret.txt"
    outside.write_text("secret")
    linked = "e" * 32 + "-secret.txt"
    (tmp_path / "chat-attachments" / "thread-one" / linked).symlink_to(outside)
    with pytest.raises(ChatMediaError, match="no longer available"):
        locate_chat_attachment(linked, data_dir=tmp_path)


# The offline model's download: certificates and errors the user can act on.


def no_system_cas(monkeypatch, tmp_path) -> None:
    missing = str(tmp_path / "Python.framework" / "etc" / "openssl")
    monkeypatch.setattr(
        chat_media.ssl,
        "get_default_verify_paths",
        lambda: chat_media.ssl.DefaultVerifyPaths(
            None, None, "SSL_CERT_FILE", f"{missing}/cert.pem", "SSL_CERT_DIR", f"{missing}/certs"
        ),
    )


def test_a_frozen_backend_without_system_certificates_uses_the_bundled_ones(
    monkeypatch, tmp_path
) -> None:
    import certifi

    loaded: list[str] = []
    real = chat_media.ssl.SSLContext.load_verify_locations

    def load(self, cafile=None, *args, **kwargs):
        loaded.append(cafile)
        return real(self, cafile, *args, **kwargs)

    monkeypatch.setattr(chat_media.ssl.SSLContext, "load_verify_locations", load)
    no_system_cas(monkeypatch, tmp_path)
    made, source = chat_media._download_tls_context()
    assert loaded == [certifi.where()]
    assert made.verify_mode == chat_media.ssl.CERT_REQUIRED and made.check_hostname
    assert made.cert_store_stats()["x509_ca"] > 0
    assert source.startswith("bundled certifi")


def test_system_certificates_are_kept_when_present(monkeypatch, tmp_path) -> None:
    bundle = tmp_path / "cert.pem"
    bundle.write_text("")
    monkeypatch.setattr(
        chat_media.ssl,
        "get_default_verify_paths",
        lambda: chat_media.ssl.DefaultVerifyPaths(str(bundle), None, "", "", "", ""),
    )
    _context, source = chat_media._download_tls_context()
    assert source == f"system ({bundle})"


def test_the_download_passes_its_context_and_names_a_certificate_failure(
    monkeypatch, tmp_path, caplog
) -> None:
    seen: dict[str, object] = {}

    def refuse(request, **kwargs):
        seen.update(kwargs)
        raise chat_media.URLError(
            chat_media.ssl.SSLCertVerificationError(1, "certificate verify failed")
        )

    no_system_cas(monkeypatch, tmp_path)
    monkeypatch.setattr(chat_media, "OFFLINE_MODEL_FREE_BYTES", 0)
    monkeypatch.setattr(chat_media, "urlopen", refuse)
    with pytest.raises(ChatMediaError) as raised:
        chat_media._ensure_offline_model(tmp_path / "models" / chat_media.OFFLINE_MODEL_NAME)
    assert isinstance(seen["context"], chat_media.ssl.SSLContext)
    assert "security certificate couldn't be verified" in str(raised.value)
    assert "certificates: bundled certifi" in caplog.text
    assert "SSLCertVerificationError" in caplog.text


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (chat_media.URLError(TimeoutError("timed out")), "the connection timed out"),
        (TimeoutError("timed out"), "the connection timed out"),
        (
            chat_media.HTTPError(chat_media.OFFLINE_MODEL_URL, 503, "busy", {}, None),  # type: ignore[arg-type]
            "the server answered HTTP 503",
        ),
        (chat_media.URLError(OSError(8, "nodename nor servname")), "Check the connection"),
        (OSError(28, "No space left on device"), "couldn't be saved: No space left on device"),
        (RuntimeError("boom"), "could not be installed. Check the connection"),
    ],
)
def test_download_failures_say_what_happened(error, expected) -> None:
    assert expected in chat_media._download_failure_message(error)


# A quarter second of 16-bit PCM: the speaker close to the microphone, and talk from
# across the room (about 28 dB quieter) that the model still turns into words.
_SPEAKER = (8000).to_bytes(2, "little", signed=True) * 4000
_BACKGROUND = (300).to_bytes(2, "little", signed=True) * 4000


class _TimedEngine(FakeRecognizerEngine):
    """The fake recognizer with sherpa-onnx's word timings (seconds into the stream)."""

    def __init__(self, script: list[tuple[str, bool]], times: dict[str, float]) -> None:
        super().__init__(script)
        self.times = times

    def get_result_all(self, stream: Any) -> Any:
        from types import SimpleNamespace

        words = self.get_result(stream).split()
        return SimpleNamespace(
            tokens=[f" {word}" for word in words],
            timestamps=[self.times[word] for word in words],
            start_time=0.0,
        )


def _live_chunks(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    engine: FakeRecognizerEngine,
    audio: list[bytes],
    *,
    discard: bool = False,
    answering: bool = False,
) -> list[dict[str, Any]]:
    monkeypatch.setattr(chat_media, "_load_offline_model", lambda _data_dir: engine)
    started = chat_media.start_chat_transcription(data_dir=tmp_path, engine="offline")
    try:
        return [
            chat_media.stream_chat_transcription(
                {
                    "data": base64.b64encode(pcm).decode(),
                    "sessionId": started["sessionId"],
                    "liveVoice": True,
                    **({"discardPhrase": True} if discard else {}),
                    **({"answering": True} if answering else {}),
                }
            )
            for pcm in audio
        ]
    finally:
        chat_media.cancel_chat_transcription(started)


def test_live_voice_sends_a_command_when_the_speaker_stops_though_the_tv_talks_on(
    monkeypatch, tmp_path
) -> None:
    """Background talk kept the model finding words, so its endpoint never came and the
    command waited for minutes. The phrase now ends 2.4 s after the speaker's voice, and
    the words the model heard from the TV after that are left out."""
    tv = "the weather tonight will be cloudy with rain later and wind from the west".split()
    script = [("Open", False), ("Open Mail", False), ("Open Mail", False), ("Open Mail", False)]
    script += [("Open Mail " + " ".join(tv[: index + 1]), False) for index in range(len(tv))]
    times = {"Open": 0.7, "Mail": 1.1} | {word: 2.3 + index * 0.25 for index, word in enumerate(tv)}
    engine = _TimedEngine(script, times)

    results = _live_chunks(monkeypatch, tmp_path, engine, [_SPEAKER] * 4 + [_BACKGROUND] * 10)

    # 2.4 s after the last loud quarter second, not a moment sooner.
    assert [result["phrase"] for result in results[:13]] == [""] * 13
    assert (results[13]["text"], results[13]["phrase"]) == ("", "Open Mail")


def test_the_next_command_over_the_tv_ends_on_time_after_the_carried_second(
    monkeypatch, tmp_path
) -> None:
    """The stream after a finished phrase hears the last second again. Quiet and word
    times count from that new stream, so the next command also goes out 2.4 s after the
    speaker's voice, without the TV's words."""
    first = [("Open", False), ("Open Mail", False), ("Open Mail", False), ("Open Mail", False)]
    first += [(f"Open Mail weather {'x ' * index}".strip(), False) for index in range(10)]
    tv = "news eleven sports traffic more after this break folks stay".split()
    second = [("Show", False), ("Show Calendar", False), ("Show Calendar", False)]
    second += [("Show Calendar", False)]
    second += [("Show Calendar " + " ".join(tv[: index + 1]), False) for index in range(10)]
    times = {"Open": 0.7, "Mail": 1.1, "weather": 2.3, "x": 2.6, "Show": 1.8, "Calendar": 2.2}
    times |= {word: 3.3 + index * 0.25 for index, word in enumerate(tv)}
    engine = _TimedEngine(first + second, times)

    audio = [_SPEAKER] * 4 + [_BACKGROUND] * 10 + [_SPEAKER] * 4 + [_BACKGROUND] * 10
    results = _live_chunks(monkeypatch, tmp_path, engine, audio)

    assert results[13]["phrase"] == "Open Mail"
    # The new stream: lead-in, the carried second (heard again, no new words), then sound.
    assert engine.calls[engine.calls.index("create_stream", 1) :][:3] == [
        "create_stream",
        "silence:8000",
        "carry:16000",
    ]
    assert [result["phrase"] for result in results[14:27]] == [""] * 13
    assert (results[27]["text"], results[27]["phrase"]) == ("", "Show Calendar")


def test_live_voice_never_holds_a_phrase_past_its_limit(monkeypatch, tmp_path) -> None:
    """With sound that never quiets, such as a loud TV, the phrase still goes out."""
    script = [(" ".join(["word"] * (index + 1)), False) for index in range(70)]
    engine = FakeRecognizerEngine(script)

    results = _live_chunks(monkeypatch, tmp_path, engine, [_SPEAKER] * 70)

    finished = [index for index, result in enumerate(results) if result["phrase"]]
    # 15 s of a phrase is 60 quarter seconds.
    assert finished[0] == 59
    assert results[59]["phrase"] == " ".join(["word"] * 60)


def test_live_voice_listens_again_after_an_interruption_despite_background_sound(
    monkeypatch, tmp_path
) -> None:
    """After a takeover, live voice drops speech until a pause. Sound that never paused
    used to keep every later word dropped."""
    engine = FakeRecognizerEngine([("the show goes on", False)] * 40)

    results = _live_chunks(monkeypatch, tmp_path, engine, [_SPEAKER] * 40, discard=True)

    ended = [index for index, result in enumerate(results) if result.get("endpoint")]
    # 8 s of waiting is 32 quarter seconds.
    assert ended[0] == 31


# A quiet room, below the level live voice counts as anyone's voice.
_QUIET = (50).to_bytes(2, "little", signed=True) * 4000


def _interrupted_chunks(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    engine: FakeRecognizerEngine,
    audio: list[bytes],
    *,
    interrupted_at: int,
    answering: bool = False,
) -> tuple[list[str], int | None]:
    """What the window keeps when a takeover or prompt comes before chunk ``interrupted_at``:
    it drops words until the first endpoint after it. Returns the words kept per chunk and
    the chunk that endpoint came with."""
    monkeypatch.setattr(chat_media, "_load_offline_model", lambda _data_dir: engine)
    started = chat_media.start_chat_transcription(data_dir=tmp_path, engine="offline")
    kept: list[str] = []
    ended: int | None = None
    try:
        for index, pcm in enumerate(audio):
            waiting = index >= interrupted_at and ended is None
            result = chat_media.stream_chat_transcription(
                {
                    "data": base64.b64encode(pcm).decode(),
                    "sessionId": started["sessionId"],
                    "liveVoice": True,
                    "discardPhrase": waiting,
                    **({"answering": True} if answering else {}),
                }
            )
            kept.append("" if waiting else str(result["phrase"] or result["text"]))
            if waiting and result.get("endpoint"):
                ended = index
    finally:
        chat_media.cancel_chat_transcription(started)
    return kept, ended


def test_words_said_right_after_a_resume_are_kept_when_nobody_was_speaking(
    monkeypatch, tmp_path
) -> None:
    """After every resume or answer, live voice dropped words until a 2.4 s pause, though
    nobody had been speaking when it came: a sentence begun then was lost whole."""
    engine = FakeRecognizerEngine([("", False)] * 7 + [("Move", False), ("Move Firefox", False)])
    audio = [_QUIET] * 7 + [_SPEAKER] * 2

    kept, ended = _interrupted_chunks(monkeypatch, tmp_path, engine, audio, interrupted_at=6)

    assert ended == 6
    assert kept[7:] == ["Move", "Move Firefox"]
    # The same stream goes on: nothing the model still had in its look-ahead is dropped.
    assert len(engine.fake.streams) == 1


def test_a_question_still_waits_before_it_takes_words_as_its_answer(monkeypatch, tmp_path) -> None:
    """A "yes" said just as a question appears was meant for something else."""
    engine = FakeRecognizerEngine([("", False)] * 7 + [("Yes", False)] * 9)
    audio = [_QUIET] * 7 + [_SPEAKER] + [_QUIET] * 8

    kept, ended = _interrupted_chunks(
        monkeypatch, tmp_path, engine, audio, interrupted_at=7, answering=True
    )

    # The "yes" is over 1.2 s after the voice: five quiet chunks.
    assert ended == 12
    assert kept[7:13] == [""] * 6


@pytest.mark.parametrize(("quiet_chunks", "kept_sound"), [(4, False), (5, True)])
def test_speech_begun_after_the_interrupted_phrase_keeps_its_first_sound(
    monkeypatch, tmp_path, quiet_chunks: int, kept_sound: bool
) -> None:
    """The wait after an interruption ended with an empty stream, so speech that began just
    then lost its first sound. The new stream hears it again, from just before it began.
    Sound after less than 1.2 s of quiet still belongs to the interrupted phrase."""
    # Only the model's own endpoint ends the wait here, in the chunk where speech starts.
    monkeypatch.setattr(offline_speech.OfflineRecognizer, "_phrase_over", lambda *_args: False)
    script = [("Delete", False)] * 2 + [("", False)] * quiet_chunks
    engine = FakeRecognizerEngine([*script, ("", True), ("Open Mail", False)])
    audio = [_SPEAKER] * 2 + [_QUIET] * quiet_chunks + [_SPEAKER] * 2

    kept, ended = _interrupted_chunks(monkeypatch, tmp_path, engine, audio, interrupted_at=1)

    assert ended == quiet_chunks + 2
    lead_in, *carried, following = engine.fake.streams[-1].samples
    assert not any(lead_in)
    assert following == [8000 / 32768] * 4000
    if kept_sound:
        # Its 100 ms loudness frame may begin just before it.
        early = len(carried[0]) - 4000 - offline_speech.LIVE_FRESH_LEAD_SAMPLES
        assert 0 <= early < offline_speech.LIVE_FRAME_SAMPLES
        assert carried[0][-4000:] == following
        assert max(carried[0][:-4000]) < 0.01
        assert len(carried) == 1
    else:
        assert carried == []


def test_the_wait_after_an_interruption_ends_after_a_breath_not_a_full_pause(
    monkeypatch, tmp_path
) -> None:
    """Someone who finished the interrupted sentence and went on two seconds later was
    still inside the 2.4 s wait, which then dropped the new sentence too."""
    script = [("Delete that", False)] * 9 + [("Open", False), ("Open Mail", False)]
    engine = FakeRecognizerEngine(script)
    audio = [_SPEAKER] * 2 + [_QUIET] * 7 + [_SPEAKER] * 2

    kept, ended = _interrupted_chunks(monkeypatch, tmp_path, engine, audio, interrupted_at=1)

    assert ended == 6
    assert kept[-2:] == ["Open", "Open Mail"]


def test_soft_words_alone_still_wait_for_the_models_own_pause(monkeypatch, tmp_path) -> None:
    """Words with no loud sound at all may be the speaker talking softly: they aren't cut
    short or dropped by the loudness rule."""
    script = [("turn", False), ("turn it", False), ("turn it down", False)]
    script += [("turn it down", False)] * 12 + [("turn it down", True)]
    engine = _TimedEngine(script, {"turn": 0.6, "it": 0.8, "down": 1.0})

    results = _live_chunks(monkeypatch, tmp_path, engine, [_BACKGROUND] * 16)

    assert [result["phrase"] for result in results] == [""] * 15 + ["turn it down"]


def _said(words: list[tuple[str, float]], silence: int = 12) -> tuple[_TimedEngine, list[bytes]]:
    """A phrase said word by word, each word with when the model heard it, then silence."""
    text = [" ".join(word for word, _ in words[: index + 1]) for index in range(len(words))]
    script = [(line, False) for line in text] + [(text[-1], False)] * silence
    return _TimedEngine(script, dict(words)), [_SPEAKER] * len(words) + [_BACKGROUND] * silence


def test_a_finished_phrase_says_where_the_user_paused(monkeypatch, tmp_path) -> None:
    """The model leaves out the punctuation of "Finish the picture. Mute.", so live voice
    couldn't tell the mute from the request. The pause before it is in the word timings."""
    engine, audio = _said([("finish", 0.7), ("the", 0.9), ("picture", 1.1), ("mute", 1.9)])

    results = _live_chunks(monkeypatch, tmp_path, engine, audio)

    finished = next(result for result in results if result["phrase"])
    assert finished["phrase"] == "finish the picture mute"
    assert finished["pauses"] == [(len("finish the picture "), 0.8)]


def test_a_comma_written_during_the_pause_does_not_hide_it(monkeypatch, tmp_path) -> None:
    """The model times the comma of "the page, pause" late in the pause, next to "pause"."""
    engine, audio = _said([("the", 0.7), ("page,", 0.9), ("pause", 1.7)])
    timed = engine.get_result_all

    def with_comma(stream: Any) -> Any:
        result = timed(stream)
        if " page," in result.tokens:
            at = result.tokens.index(" page,")
            result.tokens[at : at + 1] = [" page", ","]
            result.timestamps.insert(at + 1, 1.6)
        return result

    monkeypatch.setattr(engine, "get_result_all", with_comma, raising=False)
    results = _live_chunks(monkeypatch, tmp_path, engine, audio)
    finished = next(result for result in results if result["phrase"])
    assert finished == {
        "text": "",
        "phrase": "the page, pause",
        "pauses": [(len("the page, "), 0.8)],
    }


def test_pauses_are_found_after_the_models_spare_spaces(tmp_path) -> None:
    """After a full stop the model writes a space of its own, then the next word's."""
    from types import SimpleNamespace

    timed = [(" Go", 0.6), (".", 1.2), (" ", 1.2), (" ", 1.4), ("O", 1.4), ("pen", 1.5)]
    timed += [(" it", 1.7), (" mu", 2.6), ("te", 2.7)]
    engine = FakeRecognizerEngine()
    result = SimpleNamespace(
        tokens=[token for token, _ in timed], timestamps=[time for _, time in timed], start_time=0.0
    )
    engine.get_result_all = lambda _stream: result  # type: ignore[attr-defined]
    recognizer = offline_speech.OfflineRecognizer(engine)

    text = "Go.  Open it mute"
    assert recognizer._pauses(text) == [(text.index("Open"), 0.8), (text.index("mute"), 0.9)]


def test_a_phrase_ended_by_mute_is_not_heard_again(monkeypatch, tmp_path) -> None:
    """The next phrase's stream hears the last second again. A phrase that ends 0.6 s after
    "mute" had the word in that second: "Put the TV on mute" was followed by a "Mute" of its
    own, which muted live voice. Only the quiet since the word is carried over now."""
    engine, audio = _said([("TV", 0.7), ("on", 0.9), ("mute", 1.1)])

    results = _live_chunks(monkeypatch, tmp_path, engine, audio)

    assert next(result for result in results if result["phrase"])["phrase"] == "TV on mute"
    lead_in, carried, *_ = engine.fake.streams[-1].samples
    assert not any(lead_in)
    # Three quiet quarter seconds passed; nothing as loud as the user is in what's carried.
    assert 10_000 < len(carried) <= 3 * 4000
    assert max(carried) < 0.02


def test_words_said_in_one_go_have_no_pauses(monkeypatch, tmp_path) -> None:
    engine, audio = _said([("find", 0.7), ("the", 0.9), ("mute", 1.2), ("button", 1.5)])
    results = _live_chunks(monkeypatch, tmp_path, engine, audio)
    finished = next(result for result in results if result["phrase"])
    assert finished == {"text": "", "phrase": "find the mute button", "pauses": []}

    # A recognizer without word timings says nothing about pauses.
    plain = FakeRecognizerEngine([("open Mail", False)] * 12)
    results = _live_chunks(monkeypatch, tmp_path, plain, [_SPEAKER] * 2 + [_BACKGROUND] * 10)
    assert next(result for result in results if result["phrase"]) == {
        "text": "",
        "phrase": "open Mail",
    }


def test_a_phrase_that_ends_on_pause_ends_sooner(monkeypatch, tmp_path) -> None:
    """Rem's input is held from the first "pause" heard, but the bar showed Rem paused only
    after the full 2.4 s. It now takes as long as an answer; "pause the video" still waits."""
    waited = {}
    for last in ("pause", "paused"):
        engine, audio = _said([("then", 0.7), (last, 1.0)])
        results = _live_chunks(monkeypatch, tmp_path, engine, audio)
        waited[last] = next(i for i, result in enumerate(results) if result["phrase"]) - 1
    # In quarter seconds after the last loud one.
    assert waited == {"pause": 5, "paused": 10}


def _model_tokens(tmp_path: Path, tokens: list[str]) -> None:
    """A tokens.txt for the offline model in tmp_path's data folder."""
    folder = chat_media._offline_model_dir(tmp_path)
    folder.mkdir(parents=True, exist_ok=True)
    lines = [f"{token} {index}" for index, token in enumerate(tokens)]
    (folder / offline_speech.MODEL_FILES_TOKENS).write_text("\n".join(lines) + "\n", "utf-8")


def test_only_the_spellings_the_model_has_become_hotwords(tmp_path) -> None:
    """sherpa-onnx drops every hotword when it can't spell one, so a spelling with a
    token the model lacks is left out rather than taking the others with it."""
    tokens = ["<unk>", "▁", "▁Y", "es", "▁No", "▁St", "op", "S", "to", "p", "<blk>"]
    _model_tokens(tmp_path, tokens)

    hotwords = offline_speech.command_hotwords(chat_media._offline_model_dir(tmp_path))

    assert hotwords.split("/") == ["▁Y es :3", "▁No :4", "▁St op :2", "▁ S to p :2"]
    assert offline_speech.command_hotwords(tmp_path / "missing") == ""


def test_live_voice_listens_for_its_spoken_controls_but_dictation_does_not(
    monkeypatch, tmp_path
) -> None:
    """Said alone, "No" or "Stop" often came out of the model as nothing. Every live voice
    stream, also the one after a finished phrase, has the controls as hotwords; a
    dictation's stream has none."""
    _model_tokens(tmp_path, ["<unk>", "▁", "▁Y", "es", "▁No", "▁St", "op", "S", "to", "p"])
    expected = "▁Y es :3/▁No :4/▁St op :2/▁ S to p :2"
    engine = FakeRecognizerEngine(script=[("No", True), ("Stop", False)])
    results = _live_chunks(monkeypatch, tmp_path, engine, [_SPEAKER, _SPEAKER])

    assert [result["phrase"] for result in results] == ["No", ""]
    assert results[1]["text"] == "Stop"
    # The stream made before the first chunk heard only its lead-in silence: it is
    # replaced at once, and the stream after "No" listens for them too.
    assert engine.calls[:3] == ["create_stream", "silence:8000", "create_stream+commands"]
    assert engine.calls.count("create_stream+commands") == 2
    assert engine.fake.hotwords == [expected, expected]

    dictation = FakeRecognizerEngine(script=[("No", True), ("thanks", False)])
    monkeypatch.setattr(chat_media, "_load_offline_model", lambda _data_dir: dictation)
    started = chat_media.start_chat_transcription(data_dir=tmp_path, engine="offline")
    chunk = {"data": base64.b64encode(_SPEAKER).decode(), "sessionId": started["sessionId"]}
    try:
        chat_media.stream_chat_transcription(chunk)
        chat_media.stream_chat_transcription(chunk)
    finally:
        chat_media.cancel_chat_transcription(started)
    assert "create_stream+commands" not in dictation.calls
    assert dictation.fake.hotwords == []


def test_an_answer_ends_after_a_short_pause_while_rem_waits(monkeypatch, tmp_path) -> None:
    """While Rem waits on a question, an approval or a takeover, a spoken "Yes" went out
    only 2.4 s after the speaker stopped, long enough that people said it again. A short
    answer now ends 1.2 s after the speaker's voice."""
    script = [("Yes", False)] * 16
    audio = [_SPEAKER] * 2 + [_BACKGROUND] * 14

    waiting = _live_chunks(
        monkeypatch, tmp_path, FakeRecognizerEngine(script), audio, answering=True
    )
    usual = _live_chunks(monkeypatch, tmp_path, FakeRecognizerEngine(script), audio)

    # 1.2 s after the last loud quarter second is the fifth quiet chunk; 2.4 s the tenth.
    assert [index for index, result in enumerate(waiting) if result["phrase"]][0] == 6
    assert waiting[6] == {"text": "", "phrase": "Yes"}
    assert [index for index, result in enumerate(usual) if result["phrase"]][0] == 11


def test_a_long_phrase_still_waits_for_the_usual_pause_while_rem_waits(
    monkeypatch, tmp_path
) -> None:
    """Only an answer-sized phrase ends early: more than eight words is an instruction,
    which may go on after a breath."""
    words = "no first open the second tab and then read me the title"
    script = [(words, False)] * 16
    audio = [_SPEAKER] * 2 + [_BACKGROUND] * 14

    results = _live_chunks(
        monkeypatch, tmp_path, FakeRecognizerEngine(script), audio, answering=True
    )

    assert [index for index, result in enumerate(results) if result["phrase"]][0] == 11


@pytest.mark.parametrize(
    ("text", "ends"),
    [
        ("mute", True),
        ("Mute.", True),
        ("Unmute", True),
        ("un mute", True),
        ("Un-mute!", True),
        ("open Mail, then mute", True),
        ("mute please", True),
        ("Mute the video", False),
        ("unmute YouTube", False),
        ("Commute", False),
        ("muted", False),
        ("mutex", False),
        ("", False),
    ],
)
def test_only_a_phrase_that_ends_on_mute_or_unmute_ends_early(text: str, ends: bool) -> None:
    assert bool(offline_speech._ENDS_WITH_MUTE.search(text)) is ends


def test_mute_or_unmute_said_last_ends_the_phrase_after_a_short_pause(
    monkeypatch, tmp_path
) -> None:
    """Spoken mute waited 2.4 s of quiet before live voice muted, and an "unmute" right after
    a mute was lost. A phrase ending on "mute" or "unmute" now ends 0.6 s after the speaker's
    voice; dictation and other phrases keep the usual pause."""
    audio = [_SPEAKER] * 2 + [_BACKGROUND] * 14
    for words in ("Then mute", "Unmute"):
        results = _live_chunks(
            monkeypatch, tmp_path, FakeRecognizerEngine([(words, False)] * 16), audio
        )
        # 0.6 s after the last loud quarter second is the third quiet chunk.
        assert [index for index, result in enumerate(results) if result["phrase"]][0] == 4
        assert results[4] == {"text": "", "phrase": words}
    # Waiting on an answer, the shorter of the two pauses wins.
    waiting = _live_chunks(
        monkeypatch, tmp_path, FakeRecognizerEngine([("mute", False)] * 16), audio, answering=True
    )
    assert [index for index, result in enumerate(waiting) if result["phrase"]][0] == 4
    usual = _live_chunks(
        monkeypatch, tmp_path, FakeRecognizerEngine([("Open Mail", False)] * 16), audio
    )
    assert [index for index, result in enumerate(usual) if result["phrase"]][0] == 11
    assert offline_speech.MUTE_SILENCE_SECONDS < offline_speech.ANSWER_SILENCE_SECONDS


def test_mute_the_video_said_with_a_short_breath_stays_one_instruction(
    monkeypatch, tmp_path
) -> None:
    """ "Mute ... the video" is a screen instruction. A breath of half a second after "Mute"
    doesn't end the phrase, so the words after it keep it one instruction. Only a pause of
    0.6 s or more cuts it after "Mute", which live voice then takes as a spoken mute."""
    script = [("Mute", False)] * 4 + [("Mute the video", False)] * 14
    audio = [_SPEAKER] * 2 + [_BACKGROUND] * 2 + [_SPEAKER] * 2 + [_BACKGROUND] * 12
    results = _live_chunks(monkeypatch, tmp_path, FakeRecognizerEngine(script), audio)
    phrases = [(index, result["phrase"]) for index, result in enumerate(results)]
    phrases = [(index, phrase) for index, phrase in phrases if phrase]
    # Then the usual 2.4 s after "the video".
    assert phrases == [(15, "Mute the video")]

    # A pause of three quarter seconds: the phrase ends on "Mute".
    script = [("Mute", False)] * 5 + [("the video", False)] * 13
    audio = [_SPEAKER] * 2 + [_BACKGROUND] * 3 + [_SPEAKER] * 2 + [_BACKGROUND] * 11
    results = _live_chunks(monkeypatch, tmp_path, FakeRecognizerEngine(script), audio)
    assert [result["phrase"] for result in results if result["phrase"]][0] == "Mute"


def test_live_voice_listens_for_mute_and_unmute_in_the_models_spellings(tmp_path) -> None:
    """Said alone, "mute" came out of the model as other words; each spelling the model
    writes it in is a live voice hotword, as for "stop"."""
    tokens = ["<unk>", "▁", "▁mu", "mu", "te", "▁M", "u", "ut", "e", "▁un", "▁Un"]
    _model_tokens(tmp_path, tokens)

    hotwords = offline_speech.command_hotwords(chat_media._offline_model_dir(tmp_path))

    assert hotwords.split("/") == [
        "▁mu te :2",
        "▁M u te :2",
        "▁M ut e :2",
        "▁un mu te :2",
        "▁Un mu te :2",
    ]


def test_a_typed_wake_word_is_spelled_in_the_fewest_model_tokens(tmp_path) -> None:
    """The wake word is whatever the user typed, so it has no fixed spelling in the
    model's tokens. It is spelled as typed and capitalized, in the fewest tokens; for
    "computer" that is the model's own "▁Com pu ter". Words it can't spell are left out,
    so they can't take the others with them."""
    tokens = ["<unk>", "▁com", "▁Com", "▁comp", "pu", "ter", "u", "ut", "er"]
    tokens += ["▁un", "▁mu", "te", "mu", "▁He", "▁he", "y", "▁R", "▁r", "em"]
    _model_tokens(tmp_path, tokens)
    model = chat_media._offline_model_dir(tmp_path)

    computer = offline_speech.word_hotwords(model, ["computer"]).split("/")
    assert computer == [
        "▁com pu ter :2",
        "▁comp u ter :2",
        "▁comp ut er :2",
        "▁Com pu ter :2",
    ]
    # A phrase is one hotword across its words, and a word the model can't spell (no
    # "▁z") is left out.
    assert offline_speech.word_hotwords(model, ["un mute", "zebra", "Hey Rem"]).split("/") == [
        "▁un ▁mu te :2",
        "▁he y ▁r em :2",
        "▁He y ▁r em :2",
    ]
    assert offline_speech.word_hotwords(model, ["  ", ""]) == ""
    assert offline_speech.word_hotwords(tmp_path / "missing", ["computer"]) == ""


def test_wake_word_checks_and_live_voice_listen_for_the_wake_word(monkeypatch, tmp_path) -> None:
    """Said alone, "computer" came out of the model as nothing for 49 of 143 people, so a
    wake word check listened in vain. Checks and live voice sessions name the words to
    listen for, and every stream they make has them as hotwords; a dictation has none."""
    _model_tokens(tmp_path, ["<unk>", "▁", "▁Com", "▁com", "pu", "ter", "▁No"])
    wake = "▁com pu ter :2/▁Com pu ter :2"
    engine = FakeRecognizerEngine(script=[("Computer", True), ("play", False)])
    monkeypatch.setattr(chat_media, "_load_offline_model", lambda _data_dir: engine)

    check = chat_media.start_chat_transcription(
        data_dir=tmp_path, engine="offline", purpose="wake", listen_for=["computer"]
    )
    chunk = {"data": base64.b64encode(_SPEAKER).decode(), "sessionId": check["sessionId"]}
    try:
        assert chat_media.stream_chat_transcription(chunk)["text"] == "Computer"
        assert chat_media.stream_chat_transcription(chunk)["text"] == "Computer play"
    finally:
        chat_media.cancel_chat_transcription(check)
    # The first stream and the one after the finished phrase both listen for it.
    assert engine.calls.count("create_stream+commands") == 2
    assert engine.fake.hotwords == [wake, wake]

    # Live voice listens for the spoken controls and the wake word together.
    live = FakeRecognizerEngine(script=[("Computer", False)])
    monkeypatch.setattr(chat_media, "_load_offline_model", lambda _data_dir: live)
    started = chat_media.start_chat_transcription(
        data_dir=tmp_path, engine="offline", listen_for=["computer", " "]
    )
    body = {"data": base64.b64encode(_SPEAKER).decode(), "sessionId": started["sessionId"]}
    try:
        chat_media.stream_chat_transcription({**body, "liveVoice": True})
    finally:
        chat_media.cancel_chat_transcription(started)
    assert live.fake.hotwords == [wake, f"▁No :4/{wake}"]

    dictation = FakeRecognizerEngine(script=[("Computer", False)])
    monkeypatch.setattr(chat_media, "_load_offline_model", lambda _data_dir: dictation)
    plain = chat_media.start_chat_transcription(data_dir=tmp_path, engine="offline")
    chat_media.cancel_chat_transcription(plain)
    assert dictation.fake.hotwords == []
