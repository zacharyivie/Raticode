"""Messages go to the Rem that should answer them, and each Rem answers in its own lane."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from gofer.ui import rem_routing, rems
from gofer.ui.rem_home import RemHome
from tests.unit.test_rem_home import home  # noqa: F401


def replies(home: RemHome) -> list[dict[str, Any]]:  # noqa: F811
    return [m for m in home.store.conversation()["messages"] if m["role"] != "user"]


def user_message(home: RemHome, identity: str) -> dict[str, Any]:  # noqa: F811
    return next(m for m in home.store.conversation()["messages"] if m["id"] == identity)


@pytest.fixture
def two_rems(home: RemHome, tmp_path: Path) -> dict[str, Any]:  # noqa: F811
    trading = tmp_path / "auto-day-trading"
    trading.mkdir()
    home.configure({"projects": [{"root": str(trading)}]})
    prompts: list[tuple[str, str]] = []

    def generate(prompt: str, config: dict[str, Any], *rest: Any) -> dict[str, Any]:
        text = prompt if isinstance(prompt, str) else json.dumps(prompt)
        if text.startswith(rems.ROUTE_RULES):
            prompts.append(("route", text))
            listed = json.loads(text[len(rems.ROUTE_RULES) :].strip())
            ham = next(r["id"] for r in listed["rems"] if r["name"] == "Hamtaro")
            return {"routes": [{"message": m["id"], "to": ham} for m in listed["messages"]]}
        who = "Hamtaro" if "You are Hamtaro" in text else "Rem"
        prompts.append((who, text))
        return {"reply": f"{who} here.", "tasks": [], "memories": []}

    home.generate = generate  # type: ignore[method-assign]
    listing = home.change_rems(
        "add",
        {"name": "Hamtaro", "projects": [str(trading)], "instructions": "Security reviews"},
    )
    return {"ham": listing["added"]["id"], "prompts": prompts, "project": trading}


def answer_all(home: RemHome) -> None:  # noqa: F811
    """Read the waiting messages and let every lane answer, as the tick does."""
    home.read_now()
    home._reply()
    with home.store.read() as db:
        added = [str(item["id"]) for item in rems.added(db, home.store)]
    for rem_id in added:
        with home.store.connect() as db:
            due = rem_routing.next_queued(db, home.store, rem_id, home.owner)
        if due:
            home._reply(rem_id)


def test_an_at_name_goes_to_that_rem_and_its_reply_names_it(
    home: RemHome,  # noqa: F811
    two_rems: dict[str, Any],
) -> None:
    home.submit_message({"request_id": "m1", "body": "@Hamtaro how's the audit?"})
    answer_all(home)

    sent = user_message(home, "m1")
    assert sent["routed_to"] == [two_rems["ham"]] and not sent.get("auto_routed")
    written = replies(home)
    assert [m["body"] for m in written] == ["Hamtaro here."]
    assert written[0]["rem_id"] == two_rems["ham"]
    # The default Rem posted nothing and its conversation is free again.
    assert home.store.conversation()["conversation"]["turn_state"] == "idle"
    assert [who for who, _ in two_rems["prompts"]] == ["Hamtaro"]


def test_work_in_a_rems_project_is_auto_routed_and_rem_stops(
    home: RemHome,  # noqa: F811
    two_rems: dict[str, Any],
) -> None:
    home.submit_message({"request_id": "m2", "body": "Find vulnerabilities in auto-day-trading"})
    answer_all(home)

    sent = user_message(home, "m2")
    assert sent["routed_to"] == [two_rems["ham"]] and sent["auto_routed"] is True
    assert [m["body"] for m in replies(home)] == ["Hamtaro here."]
    assert [who for who, _ in two_rems["prompts"]] == ["route", "Hamtaro"]
    snapshot = home.store.conversation()
    assert snapshot["rems"][1]["name"] == "Hamtaro"
    assert snapshot["conversation"]["lanes"][two_rems["ham"]]["turn_state"] == "idle"


def test_other_messages_stay_with_rem_who_knows_the_other_rems(
    home: RemHome,  # noqa: F811
    two_rems: dict[str, Any],
) -> None:
    home.submit_message({"request_id": "m3", "body": "What's on my calendar today?"})
    answer_all(home)

    assert [m["body"] for m in replies(home)] == ["Rem here."]
    assert "routed_to" not in user_message(home, "m3")
    who, prompt = two_rems["prompts"][-1]
    assert who == "Rem" and "Hamtaro" in prompt and "You are Rem, the default Rem" in prompt


def test_a_split_message_gets_an_answer_from_each_rem(
    home: RemHome,  # noqa: F811
    two_rems: dict[str, Any],
) -> None:
    home.submit_message({"request_id": "m4", "body": "Rem, what's due? Hamtaro, any findings?"})
    answer_all(home)

    sent = user_message(home, "m4")
    assert sent["routed_to"] == ["rem", two_rems["ham"]]
    written = replies(home)
    assert sorted(m["body"] for m in written) == ["Hamtaro here.", "Rem here."]
    # Both answer the same message, each with its own reply.
    assert len({m["id"] for m in written}) == 2


def test_tasks_and_tickets_a_rem_makes_are_its_own(
    home: RemHome,  # noqa: F811
    two_rems: dict[str, Any],
) -> None:
    with rems.acting_as(two_rems["ham"]):
        created = home.kanban.act("rem", {"action": "create", "title": "Fix the token check"}, "t1")
    ticket = created["ticket"] if created else {}
    assert ticket["assignee_rem"] == two_rems["ham"]
    board = home.kanban.board()
    assert [p["name"] for p in board["participants"]] == ["Rem", "Hamtaro"]
    shown = next(t for t in board["tickets"] if t["ticket_id"] == ticket["id"])
    assert shown["assignee"] == "Hamtaro"
    # A Rem asked to can give the ticket to another Rem, by name.
    home.kanban.act(
        "rem",
        {
            "action": "assign",
            "ticket_id": ticket["id"],
            "expected_revision": 1,
            "assignee_id": "Rem",
        },
        "t2",
    )
    shown = next(t for t in home.kanban.board()["tickets"] if t["ticket_id"] == ticket["id"])
    assert shown["assignee_rem"] == "rem"
    # Removing a Rem gives its tickets back to Rem and keeps its name for old messages.
    home.change_rems("remove", {}, two_rems["ham"])
    assert [r["name"] for r in home.rems_listing()["rems"]] == ["Rem"]
    assert home.rems_listing()["former"][two_rems["ham"]]["name"] == "Hamtaro"


CODY = "Security reviews that create backlog tickets for Rem to fix."


@pytest.fixture
def cody(home: RemHome, tmp_path: Path) -> dict[str, Any]:  # noqa: F811
    """Cody reviews a project's security and, its instructions say, files tickets for Rem."""
    project = tmp_path / "raticode"
    project.mkdir()
    home.configure({"projects": [{"root": str(project)}]})
    listing = home.change_rems(
        "add", {"name": "Cody", "projects": [str(project)], "instructions": CODY}
    )
    return {"id": listing["added"]["id"], "project": str(project)}


def owner(home: RemHome, ticket_id: str) -> str:  # noqa: F811
    shown = next(t for t in home.kanban.board()["tickets"] if t["ticket_id"] == ticket_id)
    return str(shown["assignee_id"])


def test_a_rem_told_to_file_tickets_for_rem_files_them_for_rem(
    home: RemHome,  # noqa: F811
    cody: dict[str, Any],
) -> None:
    """The user's report: Cody's instructions said to create tickets for Rem, but every
    ticket it filed, in chat and in self-work research, was assigned to Cody."""
    from gofer.ui.rem_home_models import TicketRequest

    with rems.acting_as(cody["id"]):
        note, changed = home.kanban.apply_changes(
            [
                TicketRequest(
                    action="create",
                    title="Check the pairing token's lifetime",
                    status="backlog",
                    project_dir=cody["project"],
                )
            ],
            "m-cody",
        )
    assert owner(home, changed[0]["ticket_id"]) == "rem"
    assert "to Rem's Backlog" in note

    run = {
        "id": "cody-research",
        "worker_result": "```json\n"
        + json.dumps({"proposals": [{"title": "Sanitize link targets"}], "duplicates": []})
        + "\n```",
    }
    record = {"title": "Security review", "target": cody["project"], "session_id": "s1"}
    cody_work = home.self_work_for(cody["id"])
    with home.store.connect() as db, rems.acting_as(cody["id"]):
        _, created = cody_work._ingest(db, run, record, {cody["project"]})
    assert [owner(home, t["ticket_id"]) for t in created] == ["rem"]


def test_a_named_assignee_wins_and_tickets_naming_none_stay_with_their_rem(
    home: RemHome,  # noqa: F811
    cody: dict[str, Any],
    two_rems: dict[str, Any],
) -> None:
    """Hamtaro's instructions name nobody, so its tickets stay its own; Cody's research may
    still give one proposal to Hamtaro by its id, since Hamtaro works in Cody's project too."""
    with rems.acting_as(two_rems["ham"]):
        mine = home.kanban.act("rem", {"action": "create", "title": "Audit the API keys"}, "h1")
    assert owner(home, (mine or {})["ticket"]["id"]) == two_rems["ham"]
    both = [str(two_rems["project"]), cody["project"]]
    home.configure({"projects": [{"root": root} for root in both]})
    home.change_rems("edit", {"projects": both}, two_rems["ham"])

    proposals = [
        {"title": "Rotate trading keys", "assignee_id": two_rems["ham"]},
        {"title": "Pin the updater's certificate", "assignee_id": "Nobody"},
    ]
    run = {
        "id": "cody-named",
        "worker_result": "```json\n" + json.dumps({"proposals": proposals}) + "\n```",
    }
    record = {"title": "Security review", "target": cody["project"], "session_id": "s2"}
    with home.store.connect() as db, rems.acting_as(cody["id"]):
        _, created = home.self_work_for(cody["id"])._ingest(db, run, record, {cody["project"]})
    assert [owner(home, t["ticket_id"]) for t in created] == [two_rems["ham"], "rem"]


def test_a_rem_is_told_the_other_rems_ids_and_where_its_tickets_go(
    home: RemHome,  # noqa: F811
    cody: dict[str, Any],
) -> None:
    with home.store.read() as db:
        listed = rems.everyone(db, home.store)
        told = rems.persona(cody["id"], listed, {})
        brief = home.self_work_for(cody["id"])._assigning_brief(db)
    assert {"id": "rem", "name": "Rem"}.items() <= told["other_rems"][0].items()
    assert told["your_tickets_go_to"] == "rem"
    assert '"id":"rem"' in brief.replace(" ", "") and "assignee_id" in brief
    assert 'Omit "assignee_id" for your own work, even when another Rem shares the project' in brief
    assert CODY in brief


@pytest.mark.parametrize(
    ("instructions", "expected"),
    [
        (CODY, "rem"),
        ("Review security. Assign the findings to @rem.", "rem"),
        ("File every ticket for Juno; you only read code.", "juno-1"),
        ("Security reviews.", None),
        ("Create tickets about Rem's projects.", None),
        ("Write a report for Rem.", None),
    ],
)
def test_instructions_name_the_rem_tickets_go_to(instructions: str, expected: str | None) -> None:
    listed = [
        rems.default_rem(),
        {"id": "cody-1", "name": "Cody"},
        {"id": "juno-1", "name": "Juno"},
    ]
    assert rems.handed_to(instructions, listed, "cody-1") == expected


def test_a_rems_task_outside_its_projects_goes_to_a_rem_that_has_it(
    home: RemHome,  # noqa: F811
    two_rems: dict[str, Any],
    tmp_path: Path,
) -> None:
    from tests.unit.test_rem_home import recipe

    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    with rems.acting_as(two_rems["ham"]):
        own = home.create_task({"request_id": "own", **recipe(two_rems["project"])})["task"]
        other = home.create_task({"request_id": "other", **recipe(elsewhere)})["task"]
    assert rems.of(own) == two_rems["ham"]
    assert rems.of(other) == "rem"


def test_clearing_the_chat_keeps_the_rems(home: RemHome, two_rems: dict[str, Any]) -> None:  # noqa: F811
    with home.store.read() as db:
        conversation_id = home.store.setting(db, "conversation")["id"]
    home.clear_history({"request_id": "clear", "conversation_id": conversation_id, "confirm": True})
    listing = home.rems_listing()
    assert [r["name"] for r in listing["rems"]] == ["Rem", "Hamtaro"]
    assert listing["rems"][1]["projects"] == [str(two_rems["project"])]


def test_each_rem_has_its_own_self_work(home: RemHome, two_rems: dict[str, Any]) -> None:  # noqa: F811
    ham = two_rems["ham"]
    own = home.self_work_for(ham)
    assert own is home.self_work_for(ham) and own is not home.self_work
    home.change_rems(
        "edit",
        {
            "max_threads": 3,
            "enabled": True,
            "auto_approve_proposals": True,
            "confirm_auto_approve": True,
        },
        ham,
    )
    with home.store.read() as db:
        assert own.store.setting(db, "self_work")["max_threads"] == 3
        assert own.store.setting(db, "self_work_projects")["projects"] == [str(two_rems["project"])]
        assert "max_threads" not in home.self_work.store.setting(db, "self_work")
    # Each Rem's self-work only takes its own tickets and counts its own runs.
    assert own._mine({"assignee_rem": ham}) and not own._mine({"title": "Rem's"})
    assert home.self_work._mine({"title": "Rem's"}) and not home.self_work._mine({"rem_id": ham})
    # Objectives are kept per Rem.
    home.self_work_for(ham).change_objectives(
        {"action": "add", "text": "Find and file security problems", "expected_revision": 0}
    )
    assert [o["text"] for o in home.self_work_for(ham).objectives()["items"]] == [
        "Find and file security problems"
    ]
    assert home.self_work.objectives()["items"] == []
    # A user message resets every Rem's quiet time.
    home.submit_message({"request_id": "hi", "body": "hi"})
    with home.store.read() as db:
        assert own.store.setting(db, "self_work_state").get("last_prompt_at")


def test_a_self_work_window_or_stop_for_one_rem_leaves_the_others_alone(
    home: RemHome,  # noqa: F811
    two_rems: dict[str, Any],
) -> None:
    """Each Rem keeps its own windows and stop condition: Rem's window never turns on a Rem
    the user left off, and another Rem's window or stop never changes Rem's."""
    from datetime import UTC, datetime, timedelta

    ham = home.self_work_for(two_rems["ham"])
    soon = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
    home.self_work.change_window({"action": "schedule", "end": {"at": soon}})
    rems_window = home.self_work.view()["schedule"]["active"]["id"]
    assert home.self_work.view()["settings"]["enabled"] is True
    view = ham.view()
    assert view["settings"]["enabled"] is False
    assert view["schedule"]["active"] is None
    home.self_work.change_stop({"condition": "REM-1 is done"})
    assert ham.view()["stop"]["condition"] == ""
    # Hamtaro's own window and its cancel leave Rem's window running.
    ham.change_window({"action": "schedule", "end": {"at": soon}})
    hams_window = ham.view()["schedule"]["active"]["id"]
    assert hams_window != rems_window and ham.view()["settings"]["enabled"] is True
    ham.change_window({"action": "cancel", "window_id": hams_window})
    assert ham.view()["settings"]["enabled"] is False
    assert home.self_work.view()["schedule"]["active"]["id"] == rems_window
    assert home.self_work.view()["stop"]["condition"] == "REM-1 is done"


def test_a_task_waiting_for_an_added_rems_window_waits_for_that_window(
    home: RemHome,  # noqa: F811
    two_rems: dict[str, Any],
) -> None:
    """A task made in Hamtaro's lane "after self-work ends" waits for Hamtaro's window,
    even though due() starts tasks outside any Rem's lane."""
    from datetime import UTC, datetime, timedelta

    from gofer.ui import rem_self_work_windows as windows
    from tests.unit.test_rem_home import recipe
    from tests.unit.test_rem_task_after import gate, view
    from tests.unit.test_rem_task_after import runs as task_runs

    def changes() -> int:
        with home.store.read() as db:
            return int(db.execute("SELECT counter FROM changes WHERE name='tasks'").fetchone()[0])

    ham = two_rems["ham"]
    before = changes()
    soon = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
    home.self_work_for(ham).change_window({"action": "schedule", "end": {"at": soon}})
    # A write to Hamtaro's own schedule counts as a task change, as Rem's does.
    assert changes() > before
    window = home.self_work_for(ham).view()["schedule"]["active"]
    with rems.acting_as(ham):
        task = home.create_task(
            {
                "request_id": "after-hamtaro",
                **recipe(two_rems["project"], title="After Hamtaro", after_self_work=True),
            }
        )["task"]
    assert task["rem_id"] == ham
    assert task["waits_for"] == {"self_work_window": window["id"], "self_work_rem": ham}
    gate(home)
    gate(home)
    assert task_runs(home.store, task["id"]) == []
    assert view(home, task["id"])["dependency"]["state"] == "waiting"
    with home.store.connect() as db, rems.acting_as(ham):
        windows.end_window(db, window["id"], datetime.now(UTC), status="ended")
    gate(home)
    gate(home)
    assert len(task_runs(home.store, task["id"])) == 1


def test_a_self_work_period_posts_one_report_however_often_each_rem_ticks(
    home: RemHome,  # noqa: F811
    two_rems: dict[str, Any],
) -> None:
    """Rem's self-work task still runs while every Rem's self-work ticks again and again.

    Once, Hamtaro (self-work off) closed Rem's period on each of its ticks and Rem's tick
    opened a new one, so a report of Rem's running task was posted every 15 seconds all
    night. Each Rem's report counts only its own work, and a period that started and
    changed nothing posts no report: Rem's period is reported once, when it ends.
    """
    from datetime import UTC, datetime

    from gofer.ui import rem_self_work_windows as windows
    from gofer.ui.rem_kanban import stored_settings

    def reports() -> list[dict[str, Any]]:
        with home.store.read() as db:
            return [
                json.loads(row[0])
                for row in db.execute(
                    "SELECT body FROM messages WHERE json_extract(body,'$.kind')=? ORDER BY seq",
                    ("self_work_report",),
                )
            ]

    def period(self_work: Any) -> dict[str, Any] | None:
        with home.store.read() as db, rems.acting_as(self_work.rem_id):
            return windows.current_period(db)

    def switch(self_work: Any, on: bool) -> None:
        with home.store.connect() as db:
            settings = stored_settings(db, self_work.store)
            settings["enabled"] = on
            self_work.store.set_setting(db, "self_work", settings)

    ham = home.self_work_for(two_rems["ham"])
    switch(home.self_work, True)
    home.self_work.tick()
    rems_period = period(home.self_work)
    assert rems_period is not None
    # Rem's self-work task, started in its period and still running all along.
    with home.store.connect() as db:
        home.store.put(
            db,
            "runs",
            {
                "id": "night-run",
                "task_id": "night-task",
                "occurrence": "night-occ",
                "thread_id": "night-thread",
                "epoch": 0,
                "state": "executing",
                "created_at": datetime.now(UTC).isoformat(),
                "recipe": {"title": "Agents decide only on finished bars"},
                "self_work": {"origin": "self_work", "kind": "ticket"},
            },
        )

    # Hamtaro's self-work is off; both Rems tick all night.
    for _ in range(5):
        home.self_work.tick()
        ham.tick()
    # Hamtaro's own period: on for a while, then off. Rem's task isn't Hamtaro's work.
    switch(ham, True)
    for _ in range(3):
        ham.tick()
        home.self_work.tick()
    switch(ham, False)
    for _ in range(3):
        ham.tick()
        home.self_work.tick()
    assert reports() == []
    assert period(home.self_work) == rems_period

    # Rem's period ends: its one report, with its task still running.
    switch(home.self_work, False)
    for _ in range(5):
        home.self_work.tick()
        ham.tick()
    (report,) = reports()
    assert report["id"] == f"self-work-period-{rems_period['id']}"
    assert "rem_id" not in report
    data = report["self_work_report"]
    assert data["counts"]["started"] == data["counts"]["running"] == 1
    assert [item["run_id"] for item in data["items"]] == ["night-run"]

    # On again with that task still running, and off: nothing new started, so no report.
    switch(home.self_work, True)
    for _ in range(3):
        home.self_work.tick()
        ham.tick()
    assert period(home.self_work) is not None
    switch(home.self_work, False)
    for _ in range(3):
        home.self_work.tick()
        ham.tick()
    assert len(reports()) == 1
    assert period(home.self_work) is None


def test_an_at_name_goes_straight_to_that_rem_with_no_turn_or_model_call_by_rem(
    home: RemHome,  # noqa: F811
    two_rems: dict[str, Any],
) -> None:
    """ "@Hamtaro …" is handed to Hamtaro as it is read: the default Rem never replies to
    it, never makes a routing call and never asks its model anything."""
    home.submit_message({"request_id": "m5", "body": "@Hamtaro how's the audit?"})
    home.read_now()

    conversation = home.store.conversation()["conversation"]
    assert conversation["turn_state"] == "idle" and not conversation.get("pending")
    assert conversation["lanes"][two_rems["ham"]]["pending"] == "m5"
    sent = user_message(home, "m5")
    assert sent["routed_to"] == [two_rems["ham"]] and sent["read_at"]
    assert two_rems["prompts"] == []

    answer_all(home)
    assert [who for who, _ in two_rems["prompts"]] == ["Hamtaro"]
    assert [m["body"] for m in replies(home)] == ["Hamtaro here."]


def test_an_at_name_goes_straight_to_that_rem_while_rem_is_replying(
    home: RemHome,  # noqa: F811
    two_rems: dict[str, Any],
) -> None:
    home.submit_message({"request_id": "r1", "body": "What's on my calendar today?"})
    home.read_now()
    assert home.store.conversation()["conversation"]["turn_state"] == "replying"
    home.submit_message({"request_id": "h1", "body": "@Hamtaro any findings?"})
    home.submit_message({"request_id": "r2", "body": "And tomorrow?"})
    home.read_now()

    snapshot = home.store.conversation()
    assert snapshot["conversation"]["pending"] == "r1"
    assert snapshot["conversation"]["lanes"][two_rems["ham"]]["pending"] == "h1"
    # The message for the default Rem gets a reply of its own beside the first.
    assert snapshot["waiting"] == []
    assert [r["pending"] for r in snapshot["conversation"]["other_replies"]] == ["r2"]


def test_the_tick_hands_an_at_name_to_its_rem_while_rems_reply_thread_runs(
    home: RemHome,  # noqa: F811
    two_rems: dict[str, Any],
) -> None:
    """While the default Rem's reply is still being written, "@Hamtaro …" goes to Hamtaro
    on the usual tick once the user is quiet, without Read now and without waiting for
    that reply. The quiet wait still holds it until then, and Rem's own message then gets
    a reply of its own beside the first (rem_reply_slots)."""
    import threading

    answered = threading.Event()
    release = threading.Event()
    plain = home.generate

    def generate(prompt: Any, config: Any, *rest: Any, **options: Any) -> Any:
        text = prompt if isinstance(prompt, str) else json.dumps(prompt)
        if "You are Hamtaro" in text:
            answered.set()
        elif not text.startswith(rems.ROUTE_RULES):
            release.wait(20)  # Rem's own reply, held while the test runs.
        return plain(prompt, config, *rest)

    home.generate = generate  # type: ignore[method-assign]
    try:
        home.submit_message({"request_id": "r1", "body": "What's on my calendar today?"})
        home.tick()
        assert home.conversation_worker is not None and home.conversation_worker.is_alive()

        home.quiet_seconds = 60
        home.submit_message({"request_id": "h1", "body": "@Hamtaro any findings?"})
        home.submit_message({"request_id": "r2", "body": "And tomorrow?"})
        home.tick()
        # The user may still be writing: nothing is read yet.
        assert [m["id"] for m in home.store.conversation()["waiting"]] == ["h1", "r2"]

        home.quiet_seconds = 0  # The quiet wait has passed.
        home.tick()
        snapshot = home.store.conversation()
        assert snapshot["conversation"]["pending"] == "r1"
        assert snapshot["conversation"]["turn_state"] == "replying"
        assert snapshot["conversation"]["lanes"][two_rems["ham"]]["pending"] == "h1"
        assert snapshot["waiting"] == []
        assert [r["pending"] for r in snapshot["conversation"]["other_replies"]] == ["r2"]
        assert answered.wait(20), "Hamtaro answered while Rem was still replying"
    finally:
        release.set()
        if home.conversation_worker:
            home.conversation_worker.join(timeout=20)
        for thread in [*home.lane_workers.threads.values(), *home.reply_workers.threads.values()]:
            thread.join(timeout=20)


def test_a_message_for_rem_and_another_rem_is_handed_once(
    home: RemHome,  # noqa: F811
    two_rems: dict[str, Any],
) -> None:
    home.submit_message({"request_id": "m6", "body": "@Hamtaro @Rem status please"})
    answer_all(home)

    assert user_message(home, "m6")["routed_to"] == [two_rems["ham"], "rem"]
    assert sorted(who for who, _ in two_rems["prompts"]) == ["Hamtaro", "Rem"]
    assert sorted(m["body"] for m in replies(home)) == ["Hamtaro here.", "Rem here."]


def test_send_to_hands_your_message_to_the_rem_you_choose(
    home: RemHome,  # noqa: F811
    two_rems: dict[str, Any],
) -> None:
    from gofer.ui import rem_reply_slots as reply_slots
    from gofer.ui.rem_home_models import RemConflict

    ham = two_rems["ham"]
    pax = home.change_rems("add", {"name": "Pax"})["added"]["id"]
    for identity in ("m7", "m8"):
        home.submit_message({"request_id": identity, "body": "Fix the login in auto-day-trading"})
        answer_all(home)
        assert user_message(home, identity)["routed_to"] == [ham]
    assert [m["body"] for m in replies(home)] == ["Hamtaro here.", "Hamtaro here."]

    # Sent to the default Rem while it is free: it starts answering it at once.
    sent = home.send_to("m7", {"rem_id": "rem"})
    assert sent["message"]["routed_to"] == ["rem"] and sent["message"]["sent_by_you"] is True
    stored = user_message(home, "m7")
    assert stored["routed_to"] == ["rem"] and stored["sent_by_you"] is True
    assert "auto_routed" not in stored and "route_guess" not in stored
    conversation = home.store.conversation()["conversation"]
    assert conversation["turn_state"] == "replying" and conversation["pending"] == "m7"
    home._reply()
    assert [m["body"] for m in replies(home)][-1] == "Rem here."
    # A Rem that has it, or already answered it, isn't offered it again.
    with pytest.raises(RemConflict, match="Rem already has this message"):
        home.send_to("m7", {"rem_id": "rem"})
    with pytest.raises(RemConflict, match="Hamtaro has already answered this message"):
        home.send_to("m7", {"rem_id": ham})

    # Sent to Rem while it waits to read: a reply of its own beside the others.
    home.quiet_seconds = 60
    home.submit_message({"request_id": "w1", "body": "One more thing"})
    assert home.store.conversation()["conversation"]["turn_state"] == "waiting"
    home.send_to("m8", {"rem_id": "rem"})
    with home.store.read() as db:
        assert reply_slots.holding(db, "m8") is not None
    with pytest.raises(RemConflict, match="hasn't read this message yet"):
        home.send_to("w1", {"rem_id": pax})

    # Sent to an added Rem: its lane answers it.
    home.send_to("m7", {"rem_id": pax})
    assert user_message(home, "m7")["routed_to"] == [pax]
    with home.store.read() as db:
        lane = home.store.setting(db, rem_routing.lane_key(pax))
    assert lane["turn_state"] == "replying" and lane["pending"] == "m7"

    with pytest.raises(ValueError, match="isn't in your Rems list"):
        home.send_to("m7", {"rem_id": "gone-1"})
    with pytest.raises(ValueError, match="Only a message you wrote"):
        home.send_to(replies(home)[0]["id"], {"rem_id": pax})
    with pytest.raises(KeyError):
        home.send_to("missing", {"rem_id": pax})
    with pytest.raises(ValueError, match="Unknown fields"):
        home.send_to("m7", {"rem_id": pax, "force": True})


def test_the_waiting_line_names_the_rems_the_unread_messages_go_to(
    home: RemHome,  # noqa: F811
    two_rems: dict[str, Any],
) -> None:
    home.quiet_seconds = 60

    def line() -> tuple[str, list[str]]:
        conversation = home.store.conversation()["conversation"]
        return conversation["turn_label"], conversation.get("waiting_for") or []

    home.submit_message({"request_id": "w1", "body": "@Hamtaro how's the audit?"})
    assert line() == ("Hamtaro is waiting for more messages", [two_rems["ham"]])
    home.note_typing()
    assert line() == ("Hamtaro is waiting for you to finish typing", [two_rems["ham"]])
    home.tick()
    assert line()[0] == "Hamtaro is waiting for you to finish typing"

    home.submit_message({"request_id": "w2", "body": "@Hamtaro @Rem one more thing"})
    home.typed_at = 0.0
    home.tick()
    assert line() == ("Rem and Hamtaro are waiting for more messages", ["rem", two_rems["ham"]])

    home.read_now()
    conversation = home.store.conversation()["conversation"]
    assert "waiting_for" not in conversation
    answer_all(home)

    # With no name the default Rem is the one waiting.
    home.submit_message({"request_id": "w3", "body": "What's due today?"})
    assert line() == ("Rem is waiting for more messages", ["rem"])


def test_the_waiting_line_names_nobody_with_only_the_default_rem(home: RemHome) -> None:  # noqa: F811
    home.quiet_seconds = 60
    home.submit_message({"request_id": "only", "body": "@Rem hello"})
    conversation = home.store.conversation()["conversation"]
    assert conversation["turn_label"] == "Waiting for more messages"
    assert "waiting_for" not in conversation


def test_an_added_rems_self_work_note_is_its_own_from_any_thread(
    home: RemHome,  # noqa: F811
    two_rems: dict[str, Any],
) -> None:
    """Hamtaro's self-work posted "Set my own self-work objectives" from a thread not acting
    as Hamtaro, and the chat showed it under Rem's name and picture."""
    own = home.self_work_for(two_rems["ham"])
    with home.store.connect() as db:
        posted = own.store.message(db, "Set my own self-work objectives.", identity="obj-1")
        card = own.store.message(db, "Started", identity="card-1", work={"rem_id": "rem"})
    assert posted["rem_id"] == two_rems["ham"]
    assert "rem_id" not in card
    shown = next(m for m in home.store.conversation()["messages"] if m["id"] == "obj-1")
    assert shown["rem_id"] == two_rems["ham"]
