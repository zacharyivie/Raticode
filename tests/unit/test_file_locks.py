from __future__ import annotations

import os
import stat
import sys
import threading
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path

import pytest

from gofer.core import approvals
from gofer.core.file_locks import exclusive_file_lock
from gofer.rattish import run_retention, workflow_secrets, workspaces
from gofer.ui.headless import AgentTokenStore

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="needs O_NOFOLLOW and symlinks")

# A lock file's path and a call that takes the lock there.
LockCase = tuple[Path, Callable[[], AbstractContextManager[object]]]


def _workspace_registry(data_dir: Path) -> LockCase:
    lock = data_dir / "radish" / workspaces.REGISTRY_LOCK_FILE
    return lock, lambda: workspaces._registry_transaction(data_dir)


def _agent_tokens(data_dir: Path) -> LockCase:
    store = AgentTokenStore(data_dir)
    return store.path.with_name(f".{store.path.name}.lock"), store._changing


def _approval_request(data_dir: Path) -> LockCase:
    path = approvals.ApprovalStore(data_dir).request_path("flow", "run-1", "gate")
    return path.with_name(f"{path.name}.lock"), lambda: approvals._request_lock(path)


def _workflow_secrets_index(data_dir: Path) -> LockCase:
    index = workflow_secrets._index_path(data_dir)
    lock = index.with_name(f".{workflow_secrets.INDEX_FILE}.lock")
    return lock, lambda: workflow_secrets._index_lock(data_dir)


def _retention_settings(data_dir: Path) -> LockCase:
    lock = run_retention.retention_settings_path(data_dir).with_name(
        run_retention.RETENTION_LOCK_FILE
    )
    return lock, lambda: run_retention._retention_settings_lock(data_dir)


@posix_only
@pytest.mark.parametrize(
    "lock_for",
    [
        _workspace_registry,
        _agent_tokens,
        _approval_request,
        _workflow_secrets_index,
        _retention_settings,
    ],
    ids=["workspace-registry", "agent-tokens", "approval-request", "workflow-secrets", "retention"],
)
def test_each_lock_refuses_a_planted_symlink_without_creating_its_target(
    tmp_path: Path, lock_for: Callable[[Path], LockCase]
) -> None:
    data_dir = (tmp_path / "data").resolve()
    data_dir.mkdir()
    target = tmp_path / "elsewhere" / "planted"
    target.parent.mkdir()
    lock_path, take_lock = lock_for(data_dir)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.symlink_to(target)

    with pytest.raises((OSError, workspaces.RattishWorkspaceError)), take_lock():
        pytest.fail("the lock was taken through a symlink")

    assert not target.exists()
    assert lock_path.is_symlink()


@posix_only
def test_lock_creates_its_folder_and_a_private_lock_file(tmp_path: Path) -> None:
    lock_path = tmp_path / "new" / "folder" / "state.lock"

    with exclusive_file_lock(lock_path):
        assert lock_path.is_file()

    assert stat.S_IMODE(os.stat(lock_path).st_mode) == 0o600


def test_second_holder_waits_until_the_first_lets_go(tmp_path: Path) -> None:
    lock_path = tmp_path / "state.lock"
    started = threading.Event()
    acquired = threading.Event()

    def second_holder() -> None:
        started.set()
        with exclusive_file_lock(lock_path):
            acquired.set()

    with exclusive_file_lock(lock_path):
        thread = threading.Thread(target=second_holder)
        thread.start()
        assert started.wait(5)
        assert not acquired.wait(0.3)
    thread.join(5)

    assert acquired.is_set()
