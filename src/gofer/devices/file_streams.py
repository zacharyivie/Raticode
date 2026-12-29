"""File streams: a paired phone reads desktop files of any size straight from disk.

File events (``files.py``) copy a whole file, then send 16 KiB for each round trip through
the phone's journal and this desktop's inbox and outbox. That is durable and slow. A file
stream is a second connection to the same listener that carries nothing but file reads:

- The phone starts TLS 1.3 at once instead of wrapping it in JSON carrier frames. The
  first byte tells the listener which one it is. Both use ``DeviceTLS``: the same pinned
  identities, no certificate authority and no resumption. The protocol name differs
  (``raticode-files/1``), so neither connection can be taken for the other.
- After the usual session binding, the phone sends the JSON requests in
  ``protocol/v2/files.schema.json`` and may send many without waiting. Answers carry raw
  bytes in frames of up to 256 KiB, each with its SHA-256, and answers to different
  requests are interleaved, so a thumbnail doesn't wait behind a video.
- Nothing is copied, stored or replayed. A phone that reconnects reads on from the bytes
  it has. ``version`` changes when the file does, so two versions are never mixed.

The phone names a message, a link, a project file or an offer, never a path of its own.
``DesktopControl.stream_target`` applies every check a file event makes, the phone guard
screens the request first, and the pairing, the lock and Use Raticode from this phone are
checked again while a file is being read.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import mimetypes
import os
import struct
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from jsonschema import Draft202012Validator  # type: ignore[import-untyped]

from gofer.devices.binding import SessionBinding
from gofer.devices.files import FileTarget, open_scoped
from gofer.devices.framing import MAX_RECORD, Records, encode_record
from gofer.devices.registry import PairingError, device_id
from gofer.devices.thumbnails import Thumbnails
from gofer.devices.tls import FILES_ALPN, DeviceTLS

if TYPE_CHECKING:
    from gofer.devices.application import DeviceApplication

logger = logging.getLogger(__name__)

_VALIDATOR = Draft202012Validator(
    json.loads((Path(__file__).parent / "protocol/v2/files.schema.json").read_text())
)
# The first byte of a TLS handshake record. A carrier frame starts with a length below
# 3072, so its first byte is always 0.
TLS_HANDSHAKE = 0x16
BLOCK = 256 * 1024
# Plaintext handed to TLS at once; DeviceTLS takes at most 128 KiB between drains.
PIECE = 64 * 1024
# Requests and open files one phone may have at once. More are refused, not queued.
MAX_REQUESTS = 128
MAX_OPEN = 64
# Reads that touch the disk at once on one connection.
PARALLEL = 4
HANDSHAKE_SECONDS = 15.0
IDLE_SECONDS = 300.0
# A phone that stops taking bytes for this long, such as one that slept, is let go.
STALLED_SECONDS = 60.0
# How often a long read checks that the phone is still paired, unlocked and allowed.
RECHECK_SECONDS = 1.0
OFFER_SECONDS = 86400 - 600
CHANGED = "This file changed on your computer. Open it again."
GONE = "This file is no longer available on your computer."
# The file event each source stands for, as the phone guard screens it.
_SCREENED_AS = {
    "link": "files.link",
    "explorer": "files.open",
    "attachment": "rem.attachment",
    "reply": "files.link",
    "offer": "files.link",
}


def is_file_stream(first: bytes) -> bool:
    """Whether a connection's first bytes start a file stream rather than a session."""
    return first[:1] == bytes((TLS_HANDSHAKE,))


def version_of(info: os.stat_result) -> str:
    """A name for a file's content as it is now, without reading it or telling its path."""
    text = f"{info.st_dev}:{info.st_ino}:{info.st_size}:{info.st_mtime_ns}"
    return hashlib.sha256(text.encode()).hexdigest()[:32]


class StreamRefused(ValueError):
    """A request that gets an answer saying why instead of bytes."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code


class OpenFile:
    """A checked file held open for one phone. Reads fail once the file changes."""

    def __init__(self, target: FileTarget, source: dict[str, Any]) -> None:
        self.target = target
        self.source = source
        # When a long read last checked that the phone may still have this file.
        self.checked = 0.0
        self.fd = open_scoped(target.root, target.path, target.identity)
        self.info = os.fstat(self.fd)
        self.name = target.name or target.path.name[:160]
        self.size = self.info.st_size
        self.version = version_of(self.info)
        self._lock = threading.Lock()
        self._closed = False

    def read(self, offset: int, length: int) -> bytes:
        with self._lock:
            if self._closed:
                raise StreamRefused("not_found", GONE)
            parts = []
            while length > 0:
                piece = os.pread(self.fd, length, offset)
                if not piece:
                    raise StreamRefused("changed", CHANGED)
                parts.append(piece)
                offset += len(piece)
                length -= len(piece)
            # Checked after the read, so bytes written while it ran are never sent.
            if version_of(os.fstat(self.fd)) != self.version:
                raise StreamRefused("changed", CHANGED)
        return b"".join(parts)

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._closed = True
                os.close(self.fd)


def _digest(
    opened: OpenFile, stopped: threading.Event, check: Callable[[OpenFile], None] | None = None
) -> str:
    """The whole file's SHA-256, read a block at a time."""
    digest = hashlib.sha256()
    for offset in range(0, opened.size, BLOCK):
        if stopped.is_set():
            raise StreamRefused("cancelled", "Stopped.")
        if check and (not offset or time.monotonic() - opened.checked > RECHECK_SECONDS):
            check(opened)
        digest.update(opened.read(offset, min(BLOCK, opened.size - offset)))
    return digest.hexdigest()


class FileStreams:
    """Which phones open file streams, the files offered to them, and their thumbnails."""

    def __init__(self, application: DeviceApplication) -> None:
        self.app = application
        self.registry = application.registry
        self.thumbnails = Thumbnails(self.registry.directory / "device-thumbnails")
        with self.registry.lock:
            self.registry.db.executescript("""
              CREATE TABLE IF NOT EXISTS device_stream_peers (peer TEXT PRIMARY KEY);
              CREATE TABLE IF NOT EXISTS device_stream_offers (
                peer TEXT NOT NULL,id TEXT NOT NULL,thread TEXT NOT NULL,value BLOB NOT NULL,
                expires REAL NOT NULL,PRIMARY KEY(peer,id));
            """)

    def used_by(self, peer: str) -> bool:
        """Whether this phone has opened a file stream, so it can take a file of any size."""
        return (
            self.registry.db.execute(
                "SELECT 1 FROM device_stream_peers WHERE peer=?", (peer,)
            ).fetchone()
            is not None
        )

    def remember_peer(self, peer: str) -> None:
        with self.registry.transaction():
            if not self.used_by(peer):
                self.registry.db.execute("INSERT INTO device_stream_peers VALUES (?)", (peer,))

    def describe(self, target: FileTarget) -> tuple[dict[str, Any], str]:
        """An offer of ``target`` as it is now, with its version. Reads the whole file."""
        try:
            opened = OpenFile(target, {"kind": "offer"})
        except (OSError, ValueError) as exc:
            raise PairingError(
                str(exc) if isinstance(exc, PairingError) else "scoped_file_unavailable"
            ) from None
        try:
            digest = _digest(opened, threading.Event())
        except (OSError, StreamRefused):
            raise PairingError("scoped_file_unavailable") from None
        finally:
            opened.close()
        offer = {
            "file_id": str(uuid4()),
            "name": opened.name,
            "mime": "application/octet-stream",
            "size": opened.size,
            "sha256": digest,
            "expires_at": int(self.registry.clock()) + OFFER_SECONDS,
        }
        return offer, opened.version

    def remember_offer(
        self, peer: str, thread: str, offer: dict[str, Any], target: FileTarget, version: str
    ) -> None:
        """Keep where an offered file is read from. Inside a registry transaction."""
        db = self.registry.db
        db.execute("DELETE FROM device_stream_offers WHERE expires<=?", (self.registry.clock(),))
        value = {
            "root": str(target.root),
            "path": str(target.path),
            "identity": target.identity,
            "version": version,
        }
        db.execute(
            "INSERT INTO device_stream_offers VALUES (?,?,?,?,?)",
            (
                peer,
                offer["file_id"],
                thread,
                self.app._encode(peer, value),
                offer["expires_at"],
            ),
        )

    def has_offer(self, peer: str, thread: str, identifier: str) -> bool:
        row = self.registry.db.execute(
            "SELECT 1 FROM device_stream_offers WHERE peer=? AND id=? AND thread=?",
            (peer, identifier, thread),
        ).fetchone()
        return row is not None

    def offered(self, peer: str, thread: str, identifier: str) -> FileTarget:
        row = self.registry.db.execute(
            "SELECT value FROM device_stream_offers WHERE peer=? AND id=? AND thread=? "
            "AND expires>?",
            (peer, identifier, thread, self.registry.clock()),
        ).fetchone()
        if row is None:
            raise PairingError("file_unavailable")
        value = self.app._decode(peer, row[0])
        target = FileTarget(Path(value["root"]), Path(value["path"]), value["identity"])
        try:
            # The offer named one version of the file by its hash; a later one isn't it.
            same = version_of(target.path.lstat()) == value["version"]
        except OSError:
            same = False
        if not same:
            raise PairingError("file_unavailable")
        return target

    # Requests ----------------------------------------------------------------------

    def target(self, peer: str, source: dict[str, Any]) -> FileTarget:
        """The file ``source`` names, or StreamRefused. Touches the disk and the database."""
        from gofer.devices.application import _refusal
        from gofer.devices.desktop_control import Refused

        params = {key: value for key, value in source.items() if key != "kind"}
        event = {
            "type": "desktop.action",
            "id": str(uuid4()),
            "payload": {"op": _SCREENED_AS[source["kind"]], "params": params},
        }
        try:
            if blocked := self.app.locks.check(peer, event):
                raise PairingError(blocked)
            with self.registry.lock:
                self.app._trusted(peer)
                return self.app.desktop.stream_target(peer, source)
        except Refused as exc:
            raise StreamRefused(exc.code, str(exc)) from None
        except PairingError as exc:
            raise StreamRefused(*_refusal(str(exc))) from None

    def open(self, peer: str, source: dict[str, Any]) -> OpenFile:
        try:
            return OpenFile(self.target(peer, source), source)
        except StreamRefused:
            raise
        except (OSError, ValueError):
            raise StreamRefused("not_found", GONE) from None

    async def serve(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        first: bytes,
        signed_in: Callable[[], None],
    ) -> None:
        """Answer one phone's file stream until it ends; ``signed_in`` runs once it proved
        to be a phone paired here."""
        await _Connection(self, reader, writer, signed_in).run(first)


@dataclass
class _Request:
    task: asyncio.Task[None]
    stopped: threading.Event


class _Connection:
    def __init__(
        self,
        streams: FileStreams,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        signed_in: Callable[[], None],
    ) -> None:
        self.signed_in = signed_in
        self.streams = streams
        self.registry = streams.registry
        self.reader = reader
        self.writer = writer
        self.tls = DeviceTLS(
            certificate_pem=self.registry.identity.certificate,
            private_key_pem=self.registry.identity.private_key,
            peer_pin=None,
            server=True,
            trusted_pins=self.registry.trusted_pins(),
            alpn=FILES_ALPN,
        )
        self.records = Records()
        self.peer: str | None = None
        self.generation = ""
        self.requests: dict[int, _Request] = {}
        self.files: dict[int, asyncio.Future[OpenFile]] = {}
        self.sending = asyncio.Lock()
        self.frame: asyncio.Task[bool] | None = None
        self.disk = asyncio.Semaphore(PARALLEL)

    async def run(self, first: bytes) -> None:
        deadline = time.monotonic() + HANDSHAKE_SECONDS
        data = first
        try:
            while True:
                self.tls.feed(data)
                while chunks := self.tls.receive():
                    for chunk in chunks:
                        for record in self.records.feed(chunk):
                            await self._record(record)
                async with self.sending:
                    await self._flush()
                if self.peer is None:
                    wait = deadline - time.monotonic()
                else:
                    wait = IDLE_SECONDS
                data = await asyncio.wait_for(self.reader.read(PIECE), max(0.0, wait))
                if not data:
                    return
        except (OSError, ValueError) as exc:
            if self.peer is None:
                raise
            # A phone that signed in and left, slept or lost its network. The listener would
            # take the broken connection for a device that couldn't sign in.
            logger.debug("A phone's file stream ended: %s", type(exc).__name__)
        finally:
            await self._end()

    async def _end(self) -> None:
        tasks: list[asyncio.Task[Any]] = [request.task for request in self.requests.values()]
        for request in self.requests.values():
            request.stopped.set()
            request.task.cancel()
        if self.frame is not None:
            # Nobody is left to read the rest of it.
            self.frame.cancel()
            tasks.append(self.frame)
        await asyncio.gather(*tasks, return_exceptions=True)
        for future in self.files.values():
            if future.done() and not future.cancelled() and future.exception() is None:
                future.result().close()
            else:
                future.cancel()

    async def _record(self, record: dict[str, Any]) -> None:
        if self.peer is None:
            self._bind(record)
            return
        if not _VALIDATOR.is_valid(record):
            raise PairingError("invalid_file_request")
        op, number = record["op"], record["id"]
        if op == "cancel":
            if request := self.requests.get(number):
                request.stopped.set()
                request.task.cancel()
            return
        if op == "close":
            if future := self.files.pop(number, None):
                future.add_done_callback(_close_opened)
            return
        if number in self.requests or (op == "open" and number in self.files):
            raise PairingError("invalid_file_request")
        if len(self.requests) >= MAX_REQUESTS or (op == "open" and len(self.files) >= MAX_OPEN):
            await self._send({"id": number, "ok": False, "code": "busy", "detail": "Try again."})
            return
        if op == "open":
            self.files[number] = asyncio.get_running_loop().create_future()
        stopped = threading.Event()
        task = asyncio.create_task(self._answer(op, record, stopped))
        self.requests[number] = _Request(task, stopped)
        task.add_done_callback(lambda _task: self.requests.pop(number, None))

    def _bind(self, record: dict[str, Any]) -> None:
        """The same binding a resumed session makes, for a phone paired here."""
        pin = self.tls.peer_pin
        if pin is None:
            raise PairingError("identity_missing")
        peer = device_id(record.get("initiator_id"))
        SessionBinding(
            device_id(record.get("session_id")),
            "resume",
            peer,
            self.registry.identity.device_id,
            "controller",
        ).verify(record)
        with self.registry.lock:
            self.registry.authenticate(peer, pin, "controller")
            self.generation = self.registry.generation(peer)
        self.streams.remember_peer(peer)
        self.signed_in()
        self.peer = peer
        self.tls.send(encode_record(record))

    def _check(self, opened: OpenFile) -> None:
        """The phone is still paired, unlocked and allowed to read ``opened``.

        Raises PairingError, which ends the stream, or StreamRefused for a file that is no
        longer shared. A thread's grant covers its offers on its own. A link in that thread
        also needs Use Raticode from this phone.
        """
        peer = self.peer or ""
        app = self.streams.app
        with self.registry.lock:
            self.registry.check_generation(peer, self.generation)
            self.registry.authenticate(peer, self.tls.peer_pin or b"", "controller")
            if app.locks.locked(peer):
                raise PairingError("phone_locked")
            if opened.source["kind"] == "offer":
                try:
                    app.offered_target(peer, opened.source)
                except PairingError:
                    raise StreamRefused("not_found", GONE) from None
            elif not app.desktop.allowed(peer):
                raise PairingError("phone_locked")
            elif (
                opened.source["kind"] == "link"
                and opened.source["source"] == "thread"
                and not app.has_thread_grant(peer, opened.source["thread_id"])
            ):
                raise StreamRefused("not_found", GONE)
        opened.checked = time.monotonic()

    async def _answer(self, op: str, record: dict[str, Any], stopped: threading.Event) -> None:
        number = record["id"]
        try:
            if op == "open":
                await self._open(number, record["source"])
            elif op == "thumb":
                await self._thumb(record)
            elif op == "digest":
                opened = await self._opened(record["file"])
                async with self.disk:
                    digest = await asyncio.to_thread(_digest, opened, stopped, self._check)
                await self._send(
                    {"id": number, "ok": True, "sha256": digest, "end": True}, opened=opened
                )
            else:
                await self._read(record)
        except StreamRefused as exc:
            await self._send(
                {"id": number, "ok": False, "code": exc.code, "detail": str(exc)[:300]}
            )
        except (OSError, PairingError, ValueError, TimeoutError):
            # The phone left, was unpaired or locked, or the connection broke.
            self.writer.close()

    async def _opening(self, source: dict[str, Any]) -> OpenFile:
        """Open a file off the event loop. One that opens after its request was cancelled closes."""
        work = asyncio.ensure_future(asyncio.to_thread(self.streams.open, self.peer or "", source))
        try:
            return await asyncio.shield(work)
        except asyncio.CancelledError:
            work.add_done_callback(_close_opened)
            raise

    async def _open(self, number: int, source: dict[str, Any]) -> None:
        future = self.files.get(number)
        if future is None:  # Closed before this task started.
            return
        opened = None
        try:
            opened = await self._opening(source)
            # Keep pipelined reads waiting until this file passes the final access check.
            await self._send(
                {
                    "id": number,
                    "ok": True,
                    "name": opened.name,
                    "mime": mimetypes.guess_type(opened.name)[0] or "application/octet-stream",
                    "size": opened.size,
                    "version": opened.version,
                    "end": True,
                },
                opened=opened,
            )
        except BaseException as exc:
            if opened is not None:
                opened.close()
            self.files.pop(number, None)
            if not future.done():
                future.set_exception(
                    exc if isinstance(exc, StreamRefused) else StreamRefused("not_found", GONE)
                )
                # Reads already waiting for this file are told; nobody else needs to be.
                future.exception()
            raise
        if future.cancelled():
            opened.close()
            return
        future.set_result(opened)

    async def _opened(self, number: int) -> OpenFile:
        future = self.files.get(number)
        if future is None:
            raise StreamRefused("not_found", GONE)
        return await asyncio.shield(future)

    async def _read(self, record: dict[str, Any]) -> None:
        """Send a range as blocks, reading the next one while the last is on its way."""
        opened = await self._opened(record["file"])
        offset, number = record["offset"], record["id"]
        if offset > opened.size:
            raise StreamRefused("invalid", "This file ends before that.")
        end = min(opened.size, offset + record["length"])

        def block(start: int) -> tuple[bytes, str]:
            data = opened.read(start, min(BLOCK, end - start))
            return data, hashlib.sha256(data).hexdigest()

        async def load(start: int) -> tuple[bytes, str]:
            async with self.disk:
                return await asyncio.to_thread(block, start)

        coming = asyncio.create_task(load(offset))
        try:
            while True:
                data, digest = await coming
                following = offset + len(data)
                if following < end:
                    coming = asyncio.create_task(load(following))
                await self._send(
                    {
                        "id": number,
                        "ok": True,
                        "offset": offset,
                        "sha256": digest,
                        "end": following >= end,
                    },
                    data,
                    opened=opened,
                    continuation=offset != record["offset"],
                )
                offset = following
                if offset >= end:
                    return
        finally:
            if not coming.done():
                coming.cancel()
            await asyncio.gather(coming, return_exceptions=True)

    async def _thumb(self, record: dict[str, Any]) -> None:
        number = record["id"]
        opened = await self._opening(record["source"])
        try:
            about = {"id": number, "ok": True, "version": opened.version, "end": True}
            if record.get("version") == opened.version:
                await self._send({**about, "unchanged": True}, opened=opened)
                return
            made = await self.streams.thumbnails.make(opened, record["side"])
        finally:
            opened.close()
        about.update(name=opened.name, size=opened.size)
        if made is None:
            # The phone draws a tile with the file's type instead.
            await self._send({**about, "none": True}, opened=opened)
            return
        await self._send(
            {
                **about,
                "kind": made.kind,
                "mime": made.mime,
                "width": made.width,
                "height": made.height,
                "duration_ms": made.duration_ms,
                "sha256": hashlib.sha256(made.data).hexdigest(),
            },
            made.data,
            opened=opened,
        )

    async def _send(
        self,
        header: dict[str, Any],
        body: bytes = b"",
        *,
        opened: OpenFile | None = None,
        continuation: bool = False,
    ) -> None:
        head = json.dumps(header, separators=(",", ":"), ensure_ascii=False).encode()
        assert len(head) <= MAX_RECORD
        await self.sending.acquire()
        # Drawing a thumbnail, hashing a file or waiting behind another frame can outlast
        # the phone's access. Only consecutive blocks may share a recent check.
        try:
            if opened and (not continuation or time.monotonic() - opened.checked > RECHECK_SECONDS):
                await asyncio.to_thread(self._check, opened)
        except BaseException:
            self.sending.release()
            raise
        # A frame goes out whole or the connection ends. The phone reads the next frame right
        # after this one, so a cancelled request must not leave half of it on the wire. Its
        # own task, which holds the turn to send, finishes it.
        self.frame = asyncio.create_task(
            self._frame(memoryview(struct.pack(">II", len(head), len(body)) + head + body))
        )
        self.frame.add_done_callback(lambda _frame: self.sending.release())
        if not await asyncio.shield(self.frame):
            raise ConnectionError("file_stream_ended")

    async def _frame(self, view: memoryview) -> bool:
        """Write one frame; False once the connection can't take it, which closes it."""
        try:
            for start in range(0, len(view), PIECE):
                self.tls.send(bytes(view[start : start + PIECE]))
                await self._flush()
        except (OSError, ValueError):
            self.writer.close()
            return False
        return True

    async def _flush(self) -> None:
        if wire := self.tls.drain():
            self.writer.write(wire)
        await asyncio.wait_for(self.writer.drain(), STALLED_SECONDS)


def _close_opened(future: asyncio.Future[OpenFile]) -> None:
    if not future.cancelled() and future.exception() is None:
        future.result().close()
