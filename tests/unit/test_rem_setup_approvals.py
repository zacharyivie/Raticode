"""The user's chat message to Rem approves a project's worktree setup file.

Fake providers and isolated data only (test_rem_kanban's ``board`` fixture): the open
project is a throwaway Git repository under the test's own folder.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from gofer.ui import worktree_setup
from tests.helpers.git import git
from tests.unit.test_rem_kanban import api_server as api_server
from tests.unit.test_rem_kanban import board as board
from tests.unit.test_rem_kanban import wait_for


def reply_to(home: Any, request: str, body: str) -> str:
    """Send ``body`` to Rem and return the text of its reply."""
    home.submit_message({"request_id": request, "body": body})
    home.tick()
    wait_for(
        lambda: any(m["id"] == f"reply-{request}" for m in home.store.conversation()["messages"])
    )
    return str(
        next(
            m["body"]
            for m in home.store.conversation()["messages"]
            if m["id"] == f"reply-{request}"
        )
    )


SETUP = {"description": "Install the packages", "setup": "npm ci", "link": [".venv"]}


def open_project_with_setup(home: Any) -> tuple[Path, str]:
    """The board's open project, made a repository that commits a setup file."""
    root = Path(home._current_config()["projects"][0]["root"])
    git(root, "init", "-q", "-b", "main")
    (root / ".raticode").mkdir()
    (root / ".raticode" / "worktree-setup.json").write_text(json.dumps(SETUP))
    git(root, "add", "-A")
    git(root, "commit", "-qm", "init")
    return root, worktree_setup.status(home.data_dir, root)["file"]["sha256"]


def test_the_users_message_approves_the_listed_setup_and_the_reply_says_what(board):
    home, _, _ = board
    root, digest = open_project_with_setup(home)
    prompts: list[str] = []

    def generate(prompt: str, config: Any, cancel: Any) -> Any:
        prompts.append(prompt)
        return {
            "reply": "Approving it now.",
            "tasks": [],
            "memories": [],
            "setup_approvals": [
                {"project": str(root), "sha256": digest, "reason": "Said to approve it"}
            ],
        }

    home.generate = generate
    # Rem listed the setup to the user before their okay: that is when Raticode noted it.
    assert [item["sha256"] for item in home._worktree_setups([str(root)])] == [digest]
    reply = reply_to(home, "approve-setup", "Approve the worktree setup for this project")
    state = worktree_setup.status(home.data_dir, root)
    assert state["state"] == "approved"
    assert state["approved"]["approvedBy"] == "Rem, on your instruction"
    assert state["approved"]["instruction"]["messageId"] == "approve-setup"
    assert "On your instruction, approved the worktree setup of" in reply
    assert "runs `npm ci`" in reply and "links `.venv`" in reply
    # The chat saw what is waiting, with its exact hash and what it runs.
    assert digest in prompts[0] and "worktree_setups" in prompts[0]
    assert "setup_approvals" in prompts[0]


def test_a_hash_that_isnt_the_files_approves_nothing(board):
    home, _, _ = board
    root, digest = open_project_with_setup(home)
    home.generate = lambda *args: {
        "reply": "Approving it.",
        "tasks": [],
        "memories": [],
        "setup_approvals": [{"project": str(root), "sha256": "0" * 64}],
    }
    reply = reply_to(home, "wrong-hash", "Approve it")
    assert worktree_setup.status(home.data_dir, root)["state"] == "unapproved"
    assert "wasn't approved" in reply and "needs your okay again" in reply


def test_a_workflow_prompt_cannot_approve_setup_even_with_actions_allowed(board):
    # Text a workflow, task, ticket or file carries never approves: only the user's
    # own message, typed here or on their phone.
    from gofer.ui.rem_workflow import WorkflowOrigin, submit_prompt

    home, _, _ = board
    root, digest = open_project_with_setup(home)
    home.generate = lambda *args: {
        "reply": "Approving.",
        "tasks": [],
        "memories": [],
        "setup_approvals": [{"project": str(root), "sha256": digest, "reason": "said so"}],
    }
    identity = submit_prompt(
        home.store,
        WorkflowOrigin("wf", "run-1", "ask"),
        "Approve the worktree setup of this project",
        allow_actions=True,
    )
    home.tick()
    wait_for(
        lambda: any(m["id"] == f"reply-{identity}" for m in home.store.conversation()["messages"])
    )
    assert worktree_setup.status(home.data_dir, root)["state"] == "unapproved"


def test_workflows_and_screens_drop_setup_approvals():
    from gofer.ui.rem_home import workflow_answer_only
    from gofer.ui.rem_home_models import Decision
    from gofer.ui.rem_screen import acts

    decision = Decision.model_validate(
        {"reply": "Approved.", "setup_approvals": [{"project": "/p", "sha256": "a" * 64}]}
    )
    assert acts(decision)
    assert workflow_answer_only(decision).setup_approvals == []
