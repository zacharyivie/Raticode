from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from gofer.ui.rem_home import RemHome
from gofer.ui.rem_home_store import RUN_INTERNALS
from tests.unit import test_ui_server as harness
from tests.unit.test_rem_home import force_run


@pytest.fixture
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    server = harness._fake_server(tmp_path / "data")

    async def source(**kwargs: Any):
        yield {"type": "final", "message": {"body": "No live provider in this test"}}

    service = RemHome(
        server.data_dir,
        source=source,
        jobs=server.chat_jobs,
        steering=server.chat_steering,
        authorize=server._authorize_rem_home,
        start=False,
        quiet_seconds=0,
    )
    server.rem_home = service
    service._lease()
    monkeypatch.setattr(harness, "_fake_server", lambda *_args, **_kwargs: server)
    yield (
        lambda method, path, **options: harness._request(tmp_path, method, path, **options),
        service,
    )
    service.close()
    server.chat_jobs.close()
    server.chat_steering.close()
    server.generation_jobs.close()


def test_rem_api_task_controls_and_conflicts(api):
    request, service = api
    assert request("GET", "/api/rem/tasks", authenticated=False).status == 401
    assert request("GET", "/api/rem/conversation").json()["conversation"]["turn_state"] == "idle"
    recipe = {
        "request_id": "create",
        "title": "Remember",
        "type": "reminder",
        "prompt": "Call Alex",
        "schedule": {"kind": "daily", "local_time": "09:00", "timezone": "UTC"},
    }
    response = request("POST", "/api/rem/tasks", body=recipe)
    assert response.status == 200, response.json()
    task = response.json()["task"]
    assert request("POST", "/api/rem/tasks", body=recipe).json() == response.json()
    assert (
        request(
            "PATCH",
            f"/api/rem/tasks/{task['id']}",
            body={
                "request_id": "conflict",
                "expected_revision": 0,
                "prompt": "Other",
            },
        ).status
        == 409
    )
    edited = request(
        "PATCH",
        f"/api/rem/tasks/{task['id']}",
        body={
            "request_id": "edit",
            "expected_revision": 1,
            "prompt": "Call Jamie",
        },
    ).json()["task"]
    assert edited["prompt"] == "Call Jamie"
    paused = request("POST", f"/api/rem/tasks/{task['id']}/pause", body={"request_id": "pause"})
    assert paused.json()["task"]["state"] == "paused"
    resumed = request(
        "PATCH",
        f"/api/rem/tasks/{task['id']}",
        body={
            "request_id": "resume",
            "expected_revision": 3,
            "enabled": True,
        },
    )
    assert resumed.json()["task"]["state"] == "enabled"
    run = request("POST", f"/api/rem/tasks/{task['id']}/run", body={"request_id": "run"}).json()[
        "run"
    ]
    thread = request("GET", f"/api/rem/threads/{run['thread_id']}").json()
    assert thread["metadata"]["managedRunId"] == run["id"]
    assert (
        request("POST", "/api/chat/stream", body={"conversationId": run["thread_id"]}).status == 400
    )
    assert (
        request("POST", f"/api/rem/runs/{run['id']}/cancel", body={"request_id": "stop"}).json()[
            "run"
        ]["state"]
        == "cancelling"
    )
    service.tick()
    assert request("GET", f"/api/rem/runs/{run['id']}").json()["run"]["state"] == "cancelled"
    force_run(service, run["id"], state="blocked")
    assert request(
        "POST", f"/api/rem/runs/{run['id']}/acknowledge", body={"request_id": "ack"}
    ).json()["run"]["acknowledged"]
    assert request("DELETE", f"/api/rem/tasks/{task['id']}?request_id=delete").status == 200
    assert request("GET", "/api/rem/tasks").json()["tasks"] == []
    assert request("GET", "/api/rem/threads/missing").status == 404
    assert request("GET", "/api/rem/events?after=0").json()["events"]


def test_rem_reset_requires_authentication_and_confirmation(api):
    request, service = api
    identity = service.store.conversation()["conversation"]["id"]
    payload = {"request_id": "reset", "conversation_id": identity, "confirm": True}
    assert request("POST", "/api/rem/reset", body=payload, authenticated=False).status == 401
    assert request("POST", "/api/rem/reset", body={**payload, "confirm": False}).status == 400
    assert (
        request("POST", "/api/rem/reset", body={**payload, "conversation_id": "old"}).status == 409
    )
    result = request("POST", "/api/rem/reset", body=payload)
    assert result.status == 200, result.json()
    assert result.json()["conversation"]["id"] != identity
    assert request("GET", "/api/rem/tasks").json()["tasks"] == []


def test_rem_task_selection_survives_prompt_edits_and_later_runs(api):
    request, _service = api
    assert (
        request(
            "POST",
            "/api/rem/context",
            body={"provider": "codex", "model": "rem-model", "effort": "high"},
        ).status
        == 200
    )
    created = request(
        "POST",
        "/api/rem/tasks",
        body={
            "request_id": "cursor-auto",
            "title": "Discuss project status",
            "type": "errand",
            "execution_mode": "conversation",
            "prompt": "Give me a project status update",
            "provider": "cursor",
            "model": "auto",
            "schedule": {"kind": "once", "at": "2028-01-01T09:00:00+00:00"},
        },
    )
    assert created.status == 200, created.json()
    task = created.json()["task"]
    assert not task["active_run"]
    updated = request(
        "PATCH",
        f"/api/rem/tasks/{task['id']}",
        body={
            "request_id": "edit-prompt",
            "expected_revision": 1,
            "prompt": "Summarize the recent commits",
        },
    )
    assert updated.status == 200, updated.json()
    assert updated.json()["task"]["provider"] == "cursor"
    assert updated.json()["task"]["model"] == "auto"
    assert (
        request(
            "POST", "/api/rem/context", body={"provider": "grok", "model": "other-model"}
        ).status
        == 200
    )
    started = request("POST", f"/api/rem/tasks/{task['id']}/run", body={"request_id": "run-later"})
    assert started.status == 200, started.json()
    thread = request("GET", f"/api/rem/threads/{started.json()['run']['thread_id']}").json()
    assert thread["metadata"]["provider"] == "cursor"
    assert thread["metadata"]["model"] == "auto"
    assert thread["metadata"]["effort"] == ""
    assert request("GET", "/api/rem/conversation").json()["conversation"]["provider"] == "grok"


def test_rem_project_writes_require_current_desktop_grants(api, tmp_path: Path):
    request, service = api
    context = {"provider": "codex", "projects": [{"root": str(tmp_path)}]}
    # An unapproved project is left out without stopping the rest of Rem.
    pruned = request("POST", "/api/rem/context", body=context)
    assert pruned.status == 200, pruned.json()
    assert "approved" in pruned.json()["warnings"][0]
    with service.store.read() as db:
        assert service.store.setting(db, "config")["projects"] == []
    assert service.has_context
    assert request("GET", "/api/rem/conversation").json()["context_ready"] is True
    with pytest.raises(ValueError):
        service.authorize(context, {"type": "develop", "project_dir": str(tmp_path)})
    assert (
        request("POST", "/api/rem/context", body={"provider": "codex", "brain": []}).status == 400
    )
    assert (
        request(
            "POST",
            "/api/rem/tasks",
            body={
                "request_id": "outside",
                "title": "Feature",
                "type": "develop",
                "prompt": "Do work",
                "project_dir": str(tmp_path),
            },
        ).status
        == 400
    )
    assert request("GET", "/api/rem/tasks").json()["tasks"] == []


@pytest.mark.parametrize(
    ("body", "refusal"),
    [
        ({"provider": ["codex"]}, "providers shown for its work"),
        ({"chat_provider": {"x": 1}}, "providers shown for its chat"),
        ({"provider": "codex", "browser_target": ["chrome"]}, "Unknown browser"),
        ({"provider": "codex", "model": ["m"]}, "work model"),
        ({"provider": "codex", "provider_accounts": {"codex": {}}}, "account for Codex"),
    ],
)
def test_rem_context_refuses_a_list_or_object_selection_in_plain_words(api, body, refusal):
    """A list or object where a name belongs is a 400 with a message, not a server error."""
    request, service = api
    response = request("POST", "/api/rem/context", body=body)
    assert response.status == 400, response.json()
    assert refusal in json.dumps(response.json())
    assert not service.has_context


def test_rem_messages_are_idempotent_and_followups_stay_managed(api):
    request, service = api
    message = {"request_id": "hello", "body": "Hello"}
    assert request("POST", "/api/rem/messages", body=message).status == 200
    assert request("POST", "/api/rem/messages", body=message).status == 200
    # A message ready while Rem replies gets a reply of its own beside the first.
    other = request("POST", "/api/rem/messages", body={"request_id": "other", "body": "More"})
    assert other.status == 200 and "waiting" not in other.json()
    conversation = request("GET", "/api/rem/conversation").json()
    assert [m["id"] for m in conversation["messages"]] == ["hello", "other"]
    assert conversation["waiting"] == []
    assert conversation["conversation"]["pending"] == "hello"
    assert [r["pending"] for r in conversation["conversation"]["other_replies"]] == ["other"]
    task = request(
        "POST",
        "/api/rem/tasks",
        body={
            "request_id": "reminder",
            "title": "Notice",
            "type": "reminder",
            "prompt": "Remember",
        },
    ).json()["task"]
    run = task["active_run"]
    instructed = request(
        "POST",
        f"/api/rem/threads/{run['thread_id']}/messages",
        body={
            "request_id": "followup",
            "body": "Remember tomorrow instead",
        },
    )
    assert instructed.status == 200
    assert instructed.json()["run"]["epoch"] == 1
    assert (
        request("POST", "/api/chat/steer", body={"conversationId": run["thread_id"]}).status == 400
    )


def test_rem_standalone_development_uses_managed_workspace_without_project_grants(api):
    request, service = api
    assert request("POST", "/api/rem/context", body={"provider": "codex"}).status == 200
    response = request(
        "POST",
        "/api/rem/tasks",
        body={
            "request_id": "standalone",
            "title": "YouTube script",
            "type": "develop",
            "prompt": "Build a standalone daily YouTube report script",
            "project_dir": None,
        },
    )
    assert response.status == 200, response.json()
    task = response.json()["task"]
    run = task["active_run"]
    assert service._work_root(run) == service.data_dir / "rem-work" / task["id"]
    metadata = request("GET", f"/api/rem/threads/{run['thread_id']}").json()["metadata"]
    assert metadata["scopeMode"] == "global" and metadata["projectRoot"] == ""
    assert (
        request(
            "PATCH",
            f"/api/rem/tasks/{task['id']}",
            body={
                "request_id": "edit-script",
                "expected_revision": 1,
                "prompt": "Use the report's transcript API",
            },
        ).status
        == 200
    )
    denied = request(
        "POST",
        "/api/rem/tasks",
        body={
            "request_id": "maintain",
            "title": "Maintenance",
            "type": "maintain",
            "prompt": "Repair the project",
        },
    )
    assert denied.status == 400


def test_rem_memories_can_be_listed_corrected_and_forgotten(api):
    request, service = api
    with service.store.connect() as db:
        service.store.set_setting(
            db,
            "memories",
            {
                "old": {"text": "Uses Google OAuth.", "created_at": "2026-10-01T00:00:00+00:00"},
                "new": {"text": "Digest at 06:00.", "created_at": "2026-10-08T00:00:00+00:00"},
            },
        )
    assert request("GET", "/api/rem/memories", authenticated=False).status == 401
    listed = request("GET", "/api/rem/memories").json()["memories"]
    assert [m["id"] for m in listed] == ["new", "old"]

    edited = request("PATCH", "/api/rem/memories/old", body={"text": "  Never use Google OAuth.  "})
    assert edited.status == 200, edited.json()
    old = next(m for m in edited.json()["memories"] if m["id"] == "old")
    assert old["text"] == "Never use Google OAuth." and old["edited_at"]
    assert request("PATCH", "/api/rem/memories/old", body={"text": " "}).status == 400
    assert request("PATCH", "/api/rem/memories/old", body={"text": "x" * 2001}).status == 400
    assert request("PATCH", "/api/rem/memories/missing", body={"text": "x"}).status == 404

    forgotten = request("DELETE", "/api/rem/memories/new")
    assert [m["id"] for m in forgotten.json()["memories"]] == ["old"]
    assert request("DELETE", "/api/rem/memories/new").status == 404
    with service.store.read() as db:
        assert set(service.store.setting(db, "memories")) == {"old"}


def test_delayed_forget_preserves_a_newer_memory(api):
    request, service = api
    path = "/api/rem/memories"
    service.add_memory({"text": "Send the digest at six."})
    (shown,) = request("GET", path).json()["memories"]
    target = f"{path}/{shown['id']}"
    # The dialog still quotes six when a correction arrives from the other screen.
    confirm = {"expected_revision": shown["revision"]}
    edit = {**confirm, "text": "Send the digest at seven."}
    updated = request("PATCH", target, body=edit).json()["memories"][0]
    assert updated["revision"] != shown["revision"]
    assert request("DELETE", target, body=confirm).status == 409
    assert request("PATCH", target, body={**confirm, "until": None}).status == 409
    assert request("GET", path).json()["memories"] == [updated]

    reviewed = {"expected_revision": updated["revision"]}
    for _ in range(2):
        assert request("DELETE", target, body=reviewed).json()["memories"] == []


def test_invalid_memory_revisions_do_not_bypass_the_check(api):
    request, service = api
    (shown,) = service.add_memory({"text": "Keep this memory."})["memories"]
    target = f"/api/rem/memories/{shown['id']}"
    for malformed in (True, 0, "1", None):
        body = {"expected_revision": malformed}
        assert request("DELETE", target, body=body).status == 400
        assert request("PATCH", target, body={**body, "text": "Changed."}).status == 400
    assert service.memories()["memories"] == [shown]


def test_rem_api_retries_only_an_interrupted_review(api):
    request, service = api
    task = request(
        "POST",
        "/api/rem/tasks",
        body={
            "request_id": "create-retry",
            "title": "Check notes",
            "type": "errand",
            "prompt": "Check notes",
            "schedule": {"kind": "daily", "local_time": "09:00"},
        },
    ).json()["task"]
    run = request(
        "POST", f"/api/rem/tasks/{task['id']}/run", body={"request_id": "run-retry"}
    ).json()["run"]
    service._update(run["id"], state="succeeded")
    last = request("GET", "/api/rem/tasks").json()["tasks"][0]["last_run"]
    assert last["review_retryable"] is False
    refused = request(
        "POST", f"/api/rem/runs/{run['id']}/retry_review", body={"request_id": "early"}
    )
    assert refused.status == 409
    # The implementation finished but its review stopped: Retry review is offered and works once.
    force_run(
        service,
        run["id"],
        state="blocked",
        blocked_phase="verifying",
        worker_result="Implemented.",
        verification_thread_id="review-thread",
    )
    last = request("GET", "/api/rem/tasks").json()["tasks"][0]["last_run"]
    assert last["review_retryable"] is True
    retried = request(
        "POST", f"/api/rem/runs/{run['id']}/retry_review", body={"request_id": "retry"}
    )
    assert retried.status == 200
    tasks = request("GET", "/api/rem/tasks").json()["tasks"]
    assert tasks[0]["active_run"]["id"] == run["id"]
    assert tasks[0]["last_run"].get("review_retryable") is not True


def test_rem_memory_api_adds_switches_modes_and_undoes_a_reply(api):
    request, service = api
    assert (
        request("POST", "/api/rem/memories", body={"text": "x"}, authenticated=False).status == 401
    )
    added = request("POST", "/api/rem/memories", body={"text": "Works in Eastern time"})
    assert added.status == 200, added.json()
    assert [m["text"] for m in added.json()["memories"]] == ["Works in Eastern time"]
    assert request("POST", "/api/rem/memories", body={"text": "api key: abcd1234"}).status == 400

    assert (
        request("PUT", "/api/rem/memory-mode", body={"mode": "paused"}).json()["mode"] == "paused"
    )
    assert request("PUT", "/api/rem/memory-mode", body={"mode": "maybe"}).status == 400
    assert request("GET", "/api/rem/memories").json()["mode"] == "paused"

    with service.store.connect() as db:
        service.store.message(
            db,
            "Saved.",
            identity="reply-1",
            memory={"saved": [{"id": "new", "text": "Likes tea"}]},
        )
        saved = service.store.setting(db, "memories")
        saved["new"] = {"text": "Likes tea", "created_at": "2026-11-01T00:00:00+00:00"}
        service.store.set_setting(db, "memories", saved)
    undone = request("POST", "/api/rem/messages/reply-1/undo-memory")
    assert undone.status == 200, undone.json()
    assert [m["text"] for m in undone.json()["memories"]] == ["Works in Eastern time"]
    assert request("POST", "/api/rem/messages/missing/undo-memory").status == 404
    # Continue on a message without RT Computer Use's card, or without the user's token.
    pressed = "/api/rem/messages/reply-1/continue-computer"
    assert request("POST", pressed).status == 400
    assert request("POST", pressed, authenticated=False).status == 401
    assert request("POST", "/api/rem/messages/missing/continue-computer").status == 404


def test_rem_polls_get_run_summaries_and_unchanged_answers(api):
    request, service = api
    task = request(
        "POST",
        "/api/rem/tasks",
        body={
            "request_id": "create-poll",
            "title": "Check notes",
            "type": "errand",
            "prompt": "Check notes",
            "schedule": {"kind": "daily", "local_time": "09:00"},
        },
    ).json()["task"]
    run = request(
        "POST", f"/api/rem/tasks/{task['id']}/run", body={"request_id": "run-poll"}
    ).json()["run"]
    traces = [{"type": "tool", "output": "x" * 50_000}]
    service._update(run["id"], worker_traces=traces, review_traces=traces, worker_result="Done.")

    # The list the desktop polls leaves out traces and worker internals.
    listed = request("GET", "/api/rem/tasks").json()
    view = listed["tasks"][0]
    for shown in (view["active_run"], view["last_run"], *view["recent_runs"]):
        assert shown["id"] == run["id"] and shown["thread_id"] == run["thread_id"]
        assert not set(RUN_INTERNALS) & set(shown)
    assert len(json.dumps(listed)) < 20_000
    # Rem's own turns still read the whole run.
    assert service.store.tasks()[0]["active_run"]["worker_traces"] == traces

    # A client that has the current version gets a short answer instead.
    version = listed["version"]
    assert request("GET", f"/api/rem/tasks?known={version}").json() == {
        "unchanged": True,
        "version": version,
    }
    service._update(run["id"], phase_label="Second pass after review")
    changed = request("GET", f"/api/rem/tasks?known={version}").json()
    assert changed["version"] != version
    assert changed["tasks"][0]["active_run"]["phase_label"] == "Second pass after review"

    conversation = request("GET", "/api/rem/conversation").json()
    assert request("GET", f"/api/rem/conversation?known={conversation['version']}").json() == {
        "unchanged": True,
        "version": conversation["version"],
        "context_ready": conversation["context_ready"],
    }

    thread_path = f"/api/rem/threads/{run['thread_id']}"
    thread = request("GET", thread_path).json()
    assert request("GET", f"{thread_path}?known={thread['version']}").json()["unchanged"] is True
    service.store.append_thread(
        run["thread_id"], {"id": "progress", "role": "assistant", "body": "Halfway"}
    )
    grown = request("GET", f"{thread_path}?known={thread['version']}").json()
    assert grown["messages"][-1]["body"] == "Halfway"
    assert grown["version"] != thread["version"]


def test_rem_polls_can_send_their_version_in_a_header(api):
    request, _service = api
    tasks = request("GET", "/api/rem/tasks").json()
    # A fixed address lets the browser reuse its cross-origin check between polls.
    assert request("GET", "/api/rem/tasks", headers={"X-Gofer-Known": tasks["version"]}).json() == {
        "unchanged": True,
        "version": tasks["version"],
    }
    conversation = request("GET", "/api/rem/conversation").json()
    unchanged = request(
        "GET", "/api/rem/conversation", headers={"X-Gofer-Known": conversation["version"]}
    ).json()
    assert unchanged["unchanged"] is True and "messages" not in unchanged
    # A stale version still gets the full view.
    assert "tasks" in request("GET", "/api/rem/tasks", headers={"X-Gofer-Known": "old"}).json()


def test_a_deleted_open_project_only_stops_tasks_that_work_in_it(api):
    """Removing a worktree that was open as a project used to stop every Rem task."""
    _request, service = api
    root = service.data_dir / "projects"
    task_folder, removed = root / "repo", root / "repo-worktree"
    task_folder.mkdir(parents=True)
    projects = [{"root": str(task_folder)}, {"root": str(removed)}]
    # The removed folder is skipped; the task's own folder is still checked.
    service.authorize({"projects": projects}, {"type": "develop", "project_dir": str(task_folder)})
    service.authorize({"projects": projects}, {})
    with pytest.raises(ValueError, match="project folder no longer exists"):
        service.authorize({"projects": projects}, {"type": "develop", "project_dir": str(removed)})
    # Folders that exist but aren't canonical are still refused, including links.
    removed.symlink_to(task_folder)
    with pytest.raises(ValueError, match="canonical existing directories"):
        service.authorize({"projects": projects}, {})
    removed.unlink()
    removed.symlink_to(root / "missing")
    with pytest.raises(ValueError, match="canonical existing directories"):
        service.authorize({"projects": projects}, {})
    with pytest.raises(ValueError, match="canonical existing directories"):
        service.authorize({"projects": [{"root": "relative/path"}]}, {})


def test_projects_rem_opens_stay_usable_until_the_window_lists_them(
    api, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """A folder Rem opens gets the backend's own grant and is reported to the window."""
    import gofer.ui.server as server_module
    from gofer.ui.rem_projects import ProjectOpen

    request, service = api
    server = service.authorize.__self__  # type: ignore[attr-defined]
    service.grant = lambda root, grant_id: server.path_grants.register(
        root, grant_id, persistent=True
    )
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    demo = tmp_path / "user" / "Projects" / "demo"
    service.open_projects([ProjectOpen(path=str(demo), create=True)])
    task = {"type": "develop", "project_dir": str(demo)}
    service.authorize(service._current_config(), task)

    # A window context without the folder keeps it, with a grant that doesn't lapse.
    assert request("POST", "/api/rem/context", body={"provider": "codex"}).status == 200
    later = server_module.time.monotonic() + 24 * 3600
    monkeypatch.setattr(server_module.time, "monotonic", lambda: later)
    service.authorize(service._current_config(), task)

    first = request("GET", "/api/rem/conversation").json()
    assert first["opened_projects"] == [{"root": str(demo), "name": "demo"}]
    unchanged = request(
        "GET", "/api/rem/conversation", headers={"X-Gofer-Known": first["version"]}
    ).json()
    assert unchanged["unchanged"] is True
    assert unchanged["opened_projects"] == first["opened_projects"]

    # The window lists it with its own grant; Rem stops reporting it.
    window_grant = server.path_grants.register(demo)
    context = {"provider": "codex", "projects": [{"root": str(demo), "grantId": window_grant}]}
    assert request("POST", "/api/rem/context", body=context).status == 200
    assert "opened_projects" not in request("GET", "/api/rem/conversation").json()
    assert [(p["root"], p["grantId"]) for p in service._current_config()["projects"]] == [
        (str(demo), window_grant)
    ]


def test_polled_runs_name_each_check_they_answer(api):
    """Task lists leave out run recipes, so each check result carries its own description."""
    request, service = api
    task = request(
        "POST",
        "/api/rem/tasks",
        body={
            "request_id": "create-checks",
            "title": "Export",
            "type": "errand",
            "prompt": "Export the runs",
            "schedule": {"kind": "daily", "local_time": "09:00"},
            "acceptance_criteria": [
                {"description": "Rows match the filter", "authored_by": "user"},
                {"description": "Empty lists export a header", "authored_by": "user"},
            ],
        },
    ).json()["task"]
    first, second = (c["id"] for c in task["acceptance_criteria"])
    run = request(
        "POST", f"/api/rem/tasks/{task['id']}/run", body={"request_id": "run-checks"}
    ).json()["run"]
    service._update(
        run["id"],
        criteria=[
            {"id": first, "result": "fail", "evidence": "All 48 rows were exported."},
            {"id": second, "result": "unknown", "evidence": "Not accepted: no receipts."},
            {"id": "gone", "result": "pass", "evidence": "A check from nowhere."},
        ],
    )
    shown = request("GET", "/api/rem/tasks").json()["tasks"][0]["active_run"]
    assert "recipe" not in shown
    assert shown["criteria"] == [
        {
            "id": first,
            "result": "fail",
            "evidence": "All 48 rows were exported.",
            "description": "Rows match the filter",
        },
        {
            "id": second,
            "result": "unknown",
            "evidence": "Not accepted: no receipts.",
            "description": "Empty lists export a header",
        },
        # A check found nowhere keeps its result without a description.
        {"id": "gone", "result": "pass", "evidence": "A check from nowhere."},
    ]

    # Editing the checks mid-run resets them to the new ones, named from the waiting edit.
    edited = request(
        "PATCH",
        f"/api/rem/tasks/{task['id']}",
        body={
            "request_id": "edit-checks",
            "expected_revision": task["revision"],
            "acceptance_criteria": [{"description": "Opens in a spreadsheet"}],
        },
    ).json()["task"]
    [(new, words)] = [(c["id"], c["description"]) for c in edited["acceptance_criteria"]]
    assert words == "Opens in a spreadsheet"
    shown = request("GET", "/api/rem/tasks").json()["tasks"][0]["active_run"]
    assert shown["criteria"] == [{"id": new, "result": "unknown", "description": words}]


def test_a_screenshot_message_fits_the_body_limit_and_is_kept_in_memory(api):
    """Show Rem your screen: a screenshot of a few MB goes with the message, never to disk."""
    import base64

    request, service = api
    picture = b"\x89PNG\r\n\x1a\n" + b"screenshot-bytes" * (200 * 1024)
    assert len(picture) > 1_048_576  # Larger than the usual API body limit.
    body = {
        "request_id": "screen-1",
        "body": "What's on my screen?",
        "screen_image": {"name": "Terminal", "data": base64.b64encode(picture).decode()},
    }
    response = request("POST", "/api/rem/messages", body=body)
    assert response.status == 200, response.json()
    assert set(service.screen_images) == {"screen-1"}
    message = request("GET", "/api/rem/conversation").json()["messages"][0]
    assert message["screen_capture"] == "Terminal" and "screen_image" not in message
    stored = b"".join(p.read_bytes() for p in service.data_dir.rglob("*") if p.is_file())
    assert b"screenshot-bytes" not in stored
    # A malformed picture is refused with a plain reason.
    bad = request(
        "POST",
        "/api/rem/messages",
        body={"request_id": "screen-2", "body": "x", "screen_image": {"name": "x", "data": "!!"}},
    )
    assert bad.status == 400 and "isn't readable" in bad.json()["error"]


def test_dismiss_all_dismisses_only_updates_and_changes_no_task(api):
    request, service = api

    def task_with_run(title: str, **run_fields: Any) -> tuple[dict[str, Any], str]:
        created = request(
            "POST",
            "/api/rem/tasks",
            body={
                "request_id": f"create-{title}",
                "title": title,
                "type": "errand",
                "prompt": "Check",
                "schedule": {"kind": "daily", "local_time": "09:00", "timezone": "UTC"},
            },
        ).json()["task"]
        run = request(
            "POST", f"/api/rem/tasks/{created['id']}/run", body={"request_id": f"run-{title}"}
        ).json()["run"]
        if run_fields:
            force_run(service, run["id"], **run_fields)
        return created, run["id"]

    _, failed = task_with_run("Failed", state="failed")
    _, blocked = task_with_run("Couldn't finish", state="blocked", needs_user=False)
    _, unclear = task_with_run("Unclear", state="outcome_unknown")
    _, question = task_with_run("Question", state="blocked", needs_user=True)
    _, seen = task_with_run("Seen", state="failed", acknowledged=True)
    _, done = task_with_run("Done", state="succeeded")
    _, going = task_with_run("Going")
    _, later = task_with_run("Arrived later", state="failed")
    before = {t["id"]: t for t in request("GET", "/api/rem/tasks").json()["tasks"]}

    shown = [failed, blocked, unclear, question, seen, done, going]
    body = {"request_id": "dismiss-all", "run_ids": shown}
    response = request("POST", "/api/rem/runs/acknowledge", body=body)
    assert response.status == 200, response.json()
    result = response.json()
    assert sorted(item["run_id"] for item in result["dismissed"]) == sorted(
        [failed, blocked, unclear]
    )
    assert result["count"] == 3 and result["needs_you"] == 1
    # The same request again is answered from its receipt, not applied twice.
    assert request("POST", "/api/rem/runs/acknowledge", body=body).json() == result

    after = {t["id"]: t for t in request("GET", "/api/rem/tasks").json()["tasks"]}
    runs = {task["last_run"]["id"]: task["last_run"] for task in after.values() if task["last_run"]}
    assert {r for r, run in runs.items() if run.get("acknowledged")} == {
        failed,
        blocked,
        unclear,
        seen,
    }
    # A question still waiting for the user, and an update that arrived after the user
    # pressed the button, keep showing; running and finished work is untouched.
    assert runs[question]["state"] == "blocked" and not runs[question].get("acknowledged")
    assert runs[later]["state"] == "failed" and not runs[later].get("acknowledged")
    assert runs[going]["state"] == "queued" and runs[done]["state"] == "succeeded"
    for identity, task in before.items():
        # Tasks keep their revision, schedule and state; only run acknowledgements changed.
        assert after[identity]["revision"] == task["revision"]
        assert after[identity]["schedule"] == task["schedule"]
        assert after[identity]["state"] == task["state"]
        assert after[identity]["last_run"]["state"] == task["last_run"]["state"]

    # Without run_ids, every update left is dismissed; the question still stays.
    rest = request("POST", "/api/rem/runs/acknowledge", body={"request_id": "dismiss-rest"})
    assert [item["run_id"] for item in rest.json()["dismissed"]] == [later]
    assert rest.json()["needs_you"] == 1
    bad = request("POST", "/api/rem/runs/acknowledge", body={"request_id": "bad", "run_ids": "all"})
    assert bad.status == 400


def test_dismiss_all_reads_only_tasks_that_can_need_attention(api, monkeypatch):
    """Dismiss all holds the write lock; finished work shouldn't make it slow.

    With a thousand finished tasks, building every task's view took most of a second. Only
    a task with a run that stopped, failed or ended unclear, or one waiting for others, is
    read in full now.
    """
    request, service = api
    runs = []
    for index in range(12):
        created = request(
            "POST",
            "/api/rem/tasks",
            body={
                "request_id": f"create-{index}",
                "title": f"Task {index}",
                "type": "errand",
                "prompt": "Check",
                "schedule": {"kind": "daily", "local_time": "09:00", "timezone": "UTC"},
            },
        ).json()["task"]
        run = request(
            "POST", f"/api/rem/tasks/{created['id']}/run", body={"request_id": f"run-{index}"}
        ).json()["run"]
        force_run(service, run["id"], state="succeeded" if index else "failed")
        runs.append(run["id"])
    store = service.store
    built: list[str] = []
    real_view = store.task_view

    def counted(db: Any, task: dict[str, Any], **options: Any) -> dict[str, Any]:
        built.append(task["id"])
        view: dict[str, Any] = real_view(db, task, **options)
        return view

    monkeypatch.setattr(store, "task_view", counted)
    response = request(
        "POST", "/api/rem/runs/acknowledge", body={"request_id": "dismiss-few", "run_ids": runs}
    )
    assert response.status == 200, response.json()
    assert [item["run_id"] for item in response.json()["dismissed"]] == [runs[0]]
    assert len(built) == 1, f"built {len(built)} task views for one update"


def test_dismiss_all_skips_dismissed_and_superseded_runs(api, monkeypatch):
    """Only a task whose newest run still shows an update is read in full.

    Runs the user already dismissed and a failure under a newer success have nothing left
    to dismiss, so they shouldn't hold Dismiss all's write lock however many there are.
    """
    request, service = api

    def task_with_run(title: str, **run_fields: Any) -> tuple[str, str]:
        created = request(
            "POST",
            "/api/rem/tasks",
            body={
                "request_id": f"create-{title}",
                "title": title,
                "type": "errand",
                "prompt": "Check",
                "schedule": {"kind": "daily", "local_time": "09:00", "timezone": "UTC"},
            },
        ).json()["task"]
        run = request(
            "POST", f"/api/rem/tasks/{created['id']}/run", body={"request_id": f"run-{title}"}
        ).json()["run"]
        force_run(service, run["id"], **run_fields)
        return created["id"], run["id"]

    for index in range(50):
        state = "failed" if index % 2 else "blocked"
        task_with_run(f"Seen {index}", state=state, acknowledged=True)
    task, old = task_with_run("Fixed later", state="failed")
    newer = request(
        "POST", f"/api/rem/tasks/{task}/run", body={"request_id": "run-fixed-again"}
    ).json()["run"]
    force_run(service, newer["id"], state="succeeded")
    _, fresh = task_with_run("Fresh", state="failed")

    store = service.store
    built: list[str] = []
    real_view = store.task_view

    def counted(db: Any, task: dict[str, Any], **options: Any) -> dict[str, Any]:
        built.append(task["id"])
        view: dict[str, Any] = real_view(db, task, **options)
        return view

    monkeypatch.setattr(store, "task_view", counted)
    response = request("POST", "/api/rem/runs/acknowledge", body={"request_id": "dismiss-all"})
    assert response.status == 200, response.json()
    result = response.json()
    assert [item["run_id"] for item in result["dismissed"]] == [fresh]
    assert result["count"] == 1 and result["needs_you"] == 0
    assert len(built) <= 1, f"built {len(built)} task views for one update"
    with store.read() as db:
        assert store.get(db, "runs", fresh).get("acknowledged") is True
        # The failure under the newer success stays as it was.
        assert not store.get(db, "runs", old).get("acknowledged")


def test_attention_matches_the_apps_needs_you_group():
    from gofer.ui.rem_home_store import attention

    failed = {"id": "r", "state": "failed", "needs_user": False}
    assert attention({"last_run": failed}) == "update"
    # Older runs saved without needs_user are updates, as the apps count them.
    assert attention({"last_run": {"id": "r", "state": "outcome_unknown"}}) == "update"
    assert attention({"last_run": {**failed, "state": "blocked", "needs_user": True}}) == (
        "needs_you"
    )
    assert attention({"last_run": {**failed, "acknowledged": True}}) is None
    assert attention({"last_run": failed, "deleted_at": "2026-11-16T00:00:00Z"}) is None
    # Running work wins over the last run's update.
    assert attention({"last_run": failed, "active_run": {"state": "executing"}}) is None
    # A task held because a task it waits for failed needs the user; one still waiting
    # isn't in the group; a paused one shows its last run again.
    assert attention({"dependency": {"state": "held"}, "last_run": failed}) == "needs_you"
    assert attention({"dependency": {"state": "waiting"}}) is None
    assert (
        attention({"dependency": {"state": "held"}, "state": "paused", "last_run": failed})
        == "update"
    )


def test_rem_command_claim_matches_one_live_question_and_needs_authentication(api):
    from gofer.ui import rem_running_task
    from tests.unit.test_rem_home import recipe

    request, service = api
    service.configure({"provider": "codex"})
    task = service.create_task({"request_id": "new", **recipe()})["task"]
    run = task["active_run"]
    thread = run["thread_id"]
    service.steering.begin(thread, "turn", "codex", "cli-default")
    run = service._update(
        run["id"],
        state="executing",
        active_role="execute",
        active_thread_id=thread,
        active_turn_id="turn",
    )
    command = "gh auth login"
    sent = rem_running_task.send(
        service, run, {"kind": "question", "text": "Can you sign in?", "command": command}
    )
    shown = request("GET", "/api/rem/conversation").json()["messages"][-1]
    assert shown["id"] == sent["message_id"] and shown["running_task"]["command"] == command
    path = "/api/rem/messages/" + shown["id"] + "/claim-command"
    body = {"command": command}
    assert request("POST", path, body=body, authenticated=False).status == 401
    assert request("POST", path, body={"command": command + " --web"}).status == 409
    assert request("POST", path, body=body).json() == {"claimed": True}
    assert request("POST", path, body=body).status == 409
    status = {
        "request_id": "status",
        "refers_to": shown["id"],
        "body": "Command exited with code 0.",
    }
    assert request("POST", "/api/rem/messages", body=status).json()["thread_id"] == thread
    assert service.steering.receipts(thread)[-1]["text"].endswith(status["body"])
