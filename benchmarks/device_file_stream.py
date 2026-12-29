"""How long a paired phone waits for a desktop file: file events against file streams.

Runs a real desktop listener and a phone's side of both protocols in one process, through a
local proxy that adds each network's round trip and rate. Before file streams a phone had to
download a whole file before it could show any of it, 16 KiB for each round trip. The phone's
own work isn't in either number: before, each chunk was also a journal save on the phone.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from gofer.devices.binding import SessionBinding  # noqa: E402
from gofer.devices.framing import Frame, OrderedFrames, Records, encode_record  # noqa: E402
from gofer.devices.lan import packet, read_frame  # noqa: E402
from gofer.devices.thumbnails import TOKEN_ENV, URL_ENV  # noqa: E402
from gofer.devices.tls import DeviceTLS  # noqa: E402
from tests.helpers.file_stream_client import FileStreamClient  # noqa: E402
from tests.helpers.file_stream_desktop import Link  # noqa: E402
from tests.unit.test_device_application import event  # noqa: E402
from tests.unit.test_device_file_streams import Desk  # noqa: E402

MB = 1024 * 1024
# Name, round trip in milliseconds, megabits a second.
NETWORKS = (("this computer", 0, None), ("Wi-Fi", 4, 300), ("Tailscale", 40, 50))
VIDEO = 8 * MB
LARGE = 64 * MB


class EventPhone:
    """The phone's side of a session, as every phone app before file streams used it."""

    def __init__(self, desk: Desk, port: int) -> None:
        self.desk, self.port = desk, port
        self.session = str(uuid4())
        self.index = 0
        self.sequence = 5000
        self.waiting: list[dict[str, Any]] = []

    async def __aenter__(self) -> EventPhone:
        phone, desktop = self.desk.phone.identity, self.desk.desktop.identity
        self.reader, self.writer = await asyncio.open_connection("127.0.0.1", self.port)
        self.tls = DeviceTLS(
            certificate_pem=phone.certificate,
            private_key_pem=phone.private_key,
            peer_pin=self.desk.pin,
            server=False,
        )
        self.frames = OrderedFrames(self.session, "resume", "responder_to_initiator")
        self.records = Records()
        self.tls.feed(b"")
        await self._flush()
        while not self.tls.handshake_complete:
            await self._more()
        binding = SessionBinding(
            self.session, "resume", phone.device_id, desktop.device_id, "controller"
        ).record()
        await self.send(binding)
        while (record := await self.next()).get("type") != "session.ready":
            pass
        await self.send(
            {
                "type": "session.ready_ack",
                "device_id": phone.device_id,
                "trust_revision": record["trust_revision"],
            }
        )
        # The desktop sends its outbox after the phone says how far it has come.
        await self.send(
            event("sync.request", 4999, thread_id=None, payload={"after_sequence": 0, "limit": 100})
        )
        return self

    async def __aexit__(self, *_: object) -> None:
        self.writer.close()

    async def _flush(self) -> None:
        wire = self.tls.drain()
        for start in range(0, len(wire), 2048):
            part = wire[start : start + 2048]
            frame = Frame(self.session, "resume", "initiator_to_responder", self.index, part)
            self.writer.write(packet(frame.encode()))
            self.index += 1
        await self.writer.drain()

    async def _more(self) -> None:
        frame = await asyncio.wait_for(read_frame(self.reader), 20)
        self.tls.feed(self.frames.accept(frame, now=time.monotonic()))
        while chunks := self.tls.receive():
            for chunk in chunks:
                self.waiting += self.records.feed(chunk)
        await self._flush()

    async def next(self) -> dict[str, Any]:
        while not self.waiting:
            await self._more()
        return self.waiting.pop(0)

    async def send(self, record: dict[str, Any]) -> None:
        self.tls.send(encode_record(record))
        await self._flush()

    async def download(self, offer: dict[str, Any], thread: str) -> bytes:
        """Ask for the file, then acknowledge each chunk to get the next."""

        async def tell(kind: str, **payload: Any) -> None:
            self.sequence += 1
            sent = {"file_id": offer["file_id"], **payload}
            await self.send(event(kind, self.sequence, thread_id=thread, payload=sent))

        await tell("file.request")
        data = bytearray()
        while True:
            record = await self.next()
            if record.get("type") == "error":
                raise RuntimeError(record["payload"])
            if record.get("type") != "file.chunk":
                continue
            chunk = record["payload"]
            data += base64.urlsafe_b64decode(chunk["data"] + "=" * (-len(chunk["data"]) % 4))
            if chunk["eof"]:
                assert hashlib.sha256(data).hexdigest() == offer["sha256"]
                return bytes(data)
            await tell("file.status", state="receiving", received_size=len(data))


class Window(BaseHTTPRequestHandler):
    """Stands in for the desktop window, which draws thumbnails: 25 KB, at once."""

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        about = {"mime": "image/webp", "width": 480, "height": 270, "duration_ms": 9000}
        self.send_header("X-Thumbnail", json.dumps(about))
        self.end_headers()
        self.wfile.write(os.urandom(25_000))

    def log_message(self, *_: object) -> None:
        pass


async def measure(folder: Path, rtt: float, megabits: float | None) -> dict[str, float]:
    desk = Desk(folder)
    found: dict[str, float] = {}

    async def timed(name: str, work: Any) -> Any:
        started = time.perf_counter()
        result = await work
        found[name] = round((time.perf_counter() - started) * 1000, 1)
        return result

    async with desk.listening():
        rate = megabits * 1e6 / 8 if megabits else None
        link = Link(desk.port, rtt / 2000, rate)
        port = await link.start()
        video = desk.project_file("clip.mp4", os.urandom(VIDEO))
        # Before: the whole file has to arrive before the phone shows anything of it.
        source = {key: value for key, value in video.items() if key != "kind"}
        offered = desk.send("desktop.action", "files.open", source)["value"]
        thread = offered["thread_id"]
        offer = next(
            e["payload"]
            for e in desk.app.pending(desk.peer, limit=1000)
            if e["type"] == "file.offer" and e["payload"]["file_id"] == offered["file_id"]
        )
        async with EventPhone(desk, port) as phone:
            await timed("before_ms", phone.download(offer, thread))
        # After: a thumbnail, the video's first part, a seek, and the whole file.
        async with FileStreamClient(desk.phone, desk.desktop, port) as stream:
            await timed("thumbnail_ms", stream.call("thumb", source=video, side=480))
            opened, _ = await stream.call("open", source=video)

            async def start() -> None:
                again, _ = await stream.call("open", source=video)
                await stream.call("read", file=again["id"], offset=0, length=512 * 1024)

            await timed("video_start_ms", start())
            seek = stream.call("read", file=opened["id"], offset=6 * MB, length=512 * 1024)
            await timed("seek_ms", seek)
            await timed("whole_ms", stream.call("read", file=opened["id"], offset=0, length=VIDEO))
            large = desk.project_file("film.mp4", os.urandom(LARGE))
            if rate is None or megabits and megabits > 100:
                big, _ = await stream.call("open", source=large)
                await timed("large_ms", stream.call("read", file=big["id"], offset=0, length=LARGE))
    if megabits:
        found["network_floor_ms"] = round(VIDEO * 8 / megabits / 1000 + rtt, 1)
    desk.desktop.close()
    desk.phone.close()
    return found


async def main() -> None:
    server = HTTPServer(("127.0.0.1", 0), Window)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    os.environ[URL_ENV] = f"http://127.0.0.1:{server.server_port}/thumbnail"
    os.environ[TOKEN_ENV] = "benchmark"
    results = {}
    with tempfile.TemporaryDirectory(prefix="file-stream-") as folder:
        for name, rtt, megabits in NETWORKS:
            place = Path(folder) / name.replace(" ", "-")
            place.mkdir()
            results[name] = {"rtt_ms": rtt, "megabits": megabits} | await measure(
                place, rtt, megabits
            )
    print(json.dumps({"video_bytes": VIDEO, "large_bytes": LARGE, "networks": results}, indent=2))
    server.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
