"""Rem's task commands (gofer.ui.rem_home_tasks) and the store checks they share."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from gofer.ui.rem_home import RemHome
from gofer.ui.rem_home_models import RemConflict
from tests.unit.test_rem_home import home as home
from tests.unit.test_rem_home import recipe

BUSY = "This task already has an active or uncertain run"


def test_a_follow_up_and_a_review_retry_refuse_a_busy_task_through_one_store_check(
    home: RemHome, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task = home.create_task({"request_id": "create", **recipe(tmp_path)})["task"]
    run = task["active_run"]
    home._finish(run["id"], "blocked", "Needs an answer", 0)
    with home.store.connect() as db:
        config = home.store.setting(db, "config")
        # Another run of the same task, in a thread of its own, is still going.
        home.store.add_run(db, task, "manual:newer", config, thread_id="newer-thread")
    checked: list[str] = []
    refuse = home.store.refuse_busy_task

    def counted(db: Any, item: dict[str, Any]) -> None:
        checked.append(item["id"])
        refuse(db, item)

    monkeypatch.setattr(home.store, "refuse_busy_task", counted)

    with pytest.raises(RemConflict, match=f"^{BUSY}$"):
        home.instruct(run["thread_id"], {"request_id": "resume", "body": "Continue"})
    with home.store.connect() as db:
        blocked = home.store.get(db, "runs", run["id"])
        with pytest.raises(RemConflict, match=f"^{BUSY}$"):
            home.store.queue_review(db, blocked, config)

    assert checked == [run["id"], run["id"]]
    with home.store.read() as db:
        assert home.store.get(db, "runs", run["id"])["state"] == "blocked"
