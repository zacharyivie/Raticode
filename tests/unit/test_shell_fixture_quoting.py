"""Shell scripts the tests write quote the paths they name.

Every ``tmp_path`` sits under "Application Support ñ" (tests/conftest.py). A planted
script that names its marker file without quotes splits the path at the space, so the
marker is written somewhere else: a test that waits for the marker skips, and a test
that asserts the marker is missing passes even when the planted script ran.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]

# A shell script: the whole f-string is one.
_SHEBANG = re.compile(r"#!\s*/(?:usr/)?bin/(?:env\s+)?(?:ba|da)?sh\b")
# Where a placeholder is a path in a shell command: the target of > or >>, or an
# argument of a command that opens or makes files.
_REDIRECT = re.compile(r"(?:^|\s)\d?>>?\s*$")
_FILE_COMMAND = re.compile(
    r"^\s*(?:exec\s+)?(?:touch|cat|rm|mkdir|cp|mv|ln|chmod|ls|cd|test|source|\.|sh|bash)\s"
)
# Where the shell command around a placeholder starts.
_COMMAND_START = re.compile(r".*(?:\n|;|&&|\|\|?)", re.DOTALL)
# A placeholder whose code names a path.
_PATH_LIKE = re.compile(r"tmp_path|marker|log|path|dir|file", re.IGNORECASE)
# Calls that quote their argument for the shell: shlex.quote, shlex.join and the tests'
# own helpers.
_QUOTING_HELPERS = {"q", "quote", "git_quote"}


def _quoted_call(expr: ast.expr) -> bool:
    for node in ast.walk(expr):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name) and func.id in _QUOTING_HELPERS:
            return True
        if (
            isinstance(func, ast.Attribute)
            and isinstance(func.value, ast.Name)
            and func.value.id == "shlex"
            and func.attr in {"quote", "join"}
        ):
            return True
    return False


def _inside_quotes(before: str, after: str) -> bool:
    """The placeholder sits inside '...' or "..." in the script, path suffix included."""
    if not before or before[-1] not in "'\"":
        return False
    rest = re.match(r"[^\s'\"]*(['\"])", after)
    return rest is not None and rest.group(1) == before[-1]


def _text(part: ast.expr | None) -> str:
    return str(part.value) if isinstance(part, ast.Constant) else ""


def unquoted_paths(source: str) -> list[tuple[int, str]]:
    """(line, placeholder) for each path an f-string shell script names without quotes."""
    found: list[tuple[int, str]] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.JoinedStr):
            continue
        parts = node.values
        script = bool(_SHEBANG.search("".join(_text(part) for part in parts)))
        for index, part in enumerate(parts):
            if not isinstance(part, ast.FormattedValue):
                continue
            code = ast.unparse(part.value)
            if not _PATH_LIKE.search(code) or _quoted_call(part.value):
                continue
            before = _text(parts[index - 1]) if index else ""
            after = _text(parts[index + 1]) if index + 1 < len(parts) else ""
            if _inside_quotes(before, after):
                continue
            # The shell command so far, other placeholders standing in as words.
            so_far = "".join(
                _text(p) if isinstance(p, ast.Constant) else "X" for p in parts[:index]
            )
            command = _COMMAND_START.sub("", so_far)
            if script or _REDIRECT.search(command) or _FILE_COMMAND.match(command):
                found.append((part.value.lineno, "{" + code + "}"))
    return sorted(found)


def test_shell_scripts_in_the_tests_quote_their_paths() -> None:
    problems = [
        f"{path.relative_to(TESTS.parent)}:{line}: {code} isn't quoted; use shlex.quote()"
        for path in sorted(TESTS.rglob("*.py"))
        if "__pycache__" not in path.parts
        for line, code in unquoted_paths(path.read_text(encoding="utf-8"))
    ]
    assert not problems, "\n".join(problems)


def test_the_scan_finds_the_unquoted_markers_it_was_written_for() -> None:
    planted = (
        'script.write_text(f"#!/bin/sh\\ntouch {tmp_path}/STARTED\\nexec cat\\n")\n'
        'script.write_text(f"#!/bin/sh\\necho ran >> {marker}\\ncat\\n")\n'
        'setup.write_text(f"echo planted > {marker}\\n")\n'
        'f"cat {log_path} && echo OWN-READ"\n'
        "f\"touch {'/'.join([str(tmp_path), 'x'])}\"\n"
    )
    assert [line for line, _ in unquoted_paths(planted)] == [1, 2, 3, 4, 5]


def test_the_scan_accepts_quoted_paths_and_non_shell_text() -> None:
    fine = (
        "f\"#!/bin/sh\\ntouch {q(tmp_path / 'STARTED')}\\n\"\n"
        'f"echo ran >> {shlex.quote(str(marker))}\\n"\n'
        "f\"echo ran >> '{marker}'\\n\"\n"
        "f'touch \"{tmp_path}/STARTED\"\\n'\n"
        'f"cd {shlex.join([str(path)])} && ls"\n'
        'f"Saved {path} for later"\n'
        'f"exit {code}"\n'
        'f"Evidence: [log](<{log}>) and <h2>{marker}</h2>"\n'
        'f"echo x > {shlex.quote(str(path))} && echo {marker};"\n'
    )
    assert unquoted_paths(fine) == []
