from __future__ import annotations

import ast
import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.helpers.git import git

ROOT = Path(__file__).resolve().parents[2]
TESTS = ROOT / "tests"
HELPERS = TESTS / "helpers"
CONTRACT_WORKFLOW = ROOT / ".github/workflows/contract-check.yml"

# Signs that a test reads the whole repository: the tracked file list (git ls-files,
# or git grep, which searches the same files) or the CLI parity manifest.
READS_WHOLE_REPO = re.compile(r"ls-files|[\"']git[\"'],\s*[\"']grep[\"']|cli-parity\.json")
# A module-level name for src (from this file) or for the installed gofer package.
SOURCE_TREE = re.compile(
    r"^\w+\s*=\s*Path\((?:__file__\)(?:\.resolve\(\))?\.parents\[\d\]\s*/\s*[\"']src[\"']"
    r"|gofer\.__file__\))",
    re.M,
)
WALKS_A_FOLDER = re.compile(r"\.rglob\(|os\.walk\(")


@pytest.fixture(scope="module")
def check_dev() -> Iterator[Any]:
    spec = importlib.util.spec_from_file_location("check_dev", ROOT / "scripts/check-dev.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    # Dataclasses look up their module while the script loads.
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setitem(sys.modules, "check_dev", module)
    spec.loader.exec_module(module)
    yield module
    monkeypatch.undo()


def _reads_whole_repo(path: Path) -> bool:
    text = path.read_text(encoding="utf-8")
    return bool(READS_WHOLE_REPO.search(text)) or _scans_backend_source(text)


def _scans_backend_source(text: str) -> bool:
    """A file that names the backend's source tree and walks a folder, like a test that
    every module writes files or runs git one way. It checks code no single change imports,
    so the changed-module tests never pick it."""
    return bool(SOURCE_TREE.search(text)) and bool(WALKS_A_FOLDER.search(text))


def _imported_modules(path: Path) -> set[str]:
    modules: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
            modules.update(f"{node.module}.{alias.name}" for alias in node.names)
    return modules


def _repo_wide_test_files() -> set[str]:
    """Test files that read the whole repository directly or through a helper."""
    helpers = {
        "tests.helpers." + path.stem
        for path in HELPERS.glob("*.py")
        if path.stem != "__init__" and _reads_whole_repo(path)
    }
    found = set()
    for path in TESTS.rglob("test_*.py"):
        if path == Path(__file__).resolve() or HELPERS in path.parents:
            continue
        if _reads_whole_repo(path) or helpers & _imported_modules(path):
            found.add(path.relative_to(ROOT).as_posix())
    return found


def _listed_files(check_dev: Any) -> set[str]:
    return {entry.split("::")[0] for entry in check_dev.REPO_WIDE_TESTS}


def test_every_repo_wide_test_file_is_in_the_check_dev_list(check_dev: Any) -> None:
    missing = sorted(_repo_wide_test_files() - _listed_files(check_dev))
    assert not missing, (
        "These test files read git ls-files or docs/cli-parity.json, or walk the backend's "
        f"source, so they belong in REPO_WIDE_TESTS in scripts/check-dev.py: {missing}"
    )


def test_the_scan_finds_the_known_repo_wide_tests() -> None:
    # Guards the guard: if the patterns stop matching, the test above passes vacuously.
    assert {
        "tests/unit/test_cli_parity.py",
        "tests/unit/test_cli_scripting_contract.py",
        "tests/unit/test_cli_agent_safety.py",
        "tests/unit/test_cli_api_commands.py",
        "tests/unit/test_website_address.py",
    } <= _repo_wide_test_files()


def test_every_listed_test_exists(check_dev: Any) -> None:
    for entry in check_dev.REPO_WIDE_TESTS:
        file, _, name = entry.partition("::")
        path = ROOT / file
        assert path.is_file(), entry
        if name:
            assert re.search(rf"^def {re.escape(name)}\(", path.read_text("utf-8"), re.M), entry


def test_the_list_keeps_the_repo_wide_checks_found_by_nightly_failures(check_dev: Any) -> None:
    assert {
        "tests/unit/test_website_mobile_download.py",
        "tests/unit/test_device_protocol.py",
        "tests/unit/test_cli_client.py::test_no_command_accepts_a_credential_on_the_command_line",
        # 42e4a055 landed a hand-written temp-and-rename in worktree_setup.py that this
        # guard refuses; nothing the change touched imports the guard's test.
        "tests/unit/test_file_writes_guard.py",
        # efa098e3 committed 23 generated VitePress cache files that .gitignore leaves out.
        "tests/unit/test_tracked_files.py",
    } <= set(check_dev.REPO_WIDE_TESTS)


def test_the_scan_finds_tests_that_walk_the_backend_source() -> None:
    # Guards the source-tree pattern the same way the test above guards the git ones.
    assert {
        "tests/unit/test_file_writes_guard.py",
        "tests/unit/test_data_folders.py",
        "tests/unit/test_git_repository_programs.py",
        "tests/unit/test_legacy_import_boundary.py",
        "tests/unit/test_provider_groups.py",
    } <= _repo_wide_test_files()


def _contract_workflow_python() -> tuple[set[str], set[str]]:
    """Scripts run with python and test files run with pytest by the contract workflow.

    Paths are relative to the repository root, like check-dev's commands.
    """
    scripts: set[str] = set()
    tests: set[str] = set()
    workflow = yaml.safe_load(CONTRACT_WORKFLOW.read_text(encoding="utf-8"))
    for job in workflow["jobs"].values():
        for step in job["steps"]:
            folder = step.get("working-directory", ".")
            for line in str(step.get("run", "")).splitlines():
                words = shlex.split(line)
                for runner, found in (("python", scripts), ("pytest", tests)):
                    if runner in words:
                        after = words[words.index(runner) + 1 :]
                        found.update(
                            (Path(folder) / word).as_posix().removeprefix("./")
                            for word in after
                            if word.endswith(".py")
                        )
    return scripts, tests


def test_check_dev_runs_the_python_checks_of_the_contract_workflow(check_dev: Any) -> None:
    scripts, tests = _contract_workflow_python()
    checks = check_dev.build_checks("py", "dev", parallel_tests=False)
    run_scripts = {word for check in checks for word in check.command if word.endswith(".py")}
    missing = sorted((scripts - run_scripts) | (tests - _listed_files(check_dev)))
    assert not missing, (
        f"{CONTRACT_WORKFLOW.relative_to(ROOT)} runs these, so scripts/check-dev.py must run "
        f"them too (scripts in build_checks, test files in REPO_WIDE_TESTS): {missing}"
    )


def test_the_contract_workflow_scan_finds_its_python_steps() -> None:
    # Guards the guard: if the parsing stops matching, the test above passes vacuously.
    scripts, tests = _contract_workflow_python()
    assert {
        "mobile/android/scripts/check-contract.py",
        "scripts/check-protocol-compat.py",
    } <= scripts
    assert {"tests/unit/test_device_protocol.py", "tests/unit/test_mobile_contract.py"} <= tests


def test_protocol_compat_skips_with_a_reason_when_no_tag_exists(tmp_path: Path) -> None:
    script = ROOT / "scripts/check-protocol-compat.py"
    copy = tmp_path / "scripts/check-protocol-compat.py"
    copy.parent.mkdir()
    copy.write_text(script.read_text(encoding="utf-8"), encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)

    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(copy), *args], capture_output=True, text=True, check=False
        )

    skipped = run("--skip-without-tags")
    assert skipped.returncode == 0, skipped.stderr
    assert skipped.stdout.startswith("Skipped: No v* tags found")
    strict = run()
    assert strict.returncode == 1
    assert "No v* tags found" in strict.stderr
    assert "Traceback" not in strict.stderr + skipped.stderr


def test_protocol_compat_checks_released_live_records_against_the_live_schema(
    tmp_path: Path,
) -> None:
    script = tmp_path / "scripts/check-protocol-compat.py"
    script.parent.mkdir()
    shutil.copyfile(ROOT / "scripts" / script.name, script)
    protocol = Path("src/gofer/devices/protocol/v2")
    fixtures = tmp_path / protocol / "fixtures"
    fixtures.mkdir(parents=True)
    for schema in (ROOT / protocol).glob("*.schema.json"):
        shutil.copyfile(schema, fixtures.parent / schema.name)
    watch = fixtures / "live.watch.json"
    shutil.copyfile(ROOT / protocol / "fixtures" / watch.name, watch)
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", str(protocol))
    git(tmp_path, "commit", "-qm", "release with live records")
    git(tmp_path, "tag", "v1.0.0")

    def check() -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, str(script)], capture_output=True, text=True)

    valid = check()
    assert valid.returncode == 0, valid.stderr
    # Requiring a new field must still fail for the released record.
    schema_path = fixtures.parent / "live.schema.json"
    schema_path.write_text('{"required": ["new_field"]}', encoding="utf-8")
    incompatible = check()
    assert incompatible.returncode == 1
    assert "live.watch" in incompatible.stderr and "new_field" in incompatible.stderr


def test_checks_cover_lint_types_tests_and_website_docs(check_dev: Any) -> None:
    checks = check_dev.build_checks("py", "main", parallel_tests=True)
    commands = [check.command for check in checks]
    assert ["py", "-m", "ruff", "check", "src", "tests"] in commands
    assert ["py", "-m", "mypy", "src", "tests"] in commands
    assert ["py", "scripts/check-website-docs.py", "--base", "main"] in commands
    assert ["py", "scripts/check-commit-messages.py", "--base", "main"] in commands
    assert ["py", "scripts/check-dead-code.py"] in commands
    assert ["py", "mobile/android/scripts/check-contract.py"] in commands
    assert ["py", "scripts/check-protocol-compat.py", "--skip-without-tags"] in commands
    pytest_command = next(c for c in commands if c[1:3] == ["-m", "pytest"])
    assert pytest_command[-len(check_dev.REPO_WIDE_TESTS) :] == list(check_dev.REPO_WIDE_TESTS)
    assert "-n" in pytest_command
    serial = check_dev.build_checks("py", "dev", parallel_tests=False)
    assert all("-n" not in check.command for check in serial)


def test_prints_one_line_per_check_and_the_output_of_failures(check_dev: Any) -> None:
    checks = [
        check_dev.Check("first", ["a"]),
        check_dev.Check("second", ["b", "--flag"]),
        check_dev.Check("third", ["c"]),
    ]

    def runner(check: Any) -> Any:
        passed = check.name != "second"
        return check_dev.Result(check, passed, 1.25, "" if passed else "boom\nbad line")

    lines: list[str] = []
    assert check_dev.run_all(checks, runner, lines.append) == 1
    assert [line.split()[:2] for line in lines[:3]] == [
        ["PASS", "first"],
        ["FAIL", "second"],
        ["PASS", "third"],
    ]
    assert "--- second: b --flag" in lines
    assert "bad line" in lines
    assert lines[-1] == "check-dev: 2 passed, 1 failed"

    passing: list[str] = []
    assert check_dev.run_all(checks[:1], runner, passing.append) == 0
    assert passing[-1] == "check-dev: 1 passed, 0 failed"


def test_a_skipped_check_says_skip_and_why(check_dev: Any) -> None:
    check = check_dev.Check("compat", ["c"])
    reason = "Skipped: No v* tags found."
    result = check_dev.Result(check, True, 0.5, f"{reason}\n")
    lines: list[str] = []
    assert check_dev.run_all([check], lambda _: result, lines.append) == 0
    assert lines[0].split()[:2] == ["SKIP", "compat"]
    assert f"compat: {reason}" in lines
    failing = check_dev.Result(check, False, 0.5, reason)
    assert check_dev.summary_line(failing).startswith("FAIL")


def test_run_check_reports_a_missing_program(check_dev: Any, tmp_path: Path) -> None:
    check = check_dev.Check("missing", [str(tmp_path / "no-such-program")])
    result = check_dev.run_check(check, tmp_path, {})
    assert not result.passed
    assert "Couldn't start" in result.output


def test_finds_a_virtualenv_python_in_the_checkout(check_dev: Any, tmp_path: Path) -> None:
    python = tmp_path / ".venv/bin/python"
    python.parent.mkdir(parents=True)
    python.write_text("")
    assert check_dev.find_python(tmp_path) == str(python)
    assert check_dev.find_python(tmp_path, "/opt/py") == "/opt/py"


def _branch_changing(tmp_path: Path, changed: str) -> Path:
    """A repository whose branch adds ``changed`` on top of a branch named base."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "README.md").write_text("start\n")
    git(repo, "add", "README.md")
    git(repo, "commit", "-q", "-m", "start")
    git(repo, "branch", "base")
    git(repo, "checkout", "-q", "-b", "work")
    path = repo / changed
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("changed\n")
    git(repo, "add", changed)
    git(repo, "commit", "-q", "-m", "change")
    return repo


def test_frontend_lint_runs_npm_run_lint_in_frontend_when_a_frontend_file_changed(
    check_dev: Any, tmp_path: Path
) -> None:
    repo = _branch_changing(tmp_path, "frontend/src/App.jsx")
    (repo / "frontend/node_modules").mkdir()
    check = check_dev.frontend_lint_check(repo, "base")
    assert check.command == ["npm", "run", "lint"]
    assert check.folder == "frontend"
    assert check.outcome is None

    # A stand-in npm records where it ran and with which arguments.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    npm = bin_dir / "npm"
    npm.write_text('#!/bin/sh\necho "ran $* in $(pwd)"\n')
    npm.chmod(0o755)
    result = check_dev.run_check(check, repo, {"PATH": f"{bin_dir}:/usr/bin:/bin"})
    assert result.passed, result.output
    assert result.output.strip() == f"ran run lint in {repo / 'frontend'}"
    lines: list[str] = []
    assert check_dev.run_all([check], lambda _: result, lines.append) == 0
    assert lines[0].split()[:3] == ["PASS", "frontend", "lint"]


def test_frontend_lint_skips_with_a_reason_when_no_frontend_file_changed(
    check_dev: Any, tmp_path: Path
) -> None:
    repo = _branch_changing(tmp_path, "src/gofer/module.py")
    check = check_dev.frontend_lint_check(repo, "base")
    result = check_dev.run_check(check, repo, {})
    assert result.passed
    lines: list[str] = []
    assert check_dev.run_all([check], lambda _: result, lines.append) == 0
    assert lines[0].split()[:3] == ["SKIP", "frontend", "lint"]
    assert "frontend lint: Skipped: no frontend files changed since base." in lines


def test_frontend_lint_fails_and_names_npm_ci_when_node_modules_is_missing(
    check_dev: Any, tmp_path: Path
) -> None:
    repo = _branch_changing(tmp_path, "frontend/src/App.jsx")
    check = check_dev.frontend_lint_check(repo, "base")
    result = check_dev.run_check(check, repo, {})
    assert not result.passed
    assert "run npm ci in frontend first" in result.output
    lines: list[str] = []
    assert check_dev.run_all([check], lambda _: result, lines.append) == 1
    assert lines[0].split()[:3] == ["FAIL", "frontend", "lint"]


def test_frontend_lint_fails_when_the_base_branch_is_unknown(
    check_dev: Any, tmp_path: Path
) -> None:
    repo = _branch_changing(tmp_path, "frontend/src/App.jsx")
    result = check_dev.run_check(check_dev.frontend_lint_check(repo, "no-such-base"), repo, {})
    assert not result.passed
    assert "Couldn't list the files changed since no-such-base" in result.output


def test_the_check_dev_test_itself_is_in_the_repo_wide_list(check_dev: Any) -> None:
    # It scans the whole tests/ tree, so drift it finds must fail the landing check.
    assert "tests/unit/test_check_dev.py" in check_dev.REPO_WIDE_TESTS


def _repo_with(tmp_path: Path, files: dict[str, str], changed: Sequence[str]) -> Path:
    """A repository holding ``files`` whose branch changes ``changed`` on top of base."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "start")
    git(repo, "branch", "base")
    git(repo, "checkout", "-q", "-b", "work")
    for name in changed:
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{path.read_text() if path.exists() else ''}# changed\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "change")
    return repo


def _selected(check: Any) -> list[str]:
    return [word for word in check.command if word.startswith("tests/")]


def test_module_names_follow_the_source_path(check_dev: Any) -> None:
    name = check_dev.module_name
    assert name("src/gofer/cli/commands/rattish_shortcuts.py") == (
        "gofer.cli.commands.rattish_shortcuts"
    )
    assert name("src/gofer/cli/__init__.py") == "gofer.cli"
    assert name("src/gofer/cli/data.json") is None
    assert name("scripts/check-dev.py") is None
    assert name("tests/unit/test_cli_output.py") is None


def test_changing_rattish_shortcuts_selects_test_cli_output(check_dev: Any, tmp_path: Path) -> None:
    changed = "src/gofer/cli/commands/rattish_shortcuts.py"
    output_test = "tests/unit/test_cli_output.py"
    repo = _repo_with(
        tmp_path,
        {
            changed: "",
            output_test: (ROOT / output_test).read_text(encoding="utf-8"),
            "tests/unit/test_other.py": "from gofer.cli.commands import rattish_secrets\n",
        },
        [changed],
    )
    check = check_dev.changed_module_tests_check(repo, "base", "py", parallel_tests=True)
    assert check.name == "tests of changed modules"
    assert check.outcome is None
    assert _selected(check) == [output_test]
    # Same pytest flags and workers as the repo-wide check, only the files differ.
    repo_wide = check_dev.build_checks("py", "base", parallel_tests=True)[2].command
    assert check.command[: -len(_selected(check))] == repo_wide[: -len(check_dev.REPO_WIDE_TESTS)]
    # And the real tests/ tree has that import too.
    assert output_test in check_dev.tests_importing(ROOT, {"gofer.cli.commands.rattish_shortcuts"})


def test_selects_each_import_form_and_nothing_else(check_dev: Any, tmp_path: Path) -> None:
    tests = {
        "tests/unit/test_import.py": "import gofer.app.store as store\n",
        "tests/unit/test_from_module.py": "from gofer.app.store import Store\n",
        "tests/unit/test_from_package.py": "from gofer.app import (\n    other,\n    store,\n)\n",
        "tests/unit/test_similar_names.py": (
            "import gofer.app.stores\nfrom gofer.app import store_two\n"
            "from gofer.app.store_two import x\n"
        ),
        "tests/unit/test_mentions_only.py": '"""gofer.app.store is named here."""\nstore = 1\n',
        "tests/unit/test_relative.py": "from .app import store\n",
        "tests/unit/helper_store.py": "from gofer.app import store\n",
        # Already run by the repo-wide check.
        "tests/unit/test_cli_parity.py": "from gofer.app import store\n",
    }
    repo = _repo_with(tmp_path, {"src/gofer/app/store.py": "", **tests}, ["src/gofer/app/store.py"])
    check = check_dev.changed_module_tests_check(repo, "base", "py", parallel_tests=False)
    assert _selected(check) == [
        "tests/unit/test_from_module.py",
        "tests/unit/test_from_package.py",
        "tests/unit/test_import.py",
    ]
    assert "-n" not in check.command


def test_runs_the_selected_tests_and_fails_when_one_fails(check_dev: Any, tmp_path: Path) -> None:
    repo = _repo_with(
        tmp_path,
        {
            "src/gofer/__init__.py": "",
            "src/gofer/sample.py": "VALUE = 1\n",
            "tests/test_sample.py": "from gofer import sample\n\n"
            "def test_value():\n    assert sample.VALUE == 2\n",
        },
        ["src/gofer/sample.py"],
    )
    check = check_dev.changed_module_tests_check(repo, "base", sys.executable, parallel_tests=False)
    env = {**os.environ, "PYTHONPATH": str(repo / "src")}
    env.pop("PYTEST_ADDOPTS", None)
    result = check_dev.run_check(check, repo, env)
    assert not result.passed
    assert "FAILED tests/test_sample.py::test_value" in result.output
    lines: list[str] = []
    assert check_dev.run_all([check], lambda _: result, lines.append) == 1
    assert lines[0].startswith("FAIL  tests of changed modules")

    (repo / "src/gofer/sample.py").write_text("VALUE = 2\n")
    assert check_dev.run_check(check, repo, env).passed


def test_more_than_150_selected_files_skip_with_a_pointer_to_the_full_suite(
    check_dev: Any, tmp_path: Path
) -> None:
    count = check_dev.MAX_CHANGED_MODULE_TESTS + 1
    tests = {f"tests/unit/test_{n}.py": "from gofer.app import store\n" for n in range(count)}
    repo = _repo_with(tmp_path, {"src/gofer/app/store.py": "", **tests}, ["src/gofer/app/store.py"])
    check = check_dev.changed_module_tests_check(repo, "base", "py", parallel_tests=True)
    result = check_dev.run_check(check, repo, {})
    assert result.passed
    assert result.output.startswith("Skipped: ")
    assert f"{count} test files" in result.output
    assert "AGENTS.md" in result.output and "full suite" in result.output
    lines: list[str] = []
    assert check_dev.run_all([check], lambda _: result, lines.append) == 0
    assert lines[0].startswith("SKIP  tests of changed modules")
    assert any(line.startswith("tests of changed modules: Skipped: ") for line in lines)
    # The guard reads the cap, so the cap is what the ticket asked for.
    assert check_dev.MAX_CHANGED_MODULE_TESTS == 150


def test_changed_module_tests_skip_when_no_source_module_changed(
    check_dev: Any, tmp_path: Path
) -> None:
    repo = _branch_changing(tmp_path, "frontend/src/App.jsx")
    result = check_dev.run_check(
        check_dev.changed_module_tests_check(repo, "base", "py", parallel_tests=False), repo, {}
    )
    assert result.passed
    assert result.skip_reason == (
        "Skipped: no src/gofer module, test file or test helper changed since base."
    )


def test_changed_module_tests_skip_when_no_test_imports_the_module(
    check_dev: Any, tmp_path: Path
) -> None:
    repo = _branch_changing(tmp_path, "src/gofer/lonely.py")
    result = check_dev.run_check(
        check_dev.changed_module_tests_check(repo, "base", "py", parallel_tests=False), repo, {}
    )
    assert result.passed
    assert result.skip_reason is not None
    assert "no test file" in result.skip_reason


def test_changed_module_tests_fail_when_the_base_branch_is_unknown(
    check_dev: Any, tmp_path: Path
) -> None:
    repo = _branch_changing(tmp_path, "src/gofer/module.py")
    check = check_dev.changed_module_tests_check(repo, "no-such-base", "py", parallel_tests=False)
    result = check_dev.run_check(check, repo, {})
    assert not result.passed
    assert "Couldn't list the files changed since no-such-base" in result.output


def test_a_branch_changing_only_a_test_file_runs_that_file(check_dev: Any, tmp_path: Path) -> None:
    repo = _repo_with(
        tmp_path,
        {
            "tests/unit/test_x.py": "def test_x():\n    pass\n",
            "tests/unit/test_y.py": "def test_y():\n    pass\n",
            "tests/unit/helper_x.py": "",
        },
        ["tests/unit/test_x.py", "tests/unit/helper_x.py"],
    )
    check = check_dev.changed_module_tests_check(repo, "base", "py", parallel_tests=False)
    assert check.outcome is None
    assert _selected(check) == ["tests/unit/test_x.py"]


def test_a_deleted_or_repo_wide_test_file_is_not_run_again(check_dev: Any, tmp_path: Path) -> None:
    repo = _repo_with(
        tmp_path,
        {
            "tests/unit/test_gone.py": "",
            "tests/unit/test_shared_test_helpers.py": "",
            "tests/unit/test_kept.py": "",
        },
        ["tests/unit/test_shared_test_helpers.py", "tests/unit/test_kept.py"],
    )
    git(repo, "rm", "-q", "tests/unit/test_gone.py")
    git(repo, "commit", "-q", "-m", "remove")
    check = check_dev.changed_module_tests_check(repo, "base", "py", parallel_tests=False)
    assert _selected(check) == ["tests/unit/test_kept.py"]

    git(repo, "rm", "-q", "tests/unit/test_kept.py")
    git(repo, "commit", "-q", "-m", "remove the other")
    result = check_dev.run_check(
        check_dev.changed_module_tests_check(repo, "base", "py", parallel_tests=False), repo, {}
    )
    assert result.passed
    assert result.skip_reason == (
        "Skipped: no test file outside REPO_WIDE_TESTS changed or imports a changed module."
    )


def test_a_branch_changing_only_a_test_helper_runs_the_tests_that_import_it(
    check_dev: Any, tmp_path: Path
) -> None:
    helper = "tests/helpers/brain_library.py"
    repo = _repo_with(
        tmp_path,
        {
            "tests/__init__.py": "",
            "tests/helpers/__init__.py": "",
            helper: "def library():\n    return 1\n",
            "tests/helpers/boards.py": "",
            "tests/unit/test_from_module.py": (
                "from tests.helpers.brain_library import library as library\n"
            ),
            "tests/unit/test_from_package.py": "from tests.helpers import brain_library\n",
            "tests/unit/test_import.py": "import tests.helpers.brain_library\n",
            "tests/unit/test_other_helper.py": "from tests.helpers.boards import act\n",
            "tests/unit/test_mentions_only.py": '"""Uses brain_library from gofer."""\n',
            "tests/unit/test_gofer_module.py": "from gofer.ui.brain_library import BrainLibrary\n",
        },
        [helper],
    )
    check = check_dev.changed_module_tests_check(repo, "base", "py", parallel_tests=False)
    assert check.outcome is None
    assert _selected(check) == [
        "tests/unit/test_from_module.py",
        "tests/unit/test_from_package.py",
        "tests/unit/test_import.py",
    ]
    # And the real tests/ tree has that import too.
    real = check_dev.tests_importing(ROOT, {check_dev.helper_module(helper)})
    assert "tests/unit/test_brain_agent_tokens.py" in real


def test_a_helper_run_as_a_script_selects_the_tests_that_name_its_file(
    check_dev: Any, tmp_path: Path
) -> None:
    helper = "tests/helpers/fake_provider_cli.py"
    repo = _repo_with(
        tmp_path,
        {
            helper: "",
            "tests/unit/test_wire.py": 'HELPER = HERE / "helpers" / "fake_provider_cli.py"\n',
            "tests/unit/test_unrelated.py": "",
        },
        [helper],
    )
    check = check_dev.changed_module_tests_check(repo, "base", "py", parallel_tests=False)
    assert _selected(check) == ["tests/unit/test_wire.py"]


@pytest.mark.parametrize(
    "changed",
    [
        "tests/conftest.py",
        "tests/helpers/__init__.py",
        "tests/unit/conftest.py",
        "mobile/android/conftest.py",
        # tests/conftest.py loads it as a plugin, so every test runs it.
        "tests/helpers/serial_tests.py",
    ],
)
def test_a_file_every_test_loads_skips_with_a_pointer_to_the_full_suite(
    check_dev: Any, tmp_path: Path, changed: str
) -> None:
    repo = _repo_with(
        tmp_path,
        {
            "tests/conftest.py": 'pytest_plugins = ["tests.helpers.serial_tests"]\n',
            "tests/helpers/__init__.py": "",
            "tests/helpers/serial_tests.py": "",
            "tests/unit/test_x.py": "",
            "src/gofer/app/store.py": "",
            "tests/unit/test_store.py": "from gofer.app import store\n",
        },
        [changed, "tests/unit/test_x.py", "src/gofer/app/store.py"],
    )
    check = check_dev.changed_module_tests_check(repo, "base", "py", parallel_tests=False)
    result = check_dev.run_check(check, repo, {})
    assert result.passed
    assert result.skip_reason == (
        f"Skipped: {changed} changed, which every test loads: {check_dev.FULL_SUITE_RULE}"
    )
    lines: list[str] = []
    assert check_dev.run_all([check], lambda _: result, lines.append) == 0
    assert lines[0].startswith("SKIP  tests of changed modules")


def test_the_shared_helper_scan_is_in_the_repo_wide_list(check_dev: Any) -> None:
    # It reads every file in tests/unit, so a change anywhere there can fail it.
    assert "tests/unit/test_shared_test_helpers.py" in check_dev.REPO_WIDE_TESTS


def test_only_the_exact_helper_a_conftest_loads_counts_as_loaded_by_every_test(
    check_dev: Any, tmp_path: Path
) -> None:
    repo = _repo_with(
        tmp_path,
        {
            "tests/conftest.py": (
                'pytest_plugins = ["tests.helpers.serial_tests"]\n'
                "from tests.helpers import time_limit\n"
            ),
            "tests/helpers/serial.py": "",
            "tests/helpers/time_limit.py": "",
            "tests/unit/test_serial.py": "from tests.helpers import serial\n",
        },
        ["tests/helpers/serial.py"],
    )
    # tests.helpers.serial is only a prefix of the plugin's name, so it runs as usual.
    check = check_dev.changed_module_tests_check(repo, "base", "py", parallel_tests=False)
    assert check.outcome is None
    assert _selected(check) == ["tests/unit/test_serial.py"]
    helpers = {"tests.helpers.time_limit": "tests/helpers/time_limit.py"}
    assert check_dev.loaded_by_every_test(repo, [], helpers) == ["tests/helpers/time_limit.py"]


RUN_TESTS = "frontend/electron/tests/run-tests.cjs"
POLICY = "frontend/electron/browser-policy.cjs"
POLICY_TEST = "frontend/electron/tests/browser-policy.test.cjs"
# A SEPARATE file (real Chrome) that also requires browser-policy.cjs.
CHROME_TEST = "frontend/electron/tests/chrome-browser.test.cjs"


def _frontend_repo(tmp_path: Path, files: dict[str, str], changed: Sequence[str]) -> Path:
    """A repository with the real run-tests.cjs and ``files`` whose branch changes
    ``changed``, with a frontend/node_modules folder."""
    runner = (ROOT / RUN_TESTS).read_text(encoding="utf-8")
    repo = _repo_with(tmp_path, {RUN_TESTS: runner, **files}, changed)
    (repo / "frontend/node_modules").mkdir()
    return repo


def _frontend_selected(check: Any) -> list[str]:
    return [word for word in check.command if word.endswith((".test.mjs", ".test.cjs"))]


def test_changing_browser_policy_selects_its_test_and_names_the_separate_one(
    check_dev: Any, tmp_path: Path
) -> None:
    repo = _frontend_repo(
        tmp_path,
        {
            POLICY: "",
            POLICY_TEST: (ROOT / POLICY_TEST).read_text(encoding="utf-8"),
            CHROME_TEST: 'const policy = require("../browser-policy.cjs");\n',
            "frontend/electron/tests/other.test.cjs": 'require("../browser-sessions.cjs");\n',
        },
        [POLICY],
    )
    check = check_dev.frontend_tests_check(repo, "base", "node")
    assert check.name == "frontend tests of changed files"
    assert check.folder == "frontend"
    assert check.outcome is None
    assert _frontend_selected(check) == ["electron/tests/browser-policy.test.cjs"]
    assert check.command[: -len(_frontend_selected(check))] == [
        "node",
        *check_dev.FRONTEND_TEST_ARGS,
    ]
    assert check.left_out is not None
    assert "electron/tests/chrome-browser.test.cjs" in check.left_out
    assert "run npm test in frontend" in check.left_out

    result = check_dev.Result(check, True, 2.0, "ℹ pass 12\n")
    lines: list[str] = []
    assert check_dev.run_all([check], lambda _: result, lines.append) == 0
    assert lines[0].split()[:5] == ["PASS", "frontend", "tests", "of", "changed"]
    skip_lines = [line for line in lines if line.startswith(f"{check.name}: Skipped: ")]
    assert len(skip_lines) == 1
    assert "electron/tests/chrome-browser.test.cjs" in skip_lines[0]
    assert "npm test" in skip_lines[0]
    # The real tree has that import too.
    assert POLICY_TEST in check_dev.frontend_tests_importing(ROOT, {POLICY})


def test_a_branch_changing_only_a_separate_test_skips_and_names_it(
    check_dev: Any, tmp_path: Path
) -> None:
    repo = _frontend_repo(tmp_path, {CHROME_TEST: "", POLICY_TEST: ""}, [CHROME_TEST])
    check = check_dev.frontend_tests_check(repo, "base", "node")
    result = check_dev.run_check(check, repo, {})
    assert result.passed
    assert result.skip_reason is not None
    assert "electron/tests/chrome-browser.test.cjs" in result.skip_reason
    assert "run npm test in frontend" in result.skip_reason
    assert POLICY_TEST.removeprefix("frontend/") not in check.command
    lines: list[str] = []
    assert check_dev.run_all([check], lambda _: result, lines.append) == 0
    assert lines[0].split()[0] == "SKIP"
    assert sum("chrome-browser.test.cjs" in line for line in lines) == 1


def test_frontend_tests_select_each_import_form_and_changed_tests(
    check_dev: Any, tmp_path: Path
) -> None:
    tests = {
        "frontend/src/lib/from.test.mjs": 'import { a } from "./store.js";\n',
        "frontend/src/lib/dynamic.test.mjs": 'const m = await import("./store.js");\n',
        "frontend/src/lib/bare.test.mjs": "import './store.js';\n",
        "frontend/src/pages/up.test.mjs": 'import store from "../lib/store.js";\n',
        "frontend/electron/tests/require.test.cjs": "require('../../src/lib/store.js');\n",
        "frontend/electron/tests/no-ending.test.cjs": 'require("../main-helper");\n',
        "frontend/src/lib/similar.test.mjs": 'import x from "./store.json.js";\n',
        "frontend/src/lib/path-only.test.mjs": 'const file = path.join(dir, "store.js");\n',
        "frontend/src/lib/package.test.mjs": 'import store from "store.js";\n',
        "frontend/src/lib/changed.test.mjs": "",
        "frontend/src/lib/gone.test.mjs": "",
        # Not test files: a helper that imports the module, and a test with the
        # other folder's ending.
        "frontend/src/lib/helper.mjs": 'import "./store.js";\n',
        "frontend/src/lib/wrong.test.cjs": 'require("./store.js");\n',
    }
    files = {"frontend/src/lib/store.js": "", "frontend/electron/main-helper.cjs": "", **tests}
    changed = [
        "frontend/src/lib/store.js",
        "frontend/electron/main-helper.cjs",
        "frontend/src/lib/changed.test.mjs",
    ]
    repo = _frontend_repo(tmp_path, files, changed)
    git(repo, "rm", "-q", "frontend/src/lib/gone.test.mjs")
    git(repo, "commit", "-q", "-m", "remove")
    check = check_dev.frontend_tests_check(repo, "base", "node")
    assert check.left_out is None
    assert _frontend_selected(check) == [
        "electron/tests/no-ending.test.cjs",
        "electron/tests/require.test.cjs",
        "src/lib/bare.test.mjs",
        "src/lib/changed.test.mjs",
        "src/lib/dynamic.test.mjs",
        "src/lib/from.test.mjs",
        "src/pages/up.test.mjs",
    ]


MAIN_JS = "frontend/electron/main.js"
LIFECYCLE_TEST = "frontend/electron/tests/background-lifecycle.test.cjs"
HARDENING_TEST = "frontend/electron/tests/security-hardening.test.cjs"
BACKGROUND_DISPLAY = "frontend/electron/tests/background-display.test.cjs"
TEST_TMP = "frontend/electron/tests/test-tmp.test.cjs"


def test_changing_main_js_selects_the_tests_that_read_it_by_path(
    check_dev: Any, tmp_path: Path
) -> None:
    files = {
        MAIN_JS: "",
        LIFECYCLE_TEST: (ROOT / LIFECYCLE_TEST).read_text(encoding="utf-8"),
        HARDENING_TEST: (ROOT / HARDENING_TEST).read_text(encoding="utf-8"),
        "frontend/electron/tests/parts.test.cjs": 'path.resolve(__dirname, "..", "main.js");\n',
        "frontend/src/lib/meta.test.mjs": (
            'path.join(import.meta.dirname, "../../electron/main.js");\n'
        ),
        # Not reads of main.js: another folder, a template with a value, a name
        # finished at run time, and a different file.
        "frontend/electron/tests/elsewhere.test.cjs": 'path.join(root, "../main.js");\n',
        "frontend/electron/tests/template.test.cjs": "path.join(__dirname, `../${name}.js`);\n",
        "frontend/electron/tests/variable.test.cjs": 'path.join(__dirname, "..", name);\n',
        "frontend/electron/tests/other.test.cjs": 'path.join(__dirname, "../main.json");\n',
    }
    repo = _frontend_repo(tmp_path, files, [MAIN_JS])
    check = check_dev.frontend_tests_check(repo, "base", "node")
    assert check.outcome is None
    assert _frontend_selected(check) == [
        "electron/tests/background-lifecycle.test.cjs",
        "electron/tests/parts.test.cjs",
        "electron/tests/security-hardening.test.cjs",
        "src/lib/meta.test.mjs",
    ]
    # The real tree reads main.js the same way.
    readers = check_dev.frontend_tests_importing(ROOT, {MAIN_JS})
    assert {LIFECYCLE_TEST, HARDENING_TEST} <= set(readers)


def test_frontend_reads_follow_path_join_and_path_resolve(check_dev: Any) -> None:
    test_file = "frontend/electron/tests/x.test.cjs"
    source = "\n".join(
        [
            "path.join(__dirname, '../main.js')",
            'path.join(__dirname, "..", "..", "src", "pages", "App.jsx")',
            'path.join(__dirname,"git-status.cjs",)',
            'path.resolve(__dirname, "/etc", "passwd")',
            'path.join(__dirname, "/abs.cjs")',
            'path.join(__dirname, "..", name)',
        ]
    )
    assert check_dev.frontend_reads(test_file, source) == {
        "frontend/electron/main.js",
        "frontend/src/pages/App.jsx",
        "frontend/electron/tests/git-status.cjs",
        "/etc/passwd",
        "frontend/electron/tests/abs.cjs",
    }


APP_JSX = "frontend/src/pages/App.jsx"
APP_JSX_URL_READERS = (
    "frontend/src/lib/appHooks.test.mjs",
    "frontend/src/lib/chatThreads.test.mjs",
    "frontend/src/lib/viewPreload.test.mjs",
)
TICKET_BOARD_CSS = "frontend/src/components/TicketBoard.css"
TICKET_BOARD_CONTRAST = "frontend/src/lib/ticketBoardContrast.test.mjs"


def test_changing_app_jsx_selects_the_tests_that_read_it_by_import_meta_url(
    check_dev: Any, tmp_path: Path
) -> None:
    readers = {test: (ROOT / test).read_text(encoding="utf-8") for test in APP_JSX_URL_READERS}
    files = {
        APP_JSX: "",
        **readers,
        # Not reads of App.jsx: a URL that isn't relative to the test's module, and
        # another file in the same folder.
        "frontend/src/lib/cwd.test.mjs": 'fs.readFileSync(new URL("../pages/App.jsx", base));\n',
        "frontend/src/lib/other.test.mjs": (
            'fs.readFileSync(new URL("../pages/Other.jsx", import.meta.url));\n'
        ),
    }
    repo = _frontend_repo(tmp_path, files, [APP_JSX])
    check = check_dev.frontend_tests_check(repo, "base", "node")
    assert check.outcome is None
    assert _frontend_selected(check) == [
        test.removeprefix("frontend/") for test in sorted(APP_JSX_URL_READERS)
    ]
    # The real tree reads App.jsx the same way.
    assert set(APP_JSX_URL_READERS) <= set(check_dev.frontend_tests_importing(ROOT, {APP_JSX}))


def test_changing_ticket_board_css_selects_its_contrast_test(
    check_dev: Any, tmp_path: Path
) -> None:
    files = {
        TICKET_BOARD_CSS: "",
        TICKET_BOARD_CONTRAST: (ROOT / TICKET_BOARD_CONTRAST).read_text(encoding="utf-8"),
    }
    repo = _frontend_repo(tmp_path, files, [TICKET_BOARD_CSS])
    check = check_dev.frontend_tests_check(repo, "base", "node")
    assert _frontend_selected(check) == ["src/lib/ticketBoardContrast.test.mjs"]
    real = check_dev.frontend_tests_importing(ROOT, {TICKET_BOARD_CSS})
    assert TICKET_BOARD_CONTRAST in real


def test_a_template_url_with_a_folder_prefix_reads_every_file_in_that_folder(
    check_dev: Any, tmp_path: Path
) -> None:
    files = {
        "frontend/src/components/ChatPane.jsx": "",
        "frontend/src/components/rem/RemCard.jsx": "",
        "frontend/src/lib/components.test.mjs": (
            "fs.readFileSync(new URL(`../components/${file}`, import.meta.url));\n"
        ),
        "frontend/src/lib/own.test.mjs": (
            "readFileSync(new URL(`./${file}`, import.meta.url), 'utf8');\n"
        ),
    }
    repo = _frontend_repo(tmp_path, files, ["frontend/src/components/ChatPane.jsx"])
    check = check_dev.frontend_tests_check(repo, "base", "node")
    assert _frontend_selected(check) == ["src/lib/components.test.mjs"]

    # A file in a subfolder isn't in the folder the template names.
    git(repo, "branch", "deep-base")
    (repo / "frontend/src/components/rem/RemCard.jsx").write_text("// edited\n")
    git(repo, "commit", "-q", "-am", "edit")
    result = check_dev.run_check(check_dev.frontend_tests_check(repo, "deep-base"), repo, {})
    assert result.skip_reason is not None and "no frontend test file" in result.skip_reason

    # The real chatThreads test reads the components folder this way.
    real = check_dev.frontend_tests_importing(ROOT, {"frontend/src/components/ChatPane.jsx"})
    assert "frontend/src/lib/chatThreads.test.mjs" in real


def test_frontend_reads_follow_read_file_sync_of_an_import_meta_url(check_dev: Any) -> None:
    test_file = "frontend/src/lib/x.test.mjs"
    source = "\n".join(
        [
            'fs.readFileSync(new URL("../pages/App.jsx", import.meta.url), "utf8")',
            "readFileSync(new URL('./store.js?raw#top', import.meta.url))",
            "fs.readFileSync( new URL( `../components/TicketBoard.css` , import.meta.url ) )",
            "fs.readFileSync(new URL(`../components/${file}`, import.meta.url))",
            "fs.readFileSync(new URL(`./${file}`, import.meta.url))",
            'fs.readFileSync(new URL("../../../tests/fixtures/a.json", import.meta.url))',
            # Not reads with a fixed path: no fixed folder, a URL with a scheme, an
            # absolute path, another base and a URL that's built but not read here.
            "fs.readFileSync(new URL(`${file}.js`, import.meta.url))",
            'fs.readFileSync(new URL("file:///etc/passwd", import.meta.url))',
            'fs.readFileSync(new URL("/etc/passwd", import.meta.url))',
            'fs.readFileSync(new URL("./base.js", base))',
            'const COMPONENTS = new URL("../components/", import.meta.url);',
            # Outside a template, ${ is plain text.
            'fs.readFileSync(new URL("./a${b}.js", import.meta.url))',
        ]
    )
    assert check_dev.frontend_reads(test_file, source) == {
        "frontend/src/pages/App.jsx",
        "frontend/src/lib/store.js",
        "frontend/src/components/TicketBoard.css",
        "frontend/src/components/",
        "frontend/src/lib/",
        "tests/fixtures/a.json",
        "frontend/src/lib/a${b}.js",
    }


def test_adding_a_file_where_a_guard_reads_selects_the_guard(
    check_dev: Any, tmp_path: Path
) -> None:
    guards = {
        guard: (ROOT / guard).read_text(encoding="utf-8")
        for guard in (BACKGROUND_DISPLAY, TEST_TMP)
    }
    # Git doesn't follow an empty file's rename, so x.cjs has text.
    files = {
        "frontend/electron/tests/old-app.cjs": "",
        "frontend/electron/x.cjs": "module.exports = { x: 1 };\n",
        **guards,
    }
    repo = _frontend_repo(tmp_path, files, ["frontend/electron/tests/new-app.cjs"])
    check = check_dev.frontend_tests_check(repo, "base", "node")
    assert check.outcome is None
    assert _frontend_selected(check) == [
        "electron/tests/background-display.test.cjs",
        "electron/tests/test-tmp.test.cjs",
    ]

    # A file renamed into a folder a guard reads counts as added there.
    git(repo, "branch", "renamed-base")
    (repo / "frontend/benchmarks").mkdir()
    git(repo, "mv", "frontend/electron/x.cjs", "frontend/benchmarks/x.cjs")
    git(repo, "commit", "-q", "-m", "rename")
    check = check_dev.frontend_tests_check(repo, "renamed-base", "node")
    assert _frontend_selected(check) == ["electron/tests/background-display.test.cjs"]

    # Changing a file that was already there selects no guard.
    git(repo, "branch", "edited-base")
    (repo / "frontend/electron/tests/old-app.cjs").write_text("// edited\n")
    git(repo, "commit", "-q", "-am", "edit")
    result = check_dev.run_check(check_dev.frontend_tests_check(repo, "edited-base"), repo, {})
    assert result.passed
    assert result.skip_reason is not None and "no frontend test file" in result.skip_reason


def test_a_guard_outside_frontend_runs_when_its_folder_gets_a_file(
    check_dev: Any, tmp_path: Path
) -> None:
    guard = "frontend/src/lib/rattishFieldEditors.test.mjs"
    repo = _frontend_repo(tmp_path, {guard: ""}, ["rattish/contracts/new.json"])
    check = check_dev.frontend_tests_check(repo, "base", "node")
    assert _frontend_selected(check) == ["src/lib/rattishFieldEditors.test.mjs"]


def test_every_frontend_guard_exists_and_reads_the_folders_listed(check_dev: Any) -> None:
    for guard, folders in check_dev.FRONTEND_GUARDS.items():
        assert check_dev.is_frontend_test_file(guard), guard
        source = (ROOT / guard).read_text(encoding="utf-8")
        assert "readdirSync(" in source, guard
        assert all((ROOT / folder).is_dir() for folder, _ in folders), guard


def test_frontend_tests_run_in_frontend_with_the_serial_flags(
    check_dev: Any, tmp_path: Path
) -> None:
    test_file = "frontend/src/lib/sample.test.mjs"
    repo = _frontend_repo(tmp_path, {test_file: ""}, [test_file])
    # A stand-in node records where it ran and with which arguments.
    node = tmp_path / "node"
    node.write_text('#!/bin/sh\necho "ran $* in $(pwd)"\n')
    node.chmod(0o755)
    check = check_dev.frontend_tests_check(repo, "base", str(node))
    result = check_dev.run_check(check, repo, {"PATH": "/usr/bin:/bin"})
    assert result.passed, result.output
    flags = " ".join(check_dev.FRONTEND_TEST_ARGS)
    assert result.output.strip() == f"ran {flags} src/lib/sample.test.mjs in {repo / 'frontend'}"
    assert "--test-force-exit" in check_dev.FRONTEND_TEST_ARGS
    # The flags are npm run test:serial's, plus the force exit.
    scripts = json.loads((ROOT / "frontend/package.json").read_text(encoding="utf-8"))["scripts"]
    serial = shlex.split(scripts["test:serial"])
    assert serial[0] == "node"
    first_file = next(n for n, word in enumerate(serial) if word.startswith("src/"))
    serial_flags = serial[1:first_file]
    assert serial_flags == [a for a in check_dev.FRONTEND_TEST_ARGS if a != "--test-force-exit"]

    failing = tmp_path / "failing-node"
    failing.write_text("#!/bin/sh\necho 'not ok 1'\nexit 1\n")
    failing.chmod(0o755)
    check = check_dev.frontend_tests_check(repo, "base", str(failing))
    result = check_dev.run_check(check, repo, {"PATH": "/usr/bin:/bin"})
    assert not result.passed
    lines: list[str] = []
    assert check_dev.run_all([check], lambda _: result, lines.append) == 1
    assert lines[0].startswith("FAIL  frontend tests of changed files")


def test_more_than_60_frontend_tests_skip_with_a_pointer_to_the_full_suite(
    check_dev: Any, tmp_path: Path
) -> None:
    count = check_dev.MAX_FRONTEND_TESTS + 1
    tests = {f"frontend/src/lib/t{n}.test.mjs": 'import "./store.js";\n' for n in range(count)}
    repo = _frontend_repo(
        tmp_path, {"frontend/src/lib/store.js": "", **tests}, ["frontend/src/lib/store.js"]
    )
    result = check_dev.run_check(check_dev.frontend_tests_check(repo, "base"), repo, {})
    assert result.passed
    assert result.skip_reason is not None
    assert f"{count} frontend test files" in result.skip_reason
    assert "AGENTS.md" in result.skip_reason and "full suite" in result.skip_reason
    assert check_dev.MAX_FRONTEND_TESTS == 60


def test_frontend_tests_skip_when_nothing_frontend_changed_or_nothing_matches(
    check_dev: Any, tmp_path: Path
) -> None:
    repo = _branch_changing(tmp_path, "src/gofer/module.py")
    result = check_dev.run_check(check_dev.frontend_tests_check(repo, "base"), repo, {})
    assert result.passed
    assert result.skip_reason == (
        "Skipped: no frontend/src or frontend/electron file changed since base."
    )

    lonely = tmp_path / "lonely"
    lonely.mkdir()
    module = "frontend/src/lib/lonely.js"
    repo = _frontend_repo(lonely, {module: ""}, [module])
    result = check_dev.run_check(check_dev.frontend_tests_check(repo, "base"), repo, {})
    assert result.passed
    assert result.skip_reason is not None
    assert "no frontend test file" in result.skip_reason


def test_frontend_tests_fail_like_the_lint_when_node_modules_is_missing(
    check_dev: Any, tmp_path: Path
) -> None:
    repo = _branch_changing(tmp_path, "frontend/src/lib/x.test.mjs")
    result = check_dev.run_check(check_dev.frontend_tests_check(repo, "base"), repo, {})
    lint = check_dev.run_check(check_dev.frontend_lint_check(repo, "base"), repo, {})
    assert not result.passed and not lint.passed
    assert result.output == lint.output
    assert "run npm ci in frontend first" in result.output

    unknown = check_dev.frontend_tests_check(repo, "no-such-base")
    result = check_dev.run_check(unknown, repo, {})
    assert not result.passed
    assert "Couldn't list the files changed since no-such-base" in result.output


def test_frontend_tests_fail_when_the_separate_list_cant_be_read(
    check_dev: Any, tmp_path: Path
) -> None:
    repo = _branch_changing(tmp_path, "frontend/src/lib/x.test.mjs")
    (repo / "frontend/node_modules").mkdir()
    result = check_dev.run_check(check_dev.frontend_tests_check(repo, "base"), repo, {})
    assert not result.passed
    assert "SEPARATE" in result.output
    (repo / RUN_TESTS).parent.mkdir(parents=True)
    (repo / RUN_TESTS).write_text("const OTHER = [];\n")
    result = check_dev.run_check(check_dev.frontend_tests_check(repo, "base"), repo, {})
    assert not result.passed
    assert "Found no SEPARATE list" in result.output


def test_the_separate_list_matches_run_tests(check_dev: Any) -> None:
    separate = check_dev.separate_frontend_tests(ROOT)
    assert "electron/tests/chrome-signin.test.cjs" in separate
    assert "electron/git-efficiency.test.cjs" in separate
    assert all((ROOT / "frontend" / file).is_file() for file in separate)
    source = (ROOT / RUN_TESTS).read_text(encoding="utf-8")
    block = source.split("const SEPARATE = [", 1)[1].split("];", 1)[0]
    assert len(separate) == block.count(".test.cjs")


def test_find_node_uses_the_nvmrc_version_when_nvm_has_it(check_dev: Any, tmp_path: Path) -> None:
    (tmp_path / ".nvmrc").write_text("22.23.4\n")
    env = {"NVM_DIR": str(tmp_path / "nvm")}
    assert check_dev.find_node(tmp_path, env) == "node"
    node = tmp_path / "nvm/versions/node/v22.23.4/bin/node"
    node.parent.mkdir(parents=True)
    node.write_text("")
    assert check_dev.find_node(tmp_path, env) == str(node)
    assert check_dev.find_node(tmp_path / "no-checkout", env) == "node"


def test_checks_run_with_the_nvmrc_node_first_on_path(check_dev: Any, tmp_path: Path) -> None:
    (tmp_path / ".nvmrc").write_text("22.23.4\n")
    node = tmp_path / "nvm/versions/node/v22.23.4/bin/node"
    node.parent.mkdir(parents=True)
    node.write_text("")
    base = {"NVM_DIR": str(tmp_path / "nvm"), "PATH": os.pathsep.join(["/nvm/v20/bin", "/usr/bin"])}

    env = check_dev.check_env(tmp_path, base)

    assert env["PATH"].split(os.pathsep) == [str(node.parent), "/nvm/v20/bin", "/usr/bin"]
    assert base["PATH"] == os.pathsep.join(["/nvm/v20/bin", "/usr/bin"])


def test_checks_keep_path_without_the_nvmrc_node(check_dev: Any, tmp_path: Path) -> None:
    (tmp_path / ".nvmrc").write_text("22.23.4\n")
    base = {"NVM_DIR": str(tmp_path / "nvm"), "PATH": "/usr/bin", "FORCE_COLOR": "1"}

    env = check_dev.check_env(tmp_path, base)

    assert env["PATH"] == "/usr/bin"
    assert "FORCE_COLOR" not in env
    assert env["NO_COLOR"] == "1"
    assert env["PYTHONPATH"] == str(tmp_path / "src")
    bare = check_dev.check_env(tmp_path, {"NVM_DIR": str(tmp_path / "nvm")})
    assert "PATH" not in bare
