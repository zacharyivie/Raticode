"""Short handles for the IDs in Rem's chat prompt, and every way back (rem_id_handles)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from gofer.ui.rem_home import RemHome
from gofer.ui.rem_id_handles import IdHandles
from tests.unit.test_rem_home import home as home
from tests.unit.test_rem_home import recipe

TASK = "6f1c2b9e-3d4a-4e5f-8a7b-1c2d3e4f5a6b"
RUN = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
THREAD = "9f8e7d6c-5b4a-4c3d-8e2f-1a0b9c8d7e6f"
TICKET = "11111111-2222-4333-8444-555555555555"
MEMORY = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
OTHER = "12345678-1234-4234-8234-123456789abc"


def records() -> dict[str, Any]:
    return {
        "memories": [{"id": MEMORY, "text": "Prefers short replies"}],
        "tasks": [
            {
                "id": TASK,
                "title": "Audit",
                "project_dir": f"/work/{TASK}",
                "dependency": {"after": [OTHER]},
                "last_run": {"id": RUN, "thread_id": THREAD, "verification_thread_id": None},
            }
        ],
        "board": {"tickets": [{"ticket_id": TICKET, "key": "REM-4", "revision": 2}]},
        "history": [
            {
                "id": f"finished-{RUN}-0",
                "refers_to": "rem-msg-mx54xriy-7",
                "body": f"Task {TASK} finished.",
                "work": {"task_id": TASK, "state": "succeeded"},
            },
            {"id": "m1", "body": "hi"},
        ],
        "recalled_context": {
            "threads": [{"thread_id": THREAD, "messages": [{"id": OTHER}], "more_before": OTHER}],
            "linked_threads": [{"thread_id": THREAD, "run_id": RUN, "task_id": TASK}],
        },
        "current_request": {"id": "rem-msg-mx54xriy-8", "body": "Pause it"},
    }


def test_each_id_gets_one_handle_named_for_what_it_is():
    handles = IdHandles()
    shown = handles.shorten(records())
    task = shown["tasks"][0]
    assert task["id"] == "T1" and task["last_run"] == {
        "id": "R1",
        "thread_id": "H1",
        "verification_thread_id": None,
    }
    # The same ID has the same handle wherever it appears.
    assert shown["history"][0]["work"]["task_id"] == "T1"
    assert shown["recalled_context"]["linked_threads"] == [
        {"thread_id": "H1", "run_id": "R1", "task_id": "T1"}
    ]
    assert shown["memories"][0]["id"] == "M1"
    assert shown["board"]["tickets"][0] == {"ticket_id": "K1", "key": "REM-4", "revision": 2}
    assert task["dependency"]["after"] == ["T2"]
    # Chat and thread message IDs, whatever their form; short ones stay.
    assert shown["history"][0]["id"].startswith("C") and shown["history"][0]["refers_to"][0] == "C"
    assert shown["history"][1]["id"] == "m1"
    assert shown["current_request"]["id"].startswith("C")
    assert shown["recalled_context"]["threads"][0]["more_before"] == "T2"
    # Text and paths keep the IDs they contain.
    assert task["project_dir"] == f"/work/{TASK}"
    assert shown["history"][0]["body"] == f"Task {TASK} finished."
    assert TASK not in json.dumps({k: v for k, v in shown.items() if k != "history"}).replace(
        f"/work/{TASK}", ""
    )


def test_every_handle_in_an_answer_turns_back_into_its_id():
    handles = IdHandles()
    shown = handles.shorten(records())
    request = shown["current_request"]["id"]
    answer = {
        "reply": "Paused T1.",
        "controls": [{"task_id": "T1", "action": "pause"}, {"task_id": " R1 ", "action": "run"}],
        "tasks": [{"title": "Next", "after": ["T1", "T2"]}],
        "tickets": [{"action": "move", "ticket_id": "K1", "waits_for": ["K1"]}],
        "memory_changes": [{"id": "M1", "action": "forget"}],
        "recall": {
            "threads": [{"thread_id": "H1", "before_message_id": "T2"}],
            "message_ids": [request],
            "lookups": [{"kind": "task", "task_id": "T1"}],
        },
    }
    back = handles.restore(answer)
    assert back["controls"] == [
        {"task_id": TASK, "action": "pause"},
        {"task_id": RUN, "action": "run"},
    ]
    assert back["tasks"][0]["after"] == [TASK, OTHER]
    assert back["tickets"][0]["ticket_id"] == TICKET and back["tickets"][0]["waits_for"] == [TICKET]
    assert back["memory_changes"][0]["id"] == MEMORY
    assert back["recall"]["threads"][0] == {"thread_id": THREAD, "before_message_id": OTHER}
    assert back["recall"]["message_ids"] == ["rem-msg-mx54xriy-8"]
    assert back["recall"]["lookups"][0]["task_id"] == TASK
    # Free text is left alone; a handle never given out, or a full ID, passes through.
    assert back["reply"] == "Paused T1."
    assert handles.restore({"task_id": "T99"}) == {"task_id": "T99"}
    assert handles.restore({"task_id": TASK}) == {"task_id": TASK}


def test_later_reads_keep_the_handles_already_given():
    handles = IdHandles()
    handles.shorten(records())
    later = handles.shorten([{"task_id": TASK, "run_id": "fedcba98-7654-4321-8fed-cba987654321"}])
    assert later == [{"task_id": "T1", "run_id": "R2"}]


def test_a_made_up_handle_is_refused_like_an_unknown_id(home: RemHome, tmp_path: Path):
    task = home.create_task({"request_id": "create", **recipe(tmp_path, title="Audit")})["task"]
    prompts: list[str] = []

    def generate(prompt: str, config: Any, cancel: Any) -> dict[str, Any]:
        prompts.append(prompt)
        return {"reply": "Pausing it.", "controls": [{"task_id": "T99", "action": "pause"}]}

    home.generate = generate
    home.submit_message({"request_id": "pause", "body": "Pause the audit"})
    home._reply()
    assert len(prompts) == 2
    assert "task_id T99 is not the id of any task" in prompts[1]
    body = next(m for m in home.store.conversation()["messages"] if m["id"] == "reply-pause")
    assert "the pause for task T99 named a task that isn't in your list" in body["body"]
    assert next(t for t in home.store.tasks() if t["id"] == task["id"])["active_run"]


def test_a_handle_from_the_prompt_reaches_the_right_task(home: RemHome, tmp_path: Path):
    task = home.create_task({"request_id": "create", **recipe(tmp_path, title="Audit")})["task"]

    def generate(prompt: str, config: Any, cancel: Any) -> dict[str, Any]:
        context, _ = json.JSONDecoder().raw_decode(prompt, prompt.index('{"projects"'))
        assert task["id"] not in prompt
        listed = next(t for t in context["tasks"] if t["title"] == "Audit")
        return {"reply": "Pausing it.", "controls": [{"task_id": listed["id"], "action": "pause"}]}

    home.generate = generate
    home.submit_message({"request_id": "pause", "body": "Pause the audit"})
    home._reply()
    run = next(t for t in home.store.tasks() if t["id"] == task["id"])["last_run"]
    # A running task stops for the pause (cancelling) and then waits paused.
    assert run["state"] in {"paused", "cancelling"}
