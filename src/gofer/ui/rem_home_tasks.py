"""Rem's task commands: create, edit, pause, resume, wake, Run there, retry review, follow-up.

Each command takes the ``RemHome`` it acts for (``home``). A command that can start work
or change what a task runs checks ``home.authorize`` before it saves anything. ``RemHome``
keeps short methods of the same names for the server, the phone, Rem's chat and self-work.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from gofer.ui import rem_home_sleep as sleeping
from gofer.ui.rem_home_models import (
    ACTIVE,
    Recipe,
    RemConflict,
    Schedule,
    now,
    read_only_recipe,
    saved_schedule,
)
from gofer.ui.rem_home_store import begin_cycle, encode, note_gap
from gofer.ui.rem_placement import pinned_computer
from gofer.ui.rem_self_work import self_started, user_resumed
from gofer.utils.logging import get_logger

if TYPE_CHECKING:
    from gofer.ui.rem_home import RemHome

log = get_logger(__name__)

PROMPT_LIMIT = 100000
MAX_FOLLOW_UPS = 5


def follow_up_prompt(base: str, follow_ups: list[str]) -> str:
    """The task goal plus recent follow-ups, dropping the oldest to fit the limit."""
    kept = list(follow_ups)
    while kept:
        label = "User follow-up:" if len(kept) == 1 else "User follow-ups, oldest first:"
        prompt = base + f"\n\n{label}\n" + "\n\n".join(kept)
        if len(prompt) <= PROMPT_LIMIT:
            return prompt
        kept.pop(0)
    raise ValueError("The task goal is too long to add a follow-up. Edit the task first.")


def check_pin(home: RemHome, recipe: dict[str, Any]) -> None:
    """Refuse a task pinned to another computer that only this computer can run."""
    computer = recipe.get("computer")
    if computer and computer != home.computer_id() and not read_only_recipe(recipe):
        raise ValueError(
            "Only research and conversation tasks can run on another computer for now; "
            f"a {recipe.get('type') or 'task'} task changes files, so it runs on this computer"
        )


def create_task(
    home: RemHome, payload: dict[str, Any], *, remote_origin: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Create a task and queue its first run when it starts now.

    ``remote_origin`` names the paired desktop that handed this task over
    (gofer.ui.rem_remote_tasks). It is saved with the run in the same write, so the
    run never waits for a worker as the user's own.
    """
    recipe = Recipe.model_validate({k: v for k, v in payload.items() if k != "request_id"})
    with home.store.connect() as db:
        config = home.store.setting(db, "config")
    check_pin(home, recipe.model_dump())
    home.authorize(config, recipe.model_dump())

    def operation(db: sqlite3.Connection) -> dict[str, Any]:
        task = home.store.add_task(db, recipe)
        if home.store.starts_now(recipe):
            run = home.store.add_run(db, task, f"create:{payload['request_id']}", config)
            if remote_origin is not None and not run.get("remote_origin"):
                run["remote_origin"] = remote_origin
                home.store.put(db, "runs", run)
            task["next_occurrence_at"] = None
            home.store.put(db, "tasks", task)
        return {"task": home.store.task_view(db, task)}

    return home.store.command("task.create", payload, operation)


def edit_task(
    home: RemHome,
    identity: str,
    payload: dict[str, Any],
    action: str,
    *,
    context: dict[str, Any] | None = None,
    db: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    if action == "edit":
        if db is None:
            with home.store.read() as reader:
                task = home.store.get(reader, "tasks", identity)
                config = home.store.setting(reader, "config")
        else:
            task = home.store.get(db, "tasks", identity)
            config = home.store.setting(db, "config")
        recipe = Recipe.model_validate(
            {
                k: payload.get(k, task.get(k))
                for k in Recipe.model_fields
                if k in payload or k in task
            },
            context=saved_schedule(task),
        )
        check_pin(home, recipe.model_dump())
        home.authorize(config, recipe.model_dump())
    result = home.store.mutate_task(identity, payload, action, context=context, db=db)
    if action == "edit" and payload.get("enabled") is True:
        # Resume schedule undoes Switch over on every route: the window, the CLI, the
        # phone and Rem's chat. Inside a caller's transaction (Rem's chat) it is only
        # recorded; the trigger turns off once that commits (settle_workflow_switches).
        from gofer.ui import rem_task_workflow

        if rem_task_workflow.undo_switch(home.store, identity, home.data_dir, db=db):
            if db is None:
                with home.store.read() as reader:
                    task = home.store.get(reader, "tasks", identity)
                    result = {**result, "task": home.store.task_view(reader, task)}
            else:
                task = home.store.get(db, "tasks", identity)
                result = {**result, "task": home.store.task_view(db, task)}
    return result


def settle_workflow_switches(home: RemHome) -> None:
    """Turn off the triggers of switches that resumed tasks undid in a transaction."""
    from gofer.ui import rem_task_workflow

    try:
        rem_task_workflow.settle_switches(home.store, home.data_dir)
    except Exception:  # noqa: BLE001 - retried on the next tick
        log.exception("Could not turn off a switched-over workflow's trigger")


def task_workflow(home: RemHome, identity: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Make it a workflow (``draft``), and Switch over (``preview``, then ``switch``).

    Only the user's own requests get here: agent tokens can't write to ``/api/rem/``,
    and Rem's chat has no control for it, so nothing switches without the user.
    """
    from gofer.ui import rem_task_workflow

    action = payload.get("action")
    if action == "draft":
        with home.store.read() as reader:
            task = home.store.get(reader, "tasks", identity)
            config = home.store.setting(reader, "config")
        if task.get("deleted_at"):
            raise KeyError(identity)
        home.authorize(config, {k: task.get(k) for k in Recipe.model_fields if k in task})
        return rem_task_workflow.start_draft(home.store, identity, payload, config, "Raticode")
    if action == "preview":
        return rem_task_workflow.preview(home.store, identity, home.data_dir)
    if action == "switch":
        return rem_task_workflow.switch_over(
            home.store,
            identity,
            payload,
            home.data_dir,
            pause=lambda task_id: home.edit_task(
                task_id,
                {"request_id": f"workflow-switch:{uuid4()}", "cancel_current": False},
                "pause",
            ),
        )
    raise ValueError("Unknown workflow action")


def pause_run(
    home: RemHome, identity: str, payload: dict[str, Any], *, db: sqlite3.Connection | None = None
) -> dict[str, Any]:
    """Pause a running or waiting run. Its turn stops; its thread and worktree stay."""
    return home.store.mutate_run(identity, payload, "pause", db=db)


def resume_run(
    home: RemHome,
    identity: str,
    payload: dict[str, Any],
    *,
    by: str = "user",
    db: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    """Resume a paused run in its own thread: the same run, never a fresh one."""

    def operation(db: sqlite3.Connection) -> dict[str, Any]:
        run = home.store.get(db, "runs", identity)
        config = home.store.setting(db, "config")
        if run["state"] == "paused":
            recipe = dict(run.get("pending_recipe") or run["recipe"])
            task = home.store.get(db, "tasks", run["task_id"])
            recipe["project_dir"] = home.store.edited_project(db, run, task) or recipe.get(
                "project_dir"
            )
            home.authorize(config, recipe)
        return {"run": home.store.resume_paused(db, run, config, by=by)}

    return home.store.command(f"run.resume:{identity}", payload, operation, db=db)


def requeue_edited(home: RemHome, identity: str) -> None:
    """Queue a run whose recipe was edited mid-turn, checked in the same write.

    Between the worker's read and this write the run can be stopped; the stop
    wins, and the dispatcher finishes it as stopped instead of running the edit.
    """
    with home.store.connect() as db:
        run = home.store.get(db, "runs", identity)
        if run["state"] not in ACTIVE - {"cancelling"} or not run.get("pending_recipe"):
            return
        run.update(state="queued", active_turn_id=None, active_thread_id=None)
        home.store.put(db, "runs", run)
        home.store.event(db, "run.changed", {"run_id": identity, "state": "queued"})


def wake_run(
    home: RemHome, identity: str, payload: dict[str, Any], *, db: sqlite3.Connection | None = None
) -> dict[str, Any]:
    """Wake a sleeping run now (Wake now). Its worker resumes once a worker is free."""

    def operation(db: sqlite3.Connection) -> dict[str, Any]:
        run = home.store.get(db, "runs", identity)
        if not sleeping.wake_now(run, datetime.now(UTC)):
            if run["state"] in ACTIVE:
                # Already awake or about to be; a repeated tap changes nothing.
                return {"run": run}
            raise RemConflict("Only a sleeping task can be woken")
        run["waiting_reason"] = None
        home.store.put(db, "runs", run)
        home.store.event(db, "run.changed", {"run_id": identity, "state": run["state"]})
        return {"run": run}

    return home.store.command(f"run.wake:{identity}", payload, operation, db=db)


def run_there(
    home: RemHome, identity: str, payload: dict[str, Any], *, db: sqlite3.Connection | None = None
) -> dict[str, Any]:
    """Run a waiting task on the paired desktop its suggestion names (Run there).

    Only the user's pick does this: nothing starts on a paired desktop without it.
    The run must still be queued with a suggestion that offers a pick, for the same
    computer (``computer_id``, which defaults to the suggested one). The pick pins
    the run to that desktop, so Rem's tick hands it over there with
    ``chosen_by: user`` (gofer.ui.rem_remote_tasks), and makes it the user's own
    start, so self-work pacing and daily caps don't count it.
    """
    wanted = payload.get("computer_id")
    if wanted is not None and (not isinstance(wanted, str) or not 0 < len(wanted) <= 128):
        raise ValueError("computer_id must be a computer ID from the suggestion")

    def operation(db: sqlite3.Connection) -> dict[str, Any]:
        run = home.store.get(db, "runs", identity)
        suggestion = run.get("suggestion")
        if run["state"] != "queued" or run.get("remote") or pinned_computer(run):
            raise RemConflict("Only a task waiting to start can be sent to another computer")
        if not isinstance(suggestion, dict) or not suggestion.get("pick"):
            raise RemConflict("No paired desktop has room for this task now")
        computer = str(suggestion.get("computer_id") or "")
        if wanted and wanted != computer:
            raise RemConflict(
                f"{suggestion.get('computer_name') or 'That computer'} is the one with room "
                "for this task now"
            )
        recipe = {**run["recipe"], "computer": computer}
        check_pin(home, recipe)
        name = str(suggestion.get("computer_name") or "the other computer")
        run["recipe"] = recipe
        if run.get("self_work"):
            # The user's own start from here on: self-work pacing and caps skip it.
            run["self_work"] = {**run["self_work"], "origin": "user"}
        run["run_there"] = {
            "computer_id": computer,
            "computer_name": name,
            "chosen_by": "user",
            "picked_at": now(),
        }
        run["suggestion"] = None
        run["waiting_reason"] = f"Starting on {name}"
        home.store.put(db, "runs", run)
        home.store.event(db, "run.changed", {"run_id": identity, "state": run["state"]})
        return {"run": run}

    return home.store.command(f"run.run_there:{identity}", payload, operation, db=db)


def retry_review(
    home: RemHome, identity: str, payload: dict[str, Any], *, db: sqlite3.Connection | None = None
) -> dict[str, Any]:
    """Resume a failed review with the saved worker result and existing work thread."""

    def operation(db: sqlite3.Connection) -> dict[str, Any]:
        run = home.store.get(db, "runs", identity)
        task = home.store.get(db, "tasks", run["task_id"])
        if task.get("deleted_at"):
            raise ValueError("This task was deleted")
        if not home.store.interrupted_review(run):
            raise RemConflict("This run does not have an interrupted review to retry")
        if run["recipe"].get("revision") != task["revision"]:
            raise RemConflict("The task changed. Run its current version for fresh checks.")
        config = home.store.setting(db, "config")
        home.authorize(config, run["recipe"])
        home.store.queue_review(db, run, config)
        return {"run": run}

    return home.store.command(f"run.retry_review:{identity}", payload, operation, db=db)


def instruct(
    home: RemHome,
    thread_id: str,
    payload: dict[str, Any],
    *,
    notify: bool = True,
    context: dict[str, Any] | None = None,
    recipe_patch: dict[str, Any] | None = None,
    resumed_by: str | None = None,
    db: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    """Keep follow-up work in the managed lifecycle, including fresh review.

    A follow-up that restarts a paused, blocked or cancelled run records who resumed
    it: ``resumed_by``, or else Rem for its own self-work follow-ups and the user
    otherwise. A run the user already resumed stays the user's. Self-work the user
    resumed is theirs: self-work's thread limit never pauses it and it waits for a
    worker like the user's other tasks.
    """
    if set(payload) - {"request_id", "body"}:
        raise ValueError("Unknown instruction fields")
    body = payload.get("body")
    if not isinstance(body, str) or not body.strip() or len(body) > 20000:
        raise ValueError("Write an instruction of at most 20,000 characters")

    def operation(db: sqlite3.Connection) -> dict[str, Any]:
        if context is None:
            # Rem's own follow-ups carry their context; only the user's words count.
            home._note_prompt(db)
        thread = home.store.get(db, "threads", thread_id)
        run = home.store.get(db, "runs", thread["managedRunId"])
        task = home.store.get(db, "tasks", run["task_id"])
        if task.get("deleted_at"):
            raise ValueError("This task was deleted")
        config = home.store.setting(db, "config")
        stopped = run["state"] in {"blocked", "cancelled", "paused"}
        source = (
            (run.get("pending_recipe") or run["recipe"])
            if stopped or run["state"] in ACTIVE
            else task
        )
        recipe = {k: source[k] for k in Recipe.model_fields if k in source}
        previous_project = run["recipe"].get("project_dir")
        if stopped and (edited := home.store.edited_project(db, run, task)):
            recipe["project_dir"] = edited
        patch = dict(recipe_patch or {})
        if set(patch) - set(Recipe.model_fields):
            raise ValueError("Unknown follow-up task fields")
        # A thread works in one folder. Work moved to another project, by this patch
        # or by an edit since the run, continues in a new thread there, such as
        # implementing what a research task proposed.
        changed_kind = patch.get("type", recipe["type"]) != recipe["type"]
        recipe.update(patch)
        moved = recipe.get("project_dir") != previous_project
        if changed_kind:
            recipe["prompt"] = body.strip()
            recipe["execution_mode"] = "work"
            recipe["acceptance_criteria"] = patch.get("acceptance_criteria", [])
            base, follow_ups = recipe["prompt"], []
        else:
            # Keep the original goal plus a bounded list of recent follow-ups
            # instead of appending to an ever-growing prompt.
            base = (
                patch["prompt"]
                if "prompt" in patch
                else source.get("base_prompt") or source["prompt"]
            )
            previous = [] if "prompt" in patch else list(source.get("follow_ups") or [])
            follow_ups = [*previous, body.strip()][-MAX_FOLLOW_UPS:]
            recipe["prompt"] = follow_up_prompt(base, follow_ups)
        updated = Recipe.model_validate(recipe, context=saved_schedule(source)).model_dump()
        # What this follow-up will run, never the saved task: a follow-up that names a
        # usable project was refused for the folder it replaces.
        home.authorize(config, updated)
        # A repeating task changes only through an explicit task update. A
        # follow-up's patch applies to this run, so a one-off question asked
        # in a nightly task's thread can't replace what runs each night.
        saves_patch = bool(patch) and Schedule.saved(task["schedule"]).kind == "once"
        if saves_patch:
            task.update(updated, revision=task["revision"] + 1)
            task.update(base_prompt=base, follow_ups=follow_ups)
            if "schedule" in patch:
                task["schedule_revision"] += 1
                task["next_occurrence_at"] = Schedule.saved(task["schedule"]).next(
                    datetime.now(UTC), initial=True
                )
            home.store.put(db, "tasks", task)
            db.execute(
                "INSERT INTO revisions VALUES(?,?,?)",
                (task["id"], task["revision"], encode(task)),
            )
            updated["revision"] = task["revision"]
        for key in ("id", "revision"):
            if key in source and not (key == "revision" and saves_patch):
                updated[key] = source[key]
        if source.get("delegation_context"):
            updated["delegation_context"] = source["delegation_context"]
        if context:
            updated["delegation_context"] = context
        updated.update(base_prompt=base, follow_ups=follow_ups)
        # Rem's own follow-up is its message to the worker. A message the user
        # typed in the thread is the worker's next prompt as it stands: Rem
        # used to add "Please continue with the user's latest instruction."
        # after it, which read as Rem talking over the user.
        follow_up_message = body.strip() if context else None

        def user_prompts(pending: list[str]) -> list[str]:
            if context:
                # Rem's message comes last; earlier user messages stay where they are.
                return []
            return [*pending, payload["request_id"]][-MAX_FOLLOW_UPS:]

        if run["state"] in ACTIVE:
            if run["state"] == "cancelling":
                raise RemConflict("Wait for this run to stop before sending a follow-up")
            # Follow-ups are occurrence-specific; recurring task definitions
            # remain under the explicit task editor's control.
            run.update(
                epoch=run["epoch"] + 1,
                pending_recipe=updated,
                follow_up_message=follow_up_message,
                user_prompts=user_prompts(list(run.get("user_prompts") or [])),
            )
            run["criteria"] = [
                {"id": c["id"], "result": "unknown"} for c in updated["acceptance_criteria"]
            ]
            home.store.put(db, "runs", run)
        elif run["state"] in {"blocked", "cancelled", "paused"}:
            # A follow-up on a paused run resumes it in the same thread with this message.
            by = resumed_by or ("rem" if (context or {}).get("self_work") else "user")
            if user_resumed(run):
                # The user resumed it, so it stays theirs whoever follows up now.
                by = "user"
            paused = run.pop("paused", None)
            if paused is not None:
                note_gap(run, paused.get("at"))
            if paused is not None or self_started(run):
                run["resumed"] = {"at": now(), "by": by, "from": "follow_up"}
            home.store.refuse_busy_task(db, run)
            run.update(
                recipe={**run["recipe"], **updated},
                follow_up_message=follow_up_message,
                user_prompts=user_prompts([]),
            )
            # A follow-up is a fresh worker turn, never restart recovery.
            begin_cycle(run, "work", config=config)
            home.store.restore_self_work_pass(db, run)
            if moved:
                run["project_revision"] = task["revision"]
                home.store.start_in_project(db, run, previous_project)
            home.store.put(db, "runs", run)
        else:
            run = home.store.add_run(
                db,
                {**task, **updated},
                f"manual:{payload['request_id']}",
                config,
                # A new project gets a new thread; add_run picks one when unset.
                thread_id=None if moved else run["thread_id"],
                # The follow-up's own message below, or Rem's reply, carries
                # the card; a second "Started" notice showed the task twice.
                announce=False,
            )
            if not context and run.get("occurrence") == f"manual:{payload['request_id']}":
                run["user_prompts"] = user_prompts([])
                home.store.put(db, "runs", run)
        if not context:
            db.execute(
                "INSERT OR IGNORE INTO thread_messages(thread,id,body) VALUES(?,?,?)",
                (
                    run["thread_id"],
                    payload["request_id"],
                    encode(
                        {
                            "id": payload["request_id"],
                            "role": "user",
                            "sender": "user",
                            "body": body.strip(),
                            "createdAt": now(),
                        }
                    ),
                ),
            )
        if notify:
            home.store.message(
                db, "I’ll follow up and check the result.", work=home.store.work(run)
            )
        return {"run": run}

    return home.store.command(f"thread.instruct:{thread_id}", payload, operation, db=db)
