"""A paired phone reads desktop files of any size over its own file stream."""

import asyncio
import base64
import hashlib
import io
import json
import os
import threading
from collections.abc import Iterator
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DictionaryObject, NameObject, TextStringObject

from gofer.devices import file_streams, thumbnails
from gofer.devices.application import DeviceApplication
from gofer.devices.desktop_control import UPDATE_PHONE
from gofer.devices.pairing import Invitations
from gofer.devices.registry import DeviceRegistry, PairingError
from gofer.devices.service import DeviceListener
from gofer.devices.tls import ALPN
from tests.helpers.file_stream_client import FileStreamClient, pair, pin_of
from tests.helpers.stand_ins import MemorySecrets
from tests.unit.test_device_application import event
from tests.unit.test_device_desktop_control import Rem
from tests.unit.test_device_parity import parity

LARGE = 11 * 1024 * 1024 + 123


class Desk:
    """A desktop with a paired phone, a project and Rem's chat, on a real listener."""

    def __init__(self, tmp_path: Path, certificate: bytes | None = None) -> None:
        self.desktop = DeviceRegistry(tmp_path / "desktop", MemorySecrets(), initialize=True)
        self.phone = DeviceRegistry(tmp_path / "phone", MemorySecrets(), initialize=True)
        self.pin = pin_of(self.desktop.identity.certificate)
        phone = certificate or self.phone.identity.certificate
        self.peer = pair(self.desktop, self.phone.identity.device_id, phone)
        self.app = DeviceApplication(self.desktop)
        self.context, self.meta, self.shared, _ = parity(self.app, self.peer, tmp_path)
        self.root = Path(self.context["projects"][0]["root"])
        self.rem = self.app.desktop.rem = Rem(str(self.root))
        self.app.desktop.enable(self.peer, True)
        self.port = 0
        self._sequence = iter(range(10, 1000))

    def send(self, kind: str, op: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        sent = event(
            kind, next(self._sequence), thread_id=None, payload={"op": op, "params": params or {}}
        )
        replies = self.app.handle(self.peer, sent)
        parts = [r["payload"] for r in replies if r["type"] == "desktop.result"]
        if not parts or not parts[0]["ok"]:
            return parts[0] if parts else {"ok": False, **replies[-1]["payload"]}
        return {"ok": True, "value": json.loads("".join(part["body"] for part in parts))}

    def project_file(self, name: str, data: bytes) -> dict[str, Any]:
        (self.root / name).write_bytes(data)
        projects = self.send("desktop.read", "files.list")["value"]["projects"]
        project = next(p["project_id"] for p in projects if p["name"] == "Notes")
        return {"kind": "explorer", "project_id": project, "path": name}

    def link(self, path: Path) -> dict[str, Any]:
        identity = f"reply-{uuid4()}"
        self.rem.store.messages.append(
            {"id": identity, "role": "rem", "body": f"See [it](<{path}>).", "created_at": "t9"}
        )
        return {"kind": "link", "source": "rem", "message_id": identity, "href": str(path)}

    @asynccontextmanager
    async def listening(self) -> Any:
        listener = DeviceListener(self.desktop, Invitations(self.desktop), self.app)
        self.port = await listener.start()
        try:
            yield listener
        finally:
            await listener.close()

    def stream(self) -> FileStreamClient:
        return FileStreamClient(self.phone, self.desktop, self.port)


@pytest.fixture
def desk(tmp_path: Path) -> Iterator[Desk]:
    made = Desk(tmp_path)
    yield made
    made.desktop.close()
    made.phone.close()


async def test_a_file_over_the_old_limit_streams_whole_and_by_range(desk: Desk) -> None:
    data = os.urandom(LARGE)
    source = desk.project_file("film.mp4", data)
    async with desk.listening(), desk.stream() as stream:
        # The phone needn't wait for the file to open before it asks for its bytes.
        opened = await stream.ask("open", source=source)
        whole = await stream.ask("read", file=opened, offset=0, length=LARGE)
        found = await stream.answers(opened, whole)
        head = found[opened][0][0]
        assert (head["name"], head["size"], head["mime"]) == ("film.mp4", LARGE, "video/mp4")
        blocks = found[whole]
        assert max(len(body) for _, body in blocks) == file_streams.BLOCK
        assert [h["offset"] for h, _ in blocks] == list(range(0, LARGE, file_streams.BLOCK))
        assert b"".join(body for _, body in blocks) == data
        # A seek near the end reads only that part.
        last, body = await stream.call("read", file=opened, offset=LARGE - 50, length=4096)
        assert last["end"] is True and body == data[-50:]
        digest, _ = await stream.call("digest", file=opened)
        assert digest["sha256"] == hashlib.sha256(data).hexdigest()
        assert str(desk.root) not in json.dumps(head)
    # Nothing was copied into the desktop's file store for it.
    assert desk.desktop.db.execute("SELECT COUNT(*) FROM device_files").fetchone()[0] == 0


async def test_a_broken_stream_resumes_and_never_mixes_two_versions(desk: Desk) -> None:
    data = os.urandom(3 * file_streams.BLOCK)
    source = desk.project_file("report.pdf", data)
    async with desk.listening():
        async with desk.stream() as stream:
            opened = await stream.ask("open", source=source)
            first = (await stream.answers(opened))[opened][0][0]["version"]
            _, start = await stream.call("read", file=opened, offset=0, length=file_streams.BLOCK)
        async with desk.stream() as stream:
            opened = await stream.ask("open", source=source)
            assert (await stream.answers(opened))[opened][0][0]["version"] == first
            _, rest = await stream.call("read", file=opened, offset=len(start), length=LARGE)
            assert start + rest == data
            (desk.root / "report.pdf").write_bytes(b"new" * 200_000)
            refused, _ = await stream.call("read", file=opened, offset=0, length=10)
            assert (refused["ok"], refused["code"]) == (False, "changed")
            again, _ = await stream.call("open", source=source)
            assert again["version"] != first


async def test_a_small_request_overtakes_a_large_read_and_a_read_can_stop(desk: Desk) -> None:
    big = desk.project_file("big.bin", os.urandom(LARGE))
    small = desk.project_file("small.txt", b"hello")
    async with desk.listening(), desk.stream() as stream:
        large = await stream.ask("open", source=big)
        reading = await stream.ask("read", file=large, offset=0, length=LARGE)
        opened = await stream.ask("open", source=small)
        note = await stream.ask("read", file=opened, offset=0, length=5)
        seen = 0
        while True:
            header, body = await stream.frame()
            if header["id"] == note:
                assert body == b"hello"
                break
            seen += header["id"] == reading
        assert seen < LARGE // file_streams.BLOCK
        await stream.ask("cancel", id=reading)
        # The connection goes on after a cancelled read, which never reaches its end.
        after, _ = await stream.call("read", file=opened, offset=0, length=5)
        assert after["ok"]


async def test_a_read_stopped_partway_leaves_the_stream_in_step(desk: Desk) -> None:
    """Closing a video that is still loading doesn't break the file opened next."""
    big = desk.project_file("big.bin", os.urandom(LARGE))
    small = desk.project_file("small.txt", b"hello")
    async with desk.listening(), desk.stream() as stream:
        opened, _ = await stream.call("open", source=big)
        for _ in range(3):
            # More than the network holds while nothing is read, as when the phone is busy, so
            # the desktop waits partway through a frame.
            reads = [
                await stream.ask("read", file=opened["id"], offset=0, length=LARGE)
                for _ in range(2)
            ]
            await asyncio.sleep(0.5)
            for number in reads:
                await stream.ask("cancel", id=number)
            async with asyncio.timeout(8):
                # Every frame is parsed and checked against its hash on the way.
                note, _ = await stream.call("open", source=small)
                _, body = await stream.call("read", file=note["id"], offset=0, length=5)
            assert body == b"hello"


async def test_the_same_files_are_refused_as_before(desk: Desk, tmp_path: Path) -> None:
    secret = desk.project_file(".env", b"TOKEN=1")
    outside = tmp_path / "private.txt"
    outside.write_text("private")
    (desk.root / "escape.txt").symlink_to(outside)
    base = {k: secret[k] for k in ("kind", "project_id")}
    listed = desk.root / "plan.html"
    listed.write_text("<p>Plan</p>")
    link = desk.link(listed)
    sources = [
        secret,
        {**base, "path": "escape.txt"},
        {**base, "path": "../private.txt"},
        {**base, "path": str(outside)},
        desk.link(desk.root / ".env"),
        {**link, "href": str(desk.root / "other.html")},
        {"kind": "attachment", "message_id": "missing", "file_id": "missing"},
        {"kind": "reply", "message_id": link["message_id"], "position": 0},
        {"kind": "offer", "thread_id": str(uuid4()), "file_id": str(uuid4())},
    ]
    async with desk.listening(), desk.stream() as stream:
        for source in sources:
            for op, more in (("open", {}), ("thumb", {"side": 480})):
                answer, body = await stream.call(op, source=source, **more)
                assert not answer["ok"] and not body, (op, source)
                assert str(tmp_path) not in answer["detail"]
        allowed, _ = await stream.call("open", source=link)
        assert allowed["ok"]


async def test_only_a_paired_unlocked_allowed_phone_reads(desk: Desk) -> None:
    source = desk.project_file("big.bin", os.urandom(LARGE))
    async with desk.listening():
        async with desk.stream() as stream:
            desk.app.desktop.enable(desk.peer, False)
            refused, _ = await stream.call("open", source=source)
            assert refused["code"] == "unauthorized"
            desk.app.desktop.enable(desk.peer, True)
            opened = await stream.ask("open", source=source)
            await stream.answers(opened)
            desk.desktop.revoke(desk.peer)
            refused, _ = await stream.call("open", source=source)
            assert not refused["ok"]
        with pytest.raises((ConnectionError, OSError, PairingError, ValueError)):
            async with desk.stream():
                pytest.fail("an unpaired phone connected")


async def test_a_thumbnail_is_withheld_if_phone_access_ends_while_drawing(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = desk.project_file("note.txt", b"private")

    async def draw(opened: file_streams.OpenFile, side: int) -> thumbnails.Thumbnail:
        desk.app.desktop.enable(desk.peer, False)
        return thumbnails.Thumbnail("text", "image/png", 1, 1, 0, b"preview")

    monkeypatch.setattr(desk.app.streams.thumbnails, "make", draw)
    async with desk.listening(), desk.stream() as stream:
        await stream.ask("thumb", source=source, side=480)
        with pytest.raises(ConnectionError):
            await stream.frame()


@pytest.mark.parametrize("op", ["read", "digest"])
async def test_an_open_file_still_requires_current_phone_access(desk: Desk, op: str) -> None:
    source = desk.project_file("note.txt", b"private")
    async with desk.listening(), desk.stream() as stream:
        opened, _ = await stream.call("open", source=source)
        handle = opened["id"]
        await stream.call("read", file=handle, offset=0, length=1)
        desk.app.desktop.enable(desk.peer, False)
        await stream.ask(op, file=handle, **({"offset": 1, "length": 2} if op == "read" else {}))
        with pytest.raises(ConnectionError):
            await stream.frame()


async def test_a_phone_that_leaves_isnt_logged_as_one_that_couldnt_sign_in(
    desk: Desk, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO", logger="gofer")
    async with desk.listening() as listener:
        async with desk.stream() as stream:
            await stream.call("open", source=desk.project_file("a.txt", b"a"))
            stream.writer.transport.abort()
        async with asyncio.timeout(5):
            while listener.connections:
                await asyncio.sleep(0.01)
    assert not [r.getMessage() for r in caplog.records if "connection over" in r.getMessage()]


async def test_reopening_a_stream_leaves_the_session_its_connection_allowance(desk: Desk) -> None:
    async with desk.listening() as listener:
        for _ in range(8):
            async with desk.stream():
                pass
        assert listener._allow("127.0.0.1")
        # A device that can't sign in still runs out.
        desk.desktop.revoke(desk.peer)
        for _ in range(8):
            with pytest.raises((ConnectionError, OSError, ValueError)):
                async with desk.stream():
                    pytest.fail("an unpaired phone connected")
        assert not listener._allow("127.0.0.1")


async def test_a_long_read_ends_when_the_phone_is_no_longer_allowed(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(file_streams, "RECHECK_SECONDS", 0.0)
    source = desk.project_file("big.bin", os.urandom(LARGE))
    async with desk.listening(), desk.stream() as stream:
        opened = await stream.ask("open", source=source)
        await stream.ask("read", file=opened, offset=0, length=LARGE)
        await stream.frame()
        await stream.frame()
        desk.app.desktop.enable(desk.peer, False)
        with pytest.raises(ConnectionError):
            for _ in range(2 * LARGE // file_streams.BLOCK):
                await stream.frame()


async def test_file_streams_and_sessions_dont_stand_in_for_each_other(desk: Desk) -> None:
    async with desk.listening():
        wrong = desk.stream()
        wrong.alpn = ALPN
        with pytest.raises((ConnectionError, OSError, ValueError)):
            async with wrong:
                pytest.fail("a session protocol opened a file stream")
        async with desk.stream() as stream:
            # An unknown request ends the connection instead of being guessed at.
            await stream.ask("read", file=1, offset=0, length=1, path="/etc/passwd")
            with pytest.raises(ConnectionError):
                await stream.frame()


async def test_reply_files_are_listed_without_copies_once_the_phone_streams(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    film = desk.root / "film.mp4"
    film.write_bytes(os.urandom(LARGE))
    desk.rem.store.messages += [
        {"id": "ask", "role": "user", "body": "Send it", "created_at": "t7", "source": "device"},
        {
            "id": "sent",
            "role": "rem",
            "body": "Here",
            "created_at": "t8",
            "reply_to": "ask",
            "files": [{"name": film.name, "size": LARGE, "path": str(film)}],
        },
    ]
    monkeypatch.setattr(desk.app.desktop, "_asked_by", lambda _peer, _message: True)

    def listed() -> dict[str, Any]:
        home = desk.send("desktop.read", "rem.home")["value"]
        found: dict[str, Any] = next(m for m in home["messages"] if m["id"] == "sent")["files"][0]
        return found

    # A phone that never opened a stream still sees the file it can't take.
    assert (listed()["size"], "position" in listed()) == (LARGE, False)
    link = desk.link(film)
    del link["kind"]
    assert desk.send("desktop.action", "files.link", link)["detail"] == UPDATE_PHONE
    async with desk.listening(), desk.stream() as stream:
        shown = listed()
        assert (shown["name"], shown["size"], shown["position"]) == ("film.mp4", LARGE, 0)
        assert str(desk.root) not in json.dumps(shown)
        source = {"kind": "reply", "message_id": "sent", "position": 0}
        opened, _ = await stream.call("open", source=source)
        assert opened["size"] == LARGE
    assert desk.desktop.db.execute("SELECT COUNT(*) FROM device_files").fetchone()[0] == 0


async def test_a_shared_thread_offers_files_of_any_size(desk: Desk) -> None:
    film = desk.root / "film.mp4"
    film.write_bytes(os.urandom(LARGE))
    thread = desk.shared["thread_id"]
    with pytest.raises(PairingError, match="scoped_file_unavailable"):
        desk.app.offer_file(desk.peer, thread, str(film))
    async with desk.listening(), desk.stream() as stream:
        offer = desk.app.offer_file(desk.peer, thread, str(film))["payload"]
        assert (offer["size"], offer["name"]) == (LARGE, "film.mp4")
        source = {"kind": "offer", "thread_id": thread, "file_id": offer["file_id"]}
        opened = await stream.ask("open", source=source)
        assert (await stream.answers(opened))[opened][0][0]["ok"]
        _, body = await stream.call("read", file=opened, offset=0, length=LARGE)
        assert hashlib.sha256(body).hexdigest() == offer["sha256"]
        # The offer was for that version of the file and that thread only.
        other, _ = await stream.call("open", source={**source, "thread_id": str(uuid4())})
        assert not other["ok"]
        film.write_bytes(b"changed")
        changed, _ = await stream.call("open", source=source)
        assert not changed["ok"]


async def test_offers_still_arrive_once_the_phone_may_not_use_raticode(desk: Desk) -> None:
    """A shared thread's own grant covers its files, by streams and by file events."""
    thread = desk.shared["thread_id"]
    note = desk.root / "note.txt"
    project = desk.project_file("note.txt", os.urandom(500))
    film = desk.root / "film.mp4"
    film.write_bytes(os.urandom(LARGE))

    def download(offer: dict[str, Any]) -> bytes:
        """As a phone without file streams does: ask, then acknowledge each chunk."""

        def tell(kind: str, **payload: Any) -> dict[str, Any]:
            sent = {"file_id": offer["file_id"], **payload}
            return desk.app.handle(
                desk.peer, event(kind, next(desk._sequence), thread_id=thread, payload=sent)
            )[-1]

        reply, data = tell("file.request"), b""
        while True:
            assert reply["type"] == "file.chunk", reply
            chunk = reply["payload"]
            data += base64.urlsafe_b64decode(chunk["data"] + "=" * (-len(chunk["data"]) % 4))
            if chunk["eof"]:
                return data
            reply = tell("file.status", state="receiving", received_size=len(data))

    async with desk.listening():
        async with desk.stream():
            pass
        earlier = desk.app.offer_file(desk.peer, thread, str(note))["payload"]
        desk.app.desktop.enable(desk.peer, False)
        # Offered before it was turned off, and after.
        for offer in (earlier, desk.app.offer_file(desk.peer, thread, str(note))["payload"]):
            data = download(offer)
            assert hashlib.sha256(data).hexdigest() == offer["sha256"]
        # One too large for file events is still offered, and read over a stream.
        large = desk.app.offer_file(desk.peer, thread, str(film))["payload"]
        async with desk.stream() as stream:
            source = {"kind": "offer", "thread_id": thread, "file_id": large["file_id"]}
            opened, _ = await stream.call("open", source=source)
            _, body = await stream.call("read", file=opened["id"], offset=0, length=LARGE)
            assert hashlib.sha256(body).hexdigest() == large["sha256"]
            # Nothing else is.
            other, _ = await stream.call("open", source=project)
            assert other["code"] == "unauthorized"


@pytest.mark.parametrize("kind", ["offer", "link"])
async def test_a_stream_stops_when_its_thread_is_no_longer_shared(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    monkeypatch.setattr(file_streams, "RECHECK_SECONDS", 0.0)
    thread = desk.shared["thread_id"]
    film = desk.root / "film.mp4"
    film.write_bytes(os.urandom(LARGE))
    project = desk.project_file("a.txt", b"a")
    async with desk.listening(), desk.stream() as stream:
        if kind == "offer":
            offer = desk.app.offer_file(desk.peer, thread, str(film))["payload"]
            source = {"kind": "offer", "thread_id": thread, "file_id": offer["file_id"]}
        else:
            workspace = desk.app.workspace
            shared = workspace.value(desk.peer, thread)
            assert shared
            workspace.exchange(
                desk.peer,
                desk.meta,
                [{"id": "film", "role": "assistant", "body": "[Watch](film.mp4)"}],
                desk.context,
                shared["revision"],
            )
            source = {
                "kind": "link",
                "source": "thread",
                "thread_id": thread,
                "message_id": "film",
                "href": "film.mp4",
            }
        opened, _ = await stream.call("open", source=source)
        assert opened["ok"]
        other, _ = await stream.call("open", source=project)
        number = await stream.ask("read", file=opened["id"], offset=0, length=LARGE)
        await stream.frame()
        desk.app.revoke_grant(desk.peer, thread)
        last, _ = (await stream.answers(number))[number][-1]
        assert (last["ok"], last["code"]) == (False, "not_found")
        # Only that file ended; the phone's other reads go on.
        ok, body = await stream.call("read", file=other["id"], offset=0, length=1)
        assert (ok["ok"], body) == (True, b"a")


# Thumbnails ------------------------------------------------------------------------------


@pytest.fixture
def window(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[dict[str, Any]]]:
    """A stand-in for the desktop window's thumbnail service."""
    asked: list[dict[str, Any]] = []

    class Service(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            asked.append({**request, "authorization": self.headers["Authorization"]})
            body = b"picture"
            broken = request.get("path", "").endswith("broken.png")
            self.send_response(422 if broken else 200)
            head = {"mime": "image/webp", "width": 480, "height": 270, "duration_ms": 9000}
            self.send_header("X-Thumbnail", json.dumps(head))
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_: Any) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Service)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv(thumbnails.URL_ENV, f"http://127.0.0.1:{server.server_port}/thumbnail")
    monkeypatch.setattr(thumbnails, "credential_env", lambda _name: "token")
    yield asked
    server.shutdown()
    server.server_close()


async def test_a_thumbnail_arrives_without_the_file(
    desk: Desk, window: list[dict[str, Any]]
) -> None:
    source = desk.project_file("film.mp4", os.urandom(LARGE))
    async with desk.listening(), desk.stream() as stream:
        before = stream.received
        first, body = await stream.call("thumb", source=source, side=480)
        assert body == b"picture"
        assert (first["kind"], first["width"], first["duration_ms"]) == ("video", 480, 9000)
        assert stream.received - before < 2048
        # Drawn once, then kept on the computer; the phone's own copy stays good by version.
        again, _ = await stream.call("thumb", source=source, side=480)
        assert again["ok"] and len(window) == 1
        same, body = await stream.call("thumb", source=source, side=480, version=first["version"])
        assert same["unchanged"] is True and body == b""
    # The window gets the file this side checked, so it draws that file or nothing.
    info = (desk.root / "film.mp4").stat()
    assert (window[0]["dev"], window[0]["ino"]) == (str(info.st_dev), str(info.st_ino))
    assert window[0]["authorization"] == "Bearer token"
    kept = list((desk.desktop.directory / "device-thumbnails").iterdir())
    assert len(kept) == 1 and kept[0].stat().st_mode & 0o077 == 0


async def test_files_without_a_picture_get_their_type_instead(
    desk: Desk, window: list[dict[str, Any]]
) -> None:
    async with desk.listening(), desk.stream() as stream:
        for name in ("data.zip", "broken.png"):
            source = desk.project_file(name, b"data")
            for _ in range(2):
                answer, body = await stream.call("thumb", source=source, side=480)
                assert answer["none"] is True and answer["size"] == 4 and body == b""
        # A file the window failed on isn't tried again at once.
        assert [Path(request["path"]).name for request in window] == ["broken.png"]
        await stream.call("thumb", source=desk.project_file("a.md", b"# Hi"), side=480)
        assert window[-1]["text"] == "# Hi" and "path" not in window[-1]


async def test_a_pdfs_first_page_reaches_the_window_without_its_scripts(
    desk: Desk, window: list[dict[str, Any]]
) -> None:
    writer = PdfWriter()
    for width in (300, 400):
        writer.add_blank_page(width=width, height=200)
    script = DictionaryObject(
        {
            NameObject("/S"): NameObject("/JavaScript"),
            NameObject("/JS"): TextStringObject("app.launchURL('https://example.com/');"),
        }
    )
    writer.root_object[NameObject("/OpenAction")] = script
    writer.pages[0][NameObject("/AA")] = DictionaryObject({NameObject("/O"): script})
    made = io.BytesIO()
    writer.write(made)
    assert b"/JavaScript" in made.getvalue()
    source = desk.project_file("report.pdf", made.getvalue())
    async with desk.listening(), desk.stream() as stream:
        answer, body = await stream.call("thumb", source=source, side=480)
        assert answer["kind"] == "pdf" and body == b"picture"
        broken = desk.project_file("bad.pdf", b"%PDF-1.4 nothing")
        assert (await stream.call("thumb", source=broken, side=480))[0]["none"] is True
    [request] = window
    assert (request["width"], request["height"], "path" in request) == (300, 200, False)
    page = base64.b64decode(request["data"])
    assert len(PdfReader(io.BytesIO(page)).pages) == 1
    assert b"/JavaScript" not in page and b"/JS" not in page and b"/AA" not in page


def test_the_oldest_thumbnails_make_way(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(thumbnails, "CACHE_BYTES", 1000)
    kept = thumbnails.Thumbnails(tmp_path / "kept")
    made = thumbnails.Thumbnail("image", "image/webp", 1, 1, 0, b"x" * 400)
    for number, name in enumerate("abc"):
        kept._save(name, made)
        os.utime(tmp_path / "kept" / name, (number, number))
    kept._save("d", made)
    assert sorted(p.name for p in (tmp_path / "kept").iterdir()) == ["c", "d"]
