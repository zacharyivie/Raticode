"""Unexpected failures in API handlers are answered and logged; user errors stay quiet."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from gofer.ui.routes import RouteRequest
from gofer.ui.server import GoferUiRequestHandler
from tests.unit.test_ui_server import _request


def _break(monkeypatch: pytest.MonkeyPatch, error: BaseException, *, after_response: bool = False):
    # GET /api/workflows is a route-table handler; errors its route doesn't map reach
    # the central handler, as they did from the old if-chain.
    def handler(self: GoferUiRequestHandler, _request: RouteRequest) -> None:
        if after_response:
            self._send_json({"partial": True})
        raise error

    monkeypatch.setattr(GoferUiRequestHandler, "_workflows_list", handler)


def test_an_unexpected_error_gets_a_500_and_a_logged_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.DEBUG, logger="gofer")
    _break(monkeypatch, KeyError("missing-key"))
    result = _request(tmp_path, "GET", "/api/workflows?token=query-secret")
    assert result.status == 500
    assert "Settings > Developer" in json.loads(result.body)["error"]
    [record] = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert record.getMessage() == "Unexpected error answering GET /api/workflows"
    assert record.exc_info and record.exc_info[0] is KeyError
    assert "query-secret" not in record.getMessage(), "the query string is not logged"


def test_a_rejected_request_is_a_quiet_400(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.DEBUG, logger="gofer")
    _break(monkeypatch, ValueError("title 'my private plans' is too long"))
    result = _request(tmp_path, "GET", "/api/workflows")
    assert result.status == 400
    assert [(r.levelno, r.getMessage()) for r in caplog.records if r.name == "gofer.ui.server"] == [
        (logging.DEBUG, "Rejected GET /api/workflows with 400 (ValueError)")
    ]


def test_an_error_after_the_response_started_is_logged_without_a_second_response(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.DEBUG, logger="gofer")
    _break(monkeypatch, RuntimeError("late failure"), after_response=True)
    result = _request(tmp_path, "GET", "/api/workflows")
    assert result.status == 200
    assert json.loads(result.body) == {"partial": True}
    assert [r.levelno for r in caplog.records if r.name == "gofer.ui.server"] == [logging.ERROR]


def test_a_client_that_disconnects_is_not_logged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.DEBUG, logger="gofer")
    _break(monkeypatch, BrokenPipeError())
    with pytest.raises(BrokenPipeError):  # handle() ends these quietly in the real server.
        _request(tmp_path, "GET", "/api/workflows")
    assert not [r for r in caplog.records if r.name == "gofer.ui.server"]


@pytest.mark.parametrize(
    ("error", "level"),
    [
        (PermissionError(13, "Permission denied"), logging.WARNING),
        (ValueError("bad model"), logging.DEBUG),
    ],
)
def test_failed_settings_saves_are_logged_only_when_not_the_requests_fault(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error: Exception,
    level: int,
):
    from gofer.ui import server as server_module

    def save(_provider: str, _body: dict[str, object]) -> None:
        raise error

    monkeypatch.setattr(server_module, "save_provider_preference", save)
    caplog.set_level(logging.DEBUG, logger="gofer")
    result = _request(tmp_path, "POST", "/api/provider/settings", body={"provider": "codex"})
    assert result.status == 400
    [record] = [r for r in caplog.records if r.name == "gofer.ui.server"]
    assert record.levelno == level
    assert record.getMessage().startswith("Saving provider settings")
    assert (record.exc_info is not None) == (level == logging.WARNING)


def test_a_poll_that_finds_the_database_busy_gets_a_quiet_503_with_retry_after(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    """Rem's board read meets another connection's lock past its whole wait: the app is
    told to ask again, and the log gets one line, not an unexpected-error traceback."""
    import sqlite3

    from gofer.ui.rem_home_store import RemHomeStore

    store = RemHomeStore(tmp_path / "rem")
    store.busy_timeout = 0.05
    store.lock_wait = 0.2

    def kanban_view(self: GoferUiRequestHandler, _request: RouteRequest) -> dict[str, object]:
        with store.read() as db:
            return {"tickets": db.execute("SELECT count(*) FROM tasks").fetchone()[0]}

    monkeypatch.setattr(GoferUiRequestHandler, "_kanban_view", kanban_view)
    # No connection locks the store exclusively while its idle connection has the log open.
    store.close()
    holder = sqlite3.connect(store.path, timeout=0, isolation_level=None)
    holder.execute("PRAGMA locking_mode=EXCLUSIVE")
    holder.execute("BEGIN EXCLUSIVE")
    caplog.set_level(logging.DEBUG, logger="gofer")
    try:
        result = _request(tmp_path, "GET", "/api/rem/kanban?known=v1")
    finally:
        holder.close()

    assert result.status == 503
    assert ("Retry-After", "5") in result.headers
    assert "busy" in json.loads(result.body)["error"]
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    busy = "GET /api/rem/kanban found its database busy; answered 503"
    assert [(r.name, r.levelno, r.getMessage()) for r in warnings] == [
        ("gofer.ui.server", logging.WARNING, busy)
    ], "one warning, naming the path and not its query string"
    assert not [r for r in caplog.records if r.exc_info]
    assert not [r for r in caplog.records if "Unexpected error" in r.getMessage()]

    # Once the lock is gone the same poll answers.
    assert _request(tmp_path, "GET", "/api/rem/kanban").status == 200


class _Devices:
    """The paired-device service, answering a phone-sync poll or failing to."""

    application = None

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error

    def action(self, body: dict[str, object]) -> dict[str, object]:
        if self.error is not None:
            raise self.error
        return {"action": body.get("action"), "threads": []}


@pytest.mark.parametrize("error", [BrokenPipeError, ConnectionAbortedError, ConnectionResetError])
def test_an_app_that_goes_away_during_a_device_action_is_not_logged(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error: type[OSError],
):
    """A window reload closed the socket while workspace_poll answered: the server used
    to log "Device action workspace_poll failed" with a traceback, as for a storage
    failure, and then write an error to the closed socket."""
    from tests.unit import test_ui_server

    server = test_ui_server._fake_server(tmp_path)
    server.devices = _Devices()
    monkeypatch.setattr(test_ui_server, "_fake_server", lambda *a, **kw: server)
    written: list[object] = []

    def gone(self: GoferUiRequestHandler, payload: object, *args: object, **kwargs: object):
        written.append(payload)
        raise error(32, "Broken pipe")

    monkeypatch.setattr(GoferUiRequestHandler, "_send_json", gone)
    caplog.set_level(logging.DEBUG, logger="gofer")
    with pytest.raises(error):  # handle() ends these quietly in the real server.
        _request(tmp_path, "POST", "/api/devices", body={"action": "workspace_poll"})
    assert written == [{"action": "workspace_poll", "threads": []}], "no second answer"
    assert not [r for r in caplog.records if r.name == "gofer.ui.server"]


def test_a_device_storage_failure_still_logs_its_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    from tests.unit import test_ui_server

    server = test_ui_server._fake_server(tmp_path)
    server.devices = _Devices(PermissionError(13, "Permission denied"))
    monkeypatch.setattr(test_ui_server, "_fake_server", lambda *a, **kw: server)
    caplog.set_level(logging.DEBUG, logger="gofer")
    result = _request(tmp_path, "POST", "/api/devices", body={"action": "workspace_poll"})
    assert result.status == 400
    [record] = [r for r in caplog.records if r.name == "gofer.ui.server"]
    assert (record.levelno, record.getMessage()) == (
        logging.WARNING,
        "Device action workspace_poll failed",
    )
    assert record.exc_info is not None and record.exc_info[0] is PermissionError
