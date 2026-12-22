"""A routine self-work pass posts a code-written task update, with no model call."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest

from gofer.core.turn_context import rem_calls
from gofer.ui.file_mentions import message_linked_files
from gofer.ui.rem_home import RemHome, routine_update
from tests.unit.test_rem_home import home as home  # noqa: F401
from tests.unit.test_rem_home import recipe, wait_run

TICKET = {"ticket_id": "t-7", "key": "REM-7", "title": "Fix it", "scope": "rem", "role": "worked"}


def finished(home: RemHome, tmp_path: Path, prompts: list[str]) -> dict[str, Any]:
    """A finished run, with the chat model counting each task update it writes."""

    def generate(prompt: str, config: dict[str, Any], cancel: Any) -> dict[str, Any]:
        prompts.append(prompt)
        return {"summary": "The model's update.", "needs_user": False}

    home.generate = generate
    task = home.create_task({"request_id": "create", **recipe(tmp_path)})["task"]
    run = wait_run(home, task["id"], {"succeeded", "blocked", "failed"})
    assert run["state"] == "succeeded", run
    with home.store.read() as db:
        return home.store.get(db, "runs", run["id"])


def as_self_work(run: dict[str, Any], result: str, **patch: Any) -> dict[str, Any]:
    """The run as self-work stores a ticket run it started, with a later epoch."""
    return {
        **run,
        "epoch": run["epoch"] + 1,
        "worker_result": result,
        "self_work": {"kind": "ticket", "ticket_id": "t-7", "origin": "self_work"},
        "tickets": [TICKET],
        "criteria": [{"id": "check", "result": "pass", "evidence": "Ran the test"}],
        "review_notes": [],
        **patch,
    }


def deliver(home: RemHome, run: dict[str, Any], reason: str) -> dict[str, Any]:
    with home.store.connect() as db:
        home.store.put(db, "runs", run)
        home.store.enqueue_outcome(db, run, state="succeeded", reason=reason, needs_user=False)
    home.deliver_outcomes()
    return cast(dict[str, Any], home.store.conversation()["messages"][-1])


def test_routine_self_work_pass_posts_the_template_without_a_model_call(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
) -> None:
    prompts: list[str] = []
    run = finished(home, tmp_path, prompts)
    assert len(prompts) == 1
    shot = tmp_path / "evidence" / "after.png"
    shot.parent.mkdir()
    shot.write_bytes(b"png")
    log = tmp_path / "evidence" / "check.log"
    log.write_text("ok\n")
    # The links sit after the opening paragraph, so only the details can carry them,
    # and the body doesn't depend on how long the temporary folder's path is.
    result = (
        "Fixed the overflow in the side pane.\n\n"
        f"Evidence: [screenshot](<{shot}>) and [log](<{log}>).\n\n"
        "Proving test: tests/unit/test_x.py::test_y"
    )
    notes = [{"axis": "standards", "text": "a"}, {"axis": "spec", "text": "b"}]
    message = deliver(home, as_self_work(run, result, review_notes=notes), result)

    assert message["kind"] == "task_update"
    assert message["body"] == "REM-7 is done: Fixed the overflow in the side pane."
    assert message["details"].splitlines() == [
        f"[after.png](<{shot}>)",
        f"[check.log](<{log}>)",
        "The reviewer left 2 notes, shown with the task's checks.",
    ]
    # The worker's linked files show under the update as attachments.
    assert [f["path"] for f in message_linked_files(message, home.data_dir)] == [
        str(shot),
        str(log),
    ]
    assert len(prompts) == 1
    calls = rem_calls(home.data_dir, call="task_update", run_id=run["id"])["calls"]
    assert len(calls) == 1


def test_routine_update_without_files_or_notes_has_no_details(tmp_path: Path) -> None:
    run = as_self_work({"epoch": 1}, "Removed the dead helper.")
    assert routine_update(run, "succeeded", "Removed the dead helper.", False, tmp_path) == (
        "REM-7 is done: Removed the dead helper.",
        "",
    )


ROUTINE_RESULT = "Removed the dead helper."


@pytest.mark.parametrize(
    ("case", "patch", "state", "reason"),
    [
        ("user-started", {"self_work": {"kind": "ticket", "origin": "user"}}, "succeeded", None),
        ("not self-work", {"self_work": None}, "succeeded", None),
        ("blocked", {}, "blocked", "The project's check still fails."),
        (
            "failed check",
            {"criteria": [{"id": "check", "result": "fail", "evidence": "No receipt"}]},
            "succeeded",
            None,
        ),
        (
            "unknown check",
            {"criteria": [{"id": "check", "result": "unknown"}]},
            "succeeded",
            None,
        ),
        ("no checks", {"criteria": []}, "succeeded", None),
        ("unverified", {"unverified": "Not verified: needs a real phone."}, "succeeded", None),
        (
            "gap note",
            {},
            "succeeded",
            f"{ROUTINE_RESULT}\n\nNot verified here: the phone check needs a real device.",
        ),
        ("file to send", {"deliver_files_to": "message-1"}, "succeeded", None),
    ],
)
def test_other_runs_keep_the_model_update(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
    case: str,
    patch: dict[str, Any],
    state: str,
    reason: str | None,
) -> None:
    prompts: list[str] = []
    run = as_self_work(finished(home, tmp_path, prompts), ROUTINE_RESULT, **patch)
    reason = reason or ROUTINE_RESULT
    assert routine_update(run, state, reason, False, home.data_dir) is None, case
    body, _ = home._outcome_parts(run, state, reason, False)
    assert len(prompts) == 2, case
    assert body == "The model's update.", case


def test_a_run_that_needs_the_user_keeps_its_question() -> None:
    run = as_self_work({"epoch": 1}, ROUTINE_RESULT)
    assert routine_update(run, "succeeded", ROUTINE_RESULT, True, None) is None


def test_an_update_another_delivery_just_posted_is_not_written_again(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: deliver_outcomes read the outbox, then claimed each entry. When the
    tick's background delivery posted one in between, it was claimed again and the chat
    model wrote that update a second time (a flaky routine-update test under load)."""
    prompts: list[str] = []
    run = as_self_work(finished(home, tmp_path, prompts), ROUTINE_RESULT, self_work=None)
    with home.store.connect() as db:
        home.store.put(db, "runs", run)
        home.store.enqueue_outcome(
            db, run, state="succeeded", reason=ROUTINE_RESULT, needs_user=False
        )
    read_before = home.store.outbox()
    assert [entry["run_id"] for entry in read_before] == [run["id"]]
    home.deliver_outcomes()
    written = len(prompts)
    updates = len(home.store.conversation()["messages"])
    # A caller that read the outbox before that delivery posted it.
    monkeypatch.setattr(home.store, "outbox", lambda: read_before)
    home.deliver_outcomes()
    assert len(prompts) == written
    assert len(home.store.conversation()["messages"]) == updates
    assert not home.delivering
