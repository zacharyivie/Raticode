"""RT Computer Use's live channel to a paired phone: state, controls, voice and preview.

The phone's requests normally travel as durable events: saved in the phone's journal,
written to this desktop's inbox, answered through the outbox one event per tick. That is
right for a message and too slow for a voice. Live records (``protocol/v2/live.schema.json``)
travel inside the same authenticated TLS session but are never stored, acknowledged or
replayed after a reconnect:

- ``live.watch``: the phone wants RT Computer Use's state pushed while its app is on
  screen, and masked screen previews while it shows them. A watcher thread long-polls the
  window's ``watch`` and pushes a ``live.computer`` on every change, replacing the
  phone's three-second poll.
- ``live.control``: Allow, Deny, an answer, Resume, Stop, Clear queue, and starting or
  stopping live voice or wake word listening on the phone's microphone. Each names the
  session it was tapped for, so a late Stop can't end a newer one, and none is replayed.
- ``live.audio``: 16 kHz PCM from the phone's microphone, handed to the window in order,
  where the same speech model, queue, hold words, voice Stop, wake word and Rem hand-off as
  the desktop microphone use it. A current phone listens for the wake word itself and starts
  live voice with ``wake``, so nothing arrives here before the word was said; ``wake_start``
  is for phones that had the computer listen instead. Audio is never written or logged here,
  and each phone gets at most ``AUDIO_BYTES_PER_SECOND``.

Only an active paired phone with Use Raticode from this phone on and not locked by the
phone guard gets any of it. Audio has no text for the guard to read, so the window sends
each phrase recognized from the phone's audio to ``screen_phrase`` first; a flagged phrase
locks the phone, ends its live voice and is never queued or sent to Rem.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import queue
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator  # type: ignore[import-untyped]

from gofer.devices.desktop_control import Refused
from gofer.devices.phone_computer import PhoneComputer
from gofer.devices.phone_tools import PhoneTools, PhoneTurn

logger = logging.getLogger(__name__)

LIVE_SCHEMA = json.loads((Path(__file__).parent / "protocol/v2/live.schema.json").read_text())
_VALIDATOR = Draft202012Validator(LIVE_SCHEMA)
TOOL_RECORDS = frozenset({"live.phone.ready", "live.phone.result"})
PHONE_SENDS = frozenset({"live.watch", "live.control", "live.audio"}) | TOOL_RECORDS
# What one phone's microphone may send: 16 kHz 16-bit mono is 32,000 bytes a second. A phone
# holds up to 2 s said before its tap was accepted and sends them at once (ComputerLive.MicStream),
# so a second may carry that and a second of new sound.
AUDIO_BYTES_PER_SECOND = 128 * 1024
# How long one watch waits in the window before answering unchanged.
WATCH_TIMEOUT_MS = 20_000
# At most two pictures a second, and one every few seconds when nothing changes.
PREVIEW_INTERVAL = 0.5
PREVIEW_REFRESH = 5.0
PREVIEW_SIZES = ((640, 60), (480, 45))
MAX_PREVIEW_CHARS = 60_000
# Audio, voice controls and stop events wait in order for the window. Sound is dropped
# past this many; the others always wait, since a lost stop leaves the microphone on.
RELAY_QUEUE = 256
# Taps one phone may have waiting on the window at once; more are answered "conflict".
MAX_CONTROLS = 4
BUSY_CONTROLS = "The computer is still busy with your last taps."
NOT_NOW = "This phone can't use RT Computer Use now."
OTHER_PHONE = "Another phone is talking to Rem. Stop its live voice first."
ENDED_VOICE = "Your phone's live voice ended."
LOCKED_VOICE = (
    "Raticode locked your phone because of something it heard, and stopped live voice. "
    "To unlock it, open Settings > Devices > Paired devices and choose Unlock."
)
LOCKED_ANSWER = (
    "Raticode locked your phone because of that answer, and didn't send it. "
    "To unlock it, open Settings > Devices > Paired devices and choose Unlock."
)

Push = Callable[[dict[str, Any]], None]


def is_live(record: dict[str, Any]) -> bool:
    """Whether [record] belongs to the live channel rather than the event stream."""
    kind = record.get("type")
    return isinstance(kind, str) and kind.startswith("live.")


def _b64url(data: str) -> str:
    return data.replace("+", "-").replace("/", "_").rstrip("=")


@dataclass
class _Phone:
    push: Push
    tools: PhoneTools | None = None
    computer: bool = False
    preview: bool = False
    stop: threading.Event = field(default_factory=threading.Event)
    watcher: threading.Thread | None = None
    previewer: threading.Thread | None = None
    window_start: float = 0.0
    window_bytes: int = 0
    controls: int = 0


class PhoneLive:
    def __init__(
        self,
        computer: Callable[[], PhoneComputer],
        *,
        trusted: Callable[[str], bool],
        check_speech: Callable[[str, str], bool],
        check_answer: Callable[[str, str], bool] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._computer = computer
        self._trusted = trusted
        self._check_speech = check_speech
        self._check_answer = check_answer or check_speech
        self._clock = clock
        self._lock = threading.Lock()
        self._phones: dict[str, _Phone] = {}
        # The phone whose microphone feeds live voice or wake word listening.
        self._voice: str | None = None
        self._relay: queue.Queue[tuple[str, dict[str, Any]] | None] = queue.Queue()
        self._relay_thread: threading.Thread | None = None

    # The device session's side: called on its event loop, so nothing here may block.

    def receive(self, peer: str, record: dict[str, Any], push: Push) -> None:
        """Handles one live record from [peer]; answers go through [push]."""
        kind = record.get("type")
        if kind not in PHONE_SENDS or not _VALIDATOR.is_valid(record):
            if kind == "live.control" and isinstance(record.get("id"), str):
                push(self._result(record, False, "invalid", "The computer couldn't use that."))
            return
        if not self._trusted(peer) or (
            kind not in TOOL_RECORDS and not self._computer().available()
        ):
            if kind == "live.control":
                push(
                    self._result(
                        record,
                        False,
                        "unauthorized",
                        "This phone can't use RT Computer Use. Check Use Raticode from this "
                        "phone in Paired devices, and RT Computer Use in Feature Preview.",
                    )
                )
            return
        with self._lock:
            phone = self._phones.get(peer)
            if kind == "live.phone.result" and (phone is None or phone.push != push):
                return
            if phone is None or phone.push != push:
                if phone is not None:
                    phone.stop.set()
                phone = self._phones[peer] = _Phone(push)
            if kind in TOOL_RECORDS:
                if phone.tools is None:
                    phone.tools = PhoneTools(
                        lambda item: self._deliver(peer, phone, item), phone.stop
                    )
                phone.tools.receive(record)
                return
        if kind == "live.watch":
            self._watch(peer, phone, bool(record["computer"]), bool(record["preview"]))
        elif kind == "live.control":
            with self._lock:
                busy = phone.controls >= MAX_CONTROLS
                if not busy:
                    phone.controls += 1
            if busy:
                push(self._result(record, False, "conflict", BUSY_CONTROLS))
                return
            threading.Thread(
                target=self._control,
                args=(peer, phone, record),
                daemon=True,
                name="phone-live-control",
            ).start()
        else:
            self._audio(peer, phone, record)

    def ended(self, peer: str, push: Push) -> None:
        """The session that [push] answers closed: stop its threads and its microphone.

        A dropped connection isn't the user pressing Stop, so live voice ends as it does
        when the microphone goes away: what Rem was asked to do goes on.
        """
        with self._lock:
            phone = self._phones.get(peer)
            if phone is None or phone.push != push:
                return
        self.revoke(peer, lost=True)

    def may_send(self, peer: str, record: dict[str, Any]) -> bool:
        """Whether a queued [record] may still go out: a locked phone gets only answers
        to its own taps, never state or a picture that waited since before the lock."""
        return record.get("type") == "live.result" or self._trusted(peer)

    def revoke(self, peer: str, *, lost: bool = False) -> None:
        """[peer] may no longer use the live channel: no more state, pictures or sound.

        Called when its session ends, when the phone guard locks it, and when the user
        turns off Use Raticode from this phone. Its watcher and previewer stop before
        their next push, and live voice or wake word listening on its microphone ends.
        """
        with self._lock:
            phone = self._phones.pop(peer, None)
            if phone is not None:
                phone.computer = phone.preview = False
                phone.stop.set()
            voice = self._voice == peer
            if voice:
                self._voice = None
        if voice:
            self._send(peer, {"event": "stop", **({"lost": True} if lost else {})})
            self._send(peer, {"event": "wake", "on": False})

    # The window's side.

    def phone_turn(self, peer: str, request: str) -> PhoneTurn | None:
        with self._lock:
            phone = self._phones.get(peer)
            return phone.tools.claim(request) if phone and phone.tools else None

    def voice_turn(self, token: str, words: str) -> PhoneTurn | None:
        with self._lock:
            phone = self._phones.get(self._voice or "")
            return phone.tools.claim(token, words) if phone and phone.tools else None

    def screen_phrase(self, text: str) -> dict[str, Any]:
        """Whether the window may use a phrase it heard from the phone's microphone."""
        with self._lock:
            peer = self._voice
            if peer is None:
                return {"allowed": False, "detail": ENDED_VOICE}
            phone = self._phones.get(peer)
        if self._check_speech(peer, text):
            with self._lock:
                if self._voice != peer or not phone or self._phones.get(peer) is not phone:
                    return {"allowed": False, "detail": ENDED_VOICE}
                return {"allowed": True, **(phone.tools.screened(text) if phone.tools else {})}
        # The guard locked the phone, which revoked it here (PhoneLocks._lock); this
        # also covers a phone that was already locked or is no longer allowed.
        self.revoke(peer)
        return {"allowed": False, "detail": LOCKED_VOICE}

    # Internals.

    @staticmethod
    def _result(
        record: dict[str, Any], ok: bool, code: str = "", detail: str = ""
    ) -> dict[str, Any]:
        result: dict[str, Any] = {"version": 2, "type": "live.result", "id": record["id"], "ok": ok}
        if not ok:
            result.update({"code": code, "detail": detail[:300]})
        return result

    def _watch(self, peer: str, phone: _Phone, computer: bool, preview: bool) -> None:
        phone.computer, phone.preview = computer, computer and preview
        if computer and (phone.watcher is None or not phone.watcher.is_alive()):
            phone.watcher = threading.Thread(
                target=self._watching, args=(peer, phone), daemon=True, name="phone-live-watch"
            )
            phone.watcher.start()
        if phone.preview and (phone.previewer is None or not phone.previewer.is_alive()):
            phone.previewer = threading.Thread(
                target=self._previewing, args=(peer, phone), daemon=True, name="phone-live-preview"
            )
            phone.previewer.start()

    def _state(self, peer: str, view: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            source = self._voice == peer
        return self._computer().state(view, phone_source=source)

    def _deliver(self, peer: str, phone: _Phone, record: dict[str, Any]) -> bool:
        """Pushes [record] unless [peer] was revoked or lost the user's trust meanwhile.

        revoke() stops the threads, and this check before every push also catches a
        change nothing announced, such as the phone's pairing ending.
        """
        if phone.stop.is_set() or not self._trusted(peer):
            if not phone.stop.is_set():
                self.revoke(peer)
            return False
        phone.push(record)
        return True

    def _push_state(self, peer: str, phone: _Phone) -> None:
        try:
            state = self._state(peer, self._computer().status_view())
        except (Refused, ValueError) as exc:
            state = {"supported": True, "reason": str(exc)[:300], "active": False}
        self._deliver(peer, phone, {"version": 2, "type": "live.computer", "state": state})

    def _watching(self, peer: str, phone: _Phone) -> None:
        """Pushes RT Computer Use's state to the phone whenever it changes."""
        version, last = -1, None
        while phone.computer and not phone.stop.is_set():
            try:
                version, view = self._computer().watch_view(
                    version, WATCH_TIMEOUT_MS if last is not None else 0
                )
                state = self._state(peer, view)
            except (Refused, ValueError) as exc:
                # The window closed or the preview went off: say so, then look again.
                state = {"supported": True, "reason": str(exc)[:300], "active": False}
                version = -1
                if state != last:
                    if not self._deliver(
                        peer, phone, {"version": 2, "type": "live.computer", "state": state}
                    ):
                        return
                    last = state
                phone.stop.wait(2)
                continue
            if state != last and phone.computer:
                if not self._deliver(
                    peer, phone, {"version": 2, "type": "live.computer", "state": state}
                ):
                    return
                last = state

    def _previewing(self, peer: str, phone: _Phone) -> None:
        """Sends masked stills while the phone shows them: changed ones, or every few seconds."""
        frame, digest, sent = 0, "", 0.0
        while phone.preview and phone.computer and not phone.stop.is_set():
            started = self._clock()
            picture = None
            for side, quality in PREVIEW_SIZES:
                try:
                    picture = self._computer().preview(side, quality)
                except (Refused, ValueError):
                    picture = None
                    break
                jpeg = _b64url(str(picture.get("jpeg") or ""))
                if len(jpeg) <= MAX_PREVIEW_CHARS:
                    break
                picture = None
            if picture and picture.get("jpeg"):
                changed = str(picture.get("digest") or "") != digest
                if changed or started - sent >= PREVIEW_REFRESH:
                    width, height = picture.get("width"), picture.get("height")
                    if isinstance(width, int) and isinstance(height, int):
                        record = {
                            "version": 2,
                            "type": "live.preview",
                            "frame": frame,
                            "width": max(1, min(width, 1280)),
                            "height": max(1, min(height, 1280)),
                            "jpeg": _b64url(str(picture["jpeg"])),
                        }
                        if not self._deliver(peer, phone, record):
                            return
                        frame, digest, sent = frame + 1, str(picture.get("digest") or ""), started
            phone.stop.wait(max(0.0, PREVIEW_INTERVAL - (self._clock() - started)))

    def _control(self, peer: str, phone: _Phone, record: dict[str, Any]) -> None:
        try:
            self._controlling(peer, phone, record)
        finally:
            with self._lock:
                phone.controls -= 1

    def _controlling(self, peer: str, phone: _Phone, record: dict[str, Any]) -> None:
        if record["control"] == "answer":
            # Free text for Rem's question: screened like every other request from the phone.
            value = record.get("value")
            if isinstance(value, str) and value and not self._check_answer(peer, value):
                self.revoke(peer)
                phone.push(self._result(record, False, "unauthorized", LOCKED_ANSWER))
                return
        try:
            if record["control"] == "wake_start" and self._other_phone_talks(peer):
                raise Refused("conflict", OTHER_PHONE)
            self._computer().control(
                record, voice=True, allowed=lambda: self._still_allowed(peer, phone, record)
            )
        except Refused as exc:
            if exc.code == "ended":
                # Tapped for a session that already ended: nothing to do, and not an error.
                result = {**self._result(record, True), "code": "ended"}
            else:
                known = ("invalid", "conflict", "unauthorized")
                code = exc.code if exc.code in known else "unavailable"
                result = self._result(record, False, code, str(exc))
        else:
            if record["control"] in ("voice_start", "wake_start"):
                # One microphone at a time: the phone that started last feeds the window. A
                # phone locked or gone while its tap was in flight never becomes that source,
                # and the session the window just started for it stops. revoke() pops the
                # phone, so a lock after the trust check is still seen here.
                trusted = self._trusted(peer)
                with self._lock:
                    started = trusted and self._phones.get(peer) is phone
                    if started:
                        previous = self._phones.get(self._voice or "")
                        if previous and previous is not phone and previous.tools:
                            previous.tools.end_microphone()
                        self._voice = peer
                if not started:
                    self._send(peer, {"event": "stop"})
                    self._send(peer, {"event": "wake", "on": False})
                    phone.push(self._result(record, False, "unauthorized", NOT_NOW))
                    return
            result = self._result(record, True)
        phone.push(result)
        if phone.computer:
            self._push_state(peer, phone)

    def _other_phone_talks(self, peer: str) -> bool:
        """Whether live voice runs on another phone's microphone, which listening for the
        wake word on [peer] would take over."""
        with self._lock:
            other = self._voice not in (None, peer)
        return other and self._computer().status_view().get("voiceSource") == "phone"

    def _still_allowed(self, peer: str, phone: _Phone, record: dict[str, Any]) -> bool:
        """Checked right before a control acts, since the phone can be locked while the tap
        waits on the window. Its Stop still counts: it only ends Rem's access."""
        if record["control"] in ("stop", "voice_stop"):
            return True
        with self._lock:
            current = self._phones.get(peer) is phone
        return current and self._trusted(peer)

    def _audio(self, peer: str, phone: _Phone, record: dict[str, Any]) -> None:
        with self._lock:
            if self._voice != peer:
                return
        try:
            data = base64.urlsafe_b64decode(record["data"] + "=" * (-len(record["data"]) % 4))
        except (binascii.Error, ValueError):
            return
        now = self._clock()
        if now - phone.window_start >= 1.0:
            phone.window_start, phone.window_bytes = now, 0
        if phone.window_bytes + len(data) > AUDIO_BYTES_PER_SECOND or len(data) % 2:
            return
        if not data and not record.get("end"):
            return
        phone.window_bytes += len(data)
        if phone.tools is not None and (
            record["seq"] == 0 or record.get("end") or record["purpose"] == "wake"
        ):
            phone.tools.audio(record)
        event: dict[str, Any] = {
            "event": "audio",
            "stream": record["stream"],
            "purpose": record["purpose"],
            "data": record["data"],
        }
        if record.get("end"):
            event["end"] = True
        self._send(peer, event)

    def _send(self, peer: str, event: dict[str, Any]) -> None:
        """Queues [event] for the window, in order, without waiting for it."""
        with self._lock:
            if self._relay_thread is None or not self._relay_thread.is_alive():
                self._relay_thread = threading.Thread(
                    target=self._relaying, daemon=True, name="phone-live-relay"
                )
                self._relay_thread.start()
        if event["event"] == "audio" and self._relay.qsize() >= RELAY_QUEUE:
            # The window fell behind: drop sound rather than delay the session.
            logger.debug("Dropped phone audio for RT Computer Use: the window fell behind")
            return
        self._relay.put((peer, event))

    def _relaying(self) -> None:
        while (item := self._relay.get()) is not None:
            peer, event = item
            if event["event"] == "audio":
                with self._lock:
                    if self._voice != peer:
                        # Sound from before the phone was locked, left or was replaced.
                        continue
            try:
                self._computer().phone(event)
            except (Refused, ValueError):
                continue
