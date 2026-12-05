"""Every user-only CLI command refuses an agent turn cleanly: exit 5, ``user_only``, no request.

The commands are the "Decisions that stay with you" list in
website/docs/reference/cli-headless.md. Each runs the way a Rem or worker turn would:
RATICODE_AGENT_SESSION=1 and a token file holding a limited agent token (an owner token
is refused earlier, by the client, with a different code). A fake backend counts the
requests that reach it, which must be none.

A second test reads every ``require_user(...)`` call in src/gofer/cli and fails when its
action has no row here, so a new guard can't land without a refusal test.
"""

from __future__ import annotations

import ast
import json
import re
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from typer.testing import CliRunner

from gofer.cli.client import AGENT_SESSION_ENVS, AGENT_TOKEN_PREFIX, ExitCode
from gofer.cli.main import app

ROOT = Path(__file__).resolve().parents[2]
CLI_SOURCE = ROOT / "src" / "gofer" / "cli"
AGENT = AGENT_TOKEN_PREFIX + "0123456789abcdef0123456789"
CLEARED_ENV = (
    "RATICODE_URL",
    "RATICODE_SOCKET",
    "RATICODE_TOKEN",
    "RATICODE_TOKEN_FILE",
    "RATICODE_DATA_DIR",
    "GOFER_DATA_DIR",
    "GOFER_UI_API_TOKEN",
    "RATICODE_NON_INTERACTIVE",
    *AGENT_SESSION_ENVS,
)

runner = CliRunner()


class Row(NamedTuple):
    args: tuple[str, ...]
    action: str  # The refusal names it: "Only you can <action>."


def row(command: str, action: str) -> Any:
    args = tuple(command.split())
    return pytest.param(Row(args, action), id=command)


# Commands that print the CLI's JSON envelope (or a `--format json` document).
# `{file}` is a scratch JSON file and `{dir}` a scratch folder.
JSON_ROWS = [
    # Providers
    row("provider set claude_code defaultModel=opus", "change provider settings"),
    row("provider jev set-key --stdin", "save a Jev key"),
    row("provider jev check", "check the Jev key"),
    row("provider jev remove-key", "remove the Jev key"),
    row("provider jev enable", "turn Jev on or off"),
    row("provider jev disable", "turn Jev on or off"),
    # Rem, tickets and self-work
    row("rem settings apply -f {file}", "change Rem's settings"),
    row("rem tasks switch-over task-1 --yes", "switch a task over to a workflow"),
    row("tickets move REM-1 done --expected-revision 1", "mark a ticket done by hand"),
    row("tickets approve REM-1 --expected-revision 1", "approve Rem's proposals"),
    row("tickets decline REM-1 --expected-revision 1", "decline Rem's proposals"),
    row(
        "tickets projects {dir} --expected-revision 1",
        "choose which projects Rem and workers may work in",
    ),
    row("selfwork set --expected-revision 1 --enabled", "change Rem's self-work settings"),
    row("selfwork on", "change Rem's self-work settings"),
    row("selfwork off", "change Rem's self-work settings"),
    row("selfwork apply -f {file}", "change Rem's self-work settings"),
    row("selfwork start", "start Rem's self-work"),
    row("selfwork window --until 18:00", "change Rem's self-work"),
    row("selfwork stop-when tests-pass", "change when Rem's self-work stops"),
    row("selfwork objectives add --text ship", "change Rem's self-work objectives"),
    # Usage and computers
    row("usage alerts --on", "change usage alerts"),
    row("computers set 4", "change a computer's worker limit"),
    row("computers place rem overflow", "change where work runs"),
    row("computers order computer-1", "change the order of computers"),
    # Workflows through the backend
    row("rattish approve wf-1 run-1 gate", "approve a workflow approval"),
    row("rattish reject wf-1 run-1 gate", "reject a workflow approval"),
    row("rattish runs land run-1", "land a run's changes"),
    row("rattish runs discard run-1", "discard a run's changes"),
    # Workflows on this computer's own stores
    row(
        "rattish triggers approve trig-1 --yes --format json",
        "approve the workflow version a trigger runs",
    ),
    row("rattish triggers rotate-token trig-1 --format json", "replace a webhook's token"),
    row("rattish triggers webhook-port 9911 --format json", "change the webhook port"),
    row(
        "rattish triggers budget --max-tokens 5 --format json",
        "change the daily limit for triggered runs",
    ),
    row("rattish triggers resume --all --format json", "resume every trigger"),
    row("rattish secrets set API_KEY --stdin --format json", "save a workflow secret"),
    row("rattish secrets remove API_KEY --format json", "remove a workflow secret"),
    row(
        "rattish shortcuts approve short-1 --yes --format json",
        "approve the workflow version a shortcut runs",
    ),
]

# Commands with no JSON output: they refuse with exit 5 and a message on stderr.
TEXT_ROWS = [
    row("tokens create ci -o {dir}/ci-token", "Agent tokens can't be created or revoked"),
    row("tokens revoke ci", "Agent tokens can't be created or revoked"),
    row("rem skill remove {dir}", "Only you can remove a Rem skill"),
    row(
        "rem mcp add docs --url https://example.invalid/mcp --replace",
        "Only you can replace an MCP server",
    ),
    row("rem mcp remove docs", "Only you can remove an MCP server"),
    row("rem restore-db", "Only you can restore Rem's database"),
    row("workflow approve run-1 gate", "Only you can approve a workflow approval"),
    row("workflow reject run-1 gate", "Only you can reject a workflow approval"),
]


class FakeBackend:
    """A local HTTP server that answers 200 {} and records every request it gets."""

    def __init__(self) -> None:
        self.requests: list[str] = []
        seen = self.requests

        class Handler(BaseHTTPRequestHandler):
            def _answer(self) -> None:
                seen.append(f"{self.command} {self.path}")
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                body = b'{"ok": true, "data": {}}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _answer

            def log_message(self, *args: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> FakeBackend:
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def backend() -> Iterator[FakeBackend]:
    with FakeBackend() as fake:
        yield fake


@pytest.fixture
def agent_turn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, backend: FakeBackend) -> Path:
    """An agent turn with a limited agent token, pointed at the fake backend."""
    for name in CLEARED_ENV:
        monkeypatch.delenv(name, raising=False)
    data = tmp_path / "data"
    data.mkdir()
    token = tmp_path / "agent-token"
    token.write_text(AGENT + "\n", encoding="utf-8")
    token.chmod(0o600)
    monkeypatch.setenv("RATICODE_AGENT_SESSION", "1")
    monkeypatch.setenv("RATICODE_TOKEN_FILE", str(token))
    monkeypatch.setenv("RATICODE_URL", backend.url)
    monkeypatch.setenv("GOFER_DATA_DIR", str(data))
    (tmp_path / "settings.json").write_text('{"config": {}}\n', encoding="utf-8")
    return tmp_path


def _invoke(case: Row, scratch: Path) -> Any:
    args = [part.format(file=scratch / "settings.json", dir=scratch / "data") for part in case.args]
    # Input stands in for a key or secret on stdin: a refused command must not read it.
    return runner.invoke(app, args, input="sk-not-for-agents\n")


def _code(payload: dict[str, Any]) -> Any:
    """The error code from the CLI envelope, or from a `--format json` document."""
    error = payload.get("error")
    return error.get("code") if isinstance(error, dict) else payload.get("code")


@pytest.mark.parametrize("case", JSON_ROWS)
def test_user_only_commands_refuse_agent_turns_with_user_only(
    case: Row, agent_turn: Path, backend: FakeBackend
) -> None:
    result = _invoke(case, agent_turn)

    assert "Traceback" not in result.output, result.output
    assert result.exit_code == int(ExitCode.AUTH) == 5, result.output
    payload = json.loads(result.stdout)
    assert payload["ok"] is False
    assert _code(payload) == "user_only", payload
    assert f"Only you can {case.action}" in json.dumps(payload)
    assert "sk-not-for-agents" not in result.output
    assert backend.requests == []


@pytest.mark.parametrize("case", TEXT_ROWS)
def test_plain_text_user_only_commands_refuse_agent_turns(
    case: Row, agent_turn: Path, backend: FakeBackend
) -> None:
    result = _invoke(case, agent_turn)

    assert "Traceback" not in result.output, result.output
    assert result.exit_code == int(ExitCode.AUTH) == 5, result.output
    assert case.action in " ".join(result.output.split())
    assert backend.requests == []


def _action_pattern(node: ast.expr) -> re.Pattern[str] | None:
    """The action a require_user call names, with f-string parts as wildcards."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return re.compile(re.escape(node.value))
    if isinstance(node, ast.JoinedStr):
        parts = [
            re.escape(str(part.value)) if isinstance(part, ast.Constant) else r"\S+"
            for part in node.values
        ]
        return re.compile("".join(parts))
    return None


def _require_user_calls() -> list[tuple[str, ast.expr]]:
    found = []
    for path in sorted(CLI_SOURCE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
            if name == "require_user":
                where = f"{path.relative_to(ROOT)}:{node.lineno}"
                found.append((where, node.args[0] if node.args else ast.Constant(None)))
    return found


def test_every_require_user_call_has_a_refusal_row() -> None:
    calls = _require_user_calls()
    assert len(calls) >= 24, "the scan stopped finding require_user calls"
    actions = [param.values[0].action for param in JSON_ROWS]
    missing = []
    for where, argument in calls:
        pattern = _action_pattern(argument)
        if pattern is None:
            missing.append(f"{where}: give require_user a literal action")
        elif not any(pattern.fullmatch(action) for action in actions):
            missing.append(f"{where}: no row in JSON_ROWS refuses {ast.unparse(argument)}")
    assert not missing, "\n".join(missing)
