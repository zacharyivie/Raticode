"""Every ``with`` over a new SQLite connection closes it.

``with sqlite3.connect(...) as db`` only commits or rolls back on exit; the
connection stays open until the garbage collector finds it. That holds the file
(and any WAL reader lock) for an unknown time and raises ResourceWarning. Wrap the
call in ``contextlib.closing`` instead, as ``rem_db_backups`` and ``second_brain``
do. This test finds the next bare one anywhere under ``src/``.
"""

from __future__ import annotations

import ast
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[2] / "src"


def bare_connects(tree: ast.AST) -> list[int]:
    """Lines where a ``with`` item is ``sqlite3.connect(...)`` itself, not wrapped."""
    found: list[int] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.With, ast.AsyncWith)):
            continue
        for item in node.items:
            call = item.context_expr
            if (
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and call.func.attr == "connect"
                and isinstance(call.func.value, ast.Name)
                and call.func.value.id == "sqlite3"
            ):
                found.append(call.lineno)
    return found


def test_the_check_finds_a_bare_connect_and_passes_a_closed_one():
    bare = "with sqlite3.connect(path) as db:\n    pass\n"
    shared = "with lock, sqlite3.connect(path) as db:\n    pass\n"
    closed = "with closing(sqlite3.connect(path)) as db:\n    pass\n"
    assert bare_connects(ast.parse(bare)) == [1]
    assert bare_connects(ast.parse(shared)) == [1]
    assert bare_connects(ast.parse(closed)) == []


def test_no_with_block_in_src_leaves_a_sqlite_connection_open():
    unexpected = [
        f"{path.relative_to(SOURCE).as_posix()}:{line}"
        for path in sorted(SOURCE.rglob("*.py"))
        for line in bare_connects(ast.parse(path.read_text(encoding="utf-8")))
    ]
    assert not unexpected, (
        "A sqlite3 connection used with 'with' never closes; wrap it in "
        "contextlib.closing(sqlite3.connect(...)): " + ", ".join(unexpected)
    )
