"""A threaded HTTP server that refuses connections once its handler threads are all busy.

The UI server, the webhook listener and the turn tool server each give every
connection its own thread. Without a cap, callers that open connections and never
finish them pile up threads. This server takes a slot before it starts a thread and
closes the connection at once when none is free, so the accept loop never waits.
"""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


class BoundedThreadingHTTPServer(ThreadingHTTPServer):
    """Runs at most ``max_handlers`` connections at once and closes the rest unread.

    ``request_timeout``, when given, is set on each accepted socket so a caller that
    stops sending can't hold its slot past that many idle seconds.
    """

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_class: type[BaseHTTPRequestHandler],
        *,
        max_handlers: int,
        request_timeout: float | None = None,
    ) -> None:
        if max_handlers < 1:
            raise ValueError("max_handlers must be at least 1")
        self._handler_slots = threading.BoundedSemaphore(max_handlers)
        self._request_timeout = request_timeout
        super().__init__(server_address, handler_class)

    def process_request(self, request: Any, client_address: Any) -> None:
        # Refuse before ThreadingMixIn makes a thread. The accept loop never waits.
        if not self._handler_slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            if self._request_timeout is not None:
                request.settimeout(self._request_timeout)
            super().process_request(request, client_address)
        except BaseException:
            self._handler_slots.release()
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._handler_slots.release()
