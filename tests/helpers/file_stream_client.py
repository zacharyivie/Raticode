"""A paired phone's side of a file stream, for tests and the file stream benchmark."""

from __future__ import annotations

import asyncio
import hashlib
import json
import struct
from typing import Any
from uuid import uuid4

from cryptography import x509

from gofer.devices.binding import SessionBinding
from gofer.devices.framing import encode_record, strict_json
from gofer.devices.registry import DeviceRegistry
from gofer.devices.tls import FILES_ALPN, DeviceTLS, certificate_pin


def pair(desktop: DeviceRegistry, peer: str, certificate: bytes) -> str:
    """Pair the phone with this ID and certificate as a controller, as the user would."""
    pin = pin_of(certificate)
    desktop.propose(peer, pin, "controller", desktop.clock() + 300)
    desktop.confirm(peer, pin.hex())
    desktop.acknowledge(
        peer,
        pin,
        "controller",
        {"type": "session.ready_ack", "device_id": peer, "trust_revision": 1},
    )
    return peer


def pin_of(certificate: bytes) -> bytes:
    return certificate_pin(x509.load_pem_x509_certificate(certificate))


class FileStreamClient:
    """One connection. ``ask`` sends a request; ``answers`` collects all of its frames."""

    def __init__(self, phone: DeviceRegistry, desktop: DeviceRegistry, port: int) -> None:
        self.phone, self.desktop, self.port = phone, desktop, port
        self.pin = pin_of(desktop.identity.certificate)
        self.alpn = FILES_ALPN
        self.number = 0
        self.received = 0
        self._buffer = bytearray()

    async def __aenter__(self) -> FileStreamClient:
        self.reader, self.writer = await asyncio.open_connection("127.0.0.1", self.port)
        self.tls = DeviceTLS(
            certificate_pem=self.phone.identity.certificate,
            private_key_pem=self.phone.identity.private_key,
            peer_pin=self.pin,
            server=False,
            alpn=self.alpn,
        )
        binding = SessionBinding(
            str(uuid4()),
            "resume",
            self.phone.identity.device_id,
            self.desktop.identity.device_id,
            "controller",
        ).record()
        try:
            self.tls.feed(b"")
            await self._flush()
            while not self.tls.handshake_complete:
                await self._more()
            self.tls.send(encode_record(binding))
            await self._flush()
            size = struct.unpack(">I", await self._exactly(4))[0]
            assert strict_json(await self._exactly(size)) == binding
        except BaseException:
            self.writer.close()
            raise
        return self

    async def __aexit__(self, *_: object) -> None:
        self.writer.close()

    async def _flush(self) -> None:
        if wire := self.tls.drain():
            self.writer.write(wire)
        await self.writer.drain()

    async def _more(self) -> None:
        data = await asyncio.wait_for(self.reader.read(65536), 20)
        if not data:
            raise ConnectionError("closed")
        self.received += len(data)
        self.tls.feed(data)
        while chunks := self.tls.receive():
            self._buffer += b"".join(chunks)
        await self._flush()

    async def _exactly(self, size: int) -> bytes:
        while len(self._buffer) < size:
            await self._more()
        taken = bytes(self._buffer[:size])
        del self._buffer[:size]
        return taken

    async def ask(self, op: str, **fields: Any) -> int:
        self.number += 1
        number = fields.pop("id", self.number)
        self.tls.send(encode_record({"op": op, "id": number, **fields}))
        await self._flush()
        return int(number)

    async def frame(self) -> tuple[dict[str, Any], bytes]:
        head, body = struct.unpack(">II", await self._exactly(8))
        header = json.loads(await self._exactly(head))
        data = await self._exactly(body)
        if "sha256" in header and data:
            assert hashlib.sha256(data).hexdigest() == header["sha256"]
        return header, data

    async def answers(self, *numbers: int) -> dict[int, list[tuple[dict[str, Any], bytes]]]:
        """Every frame of these requests, in the order each arrived."""
        found: dict[int, list[tuple[dict[str, Any], bytes]]] = {n: [] for n in numbers}
        waiting = set(numbers)
        while waiting:
            header, data = await self.frame()
            found.setdefault(header["id"], []).append((header, data))
            if header.get("end") or not header["ok"]:
                waiting.discard(header["id"])
        return found

    async def call(self, op: str, **fields: Any) -> tuple[dict[str, Any], bytes]:
        """One request's last header, and its body joined."""
        number = await self.ask(op, **fields)
        frames = (await self.answers(number))[number]
        return frames[-1][0], b"".join(data for _, data in frames)
