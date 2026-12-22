"""Who a social proposal is recorded as: ``cli``, ``workflow:<source>`` or ``rem``, never you.

The CLI half runs ``Raticode social`` against a small recording backend and checks the
body it sends, and that bad input is refused before any request. The server half calls
``_dispatch_social_request`` on a bare request handler holding a real ``SocialService``
in a temporary folder, so the proposer rule is checked where the backend applies it.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pytest
from typer.testing import CliRunner

from gofer.cli.client import AGENT_SESSION_ENVS, ENV_AGENT_SESSION, write_api_files
from gofer.cli.main import app
from gofer.social.models import MAX_OPEN_PROPOSALS_PER_SOURCE
from gofer.social.service import SocialService
from gofer.ui.server import GoferUiRequestHandler
from tests.helpers.stand_ins import MemorySecrets
from tests.unit.test_social_posts import Clock, at, discord

CLEARED_ENV = (
    "RATICODE_URL",
    "RATICODE_SOCKET",
    "RATICODE_TOKEN",
    "RATICODE_TOKEN_FILE",
    "RATICODE_DATA_DIR",
    "GOFER_DATA_DIR",
    "RATICODE_NON_INTERACTIVE",
    *AGENT_SESSION_ENVS,
)
POST = {"title": "Release", "variants": [{"account_id": "acct-1", "text": "Raticode is out"}]}


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    # Tests run inside Rem sessions too, which set these; each test starts without them.
    for name in CLEARED_ENV:
        monkeypatch.delenv(name, raising=False)


# The CLI ----------------------------------------------------------------------------------


class Recorder:
    """A stand-in backend that keeps every request and answers with one stored post."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        recorder = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                recorder.requests.append(
                    {
                        "method": self.command,
                        "path": self.path,
                        "token": self.headers.get("Authorization"),
                        "body": json.loads(raw) if raw else None,
                    }
                )
                body = json.dumps(
                    {"id": "post-1a2b3c4d5e6f", "state": "proposed", "variants": []}
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = _answer
            do_POST = _answer

            def log_message(self, *args: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    @property
    def bodies(self) -> list[Any]:
        return [request["body"] for request in self.requests]


@pytest.fixture
def backend() -> Iterator[Recorder]:
    recorder = Recorder()
    threading.Thread(target=recorder.server.serve_forever, daemon=True).start()
    try:
        yield recorder
    finally:
        recorder.server.shutdown()
        recorder.server.server_close()


@pytest.fixture
def data(tmp_path: Path, backend: Recorder) -> Path:
    folder = tmp_path / "data"
    write_api_files(folder, url=backend.url, token="owner-token")
    return folder


def run(*args: str, stdin: str | None = None) -> tuple[int, Any]:
    result = CliRunner().invoke(app, [*args, "--format", "json"], input=stdin)
    if result.exception and not isinstance(result.exception, SystemExit):
        raise result.exception
    stdout = result.stdout.strip()
    return result.exit_code, json.loads(stdout) if stdout else None


def post_file(tmp_path: Path, content: Any = POST) -> Path:
    path = tmp_path / "post.json"
    path.write_text(content if isinstance(content, str) else json.dumps(content), "utf-8")
    return path


def refused(code: int, payload: Any, backend: Recorder) -> str:
    assert code == 2, payload
    assert payload["ok"] is False
    assert backend.requests == []
    return str(payload["error"]["message"])


def test_propose_outside_an_agent_turn_is_recorded_as_cli(
    tmp_path: Path, data: Path, backend: Recorder
) -> None:
    code, payload = run(
        "social", "propose", "--file", str(post_file(tmp_path)), "--data-dir", str(data)
    )
    assert code == 0, payload
    assert [(r["method"], r["path"]) for r in backend.requests] == [("POST", "/api/social/posts")]
    assert backend.bodies == [{**POST, "proposer": "cli"}]


def test_propose_with_a_source_is_recorded_as_that_workflow(
    tmp_path: Path, data: Path, backend: Recorder
) -> None:
    code, payload = run(
        "social",
        "propose",
        "--file",
        str(post_file(tmp_path)),
        "--source",
        "release@3",
        "--data-dir",
        str(data),
    )
    assert code == 0, payload
    assert backend.bodies == [{**POST, "proposer": "workflow:release@3"}]


def test_propose_inside_an_agent_turn_is_rem_even_with_a_source(
    tmp_path: Path, backend: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A real agent turn: the marker is set and only an agent token is accepted.
    monkeypatch.setenv(ENV_AGENT_SESSION, "1")
    monkeypatch.setenv("RATICODE_URL", backend.url)
    monkeypatch.setenv("RATICODE_TOKEN", "rtk_agent_test")
    code, payload = run(
        "social", "propose", "--file", str(post_file(tmp_path)), "--source", "release@3"
    )
    assert code == 0, payload
    assert backend.requests[0]["token"] == "Bearer rtk_agent_test"
    assert backend.bodies == [{**POST, "proposer": "rem"}]


def test_a_proposer_named_in_the_file_is_replaced(
    tmp_path: Path, data: Path, backend: Recorder
) -> None:
    path = post_file(tmp_path, {**POST, "proposer": "user"})
    code, payload = run("social", "propose", "--file", str(path), "--data-dir", str(data))
    assert code == 0, payload
    assert backend.bodies[0]["proposer"] == "cli"


@pytest.mark.parametrize("source", ["a b", "x" * 81, "", "release/3"])
def test_a_bad_source_is_refused_before_any_request(
    tmp_path: Path, data: Path, backend: Recorder, source: str
) -> None:
    code, payload = run(
        "social",
        "propose",
        "--file",
        str(post_file(tmp_path)),
        "--source",
        source,
        "--data-dir",
        str(data),
    )
    assert "--source" in refused(code, payload, backend)


def test_an_80_character_source_is_accepted(tmp_path: Path, data: Path, backend: Recorder) -> None:
    source = "x" * 80
    code, payload = run(
        "social",
        "propose",
        "--file",
        str(post_file(tmp_path)),
        "--source",
        source,
        "--data-dir",
        str(data),
    )
    assert code == 0, payload
    assert backend.bodies[0]["proposer"] == f"workflow:{source}"


def test_a_file_over_256_kb_is_refused(tmp_path: Path, data: Path, backend: Recorder) -> None:
    big = {**POST, "rationale": "x" * (256 * 1024)}
    code, payload = run(
        "social", "propose", "--file", str(post_file(tmp_path, big)), "--data-dir", str(data)
    )
    assert "256 KB" in refused(code, payload, backend)


def test_dash_reads_the_post_from_standard_input(data: Path, backend: Recorder) -> None:
    code, payload = run(
        "social", "propose", "--file", "-", "--data-dir", str(data), stdin=json.dumps(POST)
    )
    assert code == 0, payload
    assert backend.bodies == [{**POST, "proposer": "cli"}]


def test_standard_input_over_256_kb_is_refused(data: Path, backend: Recorder) -> None:
    big = json.dumps({**POST, "rationale": "x" * (256 * 1024)})
    code, payload = run("social", "propose", "--file", "-", "--data-dir", str(data), stdin=big)
    refused(code, payload, backend)


@pytest.mark.parametrize("content", [[POST], "[]", '"text"', "3"])
def test_anything_but_one_json_object_is_refused(
    tmp_path: Path, data: Path, backend: Recorder, content: Any
) -> None:
    path = post_file(tmp_path, content)
    code, payload = run("social", "propose", "--file", str(path), "--data-dir", str(data))
    assert "must hold one JSON object" in refused(code, payload, backend)


def test_a_file_that_isnt_json_is_refused(tmp_path: Path, data: Path, backend: Recorder) -> None:
    path = post_file(tmp_path, "{not json")
    code, payload = run("social", "propose", "--file", str(path), "--data-dir", str(data))
    assert "Couldn't read the post file" in refused(code, payload, backend)


@pytest.mark.parametrize(
    "post_id",
    [
        "post-1a2b3c4d5e6",
        "post-1a2b3c4d5e6f0",
        "post-1A2B3C4D5E6F",
        "post-1a2b3c4d5e6g",
        "1a2b3c4d5e6f",
        "post-../../rules",
    ],
)
def test_show_refuses_an_id_that_isnt_a_post_id(
    data: Path, backend: Recorder, post_id: str
) -> None:
    code, payload = run("social", "show", post_id, "--data-dir", str(data))
    assert "post-1a2b3c4d5e6f" in refused(code, payload, backend)


def test_show_asks_for_a_real_post_id(data: Path, backend: Recorder) -> None:
    code, payload = run("social", "show", "post-1a2b3c4d5e6f", "--data-dir", str(data))
    assert code == 0, payload
    assert [(r["method"], r["path"]) for r in backend.requests] == [
        ("GET", "/api/social/posts/post-1a2b3c4d5e6f")
    ]


# The server -------------------------------------------------------------------------------


class FakeSocialServer:
    def __init__(self, social: SocialService) -> None:
        self.social = social


@pytest.fixture
def service(tmp_path: Path) -> SocialService:
    return SocialService(
        tmp_path / "social", secrets=MemorySecrets(), clock=Clock(), media_roots=lambda: [tmp_path]
    )


def dispatch(
    service: SocialService, body: dict[str, Any], *, agent_token: str | None = None
) -> tuple[int, Any]:
    """POST ``body`` to /api/social/posts as the UI token, or as an agent token if named."""
    handler = GoferUiRequestHandler.__new__(GoferUiRequestHandler)
    handler.server = FakeSocialServer(service)  # type: ignore[assignment]
    handler._agent_token_name = agent_token
    sent: list[tuple[int, Any]] = []
    setattr(handler, "_read_json", lambda **_: json.loads(json.dumps(body)))
    setattr(
        handler,
        "_send_json",
        lambda payload, status=200: sent.append((status, json.loads(json.dumps(payload)))),
    )
    handler._dispatch_social_request("POST", urlparse("/api/social/posts"))
    assert len(sent) == 1
    return sent[0]


def a_post(account: dict[str, Any], text: str = "Raticode 0.6 is out", **fields: Any) -> Any:
    return {
        "title": "Release",
        "scheduled_at": at(60),
        "variants": [{"account_id": account["id"], "text": text}],
        **fields,
    }


def test_the_ui_token_with_proposer_cli_creates_a_cli_post(service: SocialService) -> None:
    status, post = dispatch(service, a_post(discord(service), proposer="cli"))
    assert status == 200, post
    assert post["created_by"] == "cli"
    assert post["state"] == "proposed"
    assert service.get(post["id"])["created_by"] == "cli"


@pytest.mark.parametrize("proposer", ["rem", "workflow:release@3"])
def test_the_ui_token_can_name_the_other_proposers(service: SocialService, proposer: str) -> None:
    status, post = dispatch(service, a_post(discord(service), proposer=proposer))
    assert status == 200, post
    assert service.get(post["id"])["created_by"] == proposer


def test_the_proposer_open_post_limit_applies_to_cli(service: SocialService) -> None:
    account = discord(service)
    for n in range(MAX_OPEN_PROPOSALS_PER_SOURCE):
        status, post = dispatch(service, a_post(account, f"Post {n}", proposer="cli"))
        assert status == 200, post
    status, error = dispatch(service, a_post(account, "One too many", proposer="cli"))
    assert status == 429, error
    assert error["code"] == "limit"
    assert error["error"].startswith(f"cli already has {MAX_OPEN_PROPOSALS_PER_SOURCE} posts")
    # Each proposer has its own limit: a workflow through the same token still gets in.
    status, post = dispatch(service, a_post(account, "From a workflow", proposer="workflow:w@1"))
    assert status == 200, post
    # The user isn't a proposer, so the same token without a proposer still gets through.
    status, post = dispatch(service, a_post(account, "One too many"))
    assert status == 200, post
    assert post["created_by"] == "user"


@pytest.mark.parametrize(
    "proposer",
    ["user", "task:1", "workflow:", "workflow:a b", "workflow:" + "x" * 81, "CLI", 3, None],
)
def test_a_proposer_outside_the_rule_is_ignored(service: SocialService, proposer: Any) -> None:
    status, post = dispatch(service, a_post(discord(service), proposer=proposer))
    assert status == 200, post
    assert post["created_by"] == "user"
    assert "proposer" not in service.get(post["id"])


@pytest.mark.parametrize("proposer", ["cli", "workflow:release@3", "user", None])
def test_an_agent_token_is_always_rem(service: SocialService, proposer: Any) -> None:
    body = a_post(discord(service))
    if proposer is not None:
        body["proposer"] = proposer
    status, post = dispatch(service, body, agent_token="rem-worker")
    assert status == 200, post
    assert post["created_by"] == "rem"
    assert service.get(post["id"])["created_by"] == "rem"
