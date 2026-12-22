"""The Rem, ticket and self-work commands, end to end against a real local backend.

The backend listens on a loopback port with an isolated data folder. Rem's service runs
with a stub decision generator and never starts tasks, so no provider CLI runs.
"""

from __future__ import annotations

import json
import socket
import sys
import threading
import time
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from typer.testing import CliRunner

from gofer.cli import client as client_module
from gofer.cli.client import AGENT_SESSION_ENVS, ExitCode, write_api_files
from gofer.cli.main import app
from gofer.ui import rems
from gofer.ui.rem_home import RemHome
from gofer.ui.rem_kanban import new_ticket, put_ticket
from tests.unit.test_rem_home_landing import git

runner = CliRunner()

CLIENT_ENV = (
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


def _sockets_available() -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
        return True
    except OSError:
        return False


@pytest.fixture
def backend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    if not _sockets_available():
        pytest.skip("local sockets are unavailable in this environment")
    from gofer.ui.server import create_server

    for name in CLIENT_ENV:
        monkeypatch.delenv(name, raising=False)
    data_dir = tmp_path / "data"
    project = tmp_path / "project"
    project.mkdir()
    server = create_server(host="127.0.0.1", port=0, data_dir=data_dir, api_token="cli-token")

    async def no_provider(**_: Any) -> Any:
        yield {"type": "final", "message": {"body": "No live provider in this test"}}

    server.rem_home.close()
    service = RemHome(
        server.data_dir,
        source=no_provider,
        jobs=server.chat_jobs,
        steering=server.chat_steering,
        authorize=lambda config, recipe: None,
        generate=lambda prompt, config, cancel: {"reply": "Noted.", "tasks": [], "memories": []},
        start=False,
        quiet_seconds=0,
    )
    server.rem_home = service
    # The closed service keeps its lease until it expires; this one takes over now.
    with service.store.connect() as db:
        db.execute("DELETE FROM lease")
    assert service._lease()
    service.configure(
        {"provider": "codex", "projects": [{"root": str(project), "name": "project"}]}
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    # Stands in for Rem's worker: answers a pending chat message with the stub reply.
    # Like Rem's own loop (RemHome.tick), it also reads a message that arrived while Rem
    # was still replying and starts the reply it gets beside the first (rem_reply_slots);
    # without that, a slow machine leaves it waiting forever.
    stop = threading.Event()

    def answer() -> None:
        while not stop.wait(0.05):
            service._promote_waiting()
            service._reply()
            service._start_other_replies()

    replier = threading.Thread(target=answer, daemon=True)
    replier.start()
    port = int(server.server_address[1])
    write_api_files(data_dir, url=f"http://127.0.0.1:{port}", token="cli-token", proof=True)
    monkeypatch.setenv("RATICODE_DATA_DIR", str(data_dir))
    sent: list[tuple[str, str]] = []
    original = client_module.ApiClient.request

    def counted(self: Any, method: str, path: str, **kwargs: Any) -> Any:
        sent.append((method, path))
        return original(self, method, path, **kwargs)

    monkeypatch.setattr(client_module.ApiClient, "request", counted)
    try:
        yield service, project, sent
    finally:
        stop.set()
        replier.join(timeout=5)
        for beside in list(service.reply_workers.threads.values()):
            beside.join(timeout=5)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        service.close()
        server.chat_jobs.close()
        server.chat_steering.close()
        server.generation_jobs.close()


def cli(*args: str, code: int = 0, stdin: str | None = None) -> Any:
    result = runner.invoke(app, list(args), input=stdin)
    assert result.exit_code == code, (result.stdout, result.stderr, result.exception)
    if result.stdout.strip().startswith("{"):
        envelope = json.loads(result.stdout.splitlines()[-1])
        assert envelope["ok"] is (code == 0)
        assert set(envelope) >= {"ok", "command", "data", "error", "warnings"}
        return envelope
    return result


def test_chat_send_wait_read_and_search(backend):
    service, _, _ = backend
    sent = cli("rem", "say", "Hello Rem", "--request-id", "m1")
    assert sent["command"] == "rem say" and sent["request_id"] == "m1"
    assert sent["data"]["request_id"] == "m1"
    # The same request ID is recognised, not stored twice.
    cli("rem", "say", "Hello Rem", "--request-id", "m1")
    waited = cli("rem", "say", "How are you?", "--wait", "--timeout", "30s")
    assert [m["body"] for m in waited["data"]["replies"]] == ["Noted."]
    page = cli("rem", "messages", "--tail", "3")["data"]
    # Rem answers both messages at the same time (rem_reply_slots), so the reply to the
    # first can land on either side of the second; each answer follows its own message.
    ids = [m["id"] for m in page["messages"]]
    asked = waited["data"]["request_id"]
    assert ids.index(asked) < ids.index(f"reply-{asked}")
    assert page["messages"][-1]["body"] == "Noted."
    later = cli("rem", "messages", "--after", str(page["last"]))["data"]
    assert later["messages"] == [] and later["last"] == page["last"]
    found = cli("rem", "search", "Hello")["data"]
    assert found["total"] == 1 and found["terms"] == ["Hello"]
    text = cli("rem", "messages", "--tail", "1", "--output", "text")
    assert "Noted." in text.stdout


def test_cancel_reply_stops_the_reply_rem_is_thinking_about(backend):
    service, _, sent = backend
    asked: list[threading.Event] = []

    def generate(prompt: str, config: dict[str, Any], cancel: threading.Event) -> Any:
        asked.append(cancel)
        cancel.wait(30)
        raise InterruptedError("stopped")

    service.generate = generate
    cli("rem", "say", "Summarize the repo", "--request-id", "m1")
    deadline = time.monotonic() + 30
    while not asked:
        assert time.monotonic() < deadline
        time.sleep(0.02)
    # A different message's ID never stops this reply.
    other = cli("rem", "cancel-reply", "--message", "m0")
    assert other["data"] == {"cancelled": False, "request_id": "m0"}
    assert not asked[0].is_set()
    cancelled = cli("rem", "cancel-reply", "--message", "m1")
    assert cancelled["command"] == "rem cancel-reply"
    assert cancelled["data"] == {"cancelled": True, "request_id": "m1"}
    assert ("POST", "/rem/reply/cancel") in sent
    assert asked[0].is_set()
    messages = cli("rem", "messages", "--tail", "2")["data"]["messages"]
    assert [m["body"] for m in messages] == [
        "Summarize the repo",
        "Cancelled. Tap your request below to send it again.",
    ]
    # Nothing left to cancel: a harmless answer that says so.
    again = cli("rem", "cancel-reply", "--output", "text")
    assert "isn't reading or thinking about a message" in again.stdout


def test_read_now_has_rem_read_the_waiting_messages_at_once(backend):
    from gofer.ui import rem_unread

    service, _, sent = backend
    service.quiet_seconds = rem_unread.QUIET_SECONDS
    cli("rem", "say", "Report how this project works", "--request-id", "m1")
    cli("rem", "say", "The Raticode project", "--request-id", "m2")
    assert service.store.conversation()["conversation"]["turn_state"] == "waiting"
    read = cli("rem", "read-now")
    assert read["command"] == "rem read-now"
    assert read["data"] == {"read": ["m1", "m2"]}
    assert ("POST", "/rem/read-now") in sent
    assert service.store.conversation()["conversation"]["batch"] == ["m1", "m2"]
    # Nothing waiting any more: a harmless answer that says so.
    again = cli("rem", "read-now", "--output", "text")
    assert "No messages are waiting for Rem to read" in again.stdout


def test_take_back_removes_a_message_rem_hasnt_read_and_prints_it(backend):
    from gofer.ui import rem_unread

    service, _, sent = backend
    service.quiet_seconds = rem_unread.QUIET_SECONDS
    cli("rem", "say", "Delete the old branches", "--request-id", "m1")
    cli("rem", "say", "Check the build", "--request-id", "m2")
    # An edit keeps the message's place among the unread ones.
    cli("rem", "say", "Check the tests", "--replaces", "m2", "--request-id", "m3")
    assert [m["id"] for m in service.store.conversation()["waiting"]] == ["m1", "m3"]
    taken = cli("rem", "take-back", "m1", "--output", "text")
    assert "Took back m1. Rem won't read it." in taken.stdout
    assert "Delete the old branches" in taken.stdout
    assert ("POST", "/rem/messages/m1/take-back") in sent
    assert [m["id"] for m in service.store.conversation()["waiting"]] == ["m3"]
    # Once Rem has read a message it can't be taken back.
    cli("rem", "read-now")
    refused = runner.invoke(app, ["rem", "take-back", "m3", "--output", "text"])
    assert refused.exit_code != 0
    assert "Rem has already read this message" in refused.stdout + refused.stderr


def test_send_to_gives_an_auto_routed_message_to_another_rem_and_refuses_agents(backend):
    import http.client

    from gofer.ui import headless, rem_routing

    service, project, sent = backend
    ham = service.change_rems("add", {"name": "Hamtaro", "projects": [str(project)]})["added"]
    pax = service.change_rems("add", {"name": "Pax", "projects": [str(project)]})["added"]
    # Rem's routing call gets no usable answer here, so the work goes to the first Rem with
    # the project, Hamtaro, as a guess.
    cli("rem", "say", "Fix the failing tests in project", "--request-id", "m1")
    deadline = time.monotonic() + 30
    while not (service.store.find_message("m1") or {}).get("routed_to"):
        assert time.monotonic() < deadline, "Rem never routed the message"
        time.sleep(0.05)
    routed = service.store.find_message("m1") or {}
    assert routed["routed_to"] == [ham["id"]]
    assert routed["auto_routed"] is True and routed["route_guess"] is True

    # An agent token can't make the user's choice.
    agent = headless.AgentTokenStore(service.data_dir).create("ci")
    port = json.loads(client_module.api_files(service.data_dir).endpoint_file.read_text())["port"]
    connection = http.client.HTTPConnection("127.0.0.1", int(port), timeout=10)
    connection.request(
        "POST",
        "/api/rem/messages/m1/route",
        json.dumps({"rem_id": pax["id"]}),
        {"Content-Type": "application/json", "Authorization": f"Bearer {agent}"},
    )
    response = connection.getresponse()
    refusal = json.loads(response.read())
    connection.close()
    assert response.status == 403 and refusal["code"] == "agent_token_forbidden"
    assert (service.store.find_message("m1") or {})["routed_to"] == [ham["id"]]

    # The user sends it to Pax: Pax alone has it, in its lane, and the note says so.
    moved = cli("rem", "send-to", "m1", "Pax")
    assert moved["command"] == "rem send-to"
    assert ("POST", "/rem/messages/m1/route") in sent
    message = service.store.find_message("m1") or {}
    assert message["routed_to"] == [pax["id"]] and message["sent_by_you"] is True
    assert "auto_routed" not in message and "route_guess" not in message
    with service.store.read() as db:
        lane = service.store.setting(db, rem_routing.lane_key(pax["id"]))
    assert lane["turn_state"] == "replying" and lane["pending"] == "m1"
    again = runner.invoke(app, ["rem", "send-to", "m1", "Pax", "--output", "text"])
    assert again.exit_code != 0 and "Pax already has this message" in again.stdout + again.stderr


def test_follow_prints_new_messages_as_json_lines(backend):
    service, _, _ = backend
    start = cli("rem", "messages", "--tail", "0")["data"]["last"]
    with service.store.connect() as db:
        service.store.message(db, "First update")
        service.store.message(db, "Second update")
    result = runner.invoke(
        app, ["rem", "follow", "--after", str(start), "--timeout", "1s", "--interval", "0.5"]
    )
    # Following ends at the timeout, which is exit 8 like `Raticode api --follow`.
    assert result.exit_code == 8, result.stderr
    *events, last = [json.loads(line) for line in result.stdout.splitlines()]
    assert [e["kind"] for e in events] == ["event", "event"]
    assert [e["data"]["body"] for e in events] == ["First update", "Second update"]
    assert last["kind"] == "result" and last["error"]["code"] == "timeout"
    assert last["data"] == {"events": 2}


def test_task_lifecycle_controls_revisions_and_wait(backend):
    service, project, _ = backend
    created = cli(
        "rem",
        "tasks",
        "create",
        "--title",
        "Remind",
        "--type",
        "reminder",
        "--prompt",
        "Call Alex",
        "--schedule",
        '{"kind": "daily", "local_time": "09:00", "timezone": "UTC"}',
        "--request-id",
        "t1",
    )["data"]["task"]
    identity = created["id"]
    listed = cli("rem", "tasks", "list")["data"]
    assert [t["id"] for t in listed] == [identity]
    shown = cli("rem", "tasks", "show", identity)["data"]
    stale = cli(
        "rem", "tasks", "edit", identity, "--expected-revision", "0", "--prompt", "x", code=4
    )
    assert stale["error"]["code"] == "conflict" and stale["error"]["http"] == 409
    edited = cli(
        "rem",
        "tasks",
        "edit",
        identity,
        "--expected-revision",
        str(shown["revision"]),
        "--prompt",
        "Call Jamie",
    )["data"]["task"]
    assert edited["prompt"] == "Call Jamie"
    paused = cli("rem", "tasks", "pause", identity)["data"]["task"]
    assert paused["state"] == "paused"
    resumed = cli(
        "rem", "tasks", "resume", identity, "--expected-revision", str(paused["revision"])
    )["data"]["task"]
    assert resumed["state"] == "enabled"
    run = cli("rem", "tasks", "run", identity)["data"]["run"]
    # No worker runs in this test, so the run stays queued and waiting times out.
    timed_out = cli(
        "rem", "tasks", "wait", identity, "--timeout", "1s", "--interval", "0.5", code=8
    )
    assert timed_out["error"]["code"] == "timeout"
    assert cli("rem", "runs", "show", run["id"])["data"]["state"] == "queued"
    cli("rem", "runs", "cancel", run["id"])
    deadline = time.monotonic() + 10
    while service.store.tasks()[0]["active_run"] and time.monotonic() < deadline:
        service.tick()
        time.sleep(0.05)
    stopped = cli("rem", "tasks", "wait", identity, "--timeout", "5s", code=1)
    assert stopped["error"]["code"] == "run_cancelled"
    assert stopped["data"]["state"] == "cancelled"
    assert cli("rem", "tasks", "delete", identity, code=2)["error"]["code"] == "invalid_input"
    cli("rem", "tasks", "delete", identity, "--yes")
    assert cli("rem", "tasks", "list")["data"] == []
    missing = cli("rem", "runs", "show", "nope", code=3)
    assert missing["error"]["http"] == 404


def test_tasks_create_pins_a_task_to_a_computer_and_refuses_a_develop_task_elsewhere(backend):
    service, project, _ = backend
    desktop = "c70c43e6-38b4-4c64-8c20-61397f412d22"
    pinned = cli(
        "rem",
        "tasks",
        "create",
        "--title",
        "Find the slowdown",
        "--type",
        "research",
        "--prompt",
        "Why did startup slow down?",
        "--project",
        str(project),
        "--computer",
        desktop,
        "--request-id",
        "pin-1",
    )["data"]["task"]
    assert pinned["computer"] == desktop
    refused = cli(
        "rem",
        "tasks",
        "create",
        "--title",
        "Fix it",
        "--type",
        "develop",
        "--prompt",
        "Fix the bug",
        "--project",
        str(project),
        "--computer",
        desktop,
        "--request-id",
        "pin-2",
        code=2,
    )
    assert refused["error"]["http"] == 400
    assert (
        "Only research and conversation tasks can run on another computer"
        in (refused["error"]["message"])
    )


def test_acknowledge_all_dismisses_every_update_but_keeps_questions(backend):
    from tests.unit.test_rem_home import force_run

    service, _, _ = backend
    runs = {}
    for title in ("Failed", "Question"):
        created = cli(
            "rem",
            "tasks",
            "create",
            "--title",
            title,
            "--type",
            "errand",
            "--prompt",
            "Check",
            "--schedule",
            '{"kind": "daily", "local_time": "09:00", "timezone": "UTC"}',
        )["data"]["task"]
        runs[title] = cli("rem", "tasks", "run", created["id"])["data"]["run"]["id"]
    force_run(service, runs["Failed"], state="failed", needs_user=False)
    force_run(service, runs["Question"], state="blocked", needs_user=True)
    text = cli("rem", "runs", "acknowledge-all", "--output", "text").stdout
    assert "Dismissed 1 task update. 1 still needs you." in text
    assert cli("rem", "runs", "show", runs["Failed"])["data"]["acknowledged"] is True
    assert not cli("rem", "runs", "show", runs["Question"])["data"].get("acknowledged")
    again = cli("rem", "runs", "acknowledge-all")
    assert again["command"] == "rem runs acknowledge-all"
    assert again["data"]["count"] == 0 and again["data"]["needs_you"] == 1


def test_tasks_can_wait_for_other_tasks(backend):
    service, _, _ = backend
    later = '{"kind": "once", "timezone": "UTC", "at": "2099-01-01T09:00:00+00:00"}'
    first = cli(
        "rem",
        "tasks",
        "create",
        "--title",
        "Audit",
        "--type",
        "reminder",
        "--prompt",
        "Audit",
        "--schedule",
        later,
    )["data"]["task"]
    second = cli(
        "rem",
        "tasks",
        "create",
        "--title",
        "Fix",
        "--type",
        "reminder",
        "--prompt",
        "Fix",
        "--after",
        first["id"],
    )["data"]["task"]
    assert second["prerequisites"][0]["task_id"] == first["id"]
    assert second["dependency"]["state"] == "waiting"
    assert second["active_run"] is None
    text = cli("rem", "tasks", "list", "--output", "text").stdout
    assert "waiting" in text and "Waiting for “Audit”" in text
    assert cli("rem", "tasks", "list", "--needs-you")["data"] == []
    looped = cli(
        "rem",
        "tasks",
        "edit",
        first["id"],
        "--expected-revision",
        str(first["revision"]),
        "--after",
        second["id"],
        code=2,
    )
    assert "wait for each other" in looped["error"]["message"]
    both = cli(
        "rem",
        "tasks",
        "edit",
        second["id"],
        "--expected-revision",
        "1",
        "--after",
        first["id"],
        "--clear-after",
        code=2,
    )
    assert both["error"]["code"] == "invalid_input"
    service.edit_task(first["id"], {"request_id": "drop-audit"}, "delete")
    held = cli("rem", "tasks", "list", "--needs-you")["data"]
    assert [t["id"] for t in held] == [second["id"]]
    assert held[0]["dependency"]["state"] == "held"
    assert "on_hold" in cli("rem", "tasks", "list", "--output", "text").stdout
    cleared = cli(
        "rem", "tasks", "edit", second["id"], "--expected-revision", "1", "--clear-after"
    )["data"]["task"]
    assert cleared["prerequisites"] == [] and "dependency" not in cleared
    assert cleared["next_occurrence_at"]


def test_wait_exit_codes_follow_the_run_outcome():
    assert _api_exit({"state": "succeeded"}) == 0
    assert _api_exit({"state": "blocked", "needs_user": True}) == 7
    assert _api_exit({"state": "failed"}) == 1
    assert _api_exit({"state": "outcome_unknown"}) == 8


def _api_exit(run: dict[str, Any]) -> int:
    from gofer.cli.commands.rem_api import _run_exit

    return _run_exit(run)


def test_memories(backend):
    added = cli("rem", "memories", "add", "Prefers short answers")["data"]
    assert added["mode"] == "on"
    (memory,) = added["memories"]
    cli("rem", "memories", "edit", memory["id"], "Prefers very short answers")
    assert cli("rem", "memories", "list")["data"]["memories"][0]["text"] == (
        "Prefers very short answers"
    )
    cli("rem", "memories", "mode", "paused")
    assert cli("rem", "memories", "list")["data"]["mode"] == "paused"
    cli("rem", "memories", "forget", memory["id"])
    assert cli("rem", "memories", "list")["data"]["memories"] == []
    assert cli("rem", "memories", "forget", memory["id"], code=3)["error"]["code"] == "not_found"


def test_memories_take_an_end_date_and_keep_removes_it(backend):
    added = cli("rem", "memories", "add", "In Oslo for the summit", "--until", "2099-06-30")
    (memory,) = added["data"]["memories"]
    assert memory["until"].startswith("2099-06-30T23:59:59") and memory["ended"] is False
    edited = cli("rem", "memories", "edit", memory["id"], "--until", "2099-07-01T09:00:00+02:00")
    assert edited["data"]["memories"][0]["until"] == "2099-07-01T09:00:00+02:00"
    kept = cli("rem", "memories", "edit", memory["id"], "--keep")["data"]["memories"][0]
    assert "until" not in kept
    # A date and time without a timezone is refused.
    refused = cli("rem", "memories", "edit", memory["id"], "--until", "2099-07-01T09:00", code=2)
    assert "needs a timezone" in refused["error"]["message"]
    both = cli("rem", "memories", "edit", memory["id"], "--until", "2099-07-01", "--keep", code=2)
    assert both["error"]["code"] == "invalid_input"
    text = cli("rem", "memories", "add", "Trip", "--until", "2099-01-01", "--output", "text")
    assert "(until 2099-01-01)" in text.stdout


def test_notices_start_from_now_then_report_what_needs_you(backend):
    service, _, _ = backend
    first = cli("rem", "notices")["data"]
    assert first["notices"] == [] and first["cursor"].startswith("c1.")
    with service.store.connect() as db:
        service.store.message(
            db,
            "I need your sign-in to continue.",
            kind="task_update",
            work={"task_id": "t", "run_id": "r", "title": "Deploy", "needs_user": True},
        )
        service.store.message(db, "Just chatting.")
    found = cli("rem", "notices", "--cursor", first["cursor"])["data"]
    assert [(n["reason"], n["title"]) for n in found["notices"]] == [("needs_you", "Deploy")]
    again = cli("rem", "notices", "--cursor", found["cursor"])["data"]
    assert again["notices"] == []
    only_finished = cli("rem", "notices", "--cursor", first["cursor"], "--include", "finished")[
        "data"
    ]
    assert only_finished["notices"] == []
    bogus = cli("rem", "notices", "--cursor", "bogus", code=2)
    assert bogus["error"]["http"] == 400


def test_notices_report_a_workflow_phone_notice(backend):
    """A run's notification node with channel: phone shows up as a workflow alert."""
    import anyio

    from gofer.rattish.compiler import CompileContext, RattishCompiler
    from gofer.rattish.workflow_runtime import execute_workflow

    service, project, _ = backend
    first = cli("rem", "notices", "--include", "workflow")["data"]
    assert first["notices"] == [] and first["include"] == ["workflow"]
    rattish = Path(__file__).parents[2] / "rattish"
    compiler = RattishCompiler.from_paths(
        schema_root=rattish / "schemas",
        contract_paths=[rattish / "contracts" / "notification.json"],
    )
    source = """Rattish: 1
Workflow:
  name: Phone notice
Node notify:
  type: notification
  channel: phone
  title: Backup finished
  body: 12 files copied.
"""
    ir = compiler.compile(source, CompileContext("phone-notice", project)).ir
    result = anyio.run(
        lambda: execute_workflow(ir, data_dir=service.data_dir, run_id="run-phone-1")
    )
    assert result.latest_node_outputs["notify"]["sent"] is True
    found = cli("rem", "notices", "--cursor", first["cursor"], "--include", "workflow")["data"]
    assert [
        (n["reason"], n["kind"], n["title"], n["body"], n["workflow_id"], n["run_id"])
        for n in found["notices"]
    ] == [
        (
            "workflow",
            "workflow",
            "Backup finished",
            "12 files copied.",
            "phone-notice",
            "run-phone-1",
        )
    ]
    text = cli(
        "rem", "notices", "--cursor", first["cursor"], "--include", "workflow", "--output", "text"
    ).stdout
    assert "workflow: Backup finished" in text
    # The default includes workflow alerts; naming another switch leaves them out.
    assert cli("rem", "notices", "--cursor", first["cursor"])["data"]["notices"]
    assert not cli("rem", "notices", "--cursor", first["cursor"], "--include", "finished")["data"][
        "notices"
    ]
    # A cursor from before workflow alerts still reads, starting the workflow part from now.
    legacy = ".".join(first["cursor"].split(".")[:4])
    assert cli("rem", "notices", "--cursor", legacy)["data"]["notices"] == []


def test_notices_say_how_many_workflow_notices_were_dropped(backend, monkeypatch):
    """Notices pruned from the computer's store before a read show up as dropped."""
    from gofer.core import phone_alerts

    service, _, _ = backend
    monkeypatch.setattr(phone_alerts, "KEEP", 2)
    store = phone_alerts.PhoneAlertStore(Path(service.data_dir))
    first = cli("rem", "notices", "--include", "workflow")["data"]
    assert first["dropped"] == 0
    for index in range(5):
        store.add(title=f"t{index}", body="", workflow_id="wf", run_id=f"r{index}")
    found = cli("rem", "notices", "--cursor", first["cursor"], "--include", "workflow")["data"]
    assert [n["title"] for n in found["notices"]] == ["t3", "t4"]
    assert found["dropped"] == 3
    text = cli(
        "rem", "notices", "--cursor", first["cursor"], "--include", "workflow", "--output", "text"
    ).stdout
    assert "workflow: 3 workflow messages were removed before this read" in text
    # Only a read that includes workflow alerts hears about the gap.
    assert (
        cli("rem", "notices", "--cursor", first["cursor"], "--include", "finished")["data"][
            "dropped"
        ]
        == 0
    )


def test_settings_export_apply_round_trip_and_agent_guard(backend, tmp_path, monkeypatch):
    service, project, _ = backend
    shown = cli("rem", "settings", "show")["data"]
    assert shown["context_ready"] is True
    assert shown["config"]["projects"][0]["root"] == str(project)
    target = tmp_path / "rem.json"
    target.write_text("old", encoding="utf-8")
    target.chmod(0o644)
    exported = runner.invoke(app, ["rem", "settings", "export", "--file", str(target)])
    assert exported.exit_code == 0, exported.stderr
    if sys.platform != "win32":
        # It can name MCP servers and folders: only this account may read it.
        assert target.stat().st_mode & 0o777 == 0o600
        linked = tmp_path / "linked.json"
        linked.symlink_to(tmp_path / "elsewhere.json")
        refused = runner.invoke(app, ["rem", "settings", "export", "--file", str(linked)])
        assert refused.exit_code != 0
        assert not (tmp_path / "elsewhere.json").exists()
    config = json.loads(target.read_text())
    config["model"] = "gpt-test"
    target.write_text(json.dumps(config))
    cli("rem", "settings", "apply", "--file", str(target))
    assert cli("rem", "settings", "show")["data"]["config"]["model"] == "gpt-test"
    monkeypatch.setenv("RATICODE_COMMAND_ACTIVITY", str(tmp_path / "activity"))
    refused = cli("rem", "settings", "apply", "--file", str(target), code=5)
    assert refused["error"]["code"] == "user_only"


def _proposal(service: RemHome, project: Path) -> dict[str, Any]:
    with service.store.connect() as db:
        ticket = new_ticket(
            db,
            title="Idea from self-work",
            status="backlog",
            created_by="rem",
            project_dir=str(project),
            proposal={"state": "pending", "reason": "Looks useful", "round": "r1"},
        )
        put_ticket(db, ticket)
    return ticket


def test_tickets_create_edit_move_comment_with_revisions(backend):
    service, project, _ = backend
    board = cli(
        "tickets",
        "create",
        "--title",
        "Fix flaky test",
        "--project",
        str(project),
        "--status",
        "backlog",
        "--request-id",
        "k1",
    )["data"]["board"]
    (ticket,) = board["tickets"]
    assert ticket["key"] == "REM-1" and ticket["status"] == "backlog"
    # A retried request with the same ID adds nothing.
    cli(
        "tickets",
        "create",
        "--title",
        "Fix flaky test",
        "--project",
        str(project),
        "--status",
        "backlog",
        "--request-id",
        "k1",
    )
    assert len(cli("tickets", "list")["data"]["tickets"]) == 1
    conflict = cli(
        "tickets", "edit", "REM-1", "--expected-revision", "9", "--priority", "high", code=4
    )
    assert conflict["error"]["code"] == "conflict"
    cli("tickets", "edit", "REM-1", "--expected-revision", "1", "--priority", "high")
    shown = cli("tickets", "show", "REM-1")["data"]
    assert shown["ticket"]["priority"] == "high" and shown["ticket"]["revision"] == 2
    cli("tickets", "comment", "REM-1", "Seen on CI twice", "--request-id", "c1")
    cli("tickets", "comment", "REM-1", "Seen on CI twice", "--request-id", "c1")
    comments = cli("tickets", "comments", "REM-1")["data"]["comments"]
    assert [c["body"] for c in comments].count("Seen on CI twice") == 1
    cli("tickets", "move", "REM-1", "todo", "--expected-revision", "2")
    listed = cli("tickets", "list", "--status", "todo")["data"]["tickets"]
    assert [t["key"] for t in listed] == ["REM-1"]
    cli("tickets", "move", "REM-1", "done", "--expected-revision", "3")
    assert cli("tickets", "show", "REM-1")["data"]["ticket"]["status"] == "done"
    assert cli("tickets", "move", "REM-1", "sideways", "--expected-revision", "4", code=2)


def test_tickets_wait_for_other_tickets(backend):
    service, project, _ = backend
    cli("tickets", "create", "--title", "Polling triggers", "--request-id", "w1")
    cli("tickets", "create", "--title", "Webhooks", "--request-id", "w2")
    created = cli(
        "tickets",
        "create",
        "--title",
        "Starter workflows",
        "--waits-for",
        "REM-1",
        "--waits-for",
        "REM-2",
        "--request-id",
        "w3",
    )["data"]["board"]
    starters = next(t for t in created["tickets"] if t["key"] == "REM-3")
    assert [w["key"] for w in starters["waits_for"]] == ["REM-1", "REM-2"]
    assert starters["waiting"] is True
    shown = cli("tickets", "show", "REM-3", "--output", "text")
    assert "Waits for: REM-1 Polling triggers (todo); REM-2 Webhooks (todo)" in shown.stdout
    listed = cli("tickets", "list", "--output", "text")
    assert "Starter workflows (waits for REM-1, REM-2)" in listed.stdout
    # A loop is refused with the path that would close it.
    looped = cli(
        "tickets", "edit", "REM-1", "--expected-revision", "1", "--waits-for", "REM-3", code=2
    )
    assert "REM-1 → REM-3 → REM-1" in looped["error"]["message"]
    # Replacing the list, then clearing it.
    cli("tickets", "edit", "REM-3", "--expected-revision", "1", "--waits-for", "REM-2")
    assert [w["key"] for w in cli("tickets", "show", "REM-3")["data"]["ticket"]["waits_for"]] == [
        "REM-2"
    ]
    assert cli(
        "tickets",
        "edit",
        "REM-3",
        "--expected-revision",
        "2",
        "--waits-for",
        "REM-1",
        "--clear-waits",
        code=2,
    )
    cli("tickets", "edit", "REM-3", "--expected-revision", "2", "--clear-waits")
    assert cli("tickets", "show", "REM-3")["data"]["ticket"]["waits_for"] == []
    # A cancelled ticket it waits for shows a notice.
    cli("tickets", "edit", "REM-3", "--expected-revision", "3", "--waits-for", "REM-2")
    cli("tickets", "move", "REM-2", "cancelled", "--expected-revision", "1")
    notice = cli("tickets", "show", "REM-3", "--output", "text").stdout
    assert "Notice: REM-2 “Webhooks” was cancelled" in notice


def test_tickets_show_which_decisions_a_ticket_violates(backend):
    service, project, _ = backend
    reason = "Violates decisions: D-4 (How are workflows written?): it mentions “toml workflows”."
    with service.store.connect() as db:
        ticket = new_ticket(
            db,
            title="Support TOML workflows",
            status="blocked",
            project_dir=str(project),
        )
        ticket["block_reason"] = reason
        ticket["violates_decisions"] = {"ids": ["D-4"], "reason": reason, "from": "todo"}
        put_ticket(db, ticket)
        put_ticket(db, new_ticket(db, title="Docs", status="todo", project_dir=str(project)))
    listed = cli("tickets", "list", "--output", "text").stdout
    assert "Support TOML workflows (violates D-4)" in listed
    assert "Docs (violates" not in listed
    shown = cli("tickets", "show", "REM-1", "--output", "text").stdout
    assert reason in shown
    data = cli("tickets", "show", "REM-1")["data"]["ticket"]
    assert data["violates_decisions"] == ["D-4"] and data["violation_reason"] == reason
    assert cli("tickets", "show", "REM-2")["data"]["ticket"]["violates_decisions"] == []


def test_proposals_need_the_user_and_agents_cannot_decide_or_finish(backend, tmp_path, monkeypatch):
    service, project, sent = backend
    proposal = _proposal(service, project)
    key = "REM-1"
    assert [t["key"] for t in cli("tickets", "list", "--proposals")["data"]["tickets"]] == [key]
    # The app's rule holds through the CLI: an unapproved proposal can't be moved.
    refused = cli("tickets", "move", key, "todo", "--expected-revision", "1", code=2)
    assert "Approve" in refused["error"]["message"]
    monkeypatch.setenv("RATICODE_AGENT_SESSION", "1")
    before = len(sent)
    for args in (
        ("tickets", "approve", key, "--expected-revision", "1"),
        ("tickets", "decline", key, "--expected-revision", "1"),
        ("tickets", "move", key, "done", "--expected-revision", "1"),
        ("tickets", "projects", str(project), "--expected-revision", "1"),
        ("selfwork", "set", "--expected-revision", "0", "--enabled"),
    ):
        assert cli(*args, code=5)["error"]["code"] == "user_only"
    assert len(sent) == before, "refused before any request was sent"
    monkeypatch.delenv("RATICODE_AGENT_SESSION")
    cli("tickets", "approve", key, "--expected-revision", "1")
    approved = cli("tickets", "show", proposal["id"])["data"]["ticket"]
    assert approved["status"] == "todo" and approved["proposed"] is False


def test_selfwork_objectives_list_newest_first_with_stale_ones_apart(backend):
    service, _, _ = backend
    for text in ("Older goal for the list", "Newer goal for the list"):
        cli("selfwork", "objectives", "add", "--text", text)
    older = next(
        i
        for i in cli("selfwork", "objectives")["data"]["items"]
        if i["text"] == "Older goal for the list"
    )
    cli("selfwork", "objectives", "check", "--id", older["id"])
    # A self-work session ends: what it finished goes stale.
    from gofer.ui import rem_objectives

    with service.store.connect() as db:
        rem_objectives.mark_stale(db, service.store, datetime.now(UTC))
    cli("selfwork", "objectives", "add", "--text", "Newest goal for the list")
    listed = cli("selfwork", "objectives")["data"]
    assert [i["text"] for i in listed["items"]] == [
        "Newest goal for the list",
        "Newer goal for the list",
        "Older goal for the list",
    ]
    assert (listed["open"], listed["done"], listed["stale"]) == (2, 0, 1)
    text = runner.invoke(app, ["selfwork", "objectives", "--output", "text"]).stdout
    assert "0/2 done" in text
    assert text.index("Newer goal") < text.index("Stale (done in earlier self-work sessions)")
    assert text.index("Stale (") < text.index("Older goal")
    page = runner.invoke(app, ["selfwork", "objectives", "--limit", "1", "--output", "text"])
    assert "2 more; list again with --offset 1." in page.stdout
    second = cli("selfwork", "objectives", "--limit", "1", "--offset", "1")["data"]
    assert [i["text"] for i in second["items"]] == ["Newer goal for the list"]
    # The order is fixed, so there is no move any more.
    assert cli("selfwork", "objectives", "move", "--id", older["id"], code=2)


def test_selfwork_status_set_export_apply_and_report(backend, tmp_path):
    status = cli("selfwork", "status")["data"]
    revision = status["settings"]["revision"]
    assert status["state"]["mode"] in {"off", "waiting", "paused"}
    assert (
        cli(
            "selfwork",
            "set",
            "--expected-revision",
            str(revision + 5),
            "--max-threads",
            "2",
            code=4,
        )["error"]["code"]
        == "conflict"
    )
    changed = cli(
        "selfwork",
        "set",
        "--expected-revision",
        str(revision),
        "--max-threads",
        "2",
        "--no-auto-pull-backlog",
        "--no-retry-blocked",
        "--session-token-limit",
        "500000",
        "--daily-token-limit",
        "2000000",
        "--rate-limit-percent",
        "80",
        "--daily-allowance-percent",
        "11",
    )["data"]
    assert changed["settings"]["max_threads"] == 2
    assert changed["settings"]["daily_allowance_percent"] == 11
    assert changed["settings"]["retry_blocked"] is False
    assert changed["state"]["daily_allowance"]["cap_percent"] == 11
    exported = runner.invoke(app, ["selfwork", "export"])
    settings = json.loads(exported.stdout)
    assert settings == {
        "enabled": changed["settings"]["enabled"],
        "max_threads": 2,
        "auto_pull_backlog": False,
        "session_token_limit": 500_000,
        "daily_token_limit": 2_000_000,
        "rate_limit_percent": 80,
        "daily_allowance_percent": 11,
        "allowance_mode": "daily",
        "pace_aim_percent": 97,
        "pace_lead_hours": 3,
        "auto_approve_proposals": False,
        "retry_blocked": False,
        "provider_accounts": {},
    }
    settings["max_threads"] = 3
    target = tmp_path / "self-work.json"
    target.write_text(json.dumps(settings))
    applied = cli("selfwork", "apply", "--file", str(target))["data"]
    assert applied["settings"]["max_threads"] == 3
    assert applied["settings"]["retry_blocked"] is False
    target.write_text(json.dumps({"budget": 5}))
    assert cli("selfwork", "apply", "--file", str(target), code=2)
    report = cli("selfwork", "report", "--mark-seen")
    assert report["command"] == "selfwork report"
    # Pace to reset replaces the daily cap: one choice, with its aim and finish.
    revision = applied["settings"]["revision"]
    paced = cli(
        "selfwork",
        "set",
        "--expected-revision",
        str(revision),
        "--allowance-mode",
        "pace",
        "--pace-aim",
        "50",
        "--pace-lead",
        "4",
    )["data"]
    assert paced["settings"]["allowance_mode"] == "pace"
    assert paced["settings"]["daily_allowance_percent"] == 0
    # Any aim from 1 to 100: half the week is fine.
    assert paced["settings"]["pace_aim_percent"] == 50
    assert paced["settings"]["pace_lead_hours"] == 4
    assert paced["state"]["allowance_pace"]["mode"] == "pace"
    status = runner.invoke(app, ["selfwork", "status", "--output", "text"])
    assert "allowance_mode=pace" in status.stdout
    both = cli(
        "selfwork",
        "set",
        "--expected-revision",
        str(paced["settings"]["revision"]),
        "--daily-allowance-percent",
        "10",
        code=2,
    )
    assert "can't both be on" in both["error"]["message"]
    assert cli(
        "selfwork",
        "set",
        "--expected-revision",
        str(paced["settings"]["revision"]),
        "--allowance-mode",
        "weekly",
        code=2,
    )


IRKUTSK = ZoneInfo("Asia/Irkutsk")


def sent_bodies(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """The bodies the CLI sends to the window and stop routes, in order."""
    bodies: list[Any] = []
    original = client_module.ApiClient.request

    def capture(self: Any, method: str, path: str, **kwargs: Any) -> Any:
        if path in {"/rem/kanban/window", "/rem/kanban/stop"}:
            bodies.append(kwargs.get("body"))
        return original(self, method, path, **kwargs)

    monkeypatch.setattr(client_module.ApiClient, "request", capture)
    return bodies


def refused(*args: str, error: str = "invalid_input") -> str:
    """Run a command that must be refused as bad input (exit 2); returns its message.

    The CLI's own checks say ``invalid_input``; the backend's refusals say ``invalid``.
    """
    envelope = cli(*args, code=2)
    assert envelope["error"]["code"] == error, envelope
    return str(envelope["error"]["message"])


def test_selfwork_window_refuses_bad_flags_before_sending_anything(backend, monkeypatch):
    bodies = sent_bodies(monkeypatch)
    either = "Give --until or --until-running-done."
    assert refused("selfwork", "window", "--until", "19:00", "--until-running-done") == either
    assert refused("selfwork", "window") == either
    assert refused("selfwork", "window", "--until", "19:00", "--then", "maybe") == (
        "--then is restore, on or off."
    )
    only = "--stop takes --until only."
    assert refused("selfwork", "window", "--stop", "--until", "19:00", "--from", "18:00") == only
    assert refused("selfwork", "window", "--stop", "--until-running-done") == only
    assert refused("selfwork", "window", "--stop") == only
    # Times and days are checked here, naming the bad value, not left to the backend's
    # "That isn't a self-work window."
    assert refused("selfwork", "window", "--until", "25:99") == (
        "--until takes HH:MM, such as 18:30, not '25:99'."
    )
    assert refused("selfwork", "window", "--from", "7pm", "--until", "19:00") == (
        "--from takes HH:MM, such as 18:30, not '7pm'."
    )
    assert refused("selfwork", "window", "--until", "19:00", "--until-day", "nextweek") == (
        "--until-day takes today, tonight, tomorrow or YYYY-MM-DD, such as 2026-12-24, "
        "not 'nextweek'."
    )
    assert "not '2026-02-30'" in refused(
        "selfwork", "window", "--until", "19:00", "--until-day", "2026-02-30"
    )
    assert refused(
        "selfwork", "window", "--from", "18:00", "--from-day", "Friday", "--until", "19:00"
    ).startswith("--from-day takes today, tonight, tomorrow or YYYY-MM-DD")
    assert refused("selfwork", "window", "--stop", "--until", "24:00").startswith("--until takes")
    assert bodies == []


def test_selfwork_window_sends_times_days_dates_and_zone_and_cancels(backend, monkeypatch):
    bodies = sent_bodies(monkeypatch)
    today = datetime.now(IRKUTSK).date()
    later = (today + timedelta(days=2)).isoformat()
    added = cli(
        "selfwork", "window",
        "--from", "10:00", "--from-day", "tomorrow",
        "--until", "11:30", "--until-day", later,
        "--timezone", "Asia/Irkutsk", "--then", "off", "--wait-for-idle",
    )["data"]  # fmt: skip
    assert bodies == [
        {
            "action": "schedule",
            "after_end": "off",
            "wait_for_idle": True,
            "end": {"time": "11:30", "date": later, "timezone": "Asia/Irkutsk"},
            "start": {"time": "10:00", "day": "tomorrow", "timezone": "Asia/Irkutsk"},
        }
    ]
    [window] = added["schedule"]["upcoming"]
    tomorrow = today + timedelta(days=1)
    starts = datetime(tomorrow.year, tomorrow.month, tomorrow.day, 10, tzinfo=IRKUTSK)
    ends = datetime.combine(date.fromisoformat(later), datetime.min.time(), IRKUTSK).replace(
        hour=11, minute=30
    )
    assert window["start_at"] == starts.astimezone(UTC).isoformat()
    assert window["end_at"] == ends.astimezone(UTC).isoformat()
    assert (window["timezone"], window["after_end"], window["wait_for_idle"]) == (
        "Asia/Irkutsk",
        "off",
        True,
    )
    # Cancelling it drops it; a window that is gone or never was can't be cancelled.
    assert cli("selfwork", "window", "--cancel", window["id"])["data"]["schedule"]["upcoming"] == []
    assert bodies[-1] == {"action": "cancel", "window_id": window["id"]}
    gone = cli("selfwork", "window", "--cancel", window["id"], code=4)
    assert gone["error"]["code"] == "conflict"
    assert cli("selfwork", "window", "--cancel", "no-such-window", code=4)["error"]["message"] == (
        "That self-work window already ended."
    )


def test_selfwork_window_that_ends_before_it_starts_says_so(backend):
    message = refused(
        "selfwork", "window",
        "--from", "10:00", "--from-day", "tomorrow",
        "--until", "09:00", "--until-day", "tomorrow",
        "--timezone", "Asia/Irkutsk",
        error="invalid",
    )  # fmt: skip
    assert message == (
        "The window would end at 9:00 AM tomorrow, before it starts at 10:00 AM tomorrow "
        "(Asia/Irkutsk)."
    )
    assert "already passed" not in message
    assert cli("selfwork", "status")["data"]["schedule"]["upcoming"] == []


def test_selfwork_window_stop_ends_self_work_at_a_time_then_leaves_it_off(backend, monkeypatch):
    bodies = sent_bodies(monkeypatch)
    # With self-work off there is nothing to stop.
    cli("selfwork", "off")
    off = cli("selfwork", "window", "--stop", "--until", "23:59", code=4)
    assert off["error"]["message"] == "Self-work is off, so there's nothing to stop."
    cli("selfwork", "on")
    stopping = cli(
        "selfwork", "window", "--stop", "--until", "23:59", "--timezone", "Asia/Irkutsk"
    )["data"]
    assert bodies[-1] == {
        "action": "stop_at",
        "end": {"time": "23:59", "timezone": "Asia/Irkutsk"},
    }
    window = stopping["schedule"]["active"]
    assert (window["after_end"], window["timezone"]) == ("off", "Asia/Irkutsk")
    end = datetime.fromisoformat(window["end_at"]).astimezone(IRKUTSK)
    assert (end.hour, end.minute) == (23, 59)


def test_selfwork_stop_when_refuses_bad_flags_before_sending_anything(backend, monkeypatch):
    bodies = sent_bodies(monkeypatch)
    alone = "--day and --timezone go with --no-later-than."
    assert refused("selfwork", "stop-when", "Tests pass", "--day", "today") == alone
    assert refused("selfwork", "stop-when", "--timezone", "Asia/Irkutsk") == alone
    assert refused("selfwork", "stop-when", "--clear", "everything") == (
        "--clear is condition, no-later-than or both."
    )
    assert refused("selfwork", "stop-when") == "Give a condition, --no-later-than, or --clear."
    assert refused("selfwork", "stop-when", "--no-later-than", "7 PM") == (
        "--no-later-than takes HH:MM, such as 18:30, not '7 PM'."
    )
    assert refused(
        "selfwork", "stop-when", "--no-later-than", "19:00", "--day", "next week"
    ).endswith("not 'next week'.")
    assert bodies == []


def test_selfwork_auto_approval_needs_the_users_confirmation(backend, tmp_path, monkeypatch):
    revision = cli("selfwork", "status")["data"]["settings"]["revision"]
    # Turning it on says what it allows and needs the explicit flag; nothing is sent first.
    refused = cli("selfwork", "set", "--expected-revision", str(revision), "--auto-approve", code=2)
    assert "--confirm-auto-approve" in refused["error"]["message"]
    monkeypatch.setenv("RATICODE_AGENT_SESSION", "1")
    agent = cli(
        "selfwork",
        "set",
        "--expected-revision",
        str(revision),
        "--auto-approve",
        "--confirm-auto-approve",
        code=5,
    )
    assert agent["error"]["code"] == "user_only"
    monkeypatch.delenv("RATICODE_AGENT_SESSION")
    on = cli(
        "selfwork",
        "set",
        "--expected-revision",
        str(revision),
        "--auto-approve",
        "--confirm-auto-approve",
    )
    assert on["data"]["settings"]["auto_approve_proposals"] is True
    assert (
        "Auto-approval is on: 0 tickets approved"
        in runner.invoke(app, ["selfwork", "status", "--output", "text"]).stdout
    )
    exported = json.loads(runner.invoke(app, ["selfwork", "export"]).stdout)
    assert exported["auto_approve_proposals"] is True
    off = cli("selfwork", "set", "--expected-revision", str(revision + 1), "--no-auto-approve")
    assert off["data"]["settings"]["auto_approve_proposals"] is False
    # A file that turns it back on needs the same confirmation.
    target = tmp_path / "self-work.json"
    target.write_text(json.dumps(exported))
    assert (
        "--confirm-auto-approve"
        in (cli("selfwork", "apply", "--file", str(target), code=2)["error"]["message"])
    )
    applied = cli("selfwork", "apply", "--file", str(target), "--confirm-auto-approve")
    assert applied["data"]["settings"]["auto_approve_proposals"] is True


def test_errors_go_to_stderr_with_an_envelope_and_exit_code(backend, monkeypatch, tmp_path):
    # Given the address directly, the backend gets the wrong token and rejects it
    # (through endpoint.json the CLI wouldn't send a token the backend can't prove).
    published = json.loads((tmp_path / "data" / "headless" / "endpoint.json").read_text())
    monkeypatch.setenv("RATICODE_URL", published["url"])
    monkeypatch.setenv("RATICODE_TOKEN", "wrong")
    result = runner.invoke(app, ["rem", "tasks", "list"])
    assert result.exit_code == 5
    assert json.loads(result.stdout)["error"]["http"] == 401
    assert "rejected" in result.stderr
    text = runner.invoke(app, ["rem", "tasks", "list", "--output", "text"])
    assert text.exit_code == 5 and text.stdout == ""
    assert text.stderr.startswith("Raticode rem tasks list:")


def test_unreachable_backend_exits_6(tmp_path, monkeypatch):
    for name in CLIENT_ENV:
        monkeypatch.delenv(name, raising=False)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    monkeypatch.setenv("RATICODE_URL", f"http://127.0.0.1:{port}")
    monkeypatch.setenv("RATICODE_DATA_DIR", str(tmp_path))
    result = runner.invoke(app, ["selfwork", "status"])
    assert result.exit_code == 6
    assert json.loads(result.stdout)["error"]["code"] == "unreachable"


def test_task_create_names_its_threads_provider_model_and_account(backend):
    """`--account` is the thread picker's Account menu for a task: it wins over Rem's setting."""
    created = cli(
        "rem",
        "tasks",
        "create",
        "--title",
        "On work",
        "--type",
        "reminder",
        "--prompt",
        "Check in",
        "--schedule",
        '{"kind": "daily", "local_time": "09:00", "timezone": "UTC"}',
        "--provider",
        "claude_code",
        "--model",
        "fable",
        "--account",
        "work",
    )["data"]["task"]
    assert created["provider"] == "claude_code"
    assert created["model"] == "fable"
    assert created["provider_profile"] == "work"


def test_decisions_show_and_paths_print_each_record_paths_file_count(backend):
    import subprocess as sp

    service, project, _ = backend
    env = {
        "GIT_AUTHOR_NAME": "T",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "T",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
        "PATH": __import__("os").environ["PATH"],
    }
    (project / "docs").mkdir()
    (project / "docs" / "releasing.md").write_text("# Releasing\n")
    (project / "secrets").mkdir()
    for name in ("a", "b", "c"):
        (project / "secrets" / name).write_text(name)
    for args in (["init", "-q", "-b", "dev"], ["add", "-A"], ["commit", "-q", "-m", "start"]):
        sp.run(["git", "-C", str(project), *args], check=True, capture_output=True, env=env)
    cli("rem", "decisions", "add", "branch.integration", "dev", "--project", str(project))
    cli(
        "rem",
        "decisions",
        "add",
        "adr:release",
        "dev to stage",
        "--project",
        str(project),
        "--record",
        "--question",
        "How does work reach a release?",
        "--applies-to",
        "github/workflows/**",
        "--applies-to",
        "docs/releasing.md",
        "--forbids",
        "secrets/**",
    )
    listed = cli("rem", "decisions", "list")["data"]["items"]
    record_id = next(i["id"] for i in listed if i.get("remember_as") == "record")
    shown = cli("rem", "decisions", "show", record_id, "--output", "text").stdout
    assert "Applies to: github/workflows/** (matches no files), docs/releasing.md (1 file)" in shown
    assert "Never: secrets/** (matches 3 files that exist now)" in shown
    assert "Paths counted on dev at " in shown
    counted = cli(
        "rem",
        "decisions",
        "paths",
        "--id",
        record_id,
        "--applies-to",
        ".github/workflows/**",
        "--forbids",
        "docs/**",
        "--output",
        "text",
    ).stdout
    assert "Applies to: .github/workflows/** (matches no files)" in counted
    assert "Never: docs/** (matches 1 file that exists now)" in counted
    data = cli("rem", "decisions", "paths", "--project", str(project), "--applies-to", "docs/**")
    assert data["data"]["path_counts"]["applies_to"] == {"docs/**": 1}
    for args, message in (
        (["--applies-to", "docs/**"], "Give --project or --id."),
        (["--project", str(project), "--id", record_id, "--applies-to", "x"], "--project or --id"),
        (["--project", str(project)], "Give --applies-to or --forbids."),
    ):
        refused = cli("rem", "decisions", "paths", *args, code=2)["error"]
        assert refused["code"] == "invalid_input" and message in refused["message"], args


def test_decisions_show_names_the_commit_that_added_a_record_read_from_the_repository(backend):
    import subprocess as sp

    service, project, _ = backend
    env = {
        "GIT_AUTHOR_NAME": "Other Person",
        "GIT_AUTHOR_EMAIL": "other@example.invalid",
        "GIT_AUTHOR_DATE": "2026-03-04T05:06:07+00:00",
        "GIT_COMMITTER_NAME": "T",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
        "PATH": __import__("os").environ["PATH"],
    }
    folder = project / ".raticode" / "decisions"
    folder.mkdir(parents=True)
    (folder / "0001-tabs.md").write_text("---\nstatus: accepted\ntitle: Indentation\n---\nTabs.\n")
    for args in (["init", "-q", "-b", "dev"], ["add", "-A"], ["commit", "-q", "-m", "start"]):
        sp.run(["git", "-C", str(project), *args], check=True, capture_output=True, env=env)
    added = sp.run(
        ["git", "-C", str(project), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    cli("rem", "decisions", "add", "branch.integration", "dev", "--project", str(project))
    listed = cli("rem", "decisions", "list", "--project", str(project))["data"]["items"]
    record_id = next(i["id"] for i in listed if i.get("record_path", "").endswith("0001-tabs.md"))
    shown = cli("rem", "decisions", "show", record_id, "--output", "text").stdout
    expected = f"Read from the repository: added in {added[:12]} by Other Person on 2026-03-04."
    assert expected in shown
    assert "You decided" not in shown and "other@example.invalid" not in shown
    branch = next(i["id"] for i in listed if i.get("topic") == "branch.integration")
    assert "You decided on " in cli("rem", "decisions", "show", branch, "--output", "text").stdout


def test_decisions_retire_keeps_a_written_record_and_says_what_happened_to_its_file(backend):
    import subprocess as sp

    service, project, _ = backend
    env = {
        "GIT_AUTHOR_NAME": "T",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "T",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
        "PATH": __import__("os").environ["PATH"],
    }
    (project / "README.md").write_text("# App\n")
    for args in (["init", "-q", "-b", "dev"], ["add", "-A"], ["commit", "-q", "-m", "start"]):
        sp.run(["git", "-C", str(project), *args], check=True, capture_output=True, env=env)
    cli("rem", "decisions", "add", "branch.integration", "dev", "--project", str(project))
    cli(
        "rem",
        "decisions",
        "add",
        "adr:db",
        "SQLite",
        "--project",
        str(project),
        "--record",
        "--question",
        "Which database?",
    )
    listed = cli("rem", "decisions", "list")["data"]["items"]
    record = next(i for i in listed if i.get("remember_as") == "record")
    fact = next(i for i in listed if i["topic"] == "branch.integration")
    assert record["record_path"]
    refused = runner.invoke(app, ["rem", "decisions", "retire", fact["id"]])
    assert refused.exit_code != 0
    assert "forget this one instead" in (refused.stdout + str(refused.exception))
    shown = cli("rem", "decisions", "retire", record["id"], "--output", "text").stdout
    assert shown.startswith(f"Retired {record['id']}: workers stop getting it")
    assert "status: rejected" in shown
    assert f"{record['id']}  retired: Which database?" in shown
    items = cli("rem", "decisions", "list")["data"]["items"]
    assert len(items) == len(listed)
    retired = next(i for i in items if i["id"] == record["id"])
    assert retired["status"] == "rejected" and retired["retired_at"]
    text = sp.run(
        ["git", "-C", str(project), "show", f"dev:{record['record_path']}"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert "status: rejected" in text


def _scanned_project(project: Path) -> None:
    """A repository whose CI and package.json name the same check command."""
    (project / ".github" / "workflows").mkdir(parents=True)
    (project / "package.json").write_text(json.dumps({"scripts": {"test": "vitest run"}}))
    (project / "pnpm-lock.yaml").write_text("lockfileVersion: 9\n")
    (project / ".github" / "workflows" / "ci.yml").write_text(
        "on:\n  pull_request:\n    branches: [main]\njobs:\n  test:\n    steps:\n"
        "      - run: pnpm run test\n"
    )
    git(project, "init", "-q", "-b", "main")
    git(project, "add", "-A")
    git(project, "commit", "-qm", "init")


def _decision(topic: str) -> dict[str, Any]:
    items = cli("rem", "decisions", "list")["data"]["items"]
    return next(i for i in items if i["topic"] == topic)


def test_decisions_scan_preview_records_nothing_and_use_and_change_decide_its_questions(backend):
    service, project, _ = backend
    _scanned_project(project)
    preview = cli("rem", "decisions", "scan", str(project), "--preview")["data"]
    found = preview["scan"]["topics"]["checks.fast"]
    assert found[0]["answer"] == "pnpm run test"
    assert preview["outcomes"] == [] and preview["items"] == []
    shown = cli("rem", "decisions", "scan", str(project), "--preview", "--output", "text").stdout
    assert f"Scanned {project.resolve()} (read: .github/workflows/ci.yml)." in shown
    assert "checks.fast: pnpm run test\n" in shown
    assert "branch.integration: nothing found" in shown
    assert cli("rem", "decisions", "list")["data"]["items"] == []

    scanned = cli("rem", "decisions", "scan", str(project), "--output", "text").stdout
    check = _decision("checks.fast")
    assert check["status"] == "pending"
    assert f"checks.fast: pnpm run test [waiting for you {check['id']}]" in scanned

    used = cli("rem", "decisions", "use", check["id"])["data"]
    item = next(i for i in used["items"] if i["id"] == check["id"])
    assert (item["status"], item["decided_by"]) == ("confirmed", "user")
    assert item["answer"] == "pnpm run test"
    assert item["history"][-1]["action"] == "confirmed"

    # Asked again, the question waits as a new card; Change answers it with the user's own.
    cli("rem", "decisions", "reopen", check["id"])
    again = next(
        i
        for i in cli("rem", "decisions", "list")["data"]["items"]
        if i["topic"] == "checks.fast" and i["status"] == "pending"
    )
    changed = cli("rem", "decisions", "change", again["id"], "pnpm run lint")["data"]["items"]
    item = next(i for i in changed if i["id"] == again["id"])
    assert (item["status"], item["answer"]) == ("confirmed", "pnpm run lint")
    assert item["history"][-1]["action"] == "changed"
    before = next(i for i in changed if i["id"] == check["id"])
    assert (before["status"], before["superseded_by"]) == ("superseded", again["id"])
    # A decision that isn't recorded is the backend's to refuse, as not found.
    refused = cli("rem", "decisions", "change", "D-999", "x", code=ExitCode.NOT_FOUND)
    assert refused["error"]["code"] == "not_found"


def test_decisions_edit_corrects_wording_and_record_parts_and_refuses_a_stale_revision(backend):
    service, project, _ = backend
    _scanned_project(project)
    cli(
        "rem",
        "decisions",
        "add",
        "adr:db",
        "SQLite",
        "--project",
        str(project),
        "--record",
        "--question",
        "Which database?",
        "--context",
        "One computer",
    )
    record = _decision("adr:db")
    edited = cli("rem", "decisions", "edit", record["id"], "--why", "No server to run")["data"]
    item = next(i for i in edited["items"] if i["id"] == record["id"])
    assert (item["status"], item["answer"], item["why"]) == (
        "confirmed",
        "SQLite",
        "No server to run",
    )
    assert item["history"][-1]["action"] == "edited"

    cli(
        "rem",
        "decisions",
        "edit",
        record["id"],
        "--context",
        "One computer, many readers",
        "--applies-to",
        "src/store/**",
        "--note",
        "Readers grew",
    )
    item = _decision("adr:db")
    assert item["record"]["context"] == "One computer, many readers"
    assert item["record"]["applies_to"] == ["src/store/**"]
    assert item["history"][-1] == {
        **item["history"][-1],
        "action": "edited",
        "note": "Readers grew",
    }

    revision = cli("rem", "decisions", "list")["data"]["revision"]
    stale = cli(
        "rem",
        "decisions",
        "edit",
        record["id"],
        "--why",
        "Changed elsewhere",
        "--expected-revision",
        str(revision - 1),
        code=ExitCode.CONFLICT,
    )
    assert stale["error"]["code"] == "conflict"
    assert _decision("adr:db")["why"] == "No server to run"
    nothing = cli("rem", "decisions", "edit", record["id"], code=ExitCode.USAGE)["error"]
    assert nothing["message"] == "Give --answer, --question, --why or a record part."


def test_decisions_replace_keeps_the_old_decision_as_replaced_and_links_both(backend):
    service, project, _ = backend
    _scanned_project(project)
    cli(
        "rem",
        "decisions",
        "add",
        "adr:db",
        "SQLite",
        "--project",
        str(project),
        "--record",
        "--question",
        "Which database?",
        "--context",
        "One computer",
    )
    old = _decision("adr:db")
    shown = cli("rem", "decisions", "replace", old["id"], "Postgres", "--why", "Many computers")[
        "data"
    ]["items"]
    before = next(i for i in shown if i["id"] == old["id"])
    new = next(i for i in shown if i["topic"] == "adr:db" and i["id"] != old["id"])
    assert (before["status"], before["superseded_by"]) == ("superseded", new["id"])
    assert (new["status"], new["answer"], new["why"]) == ("confirmed", "Postgres", "Many computers")
    assert new["supersedes"] == old["id"] and new["question"] == "Which database?"
    # A record keeps the parts it isn't given anew.
    assert new["remember_as"] == "record" and new["record"]["context"] == "One computer"
    again = cli("rem", "decisions", "replace", old["id"], "MySQL", code=ExitCode.USAGE)["error"]
    assert "Only a decision in force can be replaced." in again["message"]


def test_decision_usage_refusals_print_an_envelope_without_a_backend(tmp_path, monkeypatch):
    """A usage refusal exits 2 with a JSON reply before any backend is looked for."""
    for name in CLIENT_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("RATICODE_DATA_DIR", str(tmp_path))
    for args, command in (
        (["rem", "decisions", "edit", "D-1"], "rem decisions edit"),
        (["rem", "landing", "set"], "rem landing set"),
        (["rem", "decisions", "add", "t", "a", "--record"], "rem decisions add"),
        (["rem", "decisions", "paths", "--applies-to", "x"], "rem decisions paths"),
    ):
        result = runner.invoke(app, [*args, "--output", "json"])
        assert result.exit_code == ExitCode.USAGE, (args, result.exception)
        envelope = json.loads(result.stdout)
        assert envelope["ok"] is False and envelope["command"] == command
        assert "Traceback" not in result.stderr
        assert result.stderr.startswith(f"Raticode {command}: ")


def test_a_decision_notice_line_names_the_question_its_id_project_and_recommendation() -> None:
    from gofer.cli.commands.rem_api import _notice_line

    notice = {
        "kind": "decision",
        "reason": "needs_you",
        "body": "Rem has a question: Which branch?",
        "project_name": "Raticode",
        "decision": {"id": "D-12", "question": "Which branch?", "recommended": "dev"},
    }
    assert _notice_line(notice) == (
        "needs_you: Rem has a question: Which branch? (D-12, Raticode; Rem recommends dev)"
    )
    bare = {**notice, "project_name": "", "decision": {"id": "D-3", "recommended": ""}}
    assert _notice_line(bare) == "needs_you: Rem has a question: Which branch? (D-3)"


def test_ticket_line_names_the_desktop_a_proposal_came_from():
    from gofer.cli.commands.tickets import _line

    base = {"key": "REM-4", "status": "backlog", "revision": 1, "title": "Cache the index"}
    assert _line({**base, "proposed": True, "proposed_on": "Desk B"}).endswith(
        "Rem: Cache the index (proposal from Desk B)"
    )
    assert _line({**base, "proposed": True, "proposed_on": ""}).endswith("(proposal)")
    # Once approved it is an ordinary ticket again.
    assert _line({**base, "proposed": False, "proposed_on": "Desk B"}).endswith("Cache the index")


def test_selfwork_sets_levels_of_effort_and_each_projects_own_objectives(backend, tmp_path):
    service, project, _ = backend
    trading = tmp_path / "agent-trading"
    trading.mkdir()
    service.configure(
        {
            "provider": "codex",
            "projects": [
                {"root": str(project), "name": "project"},
                {"root": str(trading), "name": "agent-trading"},
            ],
        }
    )
    service.kanban.set_participant_projects(
        "user",
        {"participant_id": "rem", "projects": [str(project), str(trading)], "expected_revision": 0},
    )
    status = cli("selfwork", "status")["data"]
    assert [(r["name"], r["effort_percent"]) for r in status["projects"]] == [
        ("project", 50),
        ("agent-trading", 50),
    ]
    revision = str(status["settings"]["revision"])
    changed = cli("selfwork", "set", "--expected-revision", revision, "--effort", "project=70")
    assert changed["data"]["settings"]["project_effort"] == {str(project): 70, str(trading): 30}
    text = runner.invoke(app, ["selfwork", "status", "--output", "text"]).stdout
    assert "agent-trading: level of effort 30%" in " ".join(text.split())
    refused = cli("selfwork", "set", "--expected-revision", "9", "--effort", "nowhere=5", code=2)
    assert "isn't one of Rem's projects" in refused["error"]["message"]
    cli("selfwork", "objectives", "add", "--text", "Improve reliability everywhere")
    cli(
        "selfwork",
        "objectives",
        "add",
        "--project",
        "agent-trading",
        "--text",
        "Cut the trading strategy's drawdowns",
    )
    listed = cli("selfwork", "objectives")["data"]
    assert [i["text"] for i in listed["items"]] == ["Improve reliability everywhere"]
    assert [i["text"] for i in listed["projects"][str(trading)]["items"]] == [
        "Cut the trading strategy's drawdowns"
    ]
    own = cli("selfwork", "objectives", "--project", "agent-trading")["data"]
    assert [i["text"] for i in own["items"]] == ["Cut the trading strategy's drawdowns"]
    text = runner.invoke(app, ["selfwork", "objectives", "--output", "text"]).stdout
    assert "agent-trading's own objectives" in text
    # edit --project moves a global objective there, and --global brings it back; same ID.
    goal = listed["items"][0]["id"]
    moved = cli("selfwork", "objectives", "edit", "--id", goal, "--project", "agent-trading")
    assert moved["data"]["items"] == []
    assert goal in [i["id"] for i in moved["data"]["projects"][str(trading)]["items"]]
    back = cli(
        "selfwork", "objectives", "edit", "--id", goal, "--global", "--done-when", "No flaky runs"
    )["data"]
    assert (back["items"][0]["id"], back["items"][0]["done_when"]) == (goal, "No flaky runs")
    both = cli(
        "selfwork", "objectives", "edit", "--id", goal, "--global", "--project", "project", code=2
    )
    assert "--global goes with edit" in both["error"]["message"]
    assert cli("selfwork", "objectives", "remove", "--id", goal, "--global", code=2)


def test_selfwork_objectives_ask_is_the_ask_rem_button(backend, monkeypatch):
    service, project, _ = backend
    from gofer.ui import rem_objective_ideas

    service.kanban.set_participant_projects(
        "user", {"participant_id": "rem", "projects": [str(project)], "expected_revision": 0}
    )
    broad = [
        "Improve UX across the project's features",
        "Audit unit tests and rewrite or remove unhelpful ones",
        "Harden error handling across the project",
    ]
    usual = service.generate

    def generate(prompt: str, config: Any, cancel: Any) -> Any:
        if prompt.startswith(rem_objective_ideas.RULES):
            return {"objectives": [{"text": t} for t in broad]}
        return usual(prompt, config, cancel)

    service.generate = generate
    refused = cli("selfwork", "objectives", "ask", code=2)
    assert "ask needs --project" in refused["error"]["message"]
    asked = runner.invoke(
        app, ["selfwork", "objectives", "ask", "--project", "project", "--output", "text"]
    )
    assert asked.exit_code == 0, asked.stdout
    assert "selfwork objectives list --project project" in asked.stdout
    service.self_work.ideas._threads[str(project)].join(timeout=10)
    own = cli("selfwork", "objectives", "--project", "project")["data"]
    assert [i["text"] for i in own["items"]] == broad
    assert own["asking"][str(project)]["state"] == "added"
    monkeypatch.setenv("RATICODE_AGENT_SESSION", "1")
    assert cli("selfwork", "objectives", "ask", "--project", "project", code=5)


def _requests(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, Any, Any]]:
    """Each request the CLI sends, with its body and query."""
    seen: list[tuple[str, str, Any, Any]] = []
    original = client_module.ApiClient.request

    def recorded(self: Any, method: str, path: str, **kwargs: Any) -> Any:
        seen.append((method, path, kwargs.get("body"), kwargs.get("query")))
        return original(self, method, path, **kwargs)

    monkeypatch.setattr(client_module.ApiClient, "request", recorded)
    return seen


def test_landing_set_and_show_take_the_project_folder_where_it_is_typed(backend, monkeypatch):
    service, project, _ = backend
    seen = _requests(monkeypatch)
    monkeypatch.chdir(project)
    cli("rem", "landing", "set", "--project", ".", "--automatic", "off")
    assert seen[-1] == (
        "PUT",
        "/rem/landing",
        {"project": str(project.resolve()), "automatic": False},
        None,
    )
    assert service.landing()["projects"][0]["automatic"] is False
    (project / "sub").mkdir()
    monkeypatch.chdir(project / "sub")
    shown = cli("rem", "landing", "show", "--project", "..", "--output", "text").stdout
    assert seen[-1][3] == {"project": str(project.resolve())}
    assert shown.splitlines() == [
        "Automatic landing: on by default",
        "Default landing branch: none",
        "project: lands on no branch, automatic landing off",
    ]


def test_landing_show_prints_the_defaults_and_each_open_projects_landing(backend):
    service, project, _ = backend
    shown = cli("rem", "landing", "show", "--output", "text").stdout
    assert shown.splitlines() == [
        "Automatic landing: on by default",
        "Default landing branch: none",
        "project: lands on no branch, automatic landing on (the default)",
    ]
    # A default branch the repository lacks is never said to be where work lands.
    changed = cli("rem", "landing", "set", "--branch", "release", "--automatic", "off")["data"]
    assert changed["said"] == (
        "Landing settings changed: Automatic landing for every project by default: on → off; "
        "Default landing branch: none → release."
    )
    shown = cli("rem", "landing", "show", "--output", "text").stdout
    assert shown.splitlines() == [
        "Automatic landing: off by default",
        "Default landing branch: release",
        "project: release isn't in this repository, so nothing lands here, "
        "automatic landing off (the default)",
    ]
    # The project's own branch is its decision, and must be a branch its repository has.
    git(project, "init", "-q", "-b", "main")
    git(project, "commit", "-q", "--allow-empty", "-m", "init")
    git(project, "branch", "dev")
    refused = cli("rem", "landing", "set", "--project", str(project), "--branch", "devv", code=2)[
        "error"
    ]
    assert refused["http"] == 400
    assert "devv isn't a branch in project. Its branches include dev and main." in str(refused)
    said = cli(
        "rem", "landing", "set", "--project", str(project), "--branch", "dev", "--output", "text"
    ).stdout.splitlines()
    assert said[0] == "Landing settings changed: Landing branch in project: none → dev."
    assert said[-1] == "project: lands on dev (its decision), automatic landing off (the default)"


def test_landing_set_refuses_bad_usage_before_sending_anything(backend, monkeypatch, tmp_path):
    service, project, _ = backend
    seen = _requests(monkeypatch)
    for args, message in (
        (["--automatic", "maybe"], "--automatic is on or off"),
        (["--automatic", "default"], "--automatic is on or off"),
        (["--project", str(project), "--automatic", "maybe"], "or default with --project"),
        ([], "Give --automatic or --branch"),
        (["--project", str(project)], "Give --automatic or --branch"),
    ):
        refused = cli("rem", "landing", "set", *args, code=ExitCode.USAGE)["error"]
        assert refused["code"] == "usage" and message in refused["message"], args
    assert seen == []
    # A folder that isn't there is the backend's to refuse, and nothing changes.
    gone = tmp_path / "gone"
    result = runner.invoke(
        app, ["rem", "landing", "set", "--project", str(gone), "--branch", "dev"]
    )
    assert result.exit_code != 0
    error = json.loads(result.stdout.splitlines()[-1])["error"]
    assert error["http"] == 400
    assert f"There is no project folder at {gone.resolve()}" in error["message"]
    assert service.landing()["projects"][0]["branch"] == ""


def test_screenshot_review_show_and_set_send_the_setting_and_print_it(backend, monkeypatch):
    service, _, _ = backend
    seen = _requests(monkeypatch)
    shown = cli("rem", "screenshot-review", "show", "--output", "text").stdout
    assert seen[-1][:2] == ("GET", "/rem/screenshot-review")
    off = "Screenshot review: off. Reviews don't ask for screenshots of changed UI."
    assert shown.strip() == off
    turned_on = cli("rem", "screenshot-review", "set", "on")
    assert seen[-1] == ("PUT", "/rem/screenshot-review", {"enabled": True}, None)
    assert turned_on["data"] == {"enabled": True} and service.ui_review_on() is True
    shown = cli("rem", "screenshot-review", "show", "--output", "text").stdout
    assert shown.startswith("Screenshot review: on. Reviews of develop and maintain work")
    cli("rem", "screenshot-review", "set", "off")
    assert seen[-1] == ("PUT", "/rem/screenshot-review", {"enabled": False}, None)
    assert service.screenshot_review() == {"enabled": False}


def test_screenshot_review_set_refuses_a_bad_state_before_sending_anything(backend, monkeypatch):
    service, _, _ = backend
    seen = _requests(monkeypatch)
    for state in ("yes", "ON", "true"):
        refused = cli("rem", "screenshot-review", "set", state, code=ExitCode.USAGE)["error"]
        assert refused["code"] == "usage" and "Give on or off" in refused["message"], state
    assert seen == []
    assert service.ui_review_on() is False


def test_rems_from_the_cli_with_their_own_objectives_and_confirmed_auto_approval(backend, tmp_path):
    service, project, _ = backend
    service.configure(
        {"provider": "codex", "projects": [{"root": str(project), "name": "project"}]}
    )
    added = cli("rem", "rems", "add", "Pax", "--project", str(project), "--picture", "teal")
    pax = next(r for r in added["data"]["rems"] if r["name"] == "Pax")
    # Without a name, the Rem gets an unused rat name from the bundled list.
    unnamed = cli("rem", "rems", "add")["data"]
    assert pax["picture"] == "teal" and unnamed["added"]["picture"] == "amber"
    assert unnamed["added"]["name"] in rems.name_list()
    assert unnamed["added"]["name"].casefold() not in {"rem", "pax"}
    assert pax["projects"] == [str(project)] and pax["self_work"]["enabled"] is False
    # Turning on auto-approval needs the same confirmation as `selfwork set`.
    cli("rem", "rems", "edit", "Pax", "--approve-own", "on", code=2)
    edited = cli("rem", "rems", "edit", "Pax", "--approve-own", "on", "--confirm-auto-approve")
    assert next(r for r in edited["data"]["rems"] if r["name"] == "Pax")["self_work"][
        "auto_approve_proposals"
    ]
    # "Retry blocked tasks" is on for an added Rem until it's turned off.
    assert pax["self_work"]["retry_blocked"] is True
    cli("rem", "rems", "edit", "Pax", "--retry-blocked", "maybe", code=2)
    edited = cli("rem", "rems", "edit", "Pax", "--retry-blocked", "off")
    paxed = next(r for r in edited["data"]["rems"] if r["name"] == "Pax")
    assert paxed["self_work"]["retry_blocked"] is False
    # Each Rem's objectives are its own; --rem picks the Rem.
    cli("selfwork", "objectives", "add", "--rem", "Pax", "--text", "Fix what Hamtaro files")
    cli("selfwork", "objectives", "add", "--rem", "pax", "--project", "project", "--text", "Ship")
    listed = cli("selfwork", "objectives", "--rem", "Pax")["data"]["items"]
    assert {i["text"] for i in listed} >= {"Fix what Hamtaro files"}
    assert [i["text"] for i in cli("selfwork", "objectives")["data"]["items"]] == []
    cli("selfwork", "objectives", "--rem", "Juno", code=2)


def test_rems_fallback_providers_from_the_cli_and_stop_using_fallback(backend):
    service, _, _ = backend
    service.configure({"provider": "claude_code"})
    fallbacks = '[{"provider": "codex", "model": "gpt-5.5"}, {"provider": "cursor"}]'
    edited = cli("rem", "rems", "edit", "rem", "--fallbacks", fallbacks)["data"]
    rem = next(r for r in edited["rems"] if r["id"] == "rem")
    assert rem["fallback_providers"] == [
        {"provider": "codex", "model": "gpt-5.5"},
        {"provider": "cursor", "model": ""},
    ]
    cli("rem", "rems", "edit", "rem", "--fallbacks", "not json", code=ExitCode.USAGE)
    service.fallbacks.failed("rem", "claude_code", "", "maintenance", "claude_code")
    listed = cli("rem", "rems", "list", "--output", "text")
    assert "using fallback Codex (gpt-5.5)" in " ".join(listed.stdout.split())
    stopped = cli("rem", "rems", "edit", "rem", "--stop-fallback")["data"]
    assert next(r for r in stopped["rems"] if r["id"] == "rem")["fallback"] is None
    assert service.fallbacks.provider_for("rem", "claude_code") == "claude_code"


def test_tasks_archive_unarchive_and_list_archived(backend):
    from tests.unit.test_rem_task_archive import _finished

    service, _, _ = backend
    clock = datetime.now(UTC)
    with service.store.connect() as db:
        _finished(db, service.store, "recent", clock - timedelta(hours=2))
        _finished(db, service.store, "old", clock - timedelta(days=9))
    assert [task["id"] for task in cli("rem", "tasks", "list")["data"]] == ["recent"]
    assert [task["id"] for task in cli("rem", "tasks", "list", "--archived")["data"]] == ["old"]

    archived = cli("rem", "tasks", "archive", "--output", "text").stdout
    assert "Archived 1 task." in archived
    assert cli("rem", "tasks", "list")["data"] == []
    listed = cli("rem", "tasks", "list", "--archived")["data"]
    assert [task["id"] for task in listed] == ["recent", "old"]
    assert [task["archived_by"] for task in listed] == ["user", "age"]

    back = cli("rem", "tasks", "unarchive", "recent", "old")
    assert back["command"] == "rem tasks unarchive"
    assert back["data"] == {"restored": ["recent"], "count": 1, "skipped": 0}
    assert [task["id"] for task in cli("rem", "tasks", "list")["data"]] == ["recent"]
