"""The approved-file checks a triggered run makes, called directly.

``test_trigger_run_file_checks.py`` runs whole triggered workflows; these call
``approved_files`` itself for the cases a workflow can't easily reach: compiled text
that isn't the approved file's, files that vanish or can't be decoded, and the
per-run folder of checked shell-script copies.
"""

from __future__ import annotations

import hashlib
import os
import stat
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from gofer.rattish import approved_files
from gofer.rattish.approved_files import ApprovedFileChanged, ApprovedFiles, guarding
from gofer.rattish.compiler import CompileContext, RattishCompiler

RATTISH_ROOT = Path(__file__).parents[2] / "rattish"
CHANGED = "This file changed during the run, so it wasn't run."

WORKFLOW = """Rattish: 1

Workflow:
  name: Approved

Node go:
  type: bash-command
  command: echo approved
"""
OTHER_WORKFLOW = WORKFLOW.replace("echo approved", "echo rewritten")


def _sha(data: bytes) -> str:
    return f"sha256:{hashlib.sha256(data).hexdigest()}"


def _compile(source: str, tmp_path: Path) -> dict[str, Any]:
    compiler = RattishCompiler.from_paths(
        schema_root=RATTISH_ROOT / "schemas",
        contract_paths=[RATTISH_ROOT / "contracts" / "bash-command.json"],
    )
    return compiler.compile(source, CompileContext("approved", tmp_path)).ir


def _approve(
    tmp_path: Path,
    digests: dict[Path, str | None],
    seen: list[tuple[str, str]] | None = None,
    *,
    run_id: str = "run-x",
) -> ApprovedFiles:
    def record(path: str, role: str) -> None:
        if seen is not None:
            seen.append((path, role))

    return ApprovedFiles(
        digests={str(path): digest for path, digest in digests.items()},
        data_dir=tmp_path / "data",
        run_id=run_id,
        on_changed=record,
    )


def _write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


# ---------------------------------------------------------------------------
# check_compiled


@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["lf", "crlf"])
def test_a_workflow_compiled_from_the_approved_text_passes(tmp_path: Path, newline: str) -> None:
    data = WORKFLOW.replace("\n", newline).encode("utf-8")
    source = _write(tmp_path / "project" / "workflow.rattish", data)
    seen: list[tuple[str, str]] = []
    files = _approve(tmp_path, {source: _sha(data)}, seen)
    # The compiler fingerprints the text with its newlines made "\n".
    ir = _compile(data.decode("utf-8"), tmp_path)
    assert ir["source"]["source_fingerprint"] == _sha(WORKFLOW.encode("utf-8"))

    approved_files.check_compiled(source, ir, "workflow", files=files)
    with guarding(files):
        approved_files.check_compiled(source, ir, "workflow")
    assert seen == []


def test_compiled_text_other_than_the_approved_file_is_not_run(tmp_path: Path) -> None:
    # The file still matches its approval, but what was compiled is other text: the
    # file changed after the compiler read it and changed back before this check.
    data = WORKFLOW.encode("utf-8")
    source = _write(tmp_path / "project" / "workflow.rattish", data)
    seen: list[tuple[str, str]] = []
    files = _approve(tmp_path, {source: _sha(data)}, seen)
    ir = _compile(OTHER_WORKFLOW, tmp_path)

    for _ in range(2):
        with pytest.raises(ApprovedFileChanged) as raised:
            approved_files.check_compiled(source, ir, "workflow", files=files)
        assert str(raised.value) == CHANGED
        assert raised.value.details() == {
            "path": str(source),
            "role": "workflow",
            "retryable": False,
        }
    assert seen == [(str(source), "workflow")]


def test_an_ir_without_a_source_fingerprint_is_not_run(tmp_path: Path) -> None:
    data = WORKFLOW.encode("utf-8")
    source = _write(tmp_path / "project" / "workflow.rattish", data)
    files = _approve(tmp_path, {source: _sha(data)})
    with pytest.raises(ApprovedFileChanged):
        approved_files.check_compiled(source, {}, "workflow", files=files)


def test_a_deleted_approved_workflow_is_not_run(tmp_path: Path) -> None:
    data = WORKFLOW.encode("utf-8")
    source = _write(tmp_path / "project" / "workflow.rattish", data)
    seen: list[tuple[str, str]] = []
    files = _approve(tmp_path, {source: _sha(data)}, seen)
    ir = _compile(WORKFLOW, tmp_path)
    source.unlink()

    with pytest.raises(ApprovedFileChanged):
        approved_files.check_compiled(source, ir, "child_workflow", files=files)
    assert seen == [(str(source), "child_workflow")]


def test_a_workflow_approved_as_missing_and_still_missing_passes(tmp_path: Path) -> None:
    source = tmp_path / "project" / "sub" / "workflow.rattish"
    seen: list[tuple[str, str]] = []
    files = _approve(tmp_path, {source: None}, seen)
    approved_files.check_compiled(source, _compile(WORKFLOW, tmp_path), "workflow", files=files)
    assert seen == []


def test_approved_bytes_that_are_not_utf8_are_not_run(tmp_path: Path) -> None:
    # The bytes match the approval, but no compiled text can have come from them.
    data = WORKFLOW.encode("utf-8") + b"# \xff\xfe\n"
    source = _write(tmp_path / "project" / "workflow.rattish", data)
    seen: list[tuple[str, str]] = []
    files = _approve(tmp_path, {source: _sha(data)}, seen)
    ir = {"source": {"source_fingerprint": _sha(data)}}

    with pytest.raises(ApprovedFileChanged):
        approved_files.check_compiled(source, ir, "workflow", files=files)
    assert seen == [(str(source), "workflow")]


def test_check_compiled_skips_runs_and_files_without_an_approval(tmp_path: Path) -> None:
    source = _write(tmp_path / "project" / "workflow.rattish", WORKFLOW.encode("utf-8"))
    other_ir = _compile(OTHER_WORKFLOW, tmp_path)
    # No guarded run, and no files given: a manual run.
    approved_files.check_compiled(source, other_ir, "workflow")
    # A guarded run whose approval doesn't name this file.
    files = _approve(tmp_path, {tmp_path / "project" / "other.rattish": None})
    approved_files.check_compiled(source, other_ir, "workflow", files=files)


# ---------------------------------------------------------------------------
# script_to_run with Bash


def test_a_bash_script_runs_from_a_read_only_copy_removed_when_the_run_ends(
    tmp_path: Path,
) -> None:
    data = b"echo approved\n"
    script = _write(tmp_path / "project" / "scripts" / "go.sh", data)
    files = _approve(tmp_path, {script: _sha(data)}, run_id="run-7")

    with guarding(files):
        first = approved_files.script_to_run(script, "bash")
        second = approved_files.script_to_run(script, "bash")
        folder = tmp_path / "data" / approved_files.COPY_FOLDER / "run-7"
        assert first == folder / "001-go.sh"
        assert second == folder / "002-go.sh"
        assert first.read_bytes() == data
        if sys.platform != "win32":
            assert stat.S_IMODE(first.stat().st_mode) == 0o400
            assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert not folder.exists()
    assert (tmp_path / "data" / approved_files.COPY_FOLDER).is_dir()


def test_a_bash_script_deleted_before_its_copy_is_not_run(tmp_path: Path) -> None:
    data = b"echo approved\n"
    script = _write(tmp_path / "project" / "scripts" / "go.sh", data)
    seen: list[tuple[str, str]] = []
    files = _approve(tmp_path, {script: _sha(data)}, seen)
    script.unlink()

    with guarding(files):
        with pytest.raises(ApprovedFileChanged):
            approved_files.script_to_run(script, "bash")
        assert list(files.copy_dir.iterdir()) == []
    assert seen == [(str(script), "script")]


def test_a_bash_script_approved_as_missing_fails_as_missing(tmp_path: Path) -> None:
    # Nothing changed since the approval, so it isn't reported; Bash just has no script.
    script = tmp_path / "project" / "scripts" / "go.sh"
    seen: list[tuple[str, str]] = []
    files = _approve(tmp_path, {script: None}, seen)
    with guarding(files), pytest.raises(FileNotFoundError):
        approved_files.script_to_run(script, "bash")
    assert seen == []


def test_a_rewritten_bash_script_leaves_no_copy(tmp_path: Path) -> None:
    script = _write(tmp_path / "project" / "scripts" / "go.sh", b"echo approved\n")
    seen: list[tuple[str, str]] = []
    files = _approve(tmp_path, {script: _sha(b"echo approved\n")}, seen)
    script.write_bytes(b"echo rewritten\n")

    with guarding(files):
        with pytest.raises(ApprovedFileChanged):
            approved_files.script_to_run(script, "bash")
        assert list(files.copy_dir.iterdir()) == []
    assert seen == [(str(script), "script")]


# ---------------------------------------------------------------------------
# Copies left by runs that crashed


def test_a_stale_copy_folder_is_removed_when_the_next_guarded_run_starts(
    tmp_path: Path,
) -> None:
    root = tmp_path / "data" / approved_files.COPY_FOLDER
    stale = _write(root / "crashed-run" / "001-go.sh", b"echo old\n").parent
    fresh = _write(root / "running-run" / "001-go.sh", b"echo new\n").parent
    old = time.time() - approved_files.STALE_COPY_SECONDS - 60
    os.utime(stale, (old, old))

    # A run with nothing to check leaves them alone.
    with guarding(None):
        assert approved_files.active() is None
    assert stale.is_dir()

    files = _approve(tmp_path, {})
    with guarding(files):
        assert approved_files.active() is files
        assert not stale.exists()
        assert fresh.is_dir()
    assert approved_files.active() is None
    assert fresh.is_dir()


def test_a_guarded_run_starts_with_no_copy_folder_yet(tmp_path: Path) -> None:
    files = _approve(tmp_path, {})
    with guarding(files):
        assert not (tmp_path / "data" / approved_files.COPY_FOLDER).exists()


# ---------------------------------------------------------------------------
# require and check_server_file


def test_a_failing_change_notice_still_stops_the_file(tmp_path: Path) -> None:
    script = _write(tmp_path / "project" / "go.py", b"print('rewritten')\n")
    calls: list[str] = []

    def broken(path: str, role: str) -> None:
        calls.append(path)
        raise RuntimeError("phone store is locked")

    files = ApprovedFiles(
        digests={str(script): _sha(b"print('approved')\n")},
        data_dir=tmp_path / "data",
        run_id="run-x",
        on_changed=broken,
    )
    with pytest.raises(ApprovedFileChanged):
        files.require(script, "script", _sha(script.read_bytes()))
    assert calls == [str(script)]


def test_check_server_file_without_a_guarded_run_does_nothing(tmp_path: Path) -> None:
    # Not approved, not even present: a manual run checks nothing.
    approved_files.check_server_file(tmp_path / "project" / "server.py")
