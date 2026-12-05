"""Each of Rem's projects' level of effort: its share of self-work's threads.

The user gives every project Rem works in on its own a percentage of the thread limit, such
as 70% Raticode and 30% agent-trading. With a limit of 10 that is 7 threads and 3: what counts
is threads held at once, never how many tasks a project finishes, so a project that runs
five short tickets one after another in one thread still holds one.

- Stored in self-work's settings as ``project_effort``: percent by project folder. A project
  taken off Rem's projects keeps its number, so it comes back when the project is chosen
  again; it just doesn't count meanwhile (``percents``).
- The enabled projects' percentages always total 100. One with no number yet gets an even
  share, and the rest scale around it; with no numbers at all the split is even.
- Changing some projects' numbers (``change``) keeps them and rescales the others to fill
  what is left, in the proportions they had.
- ``targets`` turns the percentages into threads: each project gets the whole threads its
  share covers, and the threads left over by rounding go to the projects closest to their
  next one, the largest share first between equally close ones.
- Self-work's threads are the thread limit less the user's own running work, which always
  goes first.
- ``Slots`` is what the scheduler checks before each start. A project below its target may
  start work when it is its turn: no other project that may still start is a whole thread
  behind it for its share. So when fewer threads are free than the projects want, say while
  the allowance's pace holds most starts back, each start goes to the project furthest
  below its share, whichever kind of work (ticket or research) that project has. One at its
  target may not start, until a pass finds threads still free because another project had
  nothing it could start: then the projects held back may borrow them (``lend``), by the
  same turns. The lender gets them back as the borrowed work finishes: a freed thread goes
  to a project below its target first. Nothing running is stopped to give threads back.
- Threads running now can't tell whose turn it is when starts are scarce: with one start at
  a time, every start is made with nothing running, so every project is level and the one
  whose work the scheduler offers first (To do before research) won each start. At 50/50
  on 29-30 Nov that gave Raticode nineteen starts in a row and then auto-day-trading the
  next twelve, each project's research filling its board with tickets. So when fewer starts are free
  than the projects need to reach their targets, the next start goes to the project
  furthest behind its share of the thread-minutes self-work held over the last ``WINDOW``
  (``behind``), then to the one whose last start is oldest, then in Rem's project order.
  The scheduler's ledger of turns (``record_turn``) says which project each run was for and
  whether it was borrowed: thread-minutes held on another project's turn, while that one
  had nothing to start, don't count toward whose turn it is, so the lender keeps its turn
  and the borrower isn't held back for it later. A turn counts at least
  ``TURN_FLOOR_MINUTES``, so a start made a moment ago already counts.
- ``balance`` is the record of how self-work actually split its effort over a period: each
  project's thread-minutes held, runs started and tokens used, from the run records and the
  usage ledger. Rem answers "has it been 50/50?" from it instead of starting research.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from gofer.ui.rem_home_models import ACTIVE
from gofer.utils.instants import stored_instant

SETTING = "project_effort"
PERCENT_MAX = 100
# Turns when starts are scarce: thread-minutes held over this rolling window decide them.
WINDOW = timedelta(hours=6)
# A turn counts at least this many thread-minutes, so one just started counts at once.
TURN_FLOOR_MINUTES = 10.0
# Where the scheduler keeps its ledger of turns, and how long and how many it keeps.
TURNS_SETTING = "self_work_turns"
TURNS_KEPT = timedelta(hours=24)
TURNS_MAX = 500
_EARLIEST = datetime.min.replace(tzinfo=UTC)
_LATEST = datetime.max.replace(tzinfo=UTC)


class EffortRefused(ValueError):
    """A level-of-effort change that can't be made."""


def _whole(shares: dict[str, float], total: int, order: list[str]) -> dict[str, int]:
    """Whole numbers that add up to ``total``, by largest remainder (``order`` breaks ties)."""
    floors = {root: int(value) for root, value in shares.items()}
    left = total - sum(floors.values())
    ranked = sorted(
        order, key=lambda root: (-(shares[root] - floors[root]), -shares[root], order.index(root))
    )
    for root in ranked[: max(0, left)]:
        floors[root] += 1
    return floors


def _stored(stored: Any) -> dict[str, int]:
    if not isinstance(stored, dict):
        return {}
    return {
        str(root): value
        for root, value in stored.items()
        if type(value) is int and 0 <= value <= PERCENT_MAX
    }


def percents(roots: list[str], stored: Any) -> dict[str, int]:
    """Each enabled project's level of effort in whole percent, totalling 100.

    ``roots`` are the enabled projects in their usual order; ``stored`` the saved numbers,
    which may name projects no longer enabled.
    """
    if not roots:
        return {}
    saved = _stored(stored)
    even = PERCENT_MAX / len(roots)
    # A project with no number yet gets an even share; the others fill the rest in the
    # proportions their numbers give.
    fresh = [root for root in roots if root not in saved]
    rest = PERCENT_MAX - even * len(fresh)
    known = {root: float(saved[root]) for root in roots if root in saved}
    weight = sum(known.values())
    if known and weight <= 0:
        known = dict.fromkeys(known, 1.0)
        weight = float(len(known))
    raw = {root: even if root in fresh else known[root] * rest / weight for root in roots}
    total = float(PERCENT_MAX)
    return _whole({r: v * PERCENT_MAX / total for r, v in raw.items()}, PERCENT_MAX, roots)


def change(roots: list[str], stored: Any, given: Any) -> dict[str, int]:
    """The saved numbers after the user sets ``given`` ({folder: percent}) for some projects.

    The given ones keep their numbers and the other enabled projects share what is left in
    the proportions they had (evenly when they had none). Projects not enabled keep theirs.
    """
    if not isinstance(given, dict) or not given:
        raise EffortRefused("Choose a level of effort for at least one project.")
    for root, value in given.items():
        if root not in roots:
            raise EffortRefused("That project isn't one of Rem's projects right now.")
        if type(value) is not int or not 0 <= value <= PERCENT_MAX:
            raise EffortRefused("Choose a whole percent from 0 to 100.")
    fixed = {str(root): int(value) for root, value in given.items()}
    others = [root for root in roots if root not in fixed]
    used = sum(fixed.values())
    if used > PERCENT_MAX or (not others and used != PERCENT_MAX):
        raise EffortRefused("The levels of effort must add up to 100%.")
    now = percents(roots, stored)
    left = PERCENT_MAX - used
    if others:
        weights = {root: float(now.get(root, 0)) for root in others}
        total = sum(weights.values())
        if total <= 0:
            weights = dict.fromkeys(others, 1.0)
            total = float(len(others))
        fixed.update(_whole({r: w * left / total for r, w in weights.items()}, left, others))
    return {**_stored(stored), **fixed}


def targets(shares: dict[str, int], threads: int) -> dict[str, int]:
    """Threads each project may hold at once out of ``threads``.

    Each gets the whole threads its share covers. The ones rounding leaves go to the projects
    closest to their next thread, and between equally close ones to the largest share: 70/30
    of 3 threads is 2 and 1, and an even split of 3 threads among 3 projects is 1 each. A
    project at 0% gets none of its own, only borrowed ones.
    """
    threads = max(0, int(threads))
    if not shares:
        return {}
    return _whole(
        {root: threads * share / PERCENT_MAX for root, share in shares.items()},
        threads,
        list(shares),
    )


class Slots:
    """The per-project room for new self-work starts during one pass of the scheduler.

    Within its target, a project starts only when no other project that may still start is
    further below its share (``_turn``). Allowance pace or a busy computer often leaves fewer
    starts than threads, and the scheduler offers To do and backlog tickets before research:
    without turns, a project with tickets took every start while one whose only work was
    research for its objectives got none.
    """

    def __init__(
        self,
        targets: dict[str, int],
        running: dict[str, int],
        shares: dict[str, int],
        history: dict[str, dict[str, Any]] | None = None,
        starts: int | None = None,
    ) -> None:
        self.targets = dict(targets)
        self.running = {root: int(running.get(root, 0)) for root in targets}
        # The levels of effort, in percent: they weigh whose turn it is.
        self.shares = {root: int(shares.get(root, 0)) for root in targets}
        # Thread-minutes each project held over the window (``held``): on its own turns,
        # and in all, borrowed ones too; and when its last turn started.
        history = history or {}
        self.own = {root: float((history.get(root) or {}).get("own", 0.0)) for root in targets}
        self.all = {root: float((history.get(root) or {}).get("all", 0.0)) for root in targets}
        self.last: dict[str, tuple[datetime, int]] = {
            root: ((history.get(root) or {}).get("last") or _EARLIEST, 0) for root in targets
        }
        self._started = 0
        # Starts this pass may still make; None when unknown, and turns then never apply.
        self.free = starts
        # Set once a pass left threads free: then any project may borrow them.
        self.lending = False
        # Projects that had work to start but were held back this pass.
        self.refused: set[str] = set()
        # Projects a pass never held back: they started all they had, so they take no turn
        # in the pass that lends out what they left free.
        self.idle: set[str] = set()

    def allows(self, project: str | None) -> bool:
        """Whether self-work may start work in ``project`` now; records a refusal."""
        if not project or project not in self.targets:
            return True
        if self._allowed(project, self.lending, self.idle):
            return True
        self.refused.add(project)
        return False

    def _allowed(self, project: str, lending: bool, idle: set[str]) -> bool:
        if not self._may_take(project, lending) or not self._turn(project, lending, idle):
            return False
        return not self._scarce(idle) or self._leader(lending, idle) == project

    def _may_take(self, project: str, lending: bool) -> bool:
        return lending or self.running[project] < self.targets[project]

    def _turn(self, project: str, lending: bool, idle: set[str]) -> bool:
        """Whether no other project that may still start is a whole thread behind ``project``
        for its share: even with one more thread, it would hold fewer per percent.

        So projects at a tie both may start, and one at 0% never holds another back.
        """
        held, share = self.running[project], self.shares[project]
        return not any(
            (self.running[other] + 1) * share <= held * self.shares[other]
            for other in self.targets
            if other != project and other not in idle and self._may_take(other, lending)
        )

    def _scarce(self, idle: set[str]) -> bool:
        """Whether fewer starts are free than the projects that may start need to reach
        their targets, so the starts have to take turns."""
        if self.free is None:
            return False
        need = sum(
            max(0, self.targets[root] - self.running[root])
            for root in self.targets
            if root not in idle
        )
        return self.free < need

    def _leader(self, lending: bool, idle: set[str]) -> str | None:
        """The project whose turn it is among those that may start: the furthest behind its
        share of the window's thread-minutes, then the one whose last turn is oldest, then
        in Rem's project order. Lending, borrowed thread-minutes count too, so projects
        borrowing take turns among themselves."""
        late = behind(self.shares, self.all if lending else self.own)
        order = list(self.targets)
        return min(
            (
                root
                for root in order
                if root not in idle
                and self._may_take(root, lending)
                and self._turn(root, lending, idle)
            ),
            key=lambda root: (-round(late[root], 6), self.last[root], order.index(root)),
            default=None,
        )

    def turn(self) -> str | None:
        """Whose turn the next start is, with one start free: what the status line names."""
        return self._leader(False, set())

    def behind(self) -> dict[str, float]:
        """Each project's thread-minutes behind its share on its own turns (ahead if < 0)."""
        return behind(self.shares, self.own)

    def borrowing(self, project: str | None) -> bool:
        """Whether a start in ``project`` now takes another project's turn or thread: it
        is allowed only because a pass is lending."""
        if not project or project not in self.targets or not self.lending:
            return False
        return not self._allowed(project, False, set())

    def take(self, project: str | None) -> None:
        """A start in ``project`` went ahead: it holds one more thread, and its turn counts."""
        if not project or project not in self.running:
            return
        borrowed = self.borrowing(project)
        self.running[project] += 1
        if self.free is not None:
            self.free -= 1
        self.all[project] += TURN_FLOOR_MINUTES
        if not borrowed:
            self.own[project] += TURN_FLOOR_MINUTES
        self._started += 1
        self.last[project] = (_LATEST, self._started)

    def lend(self) -> bool:
        """Let the next pass give free threads to any project held back; True when one was."""
        self.idle = set(self.targets) - self.refused
        self.lending = bool(self.refused)
        self.refused = set()
        return self.lending


def behind(shares: dict[str, int], minutes: dict[str, float]) -> dict[str, float]:
    """Thread-minutes each project is behind its share of all of ``minutes`` (< 0: ahead)."""
    total = sum(minutes.get(root, 0.0) for root in shares)
    return {
        root: share * total / PERCENT_MAX - minutes.get(root, 0.0) for root, share in shares.items()
    }


def record_turn(
    stored: Any, run_id: str, project: str, at: datetime, *, borrowed: bool
) -> dict[str, Any]:
    """The ledger of turns with one more: ``run_id`` started for ``project`` at ``at``.

    Turns older than TURNS_KEPT go, and at most TURNS_MAX are kept.
    """
    kept = [
        entry
        for entry in turns(stored)
        if (stored_instant(entry["at"]) or _EARLIEST) >= at - TURNS_KEPT
    ]
    kept.append(
        {"run": run_id, "project": project, "at": at.isoformat(), "borrowed": bool(borrowed)}
    )
    return {"turns": kept[-TURNS_MAX:]}


def turns(stored: Any) -> list[dict[str, Any]]:
    """The ledger's well-formed entries, oldest first."""
    listed = stored.get("turns") if isinstance(stored, dict) else None
    return [
        entry
        for entry in listed or []
        if isinstance(entry, dict)
        and isinstance(entry.get("run"), str)
        and isinstance(entry.get("project"), str)
        and isinstance(entry.get("at"), str)
    ]


def held(
    ledger: list[dict[str, Any]],
    runs: dict[str, dict[str, Any]],
    roots: list[str],
    since: datetime,
    until: datetime,
) -> dict[str, dict[str, Any]]:
    """Each project's turns over [since, until], from the ledger and its runs (by id).

    ``own`` is the thread-minutes held on its own turns, ``borrowed`` those held on turns it
    took while another project had nothing to start, ``all`` both, ``turns`` how many
    started in the window and ``last`` when the latest did. A turn started in the window
    counts at least TURN_FLOOR_MINUTES; one started before it counts only its overlap.
    """
    found: dict[str, dict[str, Any]] = {
        root: {"own": 0.0, "borrowed": 0.0, "all": 0.0, "turns": 0, "last": None} for root in roots
    }
    for entry in ledger:
        row = found.get(entry["project"])
        at = stored_instant(entry["at"])
        if row is None or at is None or at > until:
            continue
        run = runs.get(entry["run"])
        minutes = held_minutes(run, since, until) if run else 0.0
        if at >= since:
            minutes = max(minutes, TURN_FLOOR_MINUTES)
            row["turns"] += 1
            row["last"] = max(row["last"] or at, at)
        if not minutes:
            continue
        row["all"] += minutes
        row["borrowed" if entry.get("borrowed") else "own"] += minutes
    return found


def turn_line(
    names: dict[str, str],
    shares: dict[str, int],
    goal: dict[str, int],
    running: dict[str, int],
    history: dict[str, dict[str, Any]],
) -> str:
    """The status line's words for whose turn the next start is, or "" with one project or
    none below its target."""
    if len(shares) < 2:
        return ""
    slots = Slots(goal, running, shares, history)
    nxt = slots.turn()
    if nxt is None:
        return ""
    late = round(slots.behind()[nxt])
    name = names.get(nxt, nxt)
    if late < 1:
        return f"Next turn: {name}."
    hours = int(WINDOW.total_seconds() // 3600)
    return (
        f"Next turn: {name}, {late} thread-minutes behind its level of effort "
        f"over the last {hours} hours."
    )


def running_by_project(projects: Iterable[str | None], roots: list[str]) -> dict[str, int]:
    """How many threads each project's self-work holds, from the projects of its runs."""
    held = dict.fromkeys(roots, 0)
    for project in projects:
        if project in held:
            held[project] += 1
    return held


def rows(
    roots: list[str],
    shares: dict[str, int],
    goal: dict[str, int],
    held: dict[str, int],
    history: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """What clients show for each enabled project: its share and threads now versus target.

    With ``history`` (``held``'s turns), each row also has the thread-minutes it held on its
    own turns over the last WINDOW, how far behind its share that is (``behind_minutes``,
    below 0 when ahead) and whether the next start is its turn.
    """
    listed = [
        {
            "root": root,
            "name": Path(root).name or root,
            "effort_percent": shares.get(root, 0),
            "target_threads": goal.get(root, 0),
            "running_threads": held.get(root, 0),
        }
        for root in roots
    ]
    if history is None or len(roots) < 2:
        return listed
    slots = Slots(goal, held, shares, history)
    late, nxt = slots.behind(), slots.turn()
    for row in listed:
        root = str(row["root"])
        row["turn_minutes"] = round(slots.own.get(root, 0.0), 1)
        row["borrowed_minutes"] = round(float((history.get(root) or {}).get("borrowed", 0.0)), 1)
        row["behind_minutes"] = round(late.get(root, 0.0), 1)
        row["next_turn"] = root == nxt
    return listed


def line(listed: list[dict[str, Any]]) -> str:
    """The status line's words for threads by project, or "" with fewer than two projects."""
    if len(listed) < 2:
        return ""
    parts = [f"{row['name']} {row['running_threads']} of {row['target_threads']}" for row in listed]
    return "Threads by project: " + ", ".join(parts) + "."


def _overlap(start: datetime, end: datetime, since: datetime, until: datetime) -> float:
    """Seconds that [start, end] and [since, until] share."""
    return max(0.0, (min(end, until) - max(start, since)).total_seconds())


def held_minutes(run: dict[str, Any], since: datetime, until: datetime) -> float:
    """Minutes self-work's ``run`` held a thread between ``since`` and ``until``.

    From when it was created (queued work holds a thread too) to when it finished, paused
    or the user resumed it as their own, less the stretches it spent stopped before it
    started again (``gaps``, from rem_home_store.note_gap). A stand-in for a task running on
    another computer holds none here.
    """
    start = stored_instant(run.get("created_at"))
    if run.get("remote") or start is None:
        return 0.0
    state = run.get("state")
    if run.get("pausing"):
        end = stored_instant(run["pausing"].get("at"))
    elif state in ACTIVE:
        end = until
    elif state == "paused":
        end = stored_instant((run.get("paused") or {}).get("at"))
    else:
        end = stored_instant(run.get("finished_at"))
    end = end or start
    resumed = run.get("resumed") or {}
    if resumed.get("by") == "user" and (taken := stored_instant(resumed.get("at"))):
        # From then on it is the user's work, not self-work's.
        end = min(end, taken)
    held = _overlap(start, end, since, until)
    for gap in run.get("gaps") or []:
        low, high = stored_instant(gap.get("from")), stored_instant(gap.get("to"))
        if low and high:
            held -= _overlap(max(low, start), min(high, end), since, until)
    return max(0.0, held) / 60


def _percent(part: float, whole: float) -> int | None:
    return round(part * PERCENT_MAX / whole) if whole > 0 else None


def balance(
    runs: Iterable[dict[str, Any]],
    roots: list[str],
    shares: dict[str, int],
    usage: dict[str, dict[str, Any]],
    since: datetime,
    until: datetime,
    project_of: Callable[[dict[str, Any]], str | None],
) -> list[dict[str, Any]]:
    """How self-work split its effort between ``since`` and ``until``, one row per project.

    ``runs`` are self-work's own runs that may overlap the span; ``usage`` is the usage
    ledger's total per run for calls recorded in the span (usage_ledger.run_usage). Each
    row has the project's level of effort, the thread-minutes its runs held, the runs it
    started and the tokens they used, with each figure's share of all projects' in percent.
    ``calls_without_tokens`` counts calls whose provider reported no or partial usage, so
    a token total isn't read as complete when it isn't. Rem's enabled projects always have
    a row; another project has one only when its runs held time or used tokens.
    """
    found: dict[str, dict[str, Any]] = {}

    def row(root: str) -> dict[str, Any]:
        if root not in found:
            found[root] = {
                "name": (Path(root).name or root) if root else "no project",
                "effort_percent": shares.get(root),
                "thread_minutes": 0.0,
                "runs_started": 0,
                "tokens": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "calls": 0,
                "calls_without_tokens": 0,
            }
        return found[root]

    for root in roots:
        row(root)
    for run in runs:
        minutes = held_minutes(run, since, until)
        created = stored_instant(run.get("created_at"))
        started = created is not None and since <= created <= until
        used = usage.get(str(run.get("id") or ""))
        if not (minutes or started or used):
            continue
        target = row(project_of(run) or "")
        target["thread_minutes"] += minutes
        target["runs_started"] += int(started)
        if used:
            for field, key in (
                ("tokens", "total_tokens"),
                ("input_tokens", "input_tokens"),
                ("output_tokens", "output_tokens"),
            ):
                target[field] += int(used.get(key) or 0)
            target["calls"] += int(used.get("calls") or 0)
            target["calls_without_tokens"] += int(used.get("unknown_calls") or 0) + int(
                used.get("partial_calls") or 0
            )
    listed = list(found.values())
    minutes_total = sum(r["thread_minutes"] for r in listed)
    tokens_total = sum(r["tokens"] for r in listed)
    runs_total = sum(r["runs_started"] for r in listed)
    for item in listed:
        item["thread_minutes_percent"] = _percent(item["thread_minutes"], minutes_total)
        item["runs_started_percent"] = _percent(item["runs_started"], runs_total)
        item["tokens_percent"] = _percent(item["tokens"], tokens_total)
        item["thread_minutes"] = round(item["thread_minutes"], 1)
    return listed
