"""A real desktop listener for the phone's file stream test (FileStreamsInteropTest.kt).

Run with the phone's certificate; prints one JSON line with the port, the pairing and the
files to read, then takes one command per line: ``change`` rewrites the small file, ``cut``
drops every connection, and ``counts`` prints how many streams were opened. Every
connection is delayed by ``--delay`` milliseconds each way. Nothing outside the given folder
is touched and no provider runs.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sys
from pathlib import Path

from tests.unit.test_device_file_streams import LARGE, Desk


class Link:
    """A local TCP proxy with a delay each way and, when set, a rate, as a network has."""

    def __init__(self, port: int, delay: float, bytes_per_second: float | None = None) -> None:
        self.port, self.delay = port, delay
        self.seconds_per_byte = 1 / bytes_per_second if bytes_per_second else 0.0
        self.opened = 0
        self.writers: set[asyncio.StreamWriter] = set()

    async def start(self) -> int:
        server = await asyncio.start_server(self._accept, "127.0.0.1", 0)
        self.server = server
        return int(server.sockets[0].getsockname()[1])

    async def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.opened += 1
        other_reader, other_writer = await asyncio.open_connection("127.0.0.1", self.port)
        self.writers |= {writer, other_writer}
        await asyncio.gather(self._pump(reader, other_writer), self._pump(other_reader, writer))
        self.writers -= {writer, other_writer}

    async def _pump(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        loop = asyncio.get_running_loop()
        # Bounded by bytes in flight, so the delay adds time without limiting the rate.
        queue: asyncio.Queue[tuple[float, bytes]] = asyncio.Queue(512)

        async def send() -> None:
            while True:
                due, data = await queue.get()
                if (wait := due - loop.time()) > 0:
                    await asyncio.sleep(wait)
                if not data:
                    writer.close()
                    return
                writer.write(data)
                await writer.drain()

        async def receive() -> None:
            data = b"start"
            free = 0.0
            while data:
                try:
                    data = await reader.read(65536)
                except OSError:
                    data = b""
                free = max(free, loop.time()) + len(data) * self.seconds_per_byte
                await queue.put((free + self.delay, data))

        await asyncio.gather(send(), receive(), return_exceptions=True)

    def cut(self) -> None:
        for writer in list(self.writers):
            writer.transport.abort()


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("certificate", type=Path)
    parser.add_argument("--delay", type=float, default=0.0)
    options = parser.parse_args()
    desk = Desk(options.folder, options.certificate.read_bytes())
    large = os.urandom(LARGE)
    sources = {
        "large": desk.project_file("film.mp4", large),
        "small": desk.project_file("note.txt", b"hello"),
        "secret": desk.project_file(".env", b"TOKEN=1"),
    }
    async with desk.listening():
        link = Link(desk.port, options.delay / 1000)
        ready = {
            "port": await link.start(),
            "desktop": desk.desktop.identity.device_id,
            "phone": desk.peer,
            "pin": desk.pin.hex(),
            "sources": sources,
            "size": LARGE,
            "sha256": hashlib.sha256(large).hexdigest(),
        }
        print(json.dumps(ready), flush=True)
        while command := (await asyncio.to_thread(sys.stdin.readline)).strip():
            if command == "change":
                (desk.root / "note.txt").write_bytes(b"changed")
            elif command == "cut":
                link.cut()
            print(json.dumps({"opened": link.opened}), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
