"""The user's stop condition: when to judge it, the judgment off the loop, and what it does.

Self-work judges the condition after a self-work task ends (one call for any number ending
together), for a new condition, and on an idle tick when the records it reads changed. A named
ticket still open answers "not met" in code; anything else asks Rem's tool-free model on its
own thread (``work._judge``), run as the self-work's Rem. A judgment that the condition is met,
with evidence from the records, ends the period.

``windows.build_report`` and ``windows.default_zone`` are looked up on the module each call,
so tests can replace them.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from datetime import datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING, Any

from gofer.ui import rem_self_work_answers as answers
from gofer.ui import rem_self_work_periods as periods
from gofer.ui import rem_self_work_stop as stops
from gofer.ui import rem_self_work_windows as windows
from gofer.ui.rem_kanban import read_tickets, stored_settings

if TYPE_CHECKING:
    from gofer.ui.rem_self_work import SelfWork

log = logging.getLogger(__name__)


def judge_stop(work: SelfWork, clock: datetime, config: dict[str, Any]) -> bool:
    """Start judging the stop condition when it is due; whether a judgment is running.

    Due after a self-work task ends (one call for any number ending together), for a
    new condition, and on an idle tick when the records it reads changed (read at most
    once a minute, judged at most every ``stops.IDLE_EVERY``).
    """
    # Imported here: rem_self_work imports this module.
    from gofer.ui.rem_self_work import WORKING

    if work.judging():
        return True
    if work._planner_stop.is_set() or not work.home.has_context:
        return False
    probe = work._stop_probe_at is None or clock - work._stop_probe_at >= timedelta(seconds=60)
    with work.store.read() as db:
        record = stops.read(db)
        if not stops.active(record) or not record.get("condition"):
            return False
        # Runs whose ticket or research pass the board hasn't moved along yet.
        unsettled = frozenset(
            str(t["claim"].get("run_id"))
            for t in read_tickets(db, *WORKING)
            if t.get("claim") and t["claim"].get("run_id")
        ) | frozenset(
            str(p.get("run_id"))
            for p in work.store.setting(db, "self_work_state").get("passes") or []
        )
        why = stops.due(record, db, clock, idle=probe, unsettled=unsettled)
        if probe:
            work._stop_probe_at = clock
        if why is None:
            return False
        if why[0] == "pending":
            # A task just ended; the next pass moves its ticket, then the check runs.
            return True
        found = stops.records(db, record, clock)
    kind, runs = why
    decided = stops.open_named_tickets(str(record["condition"]), found)
    if decided is not None:
        # A named ticket is still open: not met, without asking the model.
        try:
            work._finish_judge(int(record["revision"]), found, runs, decided)
        except sqlite3.Error:
            log.warning("Rem self-work couldn't save its stop check", exc_info=True)
        return False
    with work.store.connect() as db:
        current = stops.read(db)
        if current["revision"] != record["revision"] or not stops.active(current):
            return False
        current["attempt"] = {
            "state": "running",
            "at": clock.isoformat(),
            "kind": kind,
            "runs": runs[:20],
        }
        stops.write(db, current)
    work._judge = threading.Thread(
        target=work.as_own(partial(run_judge, work)),
        args=(int(record["revision"]), str(record["condition"]), found, runs, config),
        name="rem-self-work-stop-check",
        daemon=True,
    )
    work._judge.start()
    return True


def run_judge(
    work: SelfWork,
    revision: int,
    condition: str,
    found: dict[str, Any],
    runs: list[str],
    config: dict[str, Any],
) -> None:
    # An outage or an unusable answer is "not met": self-work goes on, and it is retried.
    result = work._checked_answer(
        stops.prompt(condition, found),
        config,
        system=stops.JUDGE_RULES,
        call="self_work_stop",
        read=answers.judgment,
        what="check its stop condition",
    )
    if work._planner_stop.is_set():
        return
    try:
        work._finish_judge(revision, found, runs, result)
    except sqlite3.Error:
        log.warning("Rem self-work couldn't save its stop check", exc_info=True)


def finish_judge(
    work: SelfWork,
    revision: int,
    found: dict[str, Any],
    runs: list[str],
    result: stops.Judgment | None,
) -> None:
    """Store the judgment, and stop self-work when the condition is clearly met."""
    clock = work.clock()
    # Met, it ends the period: the report is read before the write takes the lock.
    met_now = bool(result and result.met and result.evidence.split())
    built = periods.report_ahead(work, clock, ending=met_now)
    with work.store.connect() as db:
        record = stops.read(db)
        if int(record["revision"]) != revision or not stops.active(record):
            # The user changed or cleared it meanwhile, or self-work already stopped.
            return
        if result is None:
            record["attempt"] = {"state": "failed", "at": clock.isoformat()}
            stops.write(db, record)
            return
        evidence = " ".join(result.evidence.split())[: stops.MAX_EVIDENCE]
        # Conservative: "met" without evidence from the records isn't taken as met.
        met = bool(result.met and evidence)
        record["judgment"] = {
            "met": met,
            "evidence": evidence,
            "at": clock.isoformat(),
            "fingerprint": stops.fingerprint(found),
        }
        record["judged_runs"] = [*(record.get("judged_runs") or []), *runs]
        record.pop("attempt", None)
        stops.write(db, record)
        settings = stored_settings(db, work.store)
        if met and windows.effective(settings["enabled"], windows.read(db), clock, db):
            if periods.stop_now(work, db, clock, stops.ENDED_BY_CONDITION, evidence):
                work._sync_period(db, clock, stops.ENDED_BY_CONDITION, built=built)
