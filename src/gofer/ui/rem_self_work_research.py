"""Self-work's research start: which projects and angles to research, and starting each run.

``research`` fills free threads with research runs, in rounds (``next_round_due``,
``begin_round``), with open objectives in place of the usual angles. ``begin_research`` writes
the brief, with the board and decision index or, with the board off, the ideas recipe;
``start_research`` authorizes it and adds the task, run and pass in one transaction.

``SelfWork`` keeps short delegates for the names reached from outside this module. The code
here calls back through ``work`` for ``_may_start``, ``_took``, ``_pin_account``, ``_announce``
and ``_round``.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from gofer.ui import rem_decisions as decisions
from gofer.ui import rem_design_depth as design_depth
from gofer.ui import rem_objective_fit as objective_fit
from gofer.ui import rem_objectives as objectives_store
from gofer.ui import rem_research_start as research_start
from gofer.ui import rems
from gofer.ui.rem_home_models import Criterion, Recipe
from gofer.ui.rem_home_store import encode
from gofer.ui.rem_kanban import add_report, open_project_roots, pending_proposal, read_tickets
from gofer.utils.instants import stored_instant

if TYPE_CHECKING:
    from gofer.ui.rem_self_work import SelfWork


# Rounds started again because every run in the one before blocked, in a row, before research
# ends for the session: a provider that stays broken can't start work every hour for ever.
MAX_UNFINISHED_ROUNDS = 3


def research(
    work: SelfWork,
    session: dict[str, Any],
    slots: int,
    config: dict[str, Any],
    passes: list[dict[str, Any]],
    tickets: list[dict[str, Any]],
    usable: set[str],
    *,
    board: bool = True,
    auto: bool = False,
    objectives: dict[str, Any] | None = None,
    before_research: Callable[[int], int] | None = None,
) -> tuple[int, str]:
    """Use the free threads for research; returns runs started and why it's finished, if so.

    ``before_research`` runs once just before the first research run would start, with the
    free threads, and returns how many it used (rem_self_work_retries); research gets the rest.

    With the board off, ideas can't pile up waiting for approval, so instead each project
    and angle is researched at most once every IDEAS_AGAIN_AFTER. With auto-approval on,
    new ideas don't wait for approval, so ideas already waiting don't stop it.

    With open objectives, research looks only for work that advances them: one run per
    objective and project it concerns, in place of the usual angles.
    """
    # Imported here: rem_self_work imports this module.
    from gofer.ui.rem_self_work import (
        MAX_PENDING_PROPOSALS,
        MAX_RESEARCH_PASSES,
        OBJECTIVE_ANGLE,
        RESEARCH_ANGLES,
        count,
    )

    pending = sum(1 for t in tickets if pending_proposal(t))
    if board and pending >= MAX_PENDING_PROPOSALS and not auto:
        return 0, f"Stopped researching: {pending} ideas are waiting for your approval."
    ordered = [r for r in open_project_roots(config) if r in usable]
    pairs: list[tuple[str, int | str]] = [
        (root, angle) for angle in range(len(RESEARCH_ANGLES)) for root in ordered
    ]
    goals = objectives_store.open_items(objectives or {"items": []})
    if goals:
        scopes = objective_scopes(work, objectives or {})
        # Taking turns: each objective's first project before any objective's second,
        # the objective with the least work this session first. Listing every project of
        # the oldest objective first gave it all the research when threads were few.
        per_goal = [
            [
                {"root": root, "goal": goal["id"]}
                for root in ordered
                # A project's own objective is researched only in that project.
                if (
                    root == objectives_store.project_of(goal)
                    if objectives_store.project_of(goal)
                    else goal["id"] not in scopes or root in scopes[goal["id"]]
                )
            ]
            for goal in goals
        ]
        interleaved = [
            pair
            for depth in range(max((len(p) for p in per_goal), default=0))
            for pair in (p[depth] for p in per_goal if depth < len(p))
        ]
        pairs = [
            (pair["root"], f"{OBJECTIVE_ANGLE}{pair['goal']}")
            for pair in objectives_store.balanced(
                interleaved,
                lambda pair: pair["goal"],
                objective_load(work, objectives or {}, tickets, passes),
            )
        ]
        # A project no open objective applies to (no global one is open, and it has none
        # of its own) researches its usual angles; turns alternate with the objectives'.
        listed = objectives or {"items": []}
        usual: list[tuple[str, int | str]] = [
            (root, angle)
            for angle in range(len(RESEARCH_ANGLES))
            for root in ordered
            if not objectives_store.open_items(objectives_store.applying(listed, root))
        ]
        if usual:
            mixed: list[tuple[str, int | str]] = []
            for depth in range(max(len(pairs), len(usual))):
                mixed.extend(pairs[depth : depth + 1] + usual[depth : depth + 1])
            pairs = mixed
    recent = recent_ideas(work) if not board else set()
    # A pass still open from an earlier session, say one paused for the user's work,
    # covers its project and angle; another would repeat it.
    held = {r.get("key") for r in passes} | {
        f"{r.get('target')}#{angle}"
        for r in passes
        for angle, (title, _) in enumerate(RESEARCH_ANGLES)
        if r.get("title") == title.format(name=Path(str(r.get("target") or "")).name)[:160]
    }

    def open_targets() -> list[tuple[str, int | str]]:
        return [
            (root, angle)
            for root, angle in pairs[:MAX_RESEARCH_PASSES]
            if f"{root}#{angle}" not in session.get("researched", [])
            and f"{root}#{angle}" not in recent
            and f"{root}#{angle}" not in held
        ]

    targets = open_targets()
    researching = any(r.get("kind") == "research" for r in passes)
    round_due = next_round_due(work, session, board=board)
    if not targets and not researching and slots > 0 and round_due is True:
        again = unfinished_round(work, session) if board else ""
        session = (
            begin_round(work, session, why="the last round couldn't finish", unfinished=True)
            if again
            else begin_round(work, session)
        )
        targets = open_targets()
    if before_research is not None and targets and slots > 0:
        # Right before a research round's next run: the Rem's blocked tasks go first.
        slots -= before_research(slots)
    started = 0
    for target, angle in targets:
        if started >= slots:
            break
        if not work._may_start(target):
            continue
        begun = begin_research(work, target, angle, config, tickets, board=board, auto=auto)
        if begun:
            work._took(target)
        started += begun
    if len(targets) > started:
        return started, ""
    if goals and not pairs:
        return started, (
            "Out of work. None of Rem's projects fits the open objectives, so there is "
            "nothing to research for them; other tickets stay where they are."
        )
    waiting = (
        f" {count(pending, 'idea')} {'waits' if pending == 1 else 'wait'} for your "
        "approval on the board."
        if board and pending
        else ""
    )
    if round_due == "unfinished":
        return started, (
            "Out of work for now. The last round of research couldn't finish, so it runs again "
            "an hour after it began." + waiting
        )
    if round_due == "gave_up":
        return started, (
            f"Out of work. Research couldn't finish {MAX_UNFINISHED_ROUNDS + 1} rounds in a "
            "row, so it is done until self-work starts again. The last reason: "
            f"{unfinished_round(work, session)}" + waiting
        )
    if round_due == "nothing_new":
        return started, (
            "Out of work. The last round of research found nothing new, so research is done "
            "until self-work starts again." + waiting
        )
    if not board:
        return started, (
            "Out of work for now. Research is done for this round, and with the board off "
            "there are no tickets to take on."
        )
    return started, (
        "Out of work for now. The backlog is reviewed and this round of research is done; "
        "the next round starts an hour after this one began." + waiting
    )


def next_round_due(work: SelfWork, session: dict[str, Any], *, board: bool) -> bool | str:
    """Whether a new research round may start now: True, False (not yet), or
    "nothing_new" when the last round found nothing, which ends research this session.

    A round whose research all blocked found nothing because it never finished: on 25 Dec
    2026 one with no model to run on ended a session that still had work. It is "unfinished"
    until an hour after it began, then due again; after MAX_UNFINISHED_ROUNDS of those in a
    row, "gave_up" ends research this session.

    With the board off nothing becomes a ticket, and each project and angle already waits
    IDEAS_AGAIN_AFTER between runs, so only the time between rounds applies.
    """
    # Imported here: rem_self_work imports this module.
    from gofer.ui.rem_self_work import (
        RESEARCH_ROUND_AFTER,
        found_in,
    )

    began = stored_instant(session.get("round_started_at") or session.get("started_at"))
    ready = bool(began is None or work.clock() - began >= RESEARCH_ROUND_AFTER)
    if board:
        with work.store.read() as db:
            found = found_in(db, str(session.get("id") or ""))
        if found <= int(session.get("found_before_round") or 0):
            if not unfinished_round(work, session):
                return "nothing_new"
            if int(session.get("unfinished_rounds") or 0) >= MAX_UNFINISHED_ROUNDS:
                return "gave_up"
            return ready or "unfinished"
    return ready


def round_prefix(session: dict[str, Any]) -> str:
    """What the ``occurrence`` of each research run in the session's current round starts with."""
    rounds = int(session.get("round") or 0)
    return f"research:{session.get('id') or ''}:{f'r{rounds}:' if rounds else ''}"


def unfinished_round(work: SelfWork, session: dict[str, Any]) -> str:
    """Why the current round's research couldn't finish, or "" when some of it did.

    A round counts only when every run in it ended blocked or with an unknown outcome. One
    the user stopped isn't started again.
    """
    prefix = round_prefix(session)
    with work.store.read() as db:
        ended = db.execute(
            "SELECT state, json_extract(body, '$.summary_short') FROM runs "
            "WHERE substr(occurrence, 1, ?) = ? ORDER BY rowid",
            (len(prefix), prefix),
        ).fetchall()
    if not ended or any(state not in ("blocked", "outcome_unknown") for state, _ in ended):
        return ""
    return str(ended[-1][1] or "it stopped before finishing.")


def begin_round(
    work: SelfWork,
    session: dict[str, Any],
    *,
    why: str = "the last round found new tickets",
    unfinished: bool = False,
) -> dict[str, Any]:
    """Start the next research round: every project and angle may be researched again.

    ``unfinished`` says it repeats a round whose research all blocked.
    """
    # Imported here: rem_self_work imports this module.
    from gofer.ui.rem_self_work import found_in

    with work.store.connect() as db:
        state = work.store.setting(db, "self_work_state")
        current = state.get("session")
        if not current or current.get("id") != session.get("id"):
            return session
        found = found_in(db, str(current["id"]))
        current.update(
            researched=[],
            round=int(current.get("round") or 0) + 1,
            round_started_at=work.clock().isoformat(),
            found_before_round=found,
            unfinished_rounds=int(current.get("unfinished_rounds") or 0) + 1 if unfinished else 0,
            exhausted="",
        )
        work.store.set_setting(db, "self_work_state", state)
        add_report(
            db,
            "note",
            text=f"Started research round {current['round'] + 1}: {why}, and nothing else "
            "was left to do.",
        )
        return dict(current)


def recent_ideas(work: SelfWork) -> set[str]:
    """Projects and angles researched with the board off within IDEAS_AGAIN_AFTER."""
    # Imported here: rem_self_work imports this module.
    from gofer.ui.rem_self_work import IDEAS_AGAIN_AFTER

    with work.store.read() as db:
        done = work.store.setting(db, "self_work_state").get("ideas_researched") or {}
    clock = work.clock()
    return {
        key
        for key, at in done.items()
        if (when := stored_instant(at)) is not None and clock - when < IDEAS_AGAIN_AFTER
    }


def objective_scopes(work: SelfWork, objectives: dict[str, Any]) -> dict[str, list[str]]:
    """Which projects each open objective concerns, from the latest objective check.

    An objective the check hasn't scoped may be researched in every project.
    """
    with work.store.read() as db:
        check = work.store.setting(db, "self_work_state").get("objective_check") or {}
    if check.get("key") != objective_fit.objectives_key(objectives):
        return {}
    return {str(k): list(v) for k, v in (check.get("scopes") or {}).items()}


def serves(ticket: dict[str, Any], objectives: dict[str, Any]) -> str:
    """The id of the open objective a ticket advances, or "" for none."""
    serves = objective_fit.judge(ticket, objectives)[1]
    return str(serves["id"]) if serves else ""


def objective_load(
    work: SelfWork,
    objectives: dict[str, Any],
    tickets: list[dict[str, Any]],
    passes: list[dict[str, Any]],
) -> dict[str, int]:
    """Each open objective's work so far: its running tickets and research, plus its
    starts this session (``objective_starts``, read now so starts earlier in this pass
    count). Self-work's next start goes to the objective with the least."""
    with work.store.read() as db:
        session = work.store.setting(db, "self_work_state").get("session") or {}
    starts = session.get("objective_starts") or {}
    load: dict[str, int] = {}
    for item in objectives_store.open_items(objectives or {"items": []}):
        load[item["id"]] = int(starts.get(item["id"]) or 0)
    for ticket in tickets:
        goal = str(ticket.get("objective_id") or "")
        if ticket.get("claim") and goal in load:
            load[goal] += 1
    for run in passes:
        goal = str(run.get("objective") or "")
        if run.get("kind") == "research" and goal in load:
            load[goal] += 1
    return load


def objective_for(work: SelfWork, angle: int | str) -> dict[str, Any] | None:
    """The open objective an objective research angle is for, read now."""
    # Imported here: rem_self_work imports this module.
    from gofer.ui.rem_self_work import OBJECTIVE_ANGLE

    if not isinstance(angle, str):
        return None
    with work.store.read() as db:
        listed = objectives_store.read(db, work.store)
    return objectives_store.served(listed, angle.removeprefix(OBJECTIVE_ANGLE))


def begin_research(
    work: SelfWork,
    target: str,
    angle: int | str,
    config: dict[str, Any],
    tickets: list[dict[str, Any]],
    *,
    board: bool = True,
    auto: bool = False,
) -> bool:
    # Imported here: rem_self_work imports this module.
    from gofer.ui.rem_self_work import (
        OBJECTIVE_FOCUS,
        PROPOSAL_FORMAT,
        RESEARCH_ANGLES,
        objective_research,
        objective_title,
        work_order,
    )

    goal = objective_for(work, angle)
    if isinstance(angle, str) and goal is None:
        # The objective was checked off or removed a moment ago.
        return False
    # The design and module depth angle starts from the churn hotspots: git, no model.
    depth, hot = depth_brief(work, target, angle, board=board)
    if not board:
        recipe = ideas_recipe(target, angle, goal)
        if depth:
            recipe = recipe.model_copy(update={"prompt": f"{depth}\n{recipe.prompt}"})
        return start_research(work, target, angle, config, recipe, hotspots=hot)
    name = Path(target).name
    title, focus = (objective_title(goal), OBJECTIVE_FOCUS) if goal else RESEARCH_ANGLES[int(angle)]
    # The decision index sits next to the board, so proposals can name what they
    # would contradict (and then wait for the user). It lists every plan's answers too:
    # the guard catches a contradicted fact only when a proposal names it.
    with work.store.read() as db:
        decided = decisions.for_prompt(decisions.read(db, work.store), [target], every_plan=True)
        assigning = assigning_brief(work, db)
    listed = [
        {
            "ticket_id": t["id"],
            "key": f"REM-{t['number']}",
            "title": t["title"],
            "status": t["status"],
        }
        for t in sorted((t for t in tickets if t.get("project_dir") == target), key=work_order)[:80]
    ]
    recipe = Recipe(
        title=title.format(name=name)[:160],
        type="research",
        project_dir=target,
        prompt=(
            (objective_research(goal, name) if goal else "")
            + (f"{depth}\n" if depth else "")
            + f"The user is away. Review the backlog below and look for {focus} in "
            f"{name}, and only {name}. Read the project's own documents, roadmap, recent "
            "commits and Second Brain notes first. Compare with similar products where you "
            "can cite a source. "
            "Save one short report with what you found.\n"
            "Only propose what fits the product's direction and isn't on the board already. "
            + (
                "Your proposals may be approved without the user reading them first and "
                "then worked on, so propose only work you would stand behind. Never start "
                "building them here. "
                if auto
                else "Your proposals wait for the user's approval, so never start building them. "
            )
            + "Name tickets on this board that describe the same work as duplicates.\n"
            + assigning
            + f"{PROPOSAL_FORMAT}\nBoard:\n{encode(listed)}"
            # Named as the worker's decisions rule names them; the background
            # then leaves out the copy of this list (rem_home._worker_background).
            + (f"\nproject_decisions:\n{encode(decided)}" if decided else "")
        ),
        acceptance_criteria=[
            Criterion(
                description="Backs each proposal with evidence from the project or a source",
                authored_by="rem_recommended",
            ),
            Criterion(
                description="Gives each proposal one to three done_when statements a "
                "reviewer can check, such as a command that passes or a screen that shows "
                "a named thing, never 'works well' or 'is cleaner'",
                authored_by="rem_recommended",
            ),
            Criterion(
                description="Ends with the required JSON block of proposals and duplicates",
                authored_by="rem_recommended",
            ),
            *(
                [
                    Criterion(
                        description=f"Proposes at most {design_depth.MAX_DEEPENING} "
                        "deepening tickets, each backed by the deletion test and with a "
                        "before and after interface sketch",
                        authored_by="rem_recommended",
                    )
                ]
                if depth
                else []
            ),
        ],
    )
    return start_research(work, target, angle, config, recipe, board=True, auto=auto, hotspots=hot)


def assigning_brief(work: SelfWork, db: sqlite3.Connection) -> str:
    """With several Rems, who this research is for and who else there is, so a proposal
    can name the Rem its ticket goes to (assignee_id). "" with only the default Rem."""
    listed = rems.everyone(db, work.store)
    if len(listed) < 2:
        return ""
    enabled = {
        str(item["id"]): rems.enabled_projects(db, work.store, str(item["id"])) for item in listed
    }
    me = rems.persona(work.rem_id, listed, enabled)
    brief = {
        key: me[key]
        for key in ("name", "what_you_are_for", "other_rems", "your_tickets_go_to")
        if me.get(key)
    }
    return (
        f"This research is for {me['name']}, one of the user's Rems:\n{encode(brief)}\n"
        "A proposal's ticket goes to the Rem in your_tickets_go_to when it is set, else "
        f'to {me["name"]}. Omit "assignee_id" for your own work, even when another Rem '
        'shares the project. Set "assignee_id" to an id from other_rems only when '
        "your instructions direct the ticket to that Rem or the work belongs in a "
        "project that Rem handles instead.\n"
    )


def depth_brief(
    work: SelfWork, target: str, angle: int | str, *, board: bool
) -> tuple[str, list[str]]:
    """The design and module depth prompt lines and its ranked files; ("", []) for
    other angles. Ranked on the landing branch's tip, the commit the run records."""
    # Imported here: rem_self_work imports this module.
    from gofer.ui.rem_self_work import DEPTH_ANGLE

    if angle != DEPTH_ANGLE:
        return "", []
    branch, commit = research_start.project_commit(target, work.home.integration_branch(target))
    rows = design_depth.hotspots(target, commit, work.clock())
    return design_depth.research_brief(rows, branch, board=board), [r["path"] for r in rows]


def ideas_recipe(target: str, angle: int | str, goal: dict[str, Any] | None = None) -> Recipe:
    """Research with the board off: no tickets are shown or made, ideas go to the report."""
    # Imported here: rem_self_work imports this module.
    from gofer.ui.rem_self_work import (
        IDEAS_FORMAT,
        OBJECTIVE_FOCUS,
        RESEARCH_ANGLES,
        objective_research,
        objective_title,
    )

    name = Path(target).name
    title, focus = (objective_title(goal), OBJECTIVE_FOCUS) if goal else RESEARCH_ANGLES[int(angle)]
    return Recipe(
        title=title.format(name=name)[:160],
        type="research",
        project_dir=target,
        prompt=(
            (objective_research(goal, name) if goal else "")
            + f"The user is away. Look for {focus} in {name}, and only {name}. Read the "
            "project's own documents, roadmap, recent commits and Second Brain notes first. "
            "Compare with similar products where you can cite a source. "
            "Save one short report with what you found and the ideas worth doing, best "
            "first.\nThe user doesn't use a ticket board, so your report is where these "
            "ideas are kept. Only suggest what fits the product's direction. Never start "
            "building them: the user decides.\n"
            f"{IDEAS_FORMAT}"
        ),
        acceptance_criteria=[
            Criterion(
                description="Backs each idea with evidence from the project or a source",
                authored_by="rem_recommended",
            ),
            Criterion(
                description="Ends with the required JSON block of ideas",
                authored_by="rem_recommended",
            ),
        ],
    )


def start_research(
    work: SelfWork,
    target: str,
    angle: int | str,
    config: dict[str, Any],
    recipe: Recipe,
    *,
    board: bool = False,
    auto: bool = False,
    hotspots: list[str] | None = None,
) -> bool:
    # Imported here: rem_self_work imports this module.
    from gofer.ui.rem_self_work import (
        DEPTH_ANGLE,
        OBJECTIVE_ANGLE,
        count_objective_start,
        guided,
    )

    name = Path(target).name
    key = f"{target}#{angle}"
    try:
        work.home.authorize(config, recipe.model_dump())
    except ValueError as exc:
        finish_research_target(work, key, note=f"Couldn't research {name}: {exc}")
        return False
    # Outside the transaction: git may take a moment.
    branch, commit = research_start.project_commit(target, work.home.integration_branch(target))
    # Start where the last round of this project and angle stopped. An objective's
    # research continues from that objective's last report. Finding it reads many runs
    # and tickets, so it reads a snapshot, which never makes a write wait; a snapshot a
    # moment old only changes the brief's text. The write below checks the session again.
    with work.store.read() as db:
        session = work.store.setting(db, "self_work_state").get("session")
        if not session or key in session.get("researched", []):
            return False
        previous = research_start.last_report(db, target, angle, recipe.title)
        closed = (
            research_start.recently_closed(
                read_tickets(db, "done", "cancelled"), target, work.clock()
            )
            if board
            else []
        )
    start = research_start.brief(commit, previous, closed, branch)
    if start:
        recipe = recipe.model_copy(update={"prompt": f"{recipe.prompt}\n\n{start}"})
    with work.store.connect() as db:
        state = work.store.setting(db, "self_work_state")
        session = state.get("session")
        if not session or key in session.get("researched", []):
            return False
        objectives = objectives_store.read(db, work.store)
        goal = (
            objectives_store.served(objectives, angle.removeprefix(OBJECTIVE_ANGLE))
            if isinstance(angle, str)
            else None
        )
        if isinstance(angle, str) and goal is None:
            return False
        task = work.store.add_task(db, guided(recipe, objectives, "research" if board else "ideas"))
        # Each round researches a project and angle again, as a run of its own.
        occurrence = f"{round_prefix(session)}{key}"
        run = work.store.add_run(db, task, occurrence, config, announce=False)
        work._pin_account(run)
        run["self_work"] = {
            "kind": "research",
            "target": target,
            "angle": angle,
            # The next round of this project and angle starts from here: dev's tip
            # when the project has dev, else the checkout's HEAD.
            "commit": commit,
            "branch": branch,
            "objectives_revision": objectives["revision"],
            **work._round(),
        }
        if goal:
            # The task card names the objective this research looks for work on.
            run["objective"] = goal
        work.store.put(db, "runs", run)
        task["next_occurrence_at"] = None
        work.store.put(db, "tasks", task)
        work._announce(
            db,
            run,
            f"Started “{recipe.title}” while you were away. Auto-approval is on, so "
            "tickets it finds go to Backlog already approved."
            if board and auto
            else f"Started “{recipe.title}” while you were away. Any tickets it proposes "
            "wait in Backlog for your approval."
            if board
            else f"Started “{recipe.title}” while you were away. The board is off, so "
            "its ideas go to the report instead of becoming tickets.",
        )
        session.setdefault("researched", []).append(key)
        if goal:
            count_objective_start(session, goal["id"])
        if not board:
            state.setdefault("ideas_researched", {})[key] = work.clock().isoformat()
        state.setdefault("passes", []).append(
            {
                "kind": "research",
                "run_id": run["id"],
                "task_id": task["id"],
                "thread_id": run["thread_id"],
                "title": recipe.title,
                "target": target,
                "key": key,
                "session_id": session["id"],
                # Whether it was shown the board and may propose tickets.
                "board": board,
                # The objective it looks for work on; its proposals serve it.
                "objective": goal["id"] if goal else "",
                # Design and module depth: its proposals become deepening tickets, and
                # the ranked files help find which files each one changes.
                "deepening": angle == DEPTH_ANGLE,
                "hotspots": list(hotspots or []),
            }
        )
        work.store.set_setting(db, "self_work_state", state)
    return True


def finish_research_target(work: SelfWork, key: str, *, note: str) -> None:
    with work.store.connect() as db:
        state = work.store.setting(db, "self_work_state")
        if state.get("session"):
            state["session"].setdefault("researched", []).append(key)
            work.store.set_setting(db, "self_work_state", state)
        add_report(db, "note", text=note[:700])
