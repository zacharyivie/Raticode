"""Small pictures of desktop files for a paired phone, made by the desktop window.

The window's Chromium draws each file in a hidden, sandboxed page with no network
(``frontend/electron/file-thumbnails.cjs``): a picture scaled down, a video's early frame, a
PDF's first page, an HTML page with scripts off, or the start of a text file. This side
chooses what kind a file is, keeps the results and shares one drawing between requests.

The window opens the file itself, so it gets the device and inode this side checked and
draws nothing else. Files no one can draw, and any file while the window isn't running,
have no thumbnail; the phone shows a tile with the file's type.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

from gofer.ui.brain_pdf import first_page
from gofer.utils.atomic_output import replace_file
from gofer.utils.process import credential_env

if TYPE_CHECKING:
    from gofer.devices.file_streams import OpenFile

logger = logging.getLogger(__name__)

URL_ENV = "GOFER_THUMBNAIL_URL"
TOKEN_ENV = "GOFER_THUMBNAIL_TOKEN"
_URL = re.compile(r"http://127\.0\.0\.1:\d{1,5}/thumbnail")
# Part of every cache key: raise it when the window draws files differently.
DRAWING = 1
MAX_BYTES = 8 * 1024 * 1024
CACHE_BYTES = 256 * 1024 * 1024
TIMEOUT = 30.0
# How long a file that couldn't be drawn isn't tried again.
FAILED_SECONDS = 600.0
TEXT_BYTES = 6000

_KINDS = {
    "image": "png jpg jpeg gif webp bmp avif ico svg",
    "video": "mp4 m4v mov webm ogv mkv avi 3gp",
    "pdf": "pdf",
    "html": "html htm",
    "text": "txt md markdown log rst csv tsv js jsx mjs cjs ts tsx py rb go rs java kt kts swift "
    "c cc cpp h hpp cs sh bash zsh fish sql css scss vue php lua rattish json jsonl yaml yml "
    "toml xml diff patch ini cfg conf",
}
KIND_OF = {extension: kind for kind, names in _KINDS.items() for extension in names.split()}


@dataclass(frozen=True)
class Thumbnail:
    kind: str
    mime: str
    width: int
    height: int
    duration_ms: int
    data: bytes


def _whole(value: Any, limit: int) -> int:
    number = int(value)
    if not 0 <= number <= limit:
        raise ValueError("thumbnail_bounds")
    return number


def _decode(head: dict[str, Any], data: bytes, kind: str) -> Thumbnail:
    if head.get("mime") not in ("image/webp", "image/jpeg", "image/png") or not data:
        raise ValueError("thumbnail_type")
    return Thumbnail(
        kind,
        head["mime"],
        _whole(head.get("width"), 4096),
        _whole(head.get("height"), 4096),
        _whole(head.get("duration_ms") or 0, 2**53),
        data,
    )


class Thumbnails:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._lock = threading.Lock()
        self._making: dict[str, asyncio.Task[Thumbnail | None]] = {}
        self._failed: dict[str, float] = {}

    async def make(self, opened: OpenFile, side: int) -> Thumbnail | None:
        """A picture of ``opened`` at most ``side`` pixels wide and high, or None."""
        kind = KIND_OF.get(opened.name.rpartition(".")[2].lower())
        if kind is None or opened.size == 0:
            return None
        key = hashlib.sha256(f"{DRAWING}:{opened.version}:{kind}:{side}".encode()).hexdigest()
        if found := await asyncio.to_thread(self._load, key, kind):
            return found
        if time.monotonic() < self._failed.get(key, 0.0):
            return None
        task = self._making.get(key)
        if task is None:
            # Its own descriptor: the phone may leave, and close its file, before this is done.
            descriptor = os.dup(opened.fd)
            task = asyncio.create_task(
                asyncio.to_thread(self._draw, key, opened, descriptor, kind, side)
            )
            self._making[key] = task
            task.add_done_callback(lambda _task: self._making.pop(key, None))
        # Shared with other requests for the same file, so one that leaves doesn't stop it.
        return await asyncio.shield(task)

    @staticmethod
    def _request(opened: OpenFile, descriptor: int, kind: str, side: int) -> dict[str, Any]:
        request: dict[str, Any] = {"kind": kind, "side": side}
        if kind == "text":
            # Read here, where the descriptor is, so the window opens no file at all.
            data = os.pread(descriptor, TEXT_BYTES, 0)
            if b"\0" in data:
                raise ValueError("not_text")
            return {**request, "text": data.decode("utf-8", "replace")}
        if kind == "pdf":
            return {**request, **first_page(descriptor)}
        # Strings: a device or inode number may not fit a JavaScript number.
        return {
            **request,
            "path": str(opened.target.path),
            "dev": str(opened.info.st_dev),
            "ino": str(opened.info.st_ino),
        }

    def _draw(
        self, key: str, opened: OpenFile, descriptor: int, kind: str, side: int
    ) -> Thumbnail | None:
        url, token = os.environ.get(URL_ENV, ""), credential_env(TOKEN_ENV)
        try:
            if not _URL.fullmatch(url) or not token:
                return None
            made = _decode(*_post(url, token, self._request(opened, descriptor, kind, side)), kind)
        except (OSError, URLError, ValueError, KeyError, TypeError) as exc:
            if isinstance(exc, HTTPError):
                exc.close()
            logger.debug("No thumbnail for a %s file: %s", kind, type(exc).__name__)
            with self._lock:
                now = time.monotonic()
                self._failed = {k: t for k, t in self._failed.items() if t > now}
                self._failed[key] = now + FAILED_SECONDS
            return None
        finally:
            os.close(descriptor)
        self._save(key, made)
        return made

    # Cache ---------------------------------------------------------------------------

    def _load(self, key: str, kind: str) -> Thumbnail | None:
        path = self.folder / key
        try:
            head, _, data = path.read_bytes().partition(b"\n")
            made = _decode(json.loads(head), data, kind)
            os.utime(path)
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return made

    def _save(self, key: str, made: Thumbnail) -> None:
        head = {
            "mime": made.mime,
            "width": made.width,
            "height": made.height,
            "duration_ms": made.duration_ms,
        }
        with self._lock:
            try:
                self.folder.mkdir(mode=0o700, exist_ok=True)
                replace_file(self.folder / key, json.dumps(head).encode() + b"\n" + made.data)
                self._trim()
            except OSError:
                logger.debug("Could not keep a thumbnail", exc_info=True)

    def _trim(self) -> None:
        """Remove the thumbnails used longest ago once they take too much room."""
        entries = [(entry.stat(), entry.path) for entry in os.scandir(self.folder)]
        total = sum(info.st_size for info, _ in entries)
        for info, path in sorted(entries, key=lambda item: item[0].st_mtime):
            if total <= CACHE_BYTES:
                return
            os.unlink(path)
            total -= info.st_size


def _post(url: str, token: str, request: dict[str, Any]) -> tuple[dict[str, Any], bytes]:
    sent = Request(
        url,
        json.dumps(request).encode(),
        {"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    with build_opener(ProxyHandler({})).open(sent, timeout=TIMEOUT) as response:
        head = json.loads(response.headers["X-Thumbnail"])
        data = response.read(MAX_BYTES + 1)
    if not isinstance(head, dict) or len(data) > MAX_BYTES:
        raise ValueError("thumbnail_answer")
    return head, data
