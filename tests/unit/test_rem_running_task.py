"""Exercise the same tool URL, provider interruption and reply path used by the app."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from gofer.ui import rem_running_task, rems
from gofer.ui.rem_home import RemHome
from gofer.ui.rem_home_recall import history_entry
from tests.unit.test_rem_home import force_run, recipe, wait_run
from tests.unit.test_rem_home import home as home
from tests.unit.test_tool_server import request


def message(url: str, kind: str, text: str, **extra: Any) -> dict[str, Any]:
    return dict(
        request(
            url,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "message", "arguments": {"kind": kind, "text": text, **extra}},
            },
        )[1]["result"]
    )


def workers(home: RemHome, tmp_path: Path, count: int = 1):
    original = home.source
    urls: dict[str, str] = {}
    received: dict[str, str] = {}

    async def source(**kwargs: Any):
        thread = kwargs["conversation_id"]
        if "independent read-only reviewer" not in kwargs["agent_instructions"]:
            if thread not in urls:
                urls[thread] = kwargs["trusted_rem_wait_url"]
                while not kwargs["cancel_event"].is_set():
                    await asyncio.sleep(0.01)
                return
            received[thread] = kwargs["messages"][-1]["body"]
        async for event in original(**kwargs):
            yield event

    home.source = source
    tasks = []
    for index in range(count):
        folder = tmp_path / str(index)
        folder.mkdir()
        tasks.append(home.create_task({"request_id": f"create-{index}", **recipe(folder)})["task"])
    deadline = time.monotonic() + 15
    while len(urls) != count:
        home.tick()
        assert time.monotonic() < deadline, home.store.tasks()
        time.sleep(0.01)
    return tasks, urls, received


def updates(home: RemHome) -> list[dict[str, Any]]:
    return [m for m in home.store.conversation()["messages"] if "running_task" in m]


def test_question_reaches_only_the_running_worker_that_asked(home: RemHome, tmp_path: Path):
    tasks, urls, received = workers(home, tmp_path, 2)
    first, second = [task["active_run"]["thread_id"] for task in tasks]
    for thread in [first, second]:
        result = message(urls[thread], "question", "Which branch? I recommend dev.")
        assert not result.get("isError"), result
    one, two = updates(home)
    assert one["body"].startswith("@You") and two["running_task"]["open"]
    assert message(urls[first], "question", "Again?").get("isError")
    reply = {"request_id": "answer", "refers_to": two["id"], "body": "Use dev."}
    receipt = home.submit_message(reply)
    assert receipt["thread_id"] == second
    assert home.submit_message(reply) == receipt
    with pytest.raises(ValueError, match="closed"):
        home.submit_message({**reply, "request_id": "late"})
    assert wait_run(home, tasks[1]["id"], {"succeeded", "failed"})["state"] == "succeeded"
    assert list(received) == [second] and received[second].endswith("Use dev.")
    assert updates(home)[1]["running_task"]["answered"]
    # The question and its answer stay in that task's thread, under its first message.
    joined = {m["id"]: m.get("reply_root") for m in home.store.conversation()["messages"]}
    cards = [f"queued-{task['active_run']['id']}" for task in tasks]
    assert [joined[one["id"]], joined[two["id"]], joined["answer"]] == [cards[0], *cards[1:] * 2]
    assert any(m["body"] == "Use dev." for m in home.store.thread(second)["messages"])
    home.submit_message(
        {"request_id": "phone", "body": "Try stage.", "refers_to": one["id"]}, source="phone"
    )
    assert wait_run(home, tasks[0]["id"], {"succeeded", "failed"})["state"] == "succeeded"
    assert received[first].endswith("Try stage.")


def test_updates_and_questions_stay_in_the_conversation_each_task_came_from(
    home: RemHome, tmp_path: Path
):
    def ask(request: str, folder: str) -> None:
        project = tmp_path / folder
        project.mkdir(exist_ok=True)
        task = recipe(project, title=f"Fix {folder}", prompt=f"Do {request}")
        home.generate = lambda p, c, e: {"reply": "On it.", "tasks": [task]}
        home.submit_message({"request_id": request, "body": f"Please fix {folder}"})
        home._reply()

    def run_of(title: str) -> dict[str, Any]:
        [task] = [t for t in home.store.tasks() if t["title"] == title]
        return dict(task["active_run"] or task["last_run"])

    def say(at: RemHome, title: str, turn: str, kind: str, text: str) -> dict[str, Any]:
        """One message from the worker's turn [turn]."""
        run = run_of(title)["id"]
        started = {"state": "executing", "active_role": "execute", "active_turn_id": turn}
        force_run(at, run, **started, running_question=None)
        with at.store.read() as db:
            current = at.store.get(db, "runs", run)
        assert rem_running_task.send(at, current, {"kind": kind, "text": text})["sent"]
        return updates(at)[-1]

    ask("ask-login", "login")
    ask("ask-docs", "docs")
    # Newer chat on another subject doesn't draw a running task's messages to it.
    home.generate = lambda p, c, e: {"reply": "Hello."}
    home.submit_message({"request_id": "chat", "body": "Hi"})
    home._reply()
    assert say(home, "Fix login", "l1", "important", "Login builds.")["reply_root"] == "ask-login"
    assert say(home, "Fix docs", "d1", "important", "Docs build.")["reply_root"] == "ask-docs"
    # The hourly update takes the same way.
    home.configure({**home._current_config(), "running_task_updates": "hourly"})
    run = run_of("Fix docs")
    rem_running_task.hourly(home, run, datetime.now(UTC) + timedelta(hours=2))
    assert updates(home)[-1]["reply_root"] == "ask-docs"
    home.configure({**home._current_config(), "running_task_updates": "important"})

    # After a restart the next worker turn still writes in the task's thread.
    restarted = RemHome(
        home.data_dir,
        source=home.source,
        jobs=home.jobs,
        steering=home.steering,
        authorize=lambda c, r: None,
        generate=home.generate,
        start=False,
        quiet_seconds=0,
    )
    try:
        question = say(restarted, "Fix login", "l2", "question", "Which branch?")
        assert question["reply_root"] == "ask-login"
    finally:
        restarted.close()

    # Continued from a later prompt, the task keeps the conversation it came from.
    login = run_of("Fix login")
    home._finish(login["id"], "blocked", "Needs a token.", login["epoch"])
    ask("ask-again", "login")
    assert len(home.store.tasks()) == 2
    assert say(home, "Fix login", "l3", "question", "Got it?")["reply_root"] == "ask-login"
    threads = {t["id"]: t for t in home.store.conversation()["conversation_threads"]}
    assert "chat" in threads and not any(m["id"] in threads for m in updates(home))


def test_task_answer_cannot_replace_an_unread_message(home: RemHome, tmp_path: Path):
    _, urls, _ = workers(home, tmp_path)
    thread, url = next(iter(urls.items()))
    home.quiet_seconds = 60
    home.submit_message({"request_id": "other", "body": "Check the release notes."})
    message(url, "question", "Which branch?")
    question = updates(home)[0]
    answer = {"refers_to": question["id"], "body": "Use dev."}
    with pytest.raises(ValueError, match="replace"):
        home.submit_message({**answer, "request_id": "mixed", "replaces": "other"})
    assert updates(home)[0]["running_task"]["open"]
    assert not home.steering.receipts(thread)
    assert home.submit_message({**answer, "request_id": "answer"})["thread_id"] == thread
    assert home.steering.receipts(thread)[-1]["text"].endswith("Use dev.")
    assert [m["id"] for m in home.store.conversation()["waiting"]] == ["other"]


@pytest.mark.parametrize("owner_auto", [True, False])
def test_ticket_question_uses_owning_rem_auto_mode(home: RemHome, tmp_path: Path, owner_auto: bool):
    tasks, urls, _ = workers(home, tmp_path)
    url = next(iter(urls.values()))
    with home.store.connect() as db:
        owner = rems.add(db, home.store, {"name": "Pax"})["id"]
        rems.edit(
            db,
            home.store,
            owner if owner_auto else rems.DEFAULT_ID,
            {"auto_approve_proposals": True, "confirm_auto_approve": True},
        )
    force_run(home, tasks[0]["active_run"]["id"], rem_id=owner, self_work={"kind": "ticket"})
    message(url, "question", "Please confirm the test plan.")
    if owner_auto:
        assert not updates(home)
        message(url, "question", "Can you sign in?")
    [question] = updates(home)
    assert question["rem_id"] == owner
    assert question["body"].endswith(
        "Can you sign in?" if owner_auto else "Please confirm the test plan."
    )


def test_hourly_update_drops_old_progress_after_switching_frequency(home: RemHome, tmp_path: Path):
    tasks, urls, _ = workers(home, tmp_path)
    url = next(iter(urls.values()))
    config = home._current_config()
    hourly = {**config, "running_task_updates": "hourly"}
    home.configure(hourly)
    message(url, "important", "Build failed.")
    home.configure({**config, "running_task_updates": "important"})
    message(url, "important", "Build passed.")
    home.configure(hourly)
    old = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    run = tasks[0]["active_run"]["id"]
    force_run(home, run, started_at=old)
    home.tick()
    assert [item["body"].splitlines()[-1] for item in updates(home)] == [
        "Build passed.",
        "Work is still in progress.",
    ]
    message(url, "important", "Testing the release.")
    home.configure(hourly)
    force_run(home, run, last_hourly=old)
    home.tick()
    assert updates(home)[-1]["body"].endswith("Testing the release.")


def test_frequency_is_live_and_hourly_ticks_once_even_without_a_milestone(
    home: RemHome, tmp_path: Path
):
    tasks, urls, _ = workers(home, tmp_path)
    url = next(iter(urls.values()))
    run = tasks[0]["active_run"]["id"]
    config = home._current_config()
    with pytest.raises(ValueError, match="frequency"):
        home.configure({**config, "running_task_updates": "other"})
    message(url, "important", "Build passed.")
    message(url, "important", "Duplicate.")
    assert len(updates(home)) == 1
    home.configure({**config, "running_task_updates": "never"})
    message(url, "important", "No.")
    message(url, "question", "No?")
    assert len(updates(home)) == 1
    home.configure({**config, "running_task_updates": "hourly"})
    message(url, "important", "On the last check.")
    home.tick()
    assert len(updates(home)) == 1
    old = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    force_run(home, run, started_at=old)
    home.tick()
    home.tick()
    assert len(updates(home)) == 2 and updates(home)[-1]["body"].endswith("On the last check.")
    force_run(home, run, last_hourly=old)
    home.tick()
    assert len(updates(home)) == 3 and "still in progress" in updates(home)[-1]["body"]
    home.configure({**config, "running_task_updates": "stuck"})
    message(url, "important", "No.")
    message(url, "question", "Can you sign in?")
    assert len(updates(home)) == 4 and updates(home)[-1]["running_task"]["question"]


def test_one_command_claim_for_a_live_proposal_only(home: RemHome, tmp_path: Path):
    from gofer.ui.rem_running_task import claim_command

    tasks, urls, _ = workers(home, tmp_path)
    url = next(iter(urls.values()))
    for invalid in [
        "echo " + "x" * 176,
        "echo a\nb",
        "echo a\x00",
        "echo a\u202e",
        "gh  auth",
        " cp a b",
        "cp a b ",
        "cp a b;id",
        "cp a $(id)",
        "cp a b\n",
        "cp a\tb",
    ]:
        assert message(url, "question", "Help?", command=invalid).get("isError"), invalid
    assert updates(home) == []
    command = "cp /private/file /project/file"
    message(url, "question", "Could you copy the file?", command=command)
    question = updates(home)[0]
    assert question["running_task"]["command"] == command
    bad_claims: list[dict[str, Any]] = [
        {"command": command + " -f"},
        {"command": command, "args": ["-f"]},
    ]
    for bad_claim in bad_claims:
        with pytest.raises(ValueError):
            claim_command(home, question["id"], bad_claim)
    assert claim_command(home, question["id"], {"command": command}) == {"claimed": True}
    with pytest.raises(ValueError):
        claim_command(home, question["id"], {"command": command})
    force_run(home, tasks[0]["active_run"]["id"], epoch=99)
    assert updates(home)[0]["running_task"]["open"] is False
    with pytest.raises(ValueError, match="closed"):
        home.submit_message({"request_id": "stale", "refers_to": question["id"], "body": "ok"})
    with home.store.connect() as db:
        db.execute("DELETE FROM messages WHERE id=?", (question["id"],))
    with pytest.raises(ValueError, match="closed"):
        home.submit_message(
            {"request_id": "late", "refers_to": question["id"], "body": "Command exited."}
        )


def test_provider_finishing_after_a_question_still_gets_the_answer(home: RemHome, tmp_path: Path):
    original = home.source
    received = []

    async def source(**kwargs: Any):
        if "independent read-only reviewer" not in kwargs["agent_instructions"]:
            if len(kwargs["messages"]) == 1:
                message(kwargs["trusted_rem_wait_url"], "question", "Which branch?")
                yield {"type": "final", "message": {"body": "I need the branch."}}
                return
            received.append(kwargs["messages"][-1]["body"])
        async for event in original(**kwargs):
            yield event

    home.source = source
    task = home.create_task({"request_id": "start", **recipe(tmp_path)})["task"]
    deadline = time.monotonic() + 15
    while not updates(home):
        home.tick()
        assert time.monotonic() < deadline
        time.sleep(0.01)
    time.sleep(0.3)
    question = updates(home)[0]
    assert question["running_task"]["open"]
    home.submit_message({"request_id": "reply", "refers_to": question["id"], "body": "dev"})
    assert wait_run(home, task["id"], {"succeeded", "failed"})["state"] == "succeeded"
    assert len(received) == 1 and "Which branch?" in received[0] and received[0].endswith("dev")


def test_a_workers_message_hides_nothing_and_rem_sees_who_wrote_it(home: RemHome, tmp_path: Path):
    _, urls, _ = workers(home, tmp_path)
    url = next(iter(urls.values()))
    hidden = "\u202eSign in\u202c to\u200b GitHub\x1b[31m?\x00"
    assert not message(url, "question", hidden, command="gh auth login").get("isError")
    [question] = updates(home)
    assert question["body"].partition("\n")[2] == "Sign in to GitHub[31m?"
    assert message(url, "important", "\u200b\u202e").get("isError")
    # Rem's prompt names the worker, so a later "yes" isn't read as the answer to Rem.
    seen = history_entry(question)
    assert seen["role"] == "rem" and "worker, not you" in seen["written_by"]
    assert "written_by" not in history_entry({"id": "a", "role": "rem", "body": "Done."})
