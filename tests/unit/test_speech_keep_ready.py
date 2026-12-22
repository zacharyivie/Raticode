"""RT Computer Use keeps the offline speech model loaded, so the microphone is ready
when it's clicked instead of spending seconds checking and loading the model."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from gofer.ui import chat_media

CONTENT = b"tokens for a tiny model"


@pytest.fixture
def model(monkeypatch, tmp_path) -> Iterator[dict[str, Any]]:
    """An installed one-file model and a fake sherpa-onnx that counts loads and hashes."""
    monkeypatch.setattr(
        chat_media, "OFFLINE_MODEL_FILES", {"tokens.txt": hashlib.sha256(CONTENT).hexdigest()}
    )
    for name, value in (
        ("_offline_engine", None),
        ("_offline_engine_path", None),
        ("_offline_engine_used", 0.0),
        ("_offline_engine_timer", None),
        ("_offline_engine_kept_until", 0.0),
        ("_verified_models", {}),
        ("_transcription_sessions", {}),
        ("_legacy_cleaned", set()),
    ):
        monkeypatch.setattr(chat_media, name, value)
    counts = {"loads": 0, "hashes": 0}

    def load(path: Path, sherpa: object) -> object:
        counts["loads"] += 1
        return object()

    real_valid = chat_media._valid_offline_model

    def valid(path: Path) -> bool:
        counts["hashes"] += 1
        return real_valid(path)

    monkeypatch.setattr(chat_media.offline_speech, "import_sherpa_onnx", lambda: object())
    monkeypatch.setattr(chat_media.offline_speech, "new_engine", load)
    monkeypatch.setattr(
        chat_media.offline_speech,
        "OfflineRecognizer",
        lambda engine, commands="", listen_for="": object(),
    )
    monkeypatch.setattr(chat_media, "_valid_offline_model", valid)
    folder = tmp_path / "speech-models" / chat_media.OFFLINE_MODEL_NAME
    yield {"counts": counts, "folder": folder, "data": tmp_path}
    timer = chat_media._offline_engine_timer
    if timer is not None:
        timer.cancel()


def install(folder: Path, content: bytes = CONTENT) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "tokens.txt").write_bytes(content)


def test_prepare_never_downloads_and_says_the_model_is_missing(model) -> None:
    result = chat_media.prepare_chat_transcription(data_dir=model["data"], keep_seconds=900)
    assert result == {"ready": False, "engine": "offline"}
    assert model["counts"]["loads"] == 0


def test_prepared_model_stays_loaded_so_live_voice_starts_without_loading_it(model) -> None:
    install(model["folder"])
    ready = chat_media.prepare_chat_transcription(data_dir=model["data"], keep_seconds=900)
    assert ready["ready"] is True
    assert model["counts"]["loads"] == 1
    # The model sat unused far longer than the idle unload: it's still kept.
    assert chat_media._unload_idle_offline_model(idle=0) is False
    assert chat_media._offline_engine is not None
    # Clicking RT Computer Use: the session starts on the loaded model.
    started = chat_media.start_chat_transcription(data_dir=model["data"], engine="offline")
    assert model["counts"]["loads"] == 1
    chat_media.cancel_chat_transcription({"sessionId": started["sessionId"]})
    # Once the window stops renewing it, it unloads as before.
    chat_media._offline_engine_kept_until = time.monotonic() - 1
    assert chat_media._unload_idle_offline_model(idle=0) is True
    assert chat_media._offline_engine is None


def test_an_unchanged_model_is_hashed_once_and_a_changed_one_again(model) -> None:
    install(model["folder"])
    chat_media._load_offline_model(model["data"])
    assert model["counts"]["hashes"] == 1
    chat_media._offline_engine = None
    chat_media._load_offline_model(model["data"])
    assert model["counts"]["hashes"] == 1, "reloading an unchanged model skips the hash"
    assert model["counts"]["loads"] == 2
    # A file replaced since: checked again, and refused when damaged.
    chat_media._offline_engine = None
    (model["folder"] / "tokens.txt").unlink()
    install(model["folder"], b"tampered tokens, not the model")
    with pytest.raises(chat_media.ChatMediaError, match="damaged or out of date"):
        chat_media._load_offline_model(model["data"])
    assert model["counts"]["hashes"] == 2


def test_wake_word_checks_stay_out_of_the_app_log_while_dictations_stay_in(model, caplog) -> None:
    """The wake word starts a check whenever someone nearby speaks; listing each one as
    a dictation filled the log with start and cancel lines nobody asked for."""
    install(model["folder"])
    # RT Computer Use keeps the model loaded while it's on; loading it is logged once.
    chat_media.prepare_chat_transcription(data_dir=model["data"], keep_seconds=900)
    caplog.set_level("DEBUG", logger="gofer.ui.chat_media")
    for _ in range(3):
        check = chat_media.start_chat_transcription(
            data_dir=model["data"], engine="offline", purpose="wake"
        )
        assert chat_media.cancel_chat_transcription({"sessionId": check["sessionId"]}) == {
            "cancelled": True
        }
    shown = [r.getMessage() for r in caplog.records if r.levelname != "DEBUG"]
    assert shown == [], "wake word checks never reach the everyday log"
    quiet = [r.getMessage() for r in caplog.records if r.levelname == "DEBUG"]
    assert sum("Wake word check started" in line for line in quiet) == 3
    assert sum("Wake word check ended" in line for line in quiet) == 3
    caplog.clear()
    # A dictation is still logged as before.
    started = chat_media.start_chat_transcription(data_dir=model["data"], engine="offline")
    chat_media.cancel_chat_transcription({"sessionId": started["sessionId"]})
    shown = [r.getMessage() for r in caplog.records if r.levelname == "INFO"]
    assert any(line.startswith("Dictation started with") for line in shown)
    assert any(line.startswith("Dictation cancelled") for line in shown)
