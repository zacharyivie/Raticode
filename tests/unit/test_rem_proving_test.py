"""Raticode's own run of a task's proving test (``gofer.ui.rem_proving_test``).

The pytest pair end to end lives with the project check's tests
(``test_rem_project_checks.py``); these cover the node command, each outcome and its
words, and the refusals ``run`` makes before it starts either side.
"""

from __future__ import annotations

import shutil
import threading
from pathlib import Path
from typing import Any

import pytest

from gofer.ui import rem_project_checks as checks
from gofer.ui import rem_proving_test as proving
from tests.helpers.git import git


@pytest.fixture(autouse=True)
def plain_sandbox(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """As in the project check's proving tests, the sandbox is a pass-through, so the
    pair runs on any computer; the ``real_sandbox`` fixture's tests keep the real one."""
    if "real_sandbox" in request.fixturenames:
        return
    monkeypatch.setattr(checks, "sandbox_problem", lambda *a, **k: None)
    monkeypatch.setattr(
        checks, "sandboxed_command", lambda command, folder, **k: ["/bin/sh", "-c", command]
    )


@pytest.fixture
def node() -> None:
    if shutil.which("node") is None:
        pytest.skip("Needs node on PATH to run a node --test pair")


@pytest.fixture
def real_sandbox(node: None) -> None:
    """The check sandbox; skipped where it can't start (no bubblewrap, no userns)."""
    problem = checks.real_problem()
    if problem:
        pytest.skip(f"Needs the check sandbox: {problem}")


# The node --test command ----------------------------------------------------------------


def node_plan(file: str) -> dict[str, str]:
    return {"kind": "node", "file": file, "test": file}


def test_a_node_test_runs_from_its_package_folder(tmp_path: Path):
    (tmp_path / "frontend" / "electron" / "tests").mkdir(parents=True)
    (tmp_path / "frontend" / "package.json").write_text("{}")
    command = proving._command(node_plan("frontend/electron/tests/x.test.cjs"), tmp_path, "py")
    assert command == "cd frontend && node --test --test-force-exit electron/tests/x.test.cjs"


def test_a_node_test_with_no_package_folder_or_one_at_the_root_runs_from_the_root(
    tmp_path: Path,
):
    assert (
        proving._command(node_plan("a.test.js"), tmp_path, "py")
        == "node --test --test-force-exit a.test.js"
    )
    (tmp_path / "web").mkdir()
    (tmp_path / "package.json").write_text("{}")
    assert (
        proving._command(node_plan("web/a.test.js"), tmp_path, "py")
        == "node --test --test-force-exit web/a.test.js"
    )


def test_the_nearest_package_folder_wins(tmp_path: Path):
    (tmp_path / "app" / "web").mkdir(parents=True)
    (tmp_path / "app" / "package.json").write_text("{}")
    (tmp_path / "app" / "web" / "package.json").write_text("{}")
    command = proving._command(node_plan("app/web/a.test.mjs"), tmp_path, "py")
    assert command == "cd app/web && node --test --test-force-exit a.test.mjs"


def test_a_quote_in_a_node_tests_path_stays_shell_quoted(tmp_path: Path):
    (tmp_path / "it's").mkdir()
    (tmp_path / "it's" / "package.json").write_text("{}")
    command = proving._command(node_plan("it's/o'k.test.js"), tmp_path, "py")
    assert command == ("cd 'it'\"'\"'s' && node --test --test-force-exit 'o'\"'\"'k.test.js'")
    at_root = proving._command(node_plan("o'k.test.js"), tmp_path, "py")
    assert at_root == "node --test --test-force-exit 'o'\"'\"'k.test.js'"


# Outcomes and their words -----------------------------------------------------------------


@pytest.mark.parametrize("code", [None, -9, -15, True, False, "1", 1.0])
def test_no_whole_exit_code_means_the_run_was_stopped(code: Any):
    for kind in ("pytest", "node"):
        assert proving.outcome({"exit_code": code}, kind) == "stopped"


@pytest.mark.parametrize("code", [126, 127])
def test_exit_126_and_127_mean_the_test_couldnt_run(code: int):
    assert proving.outcome({"exit_code": code}, "node") == "cannot_run"
    assert proving.outcome({"exit_code": code}, "pytest") == "cannot_run"


def test_pytests_no_tests_exits_mean_not_found_but_nodes_exit_5_is_a_failure():
    assert proving.outcome({"exit_code": 4}, "pytest") == "not_found"
    assert proving.outcome({"exit_code": 5}, "pytest") == "not_found"
    assert proving.outcome({"exit_code": 5}, "node") == "failed"
    assert proving.outcome({"exit_code": 4}, "node") == "failed"
    assert proving.outcome({"exit_code": 1}, "pytest") == "failed"
    assert proving.outcome({"exit_code": 0, "passed": True}, "node") == "passed"


def test_each_outcome_has_its_own_words():
    assert proving._how({"outcome": "passed", "exit_code": 0}) == "passed"
    assert proving._how({"outcome": "failed", "exit_code": 1}) == "failed (exit code 1)"
    assert (
        proving._how({"outcome": "not_found", "exit_code": 5})
        == "wasn't found or collected (pytest exit code 5)"
    )
    assert proving._how({"outcome": "cannot_run", "exit_code": 127}) == (
        "couldn't run (exit code 127)"
    )
    assert proving._how({"outcome": "stopped", "detail": "timed out after 600s"}) == (
        "was stopped (timed out after 600s)"
    )
    assert proving._how({"outcome": "stopped", "exit_code": None}) == ("was stopped (no exit code)")


def pair(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    return {
        "test": "web/a.test.js",
        "ran": True,
        "base_commit": "a" * 40,
        "commit": "b" * 40,
        "before": before,
        "after": after,
    }


def test_the_summary_names_each_side_and_what_the_pair_shows():
    failed = {"outcome": "failed", "exit_code": 1}
    passed = {"outcome": "passed", "exit_code": 0}
    proven = proving.summary(pair(failed, passed))
    assert proven == (
        "Raticode ran `web/a.test.js` in its sandbox: on the base commit aaaaaaaaaaaa with "
        "only the task's test files added it failed (exit code 1); on the work's commit "
        "bbbbbbbbbbbb it passed. It fails before the change and passes after it."
    )
    assert proving.summary(pair(passed, passed)).endswith(
        "it passed; on the work's commit bbbbbbbbbbbb it passed. It did not fail before the change."
    )
    stopped = {"outcome": "stopped", "exit_code": None, "detail": "cancelled"}
    assert proving.summary(pair(failed, stopped)).endswith(
        "it was stopped (cancelled). It does not pass after the change."
    )
    broken = {"outcome": "cannot_run", "exit_code": 127}
    assert proving.summary(pair(broken, passed)).endswith(
        "it couldn't run (exit code 127); on the work's commit bbbbbbbbbbbb it passed. "
        "It did not fail before the change."
    )
    assert proving.status(pair(broken, passed)) == "did not fail before the change"
    skipped = proving.not_run("web/a.test.js", "no base")
    assert proving.summary(skipped) == (
        "Proving test `web/a.test.js` was not run by Raticode: no base."
    )
    assert proving.status(skipped) == proving.NOT_RUN


# One side's pytest results ----------------------------------------------------------------

NODE = "tests/test_calc.py::test_answer"


def one_side(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kept: bytes | None) -> dict[str, Any]:
    """``_side`` for ``NODE`` whose pytest exited 0 and left ``kept`` as its results;
    the fresh worktree and the sandboxed run are stand-ins."""
    checkout = tmp_path / "checkout"
    checkout.mkdir(parents=True)
    made: dict[str, Any] = {}

    def fresh(commit: Any, box: Path, **_: Any) -> tuple[Path, str, None]:
        made["box"] = box
        return checkout, "c" * 40, None

    def ran(command: str, folder: Path, **settings: Any) -> dict[str, Any]:
        made["command"] = command
        return {"exit_code": 0, "passed": True, "kept": kept, "output": "ok", "seconds": 1}

    monkeypatch.setattr(checks, "folder_commit", lambda work, commit: commit)
    monkeypatch.setattr(checks, "_make_fresh", fresh)
    monkeypatch.setattr(checks, "_run_in", ran)
    side = proving._side(
        {"kind": "pytest", "file": "tests/test_calc.py", "test": NODE},
        tmp_path,
        work=None,  # type: ignore[arg-type]
        data_dir=tmp_path / "data",
        source=tmp_path,
        commit="c" * 40,
        overlay=None,
        cancel=None,
        timeout=60,
        platform=None,
        python="python3",
    )
    # Each side's own scratch path isn't shown, so both sides read the same.
    assert str(made["box"]) in made["command"] and str(made["box"]) not in side["command"]
    assert "--junitxml=<scratch>/proving-test-results.xml" in side["command"]
    return side


def results(*cases: str) -> bytes:
    return f"<testsuites><testsuite>{''.join(cases)}</testsuite></testsuites>".encode()


ANSWER = '<testcase file="tests/test_calc.py" classname="tests.test_calc" name="test_answer"/>'
OTHER = '<testcase file="tests/test_calc.py" classname="tests.test_calc" name="test_other"/>'


def test_a_pytest_exit_0_with_no_readable_results_isnt_a_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    for number, kept in enumerate((None, b"", b"<not xml")):
        side = one_side(tmp_path / str(number), monkeypatch, kept)
        assert side["outcome"] == "not_found", side
        assert side["detail"] == "pytest exited 0 but wrote no results Raticode could read"


def test_a_pytest_exit_0_that_ran_other_tests_or_skipped_the_named_one_isnt_a_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    others = one_side(tmp_path / "a", monkeypatch, results(ANSWER, OTHER, OTHER))
    assert others["outcome"] == "not_found"
    assert others["detail"] == (
        f"pytest exited 0 but its results include 2 other tests besides {NODE}"
    )
    one = one_side(tmp_path / "b", monkeypatch, results(ANSWER, OTHER))
    assert one["detail"].endswith(f"include 1 other test besides {NODE}")
    skipped = ANSWER.replace("/>", "><skipped/></testcase>")
    quiet = one_side(tmp_path / "c", monkeypatch, results(skipped))
    assert quiet["outcome"] == "not_found"
    assert quiet["detail"] == f"pytest exited 0 but its results don't show {NODE} ran and passed"
    proven = one_side(tmp_path / "d", monkeypatch, results(ANSWER))
    assert proven["outcome"] == "passed" and proven["detail"] == "", proven


# run()'s refusals on a scratch repository ---------------------------------------------------


def scratch_repo(tmp_path: Path, work_files: dict[str, str]) -> tuple[Path, str]:
    """A repository whose ``fix`` branch adds ``work_files`` in one commit after its base;
    the folder and the base commit."""
    root = tmp_path / "proj"
    root.mkdir()
    git(root, "init", "-q", "-b", "dev")
    (root / "calc.py").write_text("def answer():\n    return 41\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "start")
    base = git(root, "rev-parse", "HEAD")
    git(root, "checkout", "-q", "-b", "fix")
    for name, text in work_files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    if work_files:
        git(root, "add", ".")
        git(root, "commit", "-qm", "fix")
    return root, base


TEST_A = "def test_a():\n    assert True\n"


def test_work_with_no_commit_after_its_base_isnt_run(tmp_path: Path):
    root, base = scratch_repo(tmp_path, {})
    result = proving.run("tests/test_a.py::test_a", root, data_dir=tmp_path / "data", base=base)
    assert not result["ran"] and result["status"] == proving.NOT_RUN
    assert result["not_run_reason"] == (
        f"the work has no commit of its own after its base {base[:12]}"
    )
    assert result["base_commit"] == result["commit"] == base


def test_a_base_git_cant_read_isnt_run(tmp_path: Path):
    root, _ = scratch_repo(tmp_path, {"tests/test_a.py": TEST_A})
    missing = "f" * 40
    result = proving.run("tests/test_a.py::test_a", root, data_dir=tmp_path / "data", base=missing)
    assert not result["ran"]
    assert result["not_run_reason"].startswith(
        f"the work's base commit {missing[:12]} can't be read ("
    )


def test_more_changed_test_files_than_the_limit_arent_added_to_the_base(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(proving, "MAX_TEST_FILES", 2)
    root, base = scratch_repo(
        tmp_path,
        {
            "tests/test_a.py": TEST_A,
            "tests/test_b.py": TEST_A,
            "web/c.test.js": "",
            "calc.py": "def answer():\n    return 42\n",
        },
    )
    result = proving.run("tests/test_a.py::test_a", root, data_dir=tmp_path / "data", base=base)
    assert not result["ran"]
    assert result["not_run_reason"] == (
        "the work changed 3 test files, more than the 2 Raticode adds to its base"
    )
    assert result["base_commit"] == base and result["commit"] == git(root, "rev-parse", "HEAD")


def test_a_cancel_between_the_two_sides_stops_the_pair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    root, base = scratch_repo(tmp_path, {"tests/test_a.py": TEST_A})
    cancel = threading.Event()
    sides: list[str] = []

    def side(plan: dict[str, str], folder: Path, *, commit: str, **_: Any) -> dict[str, Any]:
        sides.append(commit)
        cancel.set()
        return {"outcome": "failed", "exit_code": 1}

    monkeypatch.setattr(proving, "_side", side)
    result = proving.run(
        "tests/test_a.py::test_a", root, data_dir=tmp_path / "data", base=base, cancel=cancel
    )
    assert not result["ran"] and result["not_run_reason"] == "the run was cancelled"
    assert sides == [base], "the work's side ran after the cancel"


# A node --test pair end to end --------------------------------------------------------------

CALC_TEST_CJS = """const test = require('node:test');
const assert = require('node:assert');
const { answer } = require('../calc.cjs');

test('answer is 42', () => {
  assert.strictEqual(answer(), 42);
});
"""


def test_a_node_test_that_fails_on_its_base_and_passes_on_the_work_is_proven(
    tmp_path: Path, node: None
):
    node_pair(tmp_path)


def test_a_node_pair_is_proven_inside_the_real_sandbox(tmp_path: Path, real_sandbox: None):
    node_pair(tmp_path)


def node_pair(tmp_path: Path) -> None:
    """A package folder whose ``answer()`` is 41 on the base; the work fixes it and adds
    a ``.test.cjs`` test, which Raticode runs on both sides."""
    root = tmp_path / "proj"
    (root / "web").mkdir(parents=True)
    git(root, "init", "-q", "-b", "dev")
    (root / "web" / "package.json").write_text('{"name": "calc", "private": true}\n')
    (root / "web" / "calc.cjs").write_text("exports.answer = () => 41;\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "start")
    base = git(root, "rev-parse", "HEAD")
    git(root, "checkout", "-q", "-b", "fix")
    (root / "web" / "tests").mkdir()
    (root / "web" / "tests" / "calc.test.cjs").write_text(CALC_TEST_CJS)
    (root / "web" / "calc.cjs").write_text("exports.answer = () => 42;\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "fix: answer is 42")
    data = tmp_path / "data"
    test = "web/tests/calc.test.cjs"
    result = proving.run(test, root, data_dir=data, base=base)
    assert result["ran"], result
    assert result["kind"] == "node" and result["base_test_files"] == [test]
    command = "cd web && node --test --test-force-exit tests/calc.test.cjs"
    # The base got the new test file but not the fix, so the test failed there.
    assert result["before"]["command"] == result["after"]["command"] == command
    assert result["before"]["outcome"] == "failed", result["before"]
    assert result["after"]["outcome"] == "passed", result["after"]
    assert result["failed_before"] and result["passes_after"]
    assert result["status"] == "fails before the change and passes after it"
    assert sorted((data / checks.SCRATCH).glob(f"{checks.BOX_PREFIX}*")) == []
