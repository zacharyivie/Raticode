"""Run one Rem worker or review turn's provider stream on a job thread.

``RemHome._turn`` prepares a turn: it admits it, writes Rem's message, builds the
instructions, the workflow options with the turn's limits, the scratch folder and the
permission mode. It then hands them to a ``TurnRunner``, starts ``TurnRunner.worker`` as
a chat job and waits on the runner's ``finished``, ``failures``, ``events`` and
``activity`` in ``RemHome._await_turn``.

The runner steers the turn, streams the provider's events into the thread, and removes
the turn's scratch and background folders, all but their kept evidence folder, before
it says it finished. It reads
``home.source``, ``home.steering`` and ``home.store`` when it uses them, so a test or a
restart that replaces one on the home is the one the turn uses.
"""

from __future__ import annotations

import asyncio
import shutil
import sqlite3
import threading
import time
from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing
from pathlib import Path
from typing import TYPE_CHECKING, Any

from gofer.subscriptions.acp_providers import ACP_PROVIDERS
from gofer.subscriptions.cli_providers import ADDITIONAL_PROVIDERS
from gofer.ui import rem_home_sleep as sleeping
from gofer.ui.chat_sessions import ResendRequired
from gofer.ui.rem_home_artifacts import artifact_tools
from gofer.ui.rem_home_device import device_tools
from gofer.ui.rem_home_models import now
from gofer.ui.rem_home_store import database_busy
from gofer.ui.report_themes import write_rules_file
from gofer.ui.scratch_cleanup import clear_turn_scratch
from gofer.utils.logging import get_logger

if TYPE_CHECKING:
    from gofer.ui.rem_home import RemHome

log = get_logger(__name__)

# Reviewers with no scratch folder that can still open a file in Raticode's data folder:
# Cursor, Copilot and OpenCode are granted the data folder (chat.py's trust_data_dir),
# and Grok reads the whole disk. Antigravity is only granted the project, so its
# reviews keep the report rules in their instructions.
RULES_FILE_READERS = ADDITIONAL_PROVIDERS | ACP_PROVIDERS

# At a turn's end, how long its unsaved thread entries keep waiting for a busy database.
SETTLE_SECONDS = 60
# After the database was busy mid-turn, how long entries wait before the next try, so a
# stuck write doesn't stall the turn's stream on every event.
BUSY_PAUSE_SECONDS = 10.0


class TurnRunner:
    """One worker or review turn, from steering to the worker thread's cleanup."""

    def __init__(
        self,
        home: RemHome,
        run: dict[str, Any],
        role: str,
        cancel: threading.Event,
        *,
        identity: str,
        turn_id: str,
        config: dict[str, Any],
        messages: list[dict[str, Any]],
        instructions: str,
        workflow: dict[str, Any],
        root: Path,
        permission: str | None,
        scratch: Path | None,
        evidence: Path | None,
        background_dir: Path | None,
    ) -> None:
        self.home = home
        self.run = run
        self.role = role
        self.cancel = cancel
        self.identity = identity
        self.turn_id = turn_id
        self.config = config
        self.provider = config.get("provider", "codex")
        self.messages = messages
        self.instructions = instructions
        self.workflow = workflow
        self.root = root
        self.permission = permission
        self.scratch = scratch
        self.evidence = evidence
        self.background_dir = background_dir
        # What RemHome._await_turn watches while the worker thread runs.
        self.events: list[dict[str, Any]] = []
        self.activity = [time.monotonic()]
        self.finished = threading.Event()
        self.failures: list[Exception] = []
        # Thread entries waiting to be saved: thoughts in batches, then the turn's end.
        self._thoughts: list[dict[str, Any]] = []
        self._flushed = time.monotonic()
        # After the database was busy, entries wait here until then before another try.
        self._busy_until = 0.0
        self._turn = home.steering.begin(
            identity,
            turn_id,
            self.provider,
            config.get("model", "cli-default"),
            data_dir=home.data_dir,
        )
        self._account = home._run_account(run, config, self.provider)

    def _flush(self, *, settle: bool = False) -> None:
        """Save the thread entries waiting in ``_thoughts``, in order, in one write.

        Batched so long turns don't take a write lock per event. While another write holds
        Rem's database past the store's own retries, the entries stay here and a later
        flush saves them, so the turn goes on and nothing it said is lost. ``settle``, at
        the end of the turn, keeps trying for up to ``SETTLE_SECONDS``.
        """
        deadline = time.monotonic() + SETTLE_SECONDS
        pause = 0.5
        while self._thoughts:
            batch = list(self._thoughts)
            try:
                self.home.store.append_threads(self.identity, batch)
            except sqlite3.OperationalError as exc:
                if not database_busy(exc):
                    raise
                if not settle:
                    log.info(
                        "Rem worker turn %s keeps %d thread entries to save once Rem's "
                        "database is free (%s)",
                        self.turn_id,
                        len(batch),
                        exc,
                    )
                    self._busy_until = time.monotonic() + BUSY_PAUSE_SECONDS
                    break
                if time.monotonic() >= deadline:
                    log.warning(
                        "Rem worker turn %s couldn't save %d thread entries: Rem's database "
                        "stayed busy for %d s",
                        self.turn_id,
                        len(batch),
                        SETTLE_SECONDS,
                    )
                    break
                time.sleep(pause)
                pause = min(pause * 2, 5.0)
                continue
            del self._thoughts[: len(batch)]
        self._flushed = time.monotonic()

    def _keep(self, entry: dict[str, Any]) -> None:
        """Queue a thread entry and save the queue, unless the database was just busy."""
        self._thoughts.append(entry)
        due = len(self._thoughts) >= 20 or time.monotonic() - self._flushed > 1
        if entry.get("kind") != "thought" or due:
            if time.monotonic() >= self._busy_until:
                self._flush()

    async def _managed_source(self, **options: Any) -> AsyncGenerator[dict[str, Any], None]:
        home, run, role = self.home, self.run, self.role
        reply_until = 0.0

        def asked(command: bool) -> None:
            nonlocal reply_until
            reply_until = time.monotonic() + (300 if command else 120)

        with (
            artifact_tools(home, run, role) as artifact,
            sleeping.sleep_tools(
                home, {**run, "active_turn_id": self.turn_id}, role, on_question=asked
            ) as waiter,
            device_tools(home, run, role) as device,
        ):
            granted = [server for server in (artifact, waiter, device) if server]
            if artifact:
                options["trusted_rem_artifacts_url"] = artifact["url"]
            if waiter:
                options["trusted_rem_wait_url"] = waiter["url"]
            if device:
                options["trusted_rem_device_test_url"] = device["url"]
            if granted:
                options["workflow"] = dict(options["workflow"])
                selected = dict(options["workflow"]["remResources"])
                selected["mcpServers"] = [*selected.get("mcpServers", []), *granted]
                options["workflow"]["remResources"] = selected
            async with aclosing(home.source(**options)) as source:
                async for event in source:
                    # A provider can finish immediately after asking. Leave the turn open
                    # for the remainder of the reply window. Steering or Stop wakes it.
                    if event.get("type") == "final":
                        while (
                            time.monotonic() < reply_until and not options["cancel_event"].is_set()
                        ):
                            await asyncio.sleep(0.1)
                    yield event

    async def _execute(self, emit: Callable[[dict[str, Any]], None]) -> None:
        home, run, role = self.home, self.run, self.role
        identity, turn_id, recipe = self.identity, self.turn_id, run["recipe"]
        config, provider, scratch, workflow = (
            self.config,
            self.provider,
            self.scratch,
            self.workflow,
        )
        # Antigravity's file tools reach only the project, even with a scratch folder.
        reads_scratch = scratch is not None and provider != "antigravity"
        if role == "verify" and (reads_scratch or provider in RULES_FILE_READERS):
            # A reviewer never saves a report and has no rules tool, so the report
            # theme waits in a file it can read instead of filling every request.
            # Every other reviewer's sandbox can read its scratch folder, which the
            # worker removes when the turn ends. A reviewer that can open neither
            # its scratch folder nor the data folder gets the rules inline.
            try:
                rules_file = write_rules_file(
                    scratch
                    if reads_scratch and scratch is not None
                    else home.data_dir / "report-themes",
                    workflow["remReportTheme"],
                )
            except OSError:
                rules_file = None  # The prompt then carries the rules, as before.
            if rules_file is not None:
                workflow["remReportRulesFile"] = str(rules_file)

        kwargs = {
            "provider": provider,
            "model": config.get("model") or "cli-default",
            "effort": config.get("effort") or None,
            "permission_mode": self.permission,
            "messages": self.messages,
            "workflow": workflow,
            "working_dir": self.root,
            "data_dir": home.data_dir,
            "conversation_id": identity + "-review" if role == "verify" else identity,
            "agent_instructions": self.instructions,
            **({"provider_profile": self._account} if self._account else {}),
            **({"trusted_scratch_dir": scratch} if scratch else {}),
            "reset_session": bool(
                run.get("reset_review_session")
                if role == "verify"
                else run.get("reset_worker_session")
            ),
        }
        events = self.events
        stream = home.steering.stream(self._turn, self._managed_source, **kwargs)
        try:
            async for event in stream:
                events.append(event)
                self.activity[0] = time.monotonic()
                visible_event = event
                if role == "verify" and event.get("type") == "final":
                    visible_event = {
                        **event,
                        "message": {
                            **(event.get("message") or {}),
                            "body": home._review_summary(
                                (event.get("message") or {}).get("body") or "", recipe
                            ),
                        },
                    }
                emit(visible_event)
                if self.cancel.is_set() or home.stop.is_set():
                    home._stop_turn(identity, turn_id)
                kind = event.get("type")
                if kind == "thought":
                    self._keep(
                        {
                            "id": f"{turn_id}-{len(events)}",
                            "role": "assistant",
                            "worker_role": role,
                            "kind": "thought",
                            "body": str(event.get("text") or ""),
                            "trace": event.get("trace"),
                        }
                    )
                elif kind in {"final", "error", "stopped"}:
                    # Saved after the thoughts before it, in the same write when it can.
                    self._keep(
                        {
                            "id": f"{turn_id}-{kind}",
                            "role": "assistant",
                            "worker_role": role,
                            "kind": kind,
                            "body": str(
                                home._review_summary(
                                    (event.get("message") or {}).get("body") or "", recipe
                                )
                                if role == "verify" and kind == "final"
                                else (event.get("message") or {}).get("body")
                                or event.get("error")
                                or "Stopped"
                            ),
                            "completedAt": now(),
                            "changes": event.get("changes"),
                        },
                    )

        finally:
            # Closed first, here in the task that read it, whatever saving does next. Left
            # open after an error, asyncio closed it later from a task of its own, which
            # anyio refuses ("Attempted to exit cancel scope in a different task").
            try:
                close = getattr(stream, "aclose", None)
                if close is not None:
                    await close()
            finally:
                self._flush(settle=True)

    def worker(self, emit: Callable[[dict[str, Any]], None]) -> None:
        """The chat job's body: run the turn, record a failure, clean up, then finish."""
        identity, turn_id = self.identity, self.turn_id
        scratch, evidence = self.scratch, self.evidence
        try:
            if evidence is not None:
                evidence.mkdir(parents=True, exist_ok=True)
            asyncio.run(self._execute(emit))
        except Exception as exc:
            # Exceptions outside the provider event stream used to disappear
            # into ChatJobs, leaving Rem with a generic "no result" error.
            if isinstance(exc, InterruptedError):
                log.info("Rem worker turn %s for %s was stopped", turn_id, identity)
            elif isinstance(exc, ResendRequired):
                # A refusal the user fixes by resending, not a fault: one line, no traceback.
                log.warning("Rem worker turn %s for %s was refused: %s", turn_id, identity, exc)
            else:
                log.exception("Rem worker turn %s for %s failed", turn_id, identity)
            self.failures.append(exc)
            error = {"type": "error", "error": str(exc)}
            self._thoughts.append(
                {
                    "id": f"{turn_id}-error",
                    "role": "assistant",
                    "worker_role": self.role,
                    "kind": "error",
                    "body": str(exc),
                    "completedAt": now(),
                }
            )
            self._flush(settle=True)
            emit(error)
        finally:
            # The worker removes its own scratch folder, so one that ends after
            # _await_turn gave up on it still cleans up. It does so before
            # saying it finished: the next turn of this run and role reuses the
            # folder's name, and the thread allows one turn at a time. Evidence
            # the worker linked stays for the chat's attachments.
            try:
                if evidence is not None and scratch is not None:
                    clear_turn_scratch(scratch)
                elif scratch is not None:
                    shutil.rmtree(scratch, ignore_errors=True)
                elif evidence is not None:
                    # A turn you watch has no scratch folder, only the run's folder its
                    # evidence folder is in: kept when the worker saved something there.
                    clear_turn_scratch(evidence.parent)
                if self.background_dir is not None:
                    # The next turn writes its background and context usage files again.
                    # The folder is the run's folder for this role, where the worker's
                    # and the reviewer's screenshots are kept (evidence/): those stay
                    # for the review, the gate and the chat's attachments.
                    clear_turn_scratch(self.background_dir)
            finally:
                self.finished.set()
