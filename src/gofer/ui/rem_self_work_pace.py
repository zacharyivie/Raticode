"""Self-work's Pace to reset: how many new tasks may start so an allowance lasts to its reset.

The pace line runs straight from 0% at the start of an allowance window to the aim (97% by
default) a few hours before the provider's reset (3 hours by default), then stays flat. Each
check compares the account's percent used with the line:

- ``used`` is the highest reading of the window over the last 30 minutes, so a percent that
  flaps by one point (88, 89, 88) doesn't flip starts on and off.
- At or ahead of the line (``used >= line``), or at the aim, nothing new starts. The next
  start is when the line reaches ``used``, the percent used now; at the aim, after the reset.
  Nothing projects what running work or the user will use before then: an estimate that
  added room for future use sent an 85% week to the reset (reported 9 December).
- Behind the line, one task per ``ROOM_PER_TASK`` points under it may run at once, and always
  one: ``starts = max(1, floor((line - used) / room)) - running``, never below 0. Self-work
  checks every 2 seconds and readings lag the work, so without this cap every thread would
  start at once the moment the line passed the reading (a simulated week with 16 threads
  then ran out at 108-119%). When running work fills that room the plan is BUSY, which
  clears as work finishes or the line rises, never at the reset.

Only the provider's own percent and reset time are used. Nothing here estimates an allowance
from token counts: a provider's limit isn't a token count Raticode can know.

An account with a 5-hour window as well (Codex, Claude when it reports one) is paced on both,
and the lower allowance wins:

- The 5-hour window gets its own line, from 0% at its start to the aim at its reset, so work
  the weekly line would allow is spread over the whole 5 hours instead of used up in 3.
- The weekly line is the higher of the week-long line and this 5-hour window's share of
  what is left of the week: a line from the weekly percent used when the 5-hour window began
  to the aim before the weekly reset. A burst early in the week (the user's own work) is so
  spread over the rest of the week, rather than holding self-work until the week-long line
  catches up, and time lost behind the week-long line is made up at the 5-hour line's even
  pace. Both lines end at the aim, so using up 5-hour window after 5-hour window can't run
  the week out: once the week is on its line, each 5-hour window gets only its share.
- When a 5-hour window hasn't started (Codex's reset slides while it is unused), one task
  with nothing running starts it, unless the week is already at its aim.

Edge cases:

- A reset time that moves (a paid reset, a provider change) starts a new line: readings
  with another reset time belong to the old window and are left out.
- A window that hasn't started (Codex at 0% with a reset that slides while nobody uses it,
  or no reset time at all) allows one start with nothing running, which starts the week.
- A reading older than 30 minutes, or none, starts nothing (fail safe, as the daily cap).
- With no weekly percent saved from the 5-hour window's start, the weekly line runs from the
  week's start as it does on an account with no 5-hour window.
- Several weekly windows (Claude's overall and per-model ones) pace against whichever is
  furthest ahead of its line. An account with no weekly window but a credits period (Grok's
  monthly credits) paces against that period, and one with only a 5-hour window paces on it.
- Sentences name the window that holds new work longest.
- Each account has its own line from its own reset time; metered API keys have no allowance
  and pacing holds nothing back on them.
- Pacing only limits new starts: running work, paused work the user resumed and the user's
  own runs are never touched.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any

from gofer.utils.instants import stored_instant

MODE_SETTING = "allowance_mode"
OFF, DAILY, PACE = "off", "daily", "pace"
MODES = (OFF, DAILY, PACE)
AIM_SETTING = "pace_aim_percent"
LEAD_SETTING = "pace_lead_hours"
# Any share of the allowance can be the aim, such as 50% to leave half the week for the user.
AIM_DEFAULT, AIM_MIN, AIM_MAX = 97, 1, 100
LEAD_DEFAULT, LEAD_MAX = 3, 24
# The daily cap a client gets when it picks Daily cap without a percent: a seventh of a week.
DAILY_DEFAULT = 14
# Points of room each running self-work task keeps for the cost it hasn't reported yet.
ROOM_PER_TASK = 1.5
# The highest reading over this long counts, so a percent flapping by one doesn't flicker.
PEAK_OVER = timedelta(minutes=30)
# New work starts only with a reading this recent.
READING_FRESH = timedelta(minutes=30)
# Points of a 5-hour window each running self-work task keeps. A task spends a far bigger
# share of 5 hours than of a week: on Codex's $20 plan 1 weekly point was 6 points of 5 hours,
# so the 1.5 weekly points above are about 9 of a 5-hour window.
FIVE_HOUR_ROOM = 10.0
FIVE_HOURS = timedelta(hours=5)
# A 5-hour window that began this soon after its week began starts the week's line at 0%.
ANCHOR_SLACK = timedelta(minutes=10)
WEEK = timedelta(days=7)
# Metered billing: nothing to pace against (provider_usage._UNAVAILABLE).
METERED = frozenset({"openai_api", "anthropic_api"})
WEEKLY, CREDITS, FIVE_HOUR = "weekly", "credits", "5-hour"
AFTER = " Running work finishes normally."

# Plan states.
ROOM = "room"  # behind the line: up to ``starts`` tasks may start
AHEAD = "ahead"  # at or ahead of the line, or at the aim: nothing new starts
BUSY = "busy"  # behind the line, but running self-work already fills the room under it
UNKNOWN = "unknown"  # no reading from the last 30 minutes: nothing new starts
NOT_STARTED = "not_started"  # the window hasn't started: one start begins it
NO_ALLOWANCE = "no_allowance"  # metered billing: pacing doesn't apply


@dataclass(frozen=True)
class Window:
    """One allowance window's newest reading."""

    id: str
    label: str
    kind: str  # WEEKLY, CREDITS or FIVE_HOUR
    percent: float
    observed_at: datetime
    resets_at: datetime | None = None
    starts_at: datetime | None = None
    period: timedelta = WEEK


@dataclass(frozen=True)
class Plan:
    """What pacing allows now on one account."""

    state: str
    # How many new tasks may start; None when pacing holds nothing back.
    starts: int | None
    window: Window | None = None
    used: float | None = None
    line: float | None = None
    next_start_at: datetime | None = None
    # More than one weekly window was read, so sentences name the one that binds.
    several: bool = False
    # The 5-hour window paced beside this weekly one, and whether the line is this 5-hour
    # window's share of the week rather than the week-long line.
    five: Window | None = None
    share: bool = False
    # The aim the line ends at, and the self-work tasks running on the account (for BUSY).
    aim: float | None = None
    running: int = 0

    @property
    def held(self) -> bool:
        return self.starts == 0


def _in_utc(value: Any) -> datetime | None:
    """A saved time in UTC, so the times this module hands on read the same everywhere."""
    stamp = stored_instant(value)
    return stamp.astimezone(UTC) if stamp else None


# Settings --------------------------------------------------------------------------------


def mode(settings: Mapping[str, Any]) -> str:
    """Off, Daily cap or Pace to reset. Settings saved before the choice existed are Daily
    cap when they have a daily percent, else Off."""
    chosen = settings.get(MODE_SETTING)
    if chosen in MODES:
        return str(chosen)
    return DAILY if int(settings.get("daily_allowance_percent") or 0) else OFF


def daily_cap(settings: Mapping[str, Any]) -> int:
    """The daily cap in force: its percent with Daily cap chosen, else 0."""
    return int(settings.get("daily_allowance_percent") or 0) if mode(settings) == DAILY else 0


def aim(settings: Mapping[str, Any]) -> int:
    value = settings.get(AIM_SETTING)
    return int(value) if type(value) is int and AIM_MIN <= value <= AIM_MAX else AIM_DEFAULT


def lead(settings: Mapping[str, Any]) -> int:
    value = settings.get(LEAD_SETTING)
    return int(value) if type(value) is int and 0 <= value <= LEAD_MAX else LEAD_DEFAULT


def resolve(stored: Mapping[str, Any], payload: Mapping[str, Any]) -> dict[str, Any]:
    """The allowance settings after a change, keeping Daily cap and Pace exclusive.

    Raises ValueError with a sentence for the user. A client that only knows the daily
    percent (an older phone) still works: a percent above 0 chooses Daily cap, 0 chooses Off.
    """
    current = mode(stored)
    changes: dict[str, Any] = {}
    for key, low, high, what in (
        (AIM_SETTING, AIM_MIN, AIM_MAX, "an aim from 1 to 100%"),
        (LEAD_SETTING, 0, LEAD_MAX, "a finish from 0 to 24 hours before the reset"),
    ):
        if key in payload:
            value = payload[key]
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f"Choose {what}.")
            changes[key] = value
    has_percent = "daily_allowance_percent" in payload
    percent = payload.get("daily_allowance_percent")
    if has_percent and (type(percent) is not int or not 0 <= percent <= 100):
        raise ValueError("Choose a percent from 1 to 100, or 0 for no limit.")
    if MODE_SETTING in payload:
        chosen = payload[MODE_SETTING]
        if chosen not in MODES:
            raise ValueError("Choose Off, Daily cap or Pace to reset.")
        if chosen == DAILY:
            if has_percent and not percent:
                raise ValueError("Choose a daily cap from 1 to 100%.")
            kept = int(stored.get("daily_allowance_percent") or 0)
            percent = percent if has_percent else (kept or DAILY_DEFAULT)
        elif has_percent and percent:
            raise ValueError(
                "Daily cap and Pace to reset can't both be on. Choose one of them."
                if chosen == PACE
                else "Choose Daily cap to set a daily percent."
            )
        else:
            percent = 0
        changes.update({MODE_SETTING: chosen, "daily_allowance_percent": percent})
    elif has_percent:
        if percent and current == PACE:
            raise ValueError(
                "Daily cap and Pace to reset can't both be on. Choose Daily cap first."
            )
        chosen = DAILY if percent else (OFF if current == DAILY else current)
        changes.update({MODE_SETTING: chosen, "daily_allowance_percent": percent})
    return changes


# The planner -------------------------------------------------------------------------------


def window_start(window: Window) -> datetime | None:
    """When the window began: its reported start, else its reset minus its length."""
    if window.resets_at is None:
        return None
    if window.starts_at is not None and window.starts_at < window.resets_at:
        return window.starts_at
    return window.resets_at - window.period


def line_at(clock: datetime, start: datetime, finish: datetime, target: float) -> float:
    """The pace line at ``clock``: 0 at ``start``, ``target`` from ``finish`` on."""
    if finish <= start:
        return float(target)
    share = (clock - start) / (finish - start)
    return float(target) * min(1.0, max(0.0, share))


def same_reset(first: datetime | None, second: datetime | None) -> bool:
    from gofer.core.usage_allowance_history import RESET_TOLERANCE_SECONDS

    if first is None or second is None:
        return first is None and second is None
    return abs((first - second).total_seconds()) <= RESET_TOLERANCE_SECONDS


def peak(window: Window, history: Sequence[Mapping[str, Any]], clock: datetime) -> float:
    """The highest reading of this window over the last 30 minutes.

    ``history`` holds saved readings (``usage_allowance_history`` rows). Readings with another
    reset time belong to another window, such as last week's before a reset, and are left out.
    """
    highest = window.percent
    for row in history:
        seen = _in_utc(row.get("observed_at"))
        if seen is None or not clock - PEAK_OVER <= seen <= clock:
            continue
        if not same_reset(_in_utc(row.get("resets_at")), window.resets_at):
            continue
        highest = max(highest, float(row.get("used_percent") or 0.0))
    return highest


def fresh(window: Window, clock: datetime) -> bool:
    return clock - window.observed_at <= READING_FRESH


def plan_window(
    window: Window,
    history: Sequence[Mapping[str, Any]],
    running: int,
    clock: datetime,
    *,
    target: int = AIM_DEFAULT,
    lead_hours: int = LEAD_DEFAULT,
    room: float = ROOM_PER_TASK,
    floor: bool = False,
    start: datetime | None = None,
    base: float = 0.0,
) -> Plan:
    """What pacing allows on one window, with ``running`` self-work tasks on its account.

    With ``floor`` an old reading still counts: use in a window only rises until its reset,
    so the last percent seen is the least it can be now. ``start`` and ``base`` draw the line
    from ``base`` percent at ``start`` (a 5-hour window's start) instead of 0 at the window's.
    """
    if not floor and not fresh(window, clock):
        return Plan(UNKNOWN, 0, window)
    began = window_start(window)
    used = peak(window, history, clock)
    if began is None or window.resets_at is None:
        # No reset time: no line to draw. One task at a time starts the window, until
        # it is used up to the aim.
        if used >= target:
            return Plan(AHEAD, 0, window, used, float(target), aim=float(target))
        return Plan(NOT_STARTED, 0 if running else 1, window, used, aim=float(target))
    finish = max(began, window.resets_at - timedelta(hours=lead_hours))
    # (start, percent there) of each line: the window-long one, and with ``start`` the share.
    lines = [(began, 0.0)]
    if start is not None:
        lines.append((min(max(start, began), finish), max(0.0, min(base, used, float(target)))))
    heights = [low + line_at(clock, begin, finish, target - low) for begin, low in lines]
    line = max(heights)
    share = start is not None and heights[-1] >= heights[0] - 1e-9
    aimed = float(target)
    # Only the percent used now against the line and the aim decides whether pacing holds.
    behind = line - used > 1e-9 and used < min(aimed, 100.0)
    if not behind and used <= lines[-1][1] and used < aimed:
        # Nothing used since the line began: a window nobody has used yet (Codex's reset
        # slides until the first request), or a 5-hour window that has just begun. One task
        # at a time starts it.
        return Plan(NOT_STARTED, 0 if running else 1, window, used, line, share=share, aim=aimed)
    if not behind:
        # At or ahead of the line: work starts again once the line reaches the percent used
        # now, or after the reset once the aim is reached. Nothing here guesses what running
        # work or the user will use before then.
        times = [
            max(clock, begin + (finish - begin) * ((used - low) / (aimed - low)))
            for begin, low in lines
            if used < aimed and finish > begin and aimed > low
        ]
        next_start = min(times, default=None)
        return Plan(AHEAD, 0, window, used, line, next_start, share=share, aim=aimed)
    # Behind the line: one task per ``room`` points under it may run, and always one.
    fits = max(1, math.floor((line - used) / room + 1e-9))
    starts = max(0, fits - running)
    state = ROOM if starts else BUSY
    return Plan(state, starts, window, used, line, share=share, aim=aimed, running=running)


def paired(window: Window, fives: Sequence[Window]) -> Window | None:
    """The 5-hour window reported beside ``window``: the same provider group ("codex:" for
    "codex:primary" and "codex:secondary"), else none."""
    group = window.id.rpartition(":")[0]
    same = [f for f in fives if f.id.rpartition(":")[0] == group and f.resets_at is not None]
    return max(same, key=lambda f: f.observed_at, default=None)


def weekly_at(
    window: Window, history: Sequence[Mapping[str, Any]], moment: datetime
) -> float | None:
    """The window's percent at ``moment``: its last saved reading then, from the same week.

    Readings are saved only when they change, so the last one at or before a moment is the
    percent in force at it. None when there is no saved reading of this week from then.
    """
    found: tuple[datetime, float] | None = None
    for row in history:
        seen = _in_utc(row.get("observed_at"))
        if seen is None or seen > moment:
            continue
        if not same_reset(_in_utc(row.get("resets_at")), window.resets_at):
            continue
        if found is None or seen >= found[0]:
            found = (seen, float(row.get("used_percent") or 0.0))
    return found[1] if found else None


def share_line(
    window: Window,
    five: Window | None,
    history: Mapping[str, Sequence[Mapping[str, Any]]],
    clock: datetime,
) -> tuple[datetime | None, float, Window | None]:
    """Where a weekly line starts when a 5-hour window paces beside it: its start, the weekly
    percent there and the 5-hour window. ``(None, 0, None)`` keeps the week-long line.

    ``history`` holds saved readings by window id, back to before the 5-hour window began.
    """
    began = window_start(window)
    if five is None or began is None or window.resets_at is None:
        return None, 0.0, None
    rows = history.get(window.id, ())
    if peak(five, history.get(five.id, ()), clock) <= 0:
        # The 5-hour window hasn't begun: the next one starts with the next task.
        return clock, peak(window, rows, clock), five
    five_start = window_start(five)
    if five_start is None:
        return None, 0.0, None
    anchor = max(five_start, began)
    if anchor - began <= ANCHOR_SLACK:
        return anchor, 0.0, five
    base = weekly_at(window, rows, anchor)
    if base is None:
        return None, 0.0, None
    return anchor, base, five


def _release(found: Plan) -> datetime:
    """When a plan lets work start again, for naming the window that holds longest."""
    if found.starts:
        return datetime.min.replace(tzinfo=UTC)
    if found.state == BUSY:
        # Free again as running work finishes, which no reading can time.
        return datetime.min.replace(tzinfo=UTC) + timedelta(seconds=1)
    if found.next_start_at is not None:
        return found.next_start_at
    if found.state != UNKNOWN and found.window is not None and found.window.resets_at:
        return found.window.resets_at
    return datetime.max.replace(tzinfo=UTC)


def plan(
    windows: Sequence[Window],
    history: Mapping[str, Sequence[Mapping[str, Any]]],
    running: int,
    clock: datetime,
    *,
    target: int = AIM_DEFAULT,
    lead_hours: int = LEAD_DEFAULT,
    provider: str = "",
    room: float = ROOM_PER_TASK,
) -> Plan:
    """What pacing allows on one account, from its windows' newest readings.

    ``history`` holds each window's saved readings by window id, ``running`` the self-work
    tasks running on the account now.
    """
    if provider in METERED:
        return Plan(NO_ALLOWANCE, None)
    current = [w for w in windows if w.resets_at is None or w.resets_at > clock]
    paced = [w for w in current if w.kind == WEEKLY] or [w for w in current if w.kind == CREDITS]
    fives = [w for w in current if w.kind == FIVE_HOUR]
    usable = [w for w in paced if fresh(w, clock)]
    if (paced and not usable) or (not paced and not any(fresh(f, clock) for f in fives)):
        newest = max(paced or fives, key=lambda w: w.observed_at, default=None)
        return Plan(UNKNOWN, 0, newest)
    plans: list[Plan] = []
    for five in fives:
        # Its own line to the aim at its reset, so 5 hours of work take the whole 5 hours.
        # First, so a tie (a 5-hour window that hasn't begun) names the 5-hour limit.
        plans.append(
            plan_window(
                five,
                history.get(five.id, ()),
                running,
                clock,
                target=target,
                lead_hours=0,
                room=FIVE_HOUR_ROOM,
                floor=bool(usable),
            )
        )
    for w in paced:
        start, base, share_of = share_line(w, paired(w, fives), history, clock)
        # A window whose reading went stale while another stays fresh (Claude often reports
        # only one window per turn) still holds at its last percent: it can't have gone down.
        found = plan_window(
            w,
            history.get(w.id, ()),
            running,
            clock,
            target=target,
            lead_hours=lead_hours,
            room=room,
            floor=w not in usable,
            start=start,
            base=base,
        )
        if share_of is not None:
            found = _after_five_hour_reset(found, share_of, target)
        else:
            found = replace(found, share=False)
        plans.append(found)

    def ahead_by(found: Plan) -> float:
        return (found.used or 0.0) - (found.line if found.line is not None else 0.0)

    binding = min(
        plans,
        key=lambda p: (
            p.starts if p.starts is not None else 1 << 30,
            -_release(p).timestamp(),
            -ahead_by(p),
        ),
    )
    if len(usable) > 1:
        binding = replace(binding, several=True)
    return binding


def _after_five_hour_reset(found: Plan, five: Window, target: int) -> Plan:
    """A weekly plan paced beside a 5-hour window, with its next start moved to the next
    5-hour window when that comes first: its share of the week starts from the percent then."""
    found = replace(found, five=five)
    window, reset = found.window, five.resets_at
    if found.starts != 0 or found.state != AHEAD or window is None or reset is None:
        return found
    used = found.used or 0.0
    if used >= target or window.resets_at is None or reset >= window.resets_at:
        return found
    if found.next_start_at is not None and found.next_start_at <= reset:
        return found
    # The next 5-hour window draws the week's line again from the percent used then, so
    # one task starts it at once.
    return replace(found, next_start_at=reset)


# Sentences ---------------------------------------------------------------------------------


def percent_text(value: float) -> str:
    return f"{value:.1f}".rstrip("0").rstrip(".") + "%"


def _what(found: Plan) -> str:
    window = found.window
    if window is None or window.kind == WEEKLY:
        named = (
            f" ({window.label})" if window is not None and found.several and window.label else ""
        )
        return "weekly allowance" + named
    if window.kind == FIVE_HOUR:
        return "5-hour limit"
    label = window.label.strip().lower()
    return label if label.endswith("credits") else "credits"


def allowance_name(found: Plan, who: str) -> str:
    """ "work's weekly allowance", "Codex's weekly allowance", "home's monthly credits"."""
    return f"{who}'s {_what(found)}"


def _clock_text(stamp: datetime, zone: tzinfo, clock: datetime) -> str:
    local = stamp.astimezone(zone)
    if local.date() == clock.astimezone(zone).date():
        return local.strftime("%H:%M")
    return local.strftime("%a %H:%M")


def limit(found: Plan, who: str, zone: tzinfo, clock: datetime) -> tuple[str, str] | None:
    """Why pacing starts nothing new now, as a key and a sentence; None while it allows one."""
    if not found.held:
        return None
    named = allowance_name(found, who)
    if found.state == UNKNOWN:
        seen = found.window.observed_at if found.window else None
        when = (
            f"the last one is from {_clock_text(seen, zone, clock)}"
            if seen
            else "there hasn't been one yet"
        )
        return "pace_unknown", (
            f"Starting nothing new: Pace to reset needs a reading of {named} from the last "
            f"30 minutes, and {when}. Check Settings > Usage; self-work goes on once a reading "
            f"comes in.{AFTER}"
        )
    if found.state == NOT_STARTED:
        return "pace_starting", (
            f"Holding new work: {named} hasn't started its window yet, so one task at a time "
            f"starts it.{AFTER}"
        )
    used = found.used or 0.0
    line = found.line or 0.0
    window = found.window
    five = found.five
    pace_line = "its pace line for this 5-hour window" if found.share else "its pace line"
    if found.state == BUSY:
        count = found.running
        running = f"the {count} self-work {'task' if count == 1 else 'tasks'} running on it"
        return "pace_busy", (
            f"Holding new work: {named} is {percent_text(used)} used, "
            f"{percent_text(line - used)} under {pace_line} ({percent_text(line)}), and "
            f"{running} already take that room. More start as running work finishes or the "
            f"line rises.{AFTER}"
        )
    resets = (
        f" It starts again after the reset at {_clock_text(window.resets_at, zone, clock)}."
        if window is not None and window.resets_at is not None
        else ""
    )
    if found.aim is not None and used >= found.aim:
        return "pace", (
            f"Holding new work: {named} is {percent_text(used)} used, which reaches the aim "
            f"({percent_text(found.aim)}).{resets}{AFTER}"
        )
    if found.next_start_at is not None:
        then = f" Next start around {_clock_text(found.next_start_at, zone, clock)}, when "
        if (
            five is not None
            and five.resets_at is not None
            and same_reset(found.next_start_at, five.resets_at)
        ):
            then += "the 5-hour limit resets."
        else:
            then += f"the line reaches {percent_text(used)}."
    else:
        then = resets
    ahead = used - line
    where = (
        f"{percent_text(ahead)} ahead of {pace_line} ({percent_text(line)})"
        if ahead > 0.05
        else f"at {pace_line} ({percent_text(line)})"
    )
    return "pace", f"Holding new work: {named} is {percent_text(used)} used, {where}.{then}{AFTER}"


def status(found: Plan, who: str, zone: tzinfo, clock: datetime) -> str:
    """One line for Settings and the phone about what pacing allows now."""
    if found.state == NO_ALLOWANCE:
        return f"{who} is billed by use, with no allowance to pace against."
    if found.held:
        stopped = limit(found, who, zone, clock)
        return stopped[1].removesuffix(AFTER) if stopped else ""
    named = allowance_name(found, who)
    window = found.window
    resets = (
        f" Resets {_clock_text(window.resets_at, zone, clock)}."
        if window is not None and window.resets_at is not None
        else ""
    )
    starts = found.starts or 0
    can = f"Up to {starts} {'task' if starts == 1 else 'tasks'} can start."
    if found.state == NOT_STARTED:
        return f"Pacing {named}: its window hasn't started, so one task starts it.{resets}"
    line = ""
    if found.line is not None:
        line = f", line {percent_text(found.line)}"
        line += " for this 5-hour window" if found.share else ""
    return f"Pacing {named}: {percent_text(found.used or 0)} used{line}. {can}{resets}"


def view(
    found: Plan | None,
    settings: Mapping[str, Any],
    who: str,
    zone: tzinfo,
    clock: datetime,
    *,
    account: str = "",
    provider: str = "",
) -> dict[str, Any]:
    """What Settings, the phone and the CLI show about pacing."""
    window = found.window if found else None
    chosen = mode(settings)
    return {
        "mode": chosen,
        "aim_percent": aim(settings),
        "lead_hours": lead(settings),
        "account": account,
        "provider": provider,
        "state": found.state if found and chosen == PACE else "",
        "starts": found.starts if found and chosen == PACE else None,
        "used_percent": round(found.used, 1) if found and found.used is not None else None,
        "line_percent": round(found.line, 1) if found and found.line is not None else None,
        "window": window.label if window else "",
        "resets_at": window.resets_at.isoformat() if window and window.resets_at else "",
        "reading_at": window.observed_at.isoformat() if window else "",
        "next_start_at": found.next_start_at.isoformat() if found and found.next_start_at else "",
        "message": status(found, who, zone, clock) if found and chosen == PACE else "",
    }


# Reading the store -----------------------------------------------------------------------


def _kind(window: Mapping[str, Any]) -> str | None:
    from gofer.core.usage_alerts import FIVE_HOUR as ALERT_FIVE_HOUR
    from gofer.core.usage_alerts import WEEKLY as ALERT_WEEKLY
    from gofer.core.usage_alerts import window_kind

    if str(window.get("id") or "") == CREDITS:
        return CREDITS
    found = window_kind(dict(window))
    if found == ALERT_WEEKLY:
        return WEEKLY
    if found == ALERT_FIVE_HOUR:
        return FIVE_HOUR
    return None


def read_windows(
    provider: str, data_dir: Path | None, clock: datetime, *, profile: str = ""
) -> list[Window]:
    """The newest stored reading of each allowance window of one account.

    ``profile`` is an account's usage identity (``profile_usage_identity``); "" reads the
    provider's default sign-in. Readings from after ``clock`` and windows whose reset has
    passed are left out.
    """
    from gofer.core.usage_ledger import usage_db
    from gofer.core.usage_service import window_used_percent
    from gofer.ui.rem_self_work_daily import period_days

    raw: list[tuple[str, Any]] = []
    with usage_db(data_dir) as db:
        row = db.execute(
            "SELECT payload FROM usage_snapshots WHERE id=?", (profile or provider,)
        ).fetchone()
        if row is not None:
            payload = json.loads(row["payload"])
            raw.extend(
                (str(payload.get("observed_at") or ""), w) for w in payload.get("windows") or []
            )
        for limit_row in db.execute(
            "SELECT observed_at, windows FROM usage_rate_limits WHERE provider=? AND profile=?",
            (provider, profile),
        ):
            raw.extend((str(limit_row["observed_at"]), w) for w in json.loads(limit_row["windows"]))
    newest: dict[str, Window] = {}
    for observed, window in raw:
        if not isinstance(window, dict) or not window.get("id"):
            continue
        kind = _kind(window)
        seen = _in_utc(observed)
        percent = window_used_percent(window)
        if kind is None or seen is None or percent is None or seen > clock + timedelta(minutes=1):
            continue
        resets = _in_utc(window.get("resets_at"))
        if resets is not None and resets <= clock:
            continue
        period = WEEK
        if kind == CREDITS:
            period = timedelta(days=period_days(window))
        elif kind == FIVE_HOUR:
            period = timedelta(hours=5)
        found = Window(
            id=str(window["id"]),
            label=str(window.get("label") or ""),
            kind=kind,
            percent=float(percent),
            observed_at=seen,
            resets_at=resets,
            starts_at=_in_utc(window.get("starts_at")),
            period=period,
        )
        kept = newest.get(found.id)
        if (
            kept is None
            or found.observed_at > kept.observed_at
            or (found.observed_at == kept.observed_at and found.percent > kept.percent)
        ):
            newest[found.id] = found
    return list(newest.values())


def read_history(
    provider: str, data_dir: Path | None, clock: datetime, *, profile: str = ""
) -> dict[str, list[dict[str, Any]]]:
    """Saved readings of the account's windows by window id: those from the last 5 1/2 hours,
    and each window's last one before that, so the percent in force when the current 5-hour
    window began is there (readings are saved only when they change)."""
    from gofer.core.usage_allowance_history import allowance_history
    from gofer.core.usage_ledger import usage_db

    since = (clock - FIVE_HOURS - PEAK_OVER).astimezone(UTC)
    grouped: dict[str, list[dict[str, Any]]] = {}
    with usage_db(data_dir) as db:
        for row in db.execute(
            """SELECT * FROM usage_allowance_history AS h
            WHERE provider=? AND profile=? AND observed_at<? AND observed_at=(
                SELECT MAX(observed_at) FROM usage_allowance_history
                WHERE provider=h.provider AND profile=h.profile AND window_id=h.window_id
                    AND observed_at<?)""",
            (provider, profile, since.isoformat(), since.isoformat()),
        ):
            grouped.setdefault(str(row["window_id"]), []).append(dict(row))
    for row in allowance_history(data_dir, provider=provider, profile=profile, since=since):
        grouped.setdefault(str(row["window_id"]), []).append(row)
    return grouped


def plan_account(
    settings: Mapping[str, Any],
    provider: str,
    data_dir: Path | None,
    running: int,
    clock: datetime,
    *,
    profile: str = "",
) -> Plan:
    """What pacing allows on one account now, read from Raticode's usage store."""
    if provider in METERED:
        return Plan(NO_ALLOWANCE, None)
    return plan(
        read_windows(provider, data_dir, clock, profile=profile),
        read_history(provider, data_dir, clock, profile=profile),
        running,
        clock,
        target=aim(settings),
        lead_hours=lead(settings),
        provider=provider,
    )
