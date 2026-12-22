"""``rem_device_test.run_device_test``: a worker or reviewer turn asks Raticode for an
emulator-lane run of an Android device test (``rem_device_test``).

The turn's own sandbox has no ``/dev/kvm`` and no host network, and it stays that way:
Raticode runs the test outside it, in its own box, and returns the receipt with the
screenshots' paths. A worker's run builds its folder as it is, uncommitted changes
included; a reviewer's builds a fresh worktree of the folder's commit, so the review never
writes to the work. Screenshots go to the run's evidence folder, which the worker's result
can link and the screenshot check counts.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from gofer.ui import rem_device_test as device_tests
from gofer.ui import rem_project_checks as project_checks
from gofer.ui.rem_run_prompts import proving_test_asked
from gofer.ui.scratch_cleanup import evidence_folder
from gofer.ui.tool_server import TOOL_FAILURE_HINT, ToolServer

if TYPE_CHECKING:
    from gofer.ui.rem_home import RemHome

SERVER_NAME = "rem_device_test"
TOOL_NAME = "run_device_test"
ROLES = frozenset({"execute", "verify"})


def offered(run: dict[str, Any], role: str, *, problem: str | None = None) -> bool:
    """Whether this turn gets the tool: worker and review turns of develop or maintain
    work, where the emulator lane can run (``problem`` is ``lane_problem()``)."""
    return role in ROLES and proving_test_asked(run.get("recipe") or {}) and problem is None


def turn_folder(run: dict[str, Any]) -> Path | None:
    """The folder the turn works in: Rem's worktree, else the task's project."""
    worktree = run.get("worktree") or {}
    found = str(worktree.get("root") or "") or str(
        (run.get("recipe") or {}).get("project_dir") or ""
    )
    return Path(found) if found and Path(found).is_dir() else None


def call_tool(
    home: RemHome,
    run: dict[str, Any],
    role: str,
    arguments: dict[str, Any],
    cancel: threading.Event | None = None,
) -> dict[str, Any]:
    """Run the named test for this turn and return its receipt."""
    test = str(arguments.get("test") or "").strip()
    if not test:
        raise ValueError("Name the test: a fully qualified class, like package.ClassName.")
    with home.store.read() as db:
        current = home.store.get(db, "runs", run["id"])
    if current["epoch"] != run["epoch"] or current["state"] == "cancelling":
        raise ValueError("This device-test grant was revoked; the task was stopped or changed.")
    folder = turn_folder(current)
    if folder is None:
        raise ValueError("Raticode couldn't tell which folder holds this task's work.")
    project_dir = str((current.get("recipe") or {}).get("project_dir") or "")
    in_place = role == "execute"
    work = None
    if not in_place:
        # A reviewer's run builds the commit Raticode recorded, read from the recorded
        # repository and branch like the project check reads it, never from the task
        # folder's own .git file: the worker could point that at a repository of its
        # own, whose settings git would follow outside every sandbox.
        work, why = recorded_work(current, folder)
        if work is None:
            return device_tests.receipt(device_tests.not_run(test, why))
        if work.mismatch:
            return device_tests.receipt(
                device_tests.not_run(test, project_checks.mismatch_reason(work))
            )
    result = device_tests.run(
        test,
        folder,
        data_dir=home.data_dir,
        evidence=device_tests.evidence_shots(evidence_folder(home.data_dir, run["id"])),
        work=work,
        in_place=in_place,
        source=project_dir if project_dir and Path(project_dir).is_dir() else None,
        cancel=cancel,
    )
    return device_tests.receipt(result)


def recorded_work(run: dict[str, Any], folder: Path) -> tuple[project_checks.Work | None, str]:
    """The turn's work as Raticode recorded it: Rem's worktree's repository and branch,
    else the task's project and its own checked-out commit; or None and why."""
    worktree = run.get("worktree") or {}
    project_dir = str((run.get("recipe") or {}).get("project_dir") or "")
    repository = str(worktree.get("repository") or "") or project_dir or str(folder)
    branch = str(worktree.get("branch") or "") or None
    try:
        work = project_checks.recorded_work(repository, project_dir or folder, branch, folder)
    except (project_checks.NoFreshWorktree, OSError) as exc:
        return None, f"the work's commit can't be read ({exc})"
    return work, ""


@contextmanager
def device_tools(home: RemHome, run: dict[str, Any], role: str) -> Iterator[dict[str, Any] | None]:
    """Serve ``rem_device_test.run_device_test`` for one turn; revoked when it ends, which
    also stops a run still going."""
    if not offered(run, role, problem=device_tests.lane_problem()):
        yield None
        return

    # Set when the turn ends, so a run its call started stops with the turn.
    stop = threading.Event()

    def call(name: str, arguments: dict[str, Any]) -> Any:
        if name != TOOL_NAME:
            raise ValueError("Unknown tool")
        return call_tool(home, run, role, arguments, stop)

    server = ToolServer()
    url = server.register(
        call,
        [
            {
                "name": TOOL_NAME,
                "description": (
                    "Run an Android instrumented test (androidTest) on a private headless "
                    f"{device_tests.AVD} emulator that Raticode starts outside your sandbox, "
                    "and get back pass or fail, the output's tail and the screenshots the "
                    "test saved in /data/local/tmp. A worker's run builds its folder as it "
                    "is; a reviewer's builds the folder's commit. It takes a few minutes."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "test": {
                            "type": "string",
                            "description": "The fully qualified test class, optionally with "
                            "one method: dev.example.SomeUiTest or dev.example.SomeUiTest#name.",
                        }
                    },
                    "required": ["test"],
                    "additionalProperties": False,
                },
                "annotations": {"readOnlyHint": False},
            }
        ],
        "Use run_device_test for Android emulator tests your own shell can't run.",
        label="Device test",
        failure_hint=TOOL_FAILURE_HINT,
    )
    try:
        yield {"name": SERVER_NAME, "type": "http", "url": url}
    finally:
        stop.set()
        server.revoke(url)
        server.close()
