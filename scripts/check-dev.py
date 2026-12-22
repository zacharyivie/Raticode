#!/usr/bin/env python3
"""Run the quick repository-wide checks before a branch lands on dev.

Targeted tests for a change can pass while a check that reads the whole repository
fails: the CLI parity manifest, the website address, no credential on the command
line, the phone protocol. This script runs those checks together and prints one
PASS or FAIL line for each, then the output of any check that failed:

- ``ruff check src tests``
- ``mypy src tests``
- the repository-wide test files in ``REPO_WIDE_TESTS``
- tests of changed modules, from the files ``git diff --name-only <base>...HEAD``
  lists, less the files ``REPO_WIDE_TESTS`` already runs:

  - the test files under ``tests/`` that import a changed ``src/gofer/**/*.py``
    module, as ``import gofer.a.b``, ``from gofer.a.b import ...`` or
    ``from gofer.a import b``
  - every changed ``tests/**/test_*.py`` file that still exists
  - the test files under ``tests/`` that import a changed ``tests/helpers`` module
    the same ways (``from tests.helpers.brain_library import ...``) or name its file,
    as tests that run a helper as a script do

  It prints SKIP when none of those changed or no test imports one, and tells you to
  run the full suite instead when more than ``MAX_CHANGED_MODULE_TESTS`` files match
  or the branch changes a file every test loads: a ``conftest.py``,
  ``tests/helpers/__init__.py`` or a helper a ``conftest.py`` loads as a plugin.
- ``scripts/check-website-docs.py``
- ``scripts/check-commit-messages.py``: no commit message credits an AI tool
- ``scripts/check-dead-code.py``: no function, class, constant, export, frontend module,
  dependency or CSS class without users
- ``mobile/android/scripts/check-contract.py``: the phone protocol's schemas and fixtures
- ``scripts/check-protocol-compat.py``: messages from the last release still fit the
  protocol. A clone without v* tags prints SKIP and the reason instead.
- ``npm run lint`` in ``frontend/``, when ``git diff --name-only <base>...HEAD`` lists a
  file under ``frontend/``. Otherwise it prints SKIP and says no frontend files changed.
  It fails when ``frontend/node_modules`` is missing: run ``npm ci`` in ``frontend/``
  (or link the main checkout's ``node_modules`` into a worktree) first.
- frontend tests of changed files, in ``frontend/`` with the flags of
  ``npm run test:serial`` plus ``--test-force-exit``, so a test that leaves a handle
  open can't hang the run:

  - every changed ``frontend/src/**/*.test.mjs`` and ``frontend/electron/**/*.test.cjs``
    file that still exists
  - the test files among those whose relative ``require()`` or ``import`` specifier
    names a changed file under ``frontend/src`` or ``frontend/electron`` (direct
    importers only), or that read one as text by a path built from their own folder
    and string literals only: ``path.join(__dirname, "../main.js")``,
    ``path.resolve(__dirname, "..", "preload.cjs")`` or the same with
    ``import.meta.dirname``, or with ``fs.readFileSync(new URL("../pages/App.jsx",
    import.meta.url))``. A template literal there with a fixed folder prefix, such as
    ``new URL(`../components/${file}`, import.meta.url)``, counts as reading every
    file in that folder.
  - the guards in ``FRONTEND_GUARDS``, tests that read every file in a folder (such
    as ``background-display.test.cjs``, which reads each ``.cjs`` file in
    ``electron/tests``, ``browser-tests``, ``benchmarks`` and ``electron``), when the
    branch adds a file to a folder one reads or renames a file into it

  The files in the ``SEPARATE`` list of ``frontend/electron/tests/run-tests.cjs``
  drive real Firefox, Chrome and Edge, Xvfb or git, so they are left out and named in
  a SKIP line that says to run ``npm test``. It prints SKIP when nothing matches, and
  tells you to run the full suite instead when more than ``MAX_FRONTEND_TESTS`` files
  match. It uses the Node version in ``.nvmrc`` when nvm has it installed, else
  ``node`` from ``PATH``, and fails like the frontend lint when ``frontend/node_modules``
  is missing.

It doesn't replace the full suite, which is still the rule for changes to shared
workflow execution, scheduling or CLI behavior. ``tests/unit/test_check_dev.py``
fails when a test file that reads ``git ls-files`` or ``docs/cli-parity.json``, or a
Python command or test file in ``.github/workflows/contract-check.yml``, is missing
here, so the lists live here and nowhere else. The phone's Gradle interop tests in
that workflow stay CI-only.

The tools run with the first Python found among ``--python``, this checkout's
``.venv``, the main checkout's ``.venv`` (when run from a git worktree) and the
Python running this script. When nvm has the Node version in ``.nvmrc``, every check
runs with that Node's folder first on ``PATH``, so tests that run ``node`` use it instead
of nvm's default. The script itself needs only the standard library.

Usage:
    python3 scripts/check-dev.py                  # changes compared with dev
    python3 scripts/check-dev.py --base main

Exit codes: 0 when every check passes, 1 when any check fails.
"""

from __future__ import annotations

import argparse
import ast
import os
import posixpath
import re
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Test files (or single tests) that check the whole repository rather than one area.
REPO_WIDE_TESTS = (
    "tests/unit/test_cli_parity.py",
    "tests/unit/test_cli_scripting_contract.py",
    "tests/unit/test_cli_agent_safety.py",
    "tests/unit/test_cli_api_commands.py",
    "tests/unit/test_website_address.py",
    "tests/unit/test_website_mobile_download.py",
    # Every website page: a {{placeholder}} outside v-pre breaks the VitePress build.
    "tests/unit/test_website_placeholders.py",
    "tests/unit/test_device_protocol.py",
    "tests/unit/test_mobile_contract.py",
    "tests/unit/test_protocol_released_compat.py",
    "tests/unit/test_device_desktop_control.py",
    "tests/unit/test_device_actions.py",
    "tests/unit/test_ui_routes.py",
    "tests/unit/test_check_dead_code.py",
    # Scans the whole tests/ tree for files that belong in this list.
    "tests/unit/test_check_dev.py",
    # Seeded mutants of every *.rattish file in the repository (about 3 s).
    "tests/unit/test_rattish_fuzz.py",
    # Scans every file in tests/unit for copies of the shared helpers (about 3 s).
    "tests/unit/test_shared_test_helpers.py",
    "tests/unit/test_cli_client.py::test_no_command_accepts_a_credential_on_the_command_line",
    # Scans every module in src/gofer for provider groups typed out beside provider_groups.
    "tests/unit/test_provider_groups.py::test_no_provider_group_is_typed_out_beside_provider_groups",
    # Walks every module in src/gofer for HTTP connections opened outside public_fetch.
    "tests/unit/test_public_fetch.py::test_only_the_listed_modules_construct_http_connections",
    # These walk every module in src/gofer, so no single change imports them: whole-file
    # writes, data folder names, the one git runner, the retired TOML engine's modules and
    # SQLite connections that close.
    "tests/unit/test_file_writes_guard.py",
    "tests/unit/test_data_folders.py",
    "tests/unit/test_git_repository_programs.py::test_backend_git_commands_all_go_through_the_one_runner",
    "tests/unit/test_legacy_import_boundary.py",
    "tests/unit/test_sqlite_connections_close.py",
    # Every tracked file against the repository's own ignore rules: efa098e3 committed a
    # generated VitePress cache that no changed module would have picked this test for.
    "tests/unit/test_tracked_files.py",
)

PYTEST_WORKERS = "4"
CHECK_TIMEOUT_SECONDS = 15 * 60
FAILED_OUTPUT_LINES = 80
# A passing check whose output has a line starting with this didn't check anything.
SKIPPED = "Skipped: "
FRONTEND = "frontend"
FRONTEND_LINT = ["npm", "run", "lint"]
NO_NODE_MODULES = f"{FRONTEND}/node_modules is missing: run npm ci in {FRONTEND} first."
SOURCE_PACKAGE = Path("src")
TESTS = "tests"
TEST_HELPERS = Path(TESTS, "helpers")
CONFTEST = "conftest.py"
CHANGED_MODULE_TESTS = "tests of changed modules"
# More test files than this is a change wide enough for the full suite.
MAX_CHANGED_MODULE_TESTS = 150
FULL_SUITE_RULE = (
    'run the full suite instead (AGENTS.md, "Before landing on `dev`": '
    '"It doesn\'t replace the full suite").'
)
FRONTEND_TESTS = "frontend tests of changed files"
MAX_FRONTEND_TESTS = 60
# The test files `npm test` runs in their own processes, in frontend/.
FRONTEND_TEST_RUNNER = Path(FRONTEND, "electron/tests/run-tests.cjs")
# `npm run test:serial`'s flags, plus a force exit so an open handle can't hang it.
FRONTEND_TEST_ARGS = [
    "--require",
    "./electron/tests/test-tmp.cjs",
    "--test",
    "--experimental-test-isolation=none",
    "--test-reporter=spec",
    "--test-force-exit",
]
# Where frontend test files live, with their name ending, relative to the checkout.
FRONTEND_TEST_FOLDERS = (
    (Path(FRONTEND, "src"), ".test.mjs"),
    (Path(FRONTEND, "electron"), ".test.cjs"),
)
# A relative module specifier: require("./x"), import x from "../x", import("./x"),
# import "./x" and export ... from "./x".
FRONTEND_SPECIFIER = re.compile(
    r"""(?:\brequire\s*\(\s*|\bimport\s*\(\s*|\bfrom\s*|\bimport\s*)(['"`])(\.\.?/[^'"`\n]+)\1"""
)
# The endings Node tries for an extensionless require().
FRONTEND_EXTENSIONS = ("", ".js", ".cjs", ".mjs", ".jsx", ".json", "/index.js")
# A path built from the test's own folder and string literals only, as a test that
# reads a source as text writes it: path.join(__dirname, "../main.js"),
# path.resolve(__dirname, "..", "preload.cjs") or path.resolve(import.meta.dirname, "x").
FRONTEND_PATH_CALL = re.compile(
    r"""\bpath\.(join|resolve)\(\s*(?:__dirname|import\.meta\.dirname)"""
    r"""((?:\s*,\s*(['"`])[^'"`\n]*\3)+)\s*,?\s*\)"""
)
FRONTEND_PATH_PART = re.compile(r"""(['"`])([^'"`\n]*)\1""")
# A file read by a URL relative to the test's own module, as ES module tests write it:
# fs.readFileSync(new URL("../pages/App.jsx", import.meta.url)). A template literal such
# as `../components/${file}` names its fixed folder prefix.
FRONTEND_URL_READ = re.compile(
    r"""\breadFileSync\(\s*new\s+URL\(\s*(['"`])([^'"`\n]*)\1\s*,\s*import\.meta\.url\s*\)"""
)
# A URL with a scheme, such as file:///etc/x or data:, isn't relative to the test.
URL_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
# Guards: tests that read every file in a folder (every Electron entry script must
# start on the hidden display, every test must clean up its temporary folders), so a
# file a branch adds or renames there can break them without changing a file they
# name. Each guard's checkout path maps to the folders it reads and whether it reads
# their subfolders too. tests/unit/test_check_dev.py checks each guard still exists
# and reads folders.
FRONTEND_GUARDS: dict[str, tuple[tuple[str, bool], ...]] = {
    "frontend/electron/tests/atomic-file.test.cjs": (("frontend/electron", False),),
    "frontend/electron/tests/background-display.test.cjs": (
        ("frontend/browser-tests", False),
        ("frontend/electron/tests", False),
        ("frontend/benchmarks", False),
        ("frontend/electron", False),
        ("frontend/src/pages", False),
        ("frontend/src/lib", False),
    ),
    "frontend/electron/tests/browser-context-menu.test.cjs": (("frontend/electron", False),),
    "frontend/electron/tests/installed-packages.test.cjs": (
        ("frontend/src", True),
        ("frontend/electron", True),
        ("frontend/browser-tests", True),
        ("frontend/dev", True),
    ),
    "frontend/electron/tests/test-tmp.test.cjs": (
        ("frontend/browser-tests", False),
        ("frontend/electron/tests", False),
    ),
    "frontend/electron/tests/vite-test-servers.test.cjs": (
        ("frontend/src", True),
        ("frontend/electron", True),
        ("frontend/browser-tests", True),
    ),
    "frontend/src/lib/apiUrlPaths.test.mjs": (("frontend/src", True),),
    "frontend/src/lib/brandContrast.test.mjs": (("frontend/src", True),),
    "frontend/src/lib/importCycles.test.mjs": (("frontend/src", True),),
    "frontend/src/lib/rattishFieldEditors.test.mjs": (("rattish/contracts", False),),
    "frontend/src/lib/textSizeFloor.test.mjs": (("frontend/src", True),),
    "frontend/src/lib/useRovingChoice.test.mjs": (("frontend/src", True),),
}


@dataclass(frozen=True)
class Check:
    name: str
    command: list[str]
    # Folder the command runs in, relative to the checkout.
    folder: str = "."
    # Set when the result is known without running the command: (passed, output).
    outcome: tuple[bool, str] | None = None
    # What a check that still runs leaves out and why, printed as a "Skipped: " line.
    left_out: str | None = None


@dataclass(frozen=True)
class Result:
    check: Check
    passed: bool
    seconds: float
    output: str

    @property
    def skip_reason(self) -> str | None:
        if not self.passed:
            return None
        lines = self.output.splitlines()
        return next((line for line in lines if line.startswith(SKIPPED)), None)


def _venv_python(folder: Path) -> Path | None:
    for candidate in (folder / ".venv/bin/python", folder / ".venv/Scripts/python.exe"):
        if candidate.is_file():
            return candidate
    return None


def _main_checkout(root: Path) -> Path | None:
    """The main checkout when ``root`` is a linked git worktree, else None."""
    try:
        common = subprocess.run(
            ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    main = Path(common).parent
    return None if main.resolve() == root.resolve() else main


def find_python(root: Path, explicit: str | None = None) -> str:
    if explicit:
        return explicit
    for folder in (root, _main_checkout(root)):
        if folder is not None and (found := _venv_python(folder)) is not None:
            return str(found)
    return sys.executable


def _has_module(python: str, module: str) -> bool:
    try:
        probe = subprocess.run([python, "-c", f"import {module}"], capture_output=True, check=False)
    except OSError:
        return False  # run_check reports the missing interpreter on each line.
    return probe.returncode == 0


def pytest_command(python: str, tests: Sequence[str], *, parallel_tests: bool) -> list[str]:
    workers = ["-n", PYTEST_WORKERS, "--dist", "worksteal"] if parallel_tests else []
    return [
        python,
        "-m",
        "pytest",
        *workers,
        "-q",
        "-p",
        "no:cacheprovider",
        "--no-header",
        "-rf",
        *tests,
    ]


def build_checks(python: str, base: str, *, parallel_tests: bool) -> list[Check]:
    return [
        Check("ruff check src tests", [python, "-m", "ruff", "check", "src", "tests"]),
        Check("mypy src tests", [python, "-m", "mypy", "src", "tests"]),
        Check(
            f"repo-wide tests ({len(REPO_WIDE_TESTS)} entries)",
            pytest_command(python, REPO_WIDE_TESTS, parallel_tests=parallel_tests),
        ),
        Check(
            "website docs check",
            [python, "scripts/check-website-docs.py", "--base", base],
        ),
        Check(
            "commit messages",
            [python, "scripts/check-commit-messages.py", "--base", base],
        ),
        Check("dead code", [python, "scripts/check-dead-code.py"]),
        Check("phone contract", [python, "mobile/android/scripts/check-contract.py"]),
        Check(
            "protocol compat with last release",
            [python, "scripts/check-protocol-compat.py", "--skip-without-tags"],
        ),
    ]


def changed_files(root: Path, base: str, *, added: bool = False) -> list[str]:
    """Files the branch changes since it left ``base``; with ``added``, only the files
    it adds and the new names of the files it renames."""
    only = ["-M", "--diff-filter=AR"] if added else []
    done = subprocess.run(
        ["git", "diff", "--name-only", *only, f"{base}...HEAD"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        raise RuntimeError(done.stderr.strip() or f"git diff {base}...HEAD failed")
    return [line for line in done.stdout.splitlines() if line]


def frontend_lint_check(root: Path, base: str) -> Check:
    """``npm run lint`` in frontend/ when the branch changes a frontend file."""
    name = "frontend lint"
    try:
        files = changed_files(root, base)
    except (OSError, RuntimeError) as error:
        message = f"Couldn't list the files changed since {base}: {error}"
        return Check(name, FRONTEND_LINT, FRONTEND, outcome=(False, message))
    if not any(file.startswith(f"{FRONTEND}/") for file in files):
        skipped = f"{SKIPPED}no frontend files changed since {base}."
        return Check(name, FRONTEND_LINT, FRONTEND, outcome=(True, skipped))
    if not (root / FRONTEND / "node_modules").is_dir():
        return Check(name, FRONTEND_LINT, FRONTEND, outcome=(False, NO_NODE_MODULES))
    return Check(name, FRONTEND_LINT, FRONTEND)


def find_node(root: Path, env: dict[str, str] | None = None) -> str:
    """nvm's node for the version in ``.nvmrc`` when it's installed, else ``node``."""
    env = os.environ if env is None else env
    try:
        version = (root / ".nvmrc").read_text(encoding="utf-8").strip().removeprefix("v")
    except OSError:
        return "node"
    nvm = Path(env.get("NVM_DIR") or Path(env.get("HOME", "~"), ".nvm")).expanduser()
    node = nvm / "versions/node" / f"v{version}" / "bin/node"
    return str(node) if version and node.is_file() else "node"


def separate_frontend_tests(root: Path) -> list[str]:
    """The ``SEPARATE`` list of run-tests.cjs, relative to frontend/."""
    source = (root / FRONTEND_TEST_RUNNER).read_text(encoding="utf-8")
    block = re.search(r"^const SEPARATE = \[(.*?)^\];", source, re.MULTILINE | re.DOTALL)
    if block is None:
        return []
    entries = (line.split("//", 1)[0] for line in block.group(1).splitlines())
    return [found for line in entries for found in re.findall(r"""["']([^"']+)["']""", line)]


def is_frontend_test_file(path: str) -> bool:
    """Whether ``path`` is a ``frontend/src/**/*.test.mjs`` or
    ``frontend/electron/**/*.test.cjs`` file."""
    file = Path(path)
    return "node_modules" not in file.parts and any(
        file.is_relative_to(folder) and file.name.endswith(ending)
        for folder, ending in FRONTEND_TEST_FOLDERS
    )


def frontend_imports(test_file: str, source: str) -> set[str]:
    """The checkout paths ``source``'s relative specifiers could name, each with the
    endings Node tries."""
    folder = posixpath.dirname(test_file)
    named = set()
    for match in FRONTEND_SPECIFIER.finditer(source):
        target = posixpath.normpath(posixpath.join(folder, match.group(2).split("?", 1)[0]))
        named.update(target + ending for ending in FRONTEND_EXTENSIONS)
    return named


def frontend_url_read(folder: str, literal: str, template: bool = False) -> str | None:
    """The checkout path ``readFileSync(new URL(literal, import.meta.url))`` reads from a
    test in ``folder``, or, for a ``template`` literal with a value in it, the folder
    ending in ``/`` that its fixed prefix names. None when the URL isn't relative or has
    no fixed folder."""
    whole_folder = template and "${" in literal
    if whole_folder:
        # Only the text before the first value is fixed, up to its last /.
        literal = literal.split("${", 1)[0]
        if "/" not in literal:
            return None
        literal = literal.rsplit("/", 1)[0] + "/"
    path = re.split(r"[?#]", literal, maxsplit=1)[0]
    if not path or path.startswith("/") or URL_SCHEME.match(path):
        return None
    target = posixpath.normpath(posixpath.join(folder, path))
    return f"{target}/" if whole_folder and path == literal else target


def frontend_reads(test_file: str, source: str) -> set[str]:
    """The checkout paths ``source`` builds from its own folder and string literals
    with ``path.join`` or ``path.resolve``, or reads with
    ``readFileSync(new URL(…, import.meta.url))``, as a test that reads a source as text
    does. A path ending in ``/`` stands for every file in that folder."""
    folder = posixpath.dirname(test_file)
    named = set()
    for match in FRONTEND_PATH_CALL.finditer(source):
        parts = [part.group(2) for part in FRONTEND_PATH_PART.finditer(match.group(2))]
        if any("${" in part for part in parts):
            continue
        if match.group(1) == "resolve":
            # path.resolve starts again at an absolute part; path.join doesn't.
            target = posixpath.join(folder, *parts)
        else:
            target = "/".join([folder, *parts])
        named.add(posixpath.normpath(target))
    for match in FRONTEND_URL_READ.finditer(source):
        quote, literal = match.groups()
        target = frontend_url_read(folder, literal, template=quote == "`")
        if target is not None:
            named.add(target)
    return named


def frontend_tests_importing(root: Path, modules: set[str]) -> list[str]:
    """Frontend test files that import one of ``modules`` (checkout paths) directly or
    read it, or every file in its folder, by a path built from their own folder."""
    folders = {posixpath.dirname(module) + "/" for module in modules}
    found = []
    for folder, ending in FRONTEND_TEST_FOLDERS:
        for path in sorted((root / folder).rglob(f"*{ending}")):
            test_file = path.relative_to(root).as_posix()
            if not is_frontend_test_file(test_file):
                continue
            source = path.read_text(encoding="utf-8", errors="replace")
            named = frontend_imports(test_file, source) | frontend_reads(test_file, source)
            if named & modules or named & folders:
                found.append(test_file)
    return found


def frontend_guards_scanning(root: Path, added: Sequence[str]) -> list[str]:
    """The guards in ``FRONTEND_GUARDS`` that read a folder one of ``added`` (checkout
    paths of added or renamed files) is in."""
    found = []
    for guard, folders in FRONTEND_GUARDS.items():
        if not (root / guard).is_file():
            continue
        if any(
            posixpath.dirname(file) == folder or (deep and file.startswith(f"{folder}/"))
            for file in added
            for folder, deep in folders
        ):
            found.append(guard)
    return found


def frontend_tests_check(root: Path, base: str, node: str = "node") -> Check:
    """``node --test`` in frontend/ on the changed frontend test files and the test
    files that import or read a changed frontend module, and the guards that read a
    folder the branch adds or renames a file in, less run-tests.cjs's SEPARATE list."""
    name = FRONTEND_TESTS
    not_run = [node, *FRONTEND_TEST_ARGS]
    try:
        files = changed_files(root, base)
        guards = frontend_guards_scanning(root, changed_files(root, base, added=True))
    except (OSError, RuntimeError) as error:
        message = f"Couldn't list the files changed since {base}: {error}"
        return Check(name, not_run, FRONTEND, outcome=(False, message))
    sources = (f"{FRONTEND}/src/", f"{FRONTEND}/electron/")
    modules = {file for file in files if file.startswith(sources)}
    if not modules and not guards:
        skipped = f"{SKIPPED}no frontend/src or frontend/electron file changed since {base}."
        return Check(name, not_run, FRONTEND, outcome=(True, skipped))
    if not (root / FRONTEND / "node_modules").is_dir():
        return Check(name, not_run, FRONTEND, outcome=(False, NO_NODE_MODULES))
    try:
        separate = separate_frontend_tests(root)
    except OSError as error:
        message = f"Couldn't read the SEPARATE list in {FRONTEND_TEST_RUNNER}: {error}"
        return Check(name, not_run, FRONTEND, outcome=(False, message))
    if not separate:
        message = f"Found no SEPARATE list in {FRONTEND_TEST_RUNNER}; update check-dev.py."
        return Check(name, not_run, FRONTEND, outcome=(False, message))
    changed_tests = {
        file for file in modules if is_frontend_test_file(file) and (root / file).is_file()
    }
    selected = changed_tests.union(frontend_tests_importing(root, modules), guards)
    in_frontend = sorted(Path(file).relative_to(FRONTEND).as_posix() for file in selected)
    left_out = [file for file in in_frontend if file in separate]
    tests = [file for file in in_frontend if file not in separate]
    note = None
    if left_out:
        note = (
            f"{', '.join(left_out)} run real browsers, Xvfb or git in their own process "
            f"(SEPARATE in {FRONTEND_TEST_RUNNER.name}): run npm test in {FRONTEND} for them."
        )
    if not tests:
        skipped = note or (
            "no frontend test file changed or imports or reads a changed frontend module."
        )
        return Check(name, not_run, FRONTEND, outcome=(True, f"{SKIPPED}{skipped}"))
    command = [*not_run, *tests]
    if len(tests) > MAX_FRONTEND_TESTS:
        skipped = (
            f"{SKIPPED}{len(tests)} frontend test files changed or import a changed module, "
            f"more than {MAX_FRONTEND_TESTS}: {FULL_SUITE_RULE}"
        )
        return Check(name, command, FRONTEND, outcome=(True, skipped))
    return Check(name, command, FRONTEND, left_out=note)


def module_name(path: str) -> str | None:
    """``gofer.a.b`` for ``src/gofer/a/b.py`` (``gofer.a`` for its ``__init__.py``)."""
    file = Path(path)
    if file.suffix != ".py" or file.parts[:2] != ("src", "gofer"):
        return None
    parts = file.relative_to(SOURCE_PACKAGE).with_suffix("").parts
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def helper_module(path: str) -> str | None:
    """``tests.helpers.x`` for ``tests/helpers/x.py``; None for its ``__init__.py``."""
    file = Path(path)
    if file.suffix != ".py" or file.parent != TEST_HELPERS or file.stem == "__init__":
        return None
    return f"{TESTS}.helpers.{file.stem}"


def is_test_file(path: str) -> bool:
    """Whether ``path`` is a ``tests/**/test_*.py`` file."""
    file = Path(path)
    return file.parts[0] == TESTS and file.name.startswith("test_") and file.suffix == ".py"


def _imports_any(source: str, modules: set[str]) -> bool:
    """Whether ``source`` imports one of ``modules`` in one of the three forms."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return False  # pytest reports it in the full suite; nothing here imports it.
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(alias.name in modules for alias in node.names):
                return True
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            if node.module in modules:
                return True
            if any(f"{node.module}.{alias.name}" in modules for alias in node.names):
                return True
    return False


def tests_importing(
    root: Path, modules: set[str], file_names: frozenset[str] = frozenset()
) -> list[str]:
    """Test files under ``tests/`` that import one of ``modules`` or name one of
    ``file_names``, relative to ``root``."""
    leaves = {module.rsplit(".", 1)[-1] for module in modules}
    found = []
    for path in sorted((root / TESTS).rglob("test_*.py")):
        source = path.read_text(encoding="utf-8", errors="replace")
        # Every form names the module's last part, so most files skip the parse.
        imports = any(leaf in source for leaf in leaves) and _imports_any(source, modules)
        if imports or any(file_name in source for file_name in file_names):
            found.append(path.relative_to(root).as_posix())
    return found


def loaded_by_every_test(root: Path, files: Sequence[str], helpers: dict[str, str]) -> list[str]:
    """The changed ``files`` that every test below them loads.

    That is each ``conftest.py``, ``tests/helpers/__init__.py`` and each changed helper
    (``helpers`` maps its module to its file) that a ``conftest.py`` imports or loads
    as a plugin.
    """
    wide = [
        file
        for file in files
        if Path(file).name == CONFTEST or Path(file) == TEST_HELPERS / "__init__.py"
    ]
    conftests = [
        path.read_text(encoding="utf-8", errors="replace")
        for path in sorted((root / TESTS).rglob(CONFTEST))
    ]
    for module, file in helpers.items():
        if any(_imports_any(source, {module}) for source in conftests) or any(
            module in _string_constants(source) for source in conftests
        ):
            wide.append(file)
    return wide


def _string_constants(source: str) -> set[str]:
    """The string literals in ``source``, such as the entries of ``pytest_plugins``."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set()
    return {
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }


def changed_module_tests_check(
    root: Path, base: str, python: str, *, parallel_tests: bool
) -> Check:
    """pytest on the changed test files and the test files that import a changed
    ``src/gofer`` module or ``tests/helpers`` module."""
    name = CHANGED_MODULE_TESTS
    not_run = [python, "-m", "pytest"]
    try:
        files = changed_files(root, base)
    except (OSError, RuntimeError) as error:
        message = f"Couldn't list the files changed since {base}: {error}"
        return Check(name, not_run, outcome=(False, message))
    helpers = {module: file for file in files if (module := helper_module(file))}
    if wide := loaded_by_every_test(root, files, helpers):
        skipped = f"{SKIPPED}{', '.join(wide)} changed, which every test loads: {FULL_SUITE_RULE}"
        return Check(name, not_run, outcome=(True, skipped))
    modules = {module for file in files if (module := module_name(file))} | set(helpers)
    changed_tests = {file for file in files if is_test_file(file) and (root / file).is_file()}
    if not modules and not changed_tests:
        skipped = f"{SKIPPED}no src/gofer module, test file or test helper changed since {base}."
        return Check(name, not_run, outcome=(True, skipped))
    helper_files = frozenset(Path(file).name for file in helpers.values())
    already_run = {entry for entry in REPO_WIDE_TESTS if "::" not in entry}
    selected = changed_tests.union(tests_importing(root, modules, helper_files))
    tests = sorted(selected - already_run)
    if not tests:
        skipped = (
            f"{SKIPPED}no test file outside REPO_WIDE_TESTS changed or imports a changed module."
        )
        return Check(name, not_run, outcome=(True, skipped))
    command = pytest_command(python, tests, parallel_tests=parallel_tests)
    if len(tests) > MAX_CHANGED_MODULE_TESTS:
        skipped = (
            f"{SKIPPED}{len(tests)} test files changed or import a changed module, more than "
            f"{MAX_CHANGED_MODULE_TESTS}: {FULL_SUITE_RULE}"
        )
        return Check(name, command, outcome=(True, skipped))
    return Check(name, command)


def check_env(root: Path, base: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment every check runs with, from ``base`` (``os.environ`` by default)."""
    env = dict(os.environ if base is None else base)
    env.pop("FORCE_COLOR", None)
    env["NO_COLOR"] = "1"
    # npm otherwise asks the registry for a newer npm on every run.
    env["NPM_CONFIG_UPDATE_NOTIFIER"] = "false"
    source = str(root / "src")
    env["PYTHONPATH"] = os.pathsep.join(p for p in (source, env.get("PYTHONPATH")) if p)
    # Tests that run Node find it on PATH: the .nvmrc version, not nvm's default.
    node = find_node(root, env)
    if node != "node":
        bin_folder = str(Path(node).parent)
        env["PATH"] = os.pathsep.join(p for p in (bin_folder, env.get("PATH")) if p)
    return env


def run_check(check: Check, root: Path, env: dict[str, str]) -> Result:
    if check.outcome is not None:
        passed, output = check.outcome
        return Result(check, passed, 0.0, output)
    started = time.monotonic()
    try:
        done = subprocess.run(
            check.command,
            cwd=root / check.folder,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=CHECK_TIMEOUT_SECONDS,
            check=False,
        )
        passed, output = done.returncode == 0, done.stdout
    except subprocess.TimeoutExpired as error:
        captured = error.stdout or ""
        if isinstance(captured, bytes):
            captured = captured.decode(errors="replace")
        passed = False
        output = f"{captured}\nStopped after {CHECK_TIMEOUT_SECONDS} seconds."
    except OSError as error:
        passed, output = False, f"Couldn't start {check.command[0]}: {error}"
    return Result(check, passed, time.monotonic() - started, output)


def summary_line(result: Result) -> str:
    status = "SKIP" if result.skip_reason else "PASS" if result.passed else "FAIL"
    return f"{status}  {result.check.name:<34} {result.seconds:6.1f} s"


def run_all(
    checks: Sequence[Check],
    runner: Callable[[Check], Result],
    write: Callable[[str], None],
) -> int:
    """Run the checks side by side and print their lines in list order."""
    with ThreadPoolExecutor(max_workers=len(checks)) as pool:
        futures = [pool.submit(runner, check) for check in checks]
        results = []
        for future in futures:
            result = future.result()
            results.append(result)
            write(summary_line(result))
    for result in results:
        if result.skip_reason:
            write(f"{result.check.name}: {result.skip_reason}")
        if result.check.left_out:
            write(f"{result.check.name}: {SKIPPED}{result.check.left_out}")
    failed = [result for result in results if not result.passed]
    for result in failed:
        lines = result.output.rstrip().splitlines()
        shown = lines[-FAILED_OUTPUT_LINES:]
        write("")
        write(f"--- {result.check.name}: {' '.join(result.check.command)}")
        if len(lines) > len(shown):
            write(f"(last {len(shown)} of {len(lines)} lines)")
        for line in shown:
            write(line)
    write("")
    write(f"check-dev: {len(results) - len(failed)} passed, {len(failed)} failed")
    return 1 if failed else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--base",
        default="dev",
        help=(
            "branch the website docs, commit message, changed module tests, frontend "
            "lint and frontend tests checks compare against"
        ),
    )
    parser.add_argument("--python", help="Python with ruff, mypy and pytest installed")
    args = parser.parse_args(argv)

    python = find_python(ROOT, args.python)
    parallel_tests = _has_module(python, "xdist")
    checks = [
        *build_checks(python, args.base, parallel_tests=parallel_tests),
        changed_module_tests_check(ROOT, args.base, python, parallel_tests=parallel_tests),
        frontend_lint_check(ROOT, args.base),
        frontend_tests_check(ROOT, args.base, find_node(ROOT)),
    ]
    env = check_env(ROOT)
    print(f"Checking {ROOT} with {python}", flush=True)
    return run_all(
        checks,
        lambda check: run_check(check, ROOT, env),
        lambda line: print(line, flush=True),
    )


if __name__ == "__main__":
    sys.exit(main())
