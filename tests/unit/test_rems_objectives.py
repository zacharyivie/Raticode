"""Each Rem has its own self-work objectives, global and per project, as Rem does.

One Rem's objectives never show in another's chat, never steer another's self-work and are
changed only by naming that Rem (rem_id) on the routes Settings, the side pane and the phone use.
"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

from gofer.ui import rem_objective_fit as objective_fit
from gofer.ui import rems
from gofer.ui.rem_home import RemHome
from tests.unit.test_rem_home import home  # noqa: F401
from tests.unit.test_rem_kanban import BASE, api_server, at, tick, wait_for
from tests.unit.test_rem_kanban import board as board
from tests.unit.test_rems_chat import answer_all, two_rems  # noqa: F401
from tests.unit.test_self_work_fill import worker_titles

assert api_server  # a fixture, imported for the HTTP test below

REMS_GOAL = "Improve Raticode UI responsiveness"
HAMS_GOAL = "Harden the trading engine's safety checks"


def objectives_shown(prompt: str) -> list[str]:
    """The objective texts a chat decision prompt gives the replying Rem."""
    start = prompt.index('"self_work"')
    block = prompt[start:]
    return [text for text in (REMS_GOAL, HAMS_GOAL) if text in block]


def test_an_added_rems_reply_reads_its_own_objectives_never_rems(
    home: RemHome,  # noqa: F811
    two_rems: dict[str, Any],  # noqa: F811
) -> None:
    """Hamtaro's chat changes its own list, so its reply must be shown its own list too.

    Before, every Rem's reply read the default Rem's self-work: Hamtaro was told Rem's
    objectives and ids, while what it decided was applied to its own list.
    """
    ham = two_rems["ham"]
    home.self_work.change_objectives({"action": "add", "text": REMS_GOAL})
    home.self_work_for(ham).change_objectives({"action": "add", "text": HAMS_GOAL})

    home.submit_message({"request_id": "o1", "body": "@Hamtaro what are you focused on?"})
    answer_all(home)
    who, prompt = two_rems["prompts"][-1]
    assert who == "Hamtaro"
    assert objectives_shown(prompt) == [HAMS_GOAL]

    home.submit_message({"request_id": "o2", "body": "Rem, what are you focused on?"})
    answer_all(home)
    who, prompt = two_rems["prompts"][-1]
    assert who == "Rem"
    assert objectives_shown(prompt) == [REMS_GOAL]


def test_an_added_rems_chat_changes_only_its_own_objectives(
    home: RemHome,  # noqa: F811
    two_rems: dict[str, Any],  # noqa: F811
) -> None:
    """ "Hamtaro, focus on …" sets Hamtaro's objectives, in its project, and leaves Rem's."""
    ham = two_rems["ham"]
    home.self_work.change_objectives({"action": "add", "text": REMS_GOAL})
    usual = home.generate

    def generate(prompt: str, config: dict[str, Any], *rest: Any) -> dict[str, Any]:
        answer = usual(prompt, config, *rest)
        if "You are Hamtaro" in str(prompt):
            answer["objectives"] = {
                "action": "add",
                "project": "auto-day-trading",
                "items": [{"text": HAMS_GOAL}],
            }
        return answer

    home.generate = generate  # type: ignore[method-assign]
    home.submit_message({"request_id": "o3", "body": "@Hamtaro focus on safety checks"})
    answer_all(home)

    own = home.self_work_for(ham).objectives()
    assert own["items"] == []
    (scope,) = own["projects"].values()
    assert [item["text"] for item in scope["items"]] == [HAMS_GOAL]
    assert list(own["projects"]) == [str(two_rems["project"])]
    assert [item["text"] for item in home.self_work.objectives()["items"]] == [REMS_GOAL]
    assert home.self_work.objectives()["projects"] == {}


def judge_by_title(home: RemHome, serves: dict[str, str]) -> list[tuple[str, dict[str, Any]]]:  # noqa: F811
    """Every Rem's ticket check: a ticket serves the objective its title maps to, by text,
    when that objective is among the ones the check was shown. Returns (Rem, records)."""
    shown: list[tuple[str, dict[str, Any]]] = []
    usual = home.generate

    def generate(prompt: str, config: Any, cancel: Any, *rest: Any) -> dict[str, Any]:
        if not prompt.startswith(objective_fit.CHECK_PREFIX):
            return usual(prompt, config, cancel, *rest)
        records = json.loads(prompt.split("Records:\n", 1)[1])
        shown.append((rems.current(), records))
        ids = {o["text"]: o["id"] for o in records["objectives"]}
        return {
            "tickets": [
                {
                    "ticket_id": t["ticket_id"],
                    "objective": ids.get(serves.get(t["title"], ""), ""),
                    "reason": "Fits." if ids.get(serves.get(t["title"], "")) else "Unrelated.",
                }
                for t in records["tickets"]
            ],
            "scopes": [],
        }

    home.generate = generate  # type: ignore[method-assign]
    return shown


def test_each_rems_objectives_steer_only_its_own_self_work(board, tmp_path: Path) -> None:  # noqa: F811
    """Rem's objective never pulls Hamtaro's tickets, and Hamtaro's never pulls Rem's.

    Hamtaro's "Render the trading chart lazily" would serve Rem's objective, but Hamtaro's
    self-work judges it only against Hamtaro's own, so it stays in To do; its safety ticket
    starts. Rem's check is never shown Hamtaro's objective or tickets.
    """
    home, fake, project = board  # noqa: F811
    trading = tmp_path / "auto-day-trading"
    trading.mkdir()
    home.configure(
        {
            "projects": [
                {"root": str(project), "name": "project"},
                {"root": str(trading), "name": "auto-day-trading"},
            ]
        }
    )
    ham = home.change_rems(
        "add", {"name": "Hamtaro", "projects": [str(trading)], "enabled": True, "max_threads": 2}
    )["added"]["id"]
    own = home.self_work_for(ham)
    own.started_at = BASE
    own.clock = lambda: BASE + timedelta(minutes=15)

    home.self_work.change_objectives({"action": "add", "text": REMS_GOAL})
    own.change_objectives({"action": "add", "text": HAMS_GOAL, "project": str(trading)})
    shown = judge_by_title(
        home,
        {
            "Render the side pane lazily": REMS_GOAL,
            "Render the trading chart lazily": REMS_GOAL,
            "Add order-size limits": HAMS_GOAL,
        },
    )
    home.kanban.create(
        "user", {"title": "Render the side pane lazily", "project_dir": str(project)}, "r1"
    )
    with rems.acting_as(ham):
        for title in ("Render the trading chart lazily", "Add order-size limits"):
            home.kanban.create("rem", {"title": title, "project_dir": str(trading)}, title)

    at(home, 15)

    def started() -> bool:
        for self_work in (home.self_work, own):
            checker = self_work._checker
            if checker is not None and checker.is_alive():
                checker.join(timeout=5)
        tick(home)
        titles = worker_titles(fake)
        return "Render the side pane lazily" in titles and "Add order-size limits" in titles

    wait_for(started, 30)
    assert "Render the trading chart lazily" not in worker_titles(fake)
    by_title = {t["title"]: t for t in home.kanban.board()["tickets"]}
    left = by_title["Render the trading chart lazily"]
    assert left["status"] == "todo" and left["objective"] is None
    assert left["objective_left"]
    assert by_title["Add order-size limits"]["objective"]["text"] == HAMS_GOAL
    assert by_title["Render the side pane lazily"]["objective"]["text"] == REMS_GOAL
    # Each Rem's check saw only its own objectives and its own tickets.
    for who, records in shown:
        texts = {o["text"] for o in records["objectives"]}
        titles = {t["title"] for t in records["tickets"]}
        if who == ham:
            assert texts == {HAMS_GOAL}
            assert "Render the side pane lazily" not in titles
        else:
            assert who == rems.DEFAULT_ID and texts == {REMS_GOAL}
            assert titles == {"Render the side pane lazily"}
    assert {who for who, _ in shown} == {rems.DEFAULT_ID, ham}


def test_settings_read_and_change_an_added_rems_own_projects_and_objectives(api_server) -> None:
    """The routes Settings › Rem › Rems and the side pane use, with rem_id: that Rem's own
    projects, levels of effort and objectives, and nothing of Rem's changes."""
    request, service = api_server
    # Inside the data folder, which the desktop's approved roots cover in this test.
    first, second = service.data_dir / "alpha", service.data_dir / "beta"
    first.mkdir()
    second.mkdir()
    service.configure({"projects": [{"root": str(first)}, {"root": str(second)}]})
    ham = service.change_rems("add", {"name": "Hamtaro", "projects": [str(first), str(second)]})[
        "added"
    ]["id"]

    view = request("GET", f"/api/rem/kanban?only=self_work&rem_id={ham}").json()["self_work"]
    assert [row["root"] for row in view["projects"]] == [str(first), str(second)]
    assert (
        "tickets"
        not in request("GET", f"/api/rem/kanban?only=self_work&rem_id={ham}").json()["board"]
    )
    # Rem has no projects of its own here.
    assert request("GET", "/api/rem/kanban?only=self_work").json()["self_work"]["projects"] == []

    added = request(
        "POST",
        "/api/rem/objectives",
        body={"action": "add", "text": HAMS_GOAL, "project": "beta", "rem_id": ham},
    )
    assert added.status == 200, added.json()
    view = request("GET", f"/api/rem/kanban?only=self_work&rem_id={ham}").json()["self_work"]
    assert [i["text"] for i in view["objectives"]["projects"][str(second)]["items"]] == [HAMS_GOAL]
    assert request("GET", "/api/rem/objectives").json()["projects"] == {}

    changed = request(
        "PUT",
        f"/api/rem/kanban/settings?only=self_work&rem_id={ham}",
        body={
            "rem_id": ham,
            "project_effort": {str(first): 70},
            "expected_revision": view["settings"]["revision"],
        },
    )
    assert changed.status == 200, changed.json()
    shares = changed.json()["self_work"]["settings"]["project_effort"]
    assert shares == {str(first): 70, str(second): 30}
    assert (
        request("GET", "/api/rem/kanban?only=self_work").json()["self_work"]["settings"][
            "project_effort"
        ]
        == {}
    )
    # A removed Rem's settings can't be read or changed.
    assert request("GET", "/api/rem/kanban?only=self_work&rem_id=gone-0000").status == 400


def test_a_rems_settings_pane_changes_only_that_rems_self_work_limits_and_stop(api_server) -> None:
    """The settings pane beside Rem's chat sends each change for the Rem picked, with its id in
    the query: its thread limit, token limit and when to stop are its own, never Rem's."""
    request, service = api_server
    ham = service.change_rems("add", {"name": "Hamtaro"})["added"]["id"]
    query = f"?only=self_work&rem_id={ham}"
    view = request("GET", f"/api/rem/kanban{query}").json()["self_work"]
    before = request("GET", "/api/rem/kanban?only=self_work").json()["self_work"]["settings"]

    changed = request(
        "PUT",
        f"/api/rem/kanban/settings{query}",
        body={
            "enabled": True,
            "max_threads": 3,
            "session_token_limit": 5000,
            "expected_revision": view["settings"]["revision"],
        },
    )
    assert changed.status == 200, changed.json()
    own = changed.json()["self_work"]["settings"]
    assert (own["enabled"], own["max_threads"], own["session_token_limit"]) == (True, 3, 5000)

    stop = request("POST", f"/api/rem/kanban/stop{query}", body={"condition": "REM-1 is done"})
    assert stop.status == 200, stop.json()
    assert stop.json()["self_work"]["stop"]["condition"] == "REM-1 is done"
    assert (
        request("GET", f"/api/rem/kanban{query}").json()["self_work"]["stop"]["condition"]
        == "REM-1 is done"
    )

    # Rem's own self-work is as it was.
    rems_view = request("GET", "/api/rem/kanban?only=self_work").json()["self_work"]
    after = rems_view["settings"]
    assert (after["max_threads"], after.get("session_token_limit")) == (
        before["max_threads"],
        before.get("session_token_limit"),
    )
    assert rems_view["stop"].get("condition") != "REM-1 is done"

    # A removed Rem's window or stop can't be changed.
    gone = "?only=self_work&rem_id=gone-0000"
    window = request(
        "POST", f"/api/rem/kanban/window{gone}", body={"action": "cancel", "window_id": "w"}
    )
    assert window.status == 400
    assert request("POST", f"/api/rem/kanban/stop{gone}", body={"clear": "both"}).status == 400
