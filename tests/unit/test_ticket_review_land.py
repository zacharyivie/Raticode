"""Review and land from the ticket: the patch, the user's Accept, and change requests."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from gofer.ui.rem_kanban import KanbanRefused, get_ticket, put_ticket
from tests.helpers.git import git
from tests.unit.test_rem_kanban import add
from tests.unit.test_rem_kanban import board as board

ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@x",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@x",
}


@pytest.fixture(autouse=True)
def identity(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in ENV.items():
        monkeypatch.setenv(key, value)


def commit(cwd: Path, name: str, text: str, message: str) -> str:
    (cwd / name).write_text(text)
    git(cwd, "add", "-A")
    git(cwd, "commit", "-qm", message)
    return git(cwd, "rev-parse", "HEAD")


# Rem's board ---------------------------------------------------------------------------------


def rem_ticket_with_branch(
    home: Any, project: Path, tmp_path: Path
) -> tuple[dict[str, Any], str, str]:
    git(project, "init", "-q", "-b", "dev")
    base = commit(project, "app.py", "one\ntwo\n", "base")
    checkout = tmp_path / "wt"
    git(project, "worktree", "add", "-q", "-b", "rem/fix-1234", str(checkout), "dev")
    tip = commit(checkout, "app.py", "one\nTWO\n", "Fix")
    git(project, "worktree", "remove", str(checkout))
    created = add(home, "Fix it", project_dir=str(project))
    run = {
        "id": "run-1",
        "task_id": "task-1",
        "occurrence": "o1",
        "state": "succeeded",
        "thread_id": "thread-1",
        "recipe": {"project_dir": str(project), "title": "Fix it"},
        "released_worktree": {
            "branch": "rem/fix-1234",
            "base": base,
            "repository": str(project),
            "base_branch": "dev",
        },
    }
    with home.store.connect() as db:
        home.store.put(db, "runs", run)
        ticket = get_ticket(db, created["id"])
        ticket.update(run_id="run-1", thread_id="thread-1", status="done")
        put_ticket(db, ticket)
    return created, base, tip


def test_a_rem_tickets_patch_lands_only_by_the_user(board, tmp_path: Path) -> None:
    home, _, project = board
    created, _, tip = rem_ticket_with_branch(home, project, tmp_path)
    address = {"ticket_id": created["id"], "scope": "rem"}
    patch = home.kanban.patch(address)
    assert patch["branches"] == ["rem/fix-1234"] and patch["baseBranch"] == "dev"
    assert patch["files"][0]["original"] == "one\ntwo\n"
    assert patch["files"][0]["modified"] == "one\nTWO\n"

    def revision() -> int:
        with home.store.read() as db:
            return int(get_ticket(db, created["id"])["revision"])

    land = {
        **address,
        "action": "land",
        "expected_revision": revision(),
        "patch_revision": patch["revision"],
    }
    with pytest.raises(KanbanRefused, match="Only you"):
        home.kanban.act("rem", land, "r1")

    commit(project, "app.py", "one\nzwei\n", "Competing")
    conflict = home.kanban.act("user", land, "r2")
    assert conflict["conflict"] is True and conflict["conflicts"] == ["app.py"]

    # The conflict offers asking the same worker to rebase; it goes to the ticket's thread.
    sent: list[tuple[str, str, str]] = []
    home.kanban.follow_up = lambda thread, body, request: sent.append((thread, body, request))
    rebase = {
        **address,
        "action": "request_changes",
        "expected_revision": revision(),
        "rebase": {"branch": "rem/fix-1234", "base_branch": "dev", "conflicts": ["app.py"]},
    }
    with pytest.raises(KanbanRefused, match="Only you"):
        home.kanban.act("rem", rebase, "r3")
    home.kanban.act("user", rebase, "r4")
    assert sent[0][0] == "thread-1" and "Rebase rem/fix-1234 onto the current dev" in sent[0][1]

    git(project, "reset", "-q", "--hard", "HEAD~1")
    landed = home.kanban.act("user", {**land, "expected_revision": revision()}, "r5")
    assert landed["landed"] is True and git(project, "rev-parse", "dev") == tip
    with home.store.read() as db:
        saved = get_ticket(db, created["id"])
    assert saved["landed"]["commit"] == tip and saved["status"] == "done"
    timeline = home.kanban.timeline(address)["comments"]
    assert any("Landed rem/fix-1234 in dev" in c["body"] for c in timeline)
    assert any(c.get("title") == "Requested changes" for c in timeline)


def set_ticket(home: Any, identity: str, **fields: Any) -> int:
    """Change a ticket's stored fields and return its revision."""
    with home.store.connect() as db:
        ticket = get_ticket(db, identity)
        ticket.update(fields)
        put_ticket(db, ticket)
        return int(ticket["revision"])


CLAIM = {"task_id": "task-2", "run_id": "run-2", "at": "2026-12-09T10:00:00Z"}
WAIT = "Wait for the ticket's run to finish first."


@pytest.mark.parametrize(
    "start",
    [
        {"status": "blocked", "block_reason": "Needs a sign-in.", "blocked_at": "2026-12-09"},
        {"status": "todo"},
    ],
    ids=["blocked", "todo"],
)
def test_accepting_a_blocked_or_to_do_ticket_lands_it_as_done(
    board, tmp_path: Path, start: dict[str, Any]
) -> None:
    home, _, project = board
    created, _, tip = rem_ticket_with_branch(home, project, tmp_path)
    revision = set_ticket(home, created["id"], summary="", **start)
    address = {"ticket_id": created["id"], "scope": "rem"}
    patch = home.kanban.patch(address)
    landed = home.kanban.act(
        "user",
        {
            **address,
            "action": "land",
            "expected_revision": revision,
            "patch_revision": patch["revision"],
        },
        "a1",
    )
    assert landed["landed"] is True and git(project, "rev-parse", "dev") == tip
    with home.store.read() as db:
        saved = get_ticket(db, created["id"])
    assert saved["status"] == "done"
    assert saved["block_reason"] == "" and saved["blocked_at"] is None
    assert saved["summary"] == "Accepted by you."
    assert saved["landed"]["commit"] == tip
    moves = [
        c for c in home.kanban.timeline(address)["comments"] if c["title"] == "Accepted and landed"
    ]
    assert len(moves) == 1
    assert moves[0]["kind"] == "status" and moves[0]["author"] == "user"
    assert moves[0]["from"] == start["status"] and moves[0]["to"] == "done"
    assert "Landed rem/fix-1234 in dev" in moves[0]["body"]


@pytest.mark.parametrize(
    ("fields", "code", "message"),
    [
        ({"status": "in_progress"}, "conflict", WAIT),
        ({"status": "in_review"}, "conflict", WAIT),
        ({"status": "todo", "claim": CLAIM}, "conflict", WAIT),
        ({"status": "cancelled"}, "invalid", "Restore this ticket before accepting it."),
    ],
    ids=["in_progress", "in_review", "claimed", "cancelled"],
)
def test_accept_is_refused_while_running_or_cancelled(
    board, tmp_path: Path, fields: dict[str, Any], code: str, message: str
) -> None:
    home, _, project = board
    created, base, _ = rem_ticket_with_branch(home, project, tmp_path)
    revision = set_ticket(home, created["id"], **fields)
    with pytest.raises(KanbanRefused) as refused:
        home.kanban.act(
            "user",
            {
                "ticket_id": created["id"],
                "scope": "rem",
                "action": "land",
                "expected_revision": revision,
            },
            "l1",
        )
    assert refused.value.code == code and str(refused.value) == message
    # Nothing landed and the ticket kept its column.
    assert git(project, "rev-parse", "dev") == base
    with home.store.read() as db:
        saved = get_ticket(db, created["id"])
    assert saved["status"] == fields["status"] and not saved.get("landed")


def request_changes(home: Any, identity: str, revision: int, request_id: str) -> None:
    home.kanban.act(
        "user",
        {
            "ticket_id": identity,
            "scope": "rem",
            "action": "request_changes",
            "expected_revision": revision,
            "note": "Rename the helper.",
        },
        request_id,
    )


def test_request_changes_waits_for_a_running_ticket_but_reaches_a_paused_one(
    board, tmp_path: Path
) -> None:
    home, _, project = board
    created, _, _ = rem_ticket_with_branch(home, project, tmp_path)
    sent: list[tuple[str, str, str]] = []
    home.kanban.follow_up = lambda thread, body, request: sent.append((thread, body, request))

    revision = set_ticket(home, created["id"], status="in_progress", claim=CLAIM, paused=None)
    with pytest.raises(KanbanRefused) as refused:
        request_changes(home, created["id"], revision, "q1")
    assert refused.value.code == "conflict"
    assert str(refused.value) == "This ticket is running. Wait for it to finish."
    assert sent == []

    # A paused run keeps its claim, and its worker still takes the request.
    revision = set_ticket(home, created["id"], paused={"by": "user", "at": "2026-12-09"})
    request_changes(home, created["id"], revision, "q2")
    assert sent == [("thread-1", "Rename the helper.", "q2")]
    timeline = home.kanban.timeline({"ticket_id": created["id"], "scope": "rem"})["comments"]
    assert [c["body"] for c in timeline if c["title"] == "Requested changes"] == [
        "Rename the helper."
    ]


def test_request_changes_needs_a_thread_and_reports_a_refused_follow_up(
    board, tmp_path: Path
) -> None:
    home, _, project = board
    created, _, _ = rem_ticket_with_branch(home, project, tmp_path)
    sent: list[tuple[str, str, str]] = []
    home.kanban.follow_up = lambda thread, body, request: sent.append((thread, body, request))

    revision = set_ticket(home, created["id"], thread_id=None)
    with pytest.raises(KanbanRefused) as refused:
        request_changes(home, created["id"], revision, "t1")
    assert refused.value.code == "invalid"
    assert str(refused.value) == "This ticket has no worker thread to send changes to."
    assert sent == []

    def busy(thread: str, body: str, request: str) -> None:
        raise ValueError("That thread is waiting on another request.")

    home.kanban.follow_up = busy
    revision = set_ticket(home, created["id"], thread_id="thread-1")
    with pytest.raises(KanbanRefused) as refused:
        request_changes(home, created["id"], revision, "t2")
    assert refused.value.code == "conflict"
    assert str(refused.value) == "That thread is waiting on another request."
    # A request the thread refused leaves no "Requested changes" entry behind.
    timeline = home.kanban.timeline({"ticket_id": created["id"], "scope": "rem"})["comments"]
    assert not any(c["title"] == "Requested changes" for c in timeline)


def test_line_comments_go_back_to_the_same_thread(board, tmp_path: Path) -> None:
    home, _, project = board
    created, _, _ = rem_ticket_with_branch(home, project, tmp_path)
    sent: list[tuple[str, str, str]] = []
    home.kanban.follow_up = lambda thread, body, request: sent.append((thread, body, request))
    with home.store.read() as db:
        revision = get_ticket(db, created["id"])["revision"]
    home.kanban.act(
        "user",
        {
            "ticket_id": created["id"],
            "scope": "rem",
            "action": "request_changes",
            "expected_revision": revision,
            "note": "Nearly there.",
            "comments": [{"path": "app.py", "line": 2, "side": "modified", "body": "Lowercase"}],
        },
        "c1",
    )
    assert sent == [
        ("thread-1", "Nearly there.\nLine comments on the patch:\n- app.py:2: Lowercase", "c1")
    ]
    with pytest.raises(KanbanRefused, match="Write a note"):
        home.kanban.act(
            "user",
            {
                "ticket_id": created["id"],
                "scope": "rem",
                "action": "request_changes",
                "expected_revision": revision,
            },
            "c2",
        )
