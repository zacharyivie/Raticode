"""Time one board field change (a priority edit) as the desktop's ticket route answers it.

``whole board`` is the answer every change got before: the whole board and self-work view,
versioned and encoded. ``one ticket`` is the answer the board's own changes ask for with
``?only=ticket``: that ticket's view, encoded. Each sample times the write (the same for
both, mostly SQLite's commit) and building the answer apart.

Usage, from the repository root:

    PYTHONPATH=src .venv/bin/python benchmarks/kanban_ticket_change.py [COPY_OF_A_DATA_FOLDER]

With a folder (a copy of Rem's ``rem-home.sqlite3`` and ``usage.sqlite3``, never the live
one: the probe edits a ticket) it times that store. Without one it builds boards of 100, 1,000
and 3,000 tickets in a throwaway folder, to show which answer grows with the board.
"""

from __future__ import annotations

import json
import statistics
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from gofer.ui.chat_jobs import ChatJobs
from gofer.ui.chat_steering import ChatSteering
from gofer.ui.rem_home import RemHome
from gofer.ui.rem_kanban import new_ticket, put_ticket
from gofer.ui.server import rem_poll_result

ROUNDS = 7


def open_home(data: Path) -> RemHome:
    return RemHome(
        data,
        source=None,
        jobs=ChatJobs(data),
        steering=ChatSteering(data),
        authorize=lambda config, root: None,
        start=False,
        quiet_seconds=0,
    )


def fill(home: RemHome, count: int) -> None:
    for start in range(0, count, 200):
        with home.store.connect() as db:
            for number in range(start, min(count, start + 200)):
                put_ticket(
                    db,
                    new_ticket(
                        db,
                        title=f"Ticket {number}",
                        description="Some words about the work. " * 20,
                        status=("backlog", "todo", "done")[number % 3],
                    ),
                )
    # A store the app has run on has its writes folded into the file, not a long WAL.
    with home.store.read() as db:
        db.commit()
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def measure(home: RemHome) -> dict[str, Any]:
    board = home.kanban.board()
    target = next(t for t in board["tickets"] if t["status"] in {"backlog", "todo"})
    revision = target["revision"]

    def change() -> None:
        nonlocal revision
        priority = "high" if revision % 2 else "low"
        payload = {
            "action": "edit",
            "ticket_id": target["ticket_id"],
            "scope": "rem",
            "expected_revision": revision,
            "priority": priority,
        }
        home.kanban.act("user", payload, f"bench-{revision}")
        revision += 1

    def whole_board() -> bytes:
        view = {"board": home.kanban.board(), "self_work": home.self_work.view()}
        return json.dumps(rem_poll_result(view, "")).encode()

    def one_ticket() -> bytes:
        return json.dumps({"ticket": home.kanban.ticket(target["ticket_id"])}).encode()

    def timed(answer: Callable[[], bytes]) -> dict[str, Any]:
        # The write is the same either way; building the answer is what the query changes.
        writes, answers, size = [], [], 0
        for _ in range(ROUNDS):
            start = time.perf_counter()
            change()
            written = time.perf_counter()
            size = len(answer())
            writes.append(1000 * (written - start))
            answers.append(1000 * (time.perf_counter() - written))
        return {
            "write_ms": round(statistics.median(writes), 1),
            "answer_ms": round(statistics.median(answers), 1),
            "bytes": size,
        }

    return {
        "tickets": len(board["tickets"]) + board["earlier"],
        "whole board": timed(whole_board),
        "one ticket": timed(one_ticket),
    }


def main() -> None:
    if len(sys.argv) > 1:
        home = open_home(Path(sys.argv[1]))
        try:
            print(json.dumps(measure(home)))
        finally:
            home.close()
        return
    for count in (100, 1000, 3000):
        with tempfile.TemporaryDirectory(prefix="kanban-bench-") as folder:
            home = open_home(Path(folder))
            try:
                fill(home, count)
                print(json.dumps(measure(home)))
            finally:
                home.close()


if __name__ == "__main__":
    main()
