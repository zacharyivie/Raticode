"""Every CLI refusal reaches the user as the JSON envelope, never as a traceback.

A command body runs outside ``run_command``'s handler until it calls it, so a CliError
raised there escapes Typer: a Rich traceback on stderr, exit 1 and nothing on stdout,
instead of ``{"ok": false, ...}`` and the error's own exit code. Such a check belongs in
the callback the command runs, or in a ``refusals`` block (``_backend.refusals``,
``_resources.refusals``) when it must refuse before the backend is looked for.
"""

from __future__ import annotations

import ast
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "src" / "gofer" / "cli"
COMMANDS = CLI / "commands"
# What a handler that stops the error could name; anything else lets it through.
CATCHES = {"CliError", "Exception", "BaseException"}


def _name(node: ast.expr) -> str:
    if isinstance(node, ast.Attribute):
        return node.attr
    return node.id if isinstance(node, ast.Name) else ""


def _builders() -> set[str]:
    """CliError, its subclasses, and the helpers that return one (``backend.invalid``)."""
    names = {"CliError"}
    trees = [ast.parse(path.read_text(encoding="utf-8")) for path in CLI.rglob("*.py")]
    for tree in trees:
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and any(_name(b) in names for b in node.bases):
                names.add(node.name)
    for tree in trees:
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.returns is not None:
                returned = node.returns
                text = returned.value if isinstance(returned, ast.Constant) else None
                if _name(returned) in names or text in names:
                    names.add(node.name)
    return names


def _is_command(function: ast.FunctionDef) -> bool:
    for decorator in function.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if _name(target) in {"command", "callback"}:
            return True
    return False


def _catches(handler: ast.ExceptHandler, builders: set[str]) -> bool:
    if handler.type is None:
        return True
    types = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any(_name(t) in CATCHES | builders for t in types)


def _escaping(nodes: list[ast.stmt], builders: set[str]) -> list[int]:
    """Lines raising a CliError that nothing in ``nodes`` would turn into an envelope."""
    lines: list[int] = []

    def visit(node: ast.AST) -> None:
        # A nested function or lambda is a callback: it runs inside the command's handler.
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            return
        if isinstance(node, ast.Try):
            if not any(_catches(h, builders) for h in node.handlers):
                for child in node.body:
                    visit(child)
            for child in [*node.orelse, *node.finalbody]:
                visit(child)
            for handler in node.handlers:
                for child in handler.body:
                    visit(child)
            return
        if isinstance(node, ast.With) and any(
            isinstance(item.context_expr, ast.Call) and _name(item.context_expr.func) == "refusals"
            for item in node.items
        ):
            return
        if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call):
            if _name(node.exc.func) in builders:
                lines.append(node.lineno)
        for inner in ast.iter_child_nodes(node):
            visit(inner)

    for statement in nodes:
        visit(statement)
    return lines


def _unhandled(source: str, builders: set[str]) -> list[tuple[str, int]]:
    found: list[tuple[str, int]] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.FunctionDef) and _is_command(node):
            found += [(node.name, line) for line in _escaping(node.body, builders)]
    return found


def test_no_command_body_raises_a_cli_error_outside_a_handler():
    builders = _builders()
    assert {"CliError", "ApiError", "invalid", "failure"} <= builders
    escaping = [
        f"{path.relative_to(ROOT)}:{line} in {function}"
        for path in sorted(COMMANDS.glob("*.py"))
        for function, line in _unhandled(path.read_text(encoding="utf-8"), builders)
    ]
    assert escaping == [], (
        "These raise a CliError in a command body, so it prints a traceback and exits 1. "
        "Move the check into the backend.run callback or a refusals block:\n" + "\n".join(escaping)
    )


def test_the_check_finds_a_bare_raise_and_allows_handled_ones():
    source = textwrap.dedent(
        """
        @app.command("bare")
        def bare(output):
            if output:
                raise CliError("bad")
            raise backend.invalid("worse")

        @app.command("handled")
        def handled(output):
            with backend.refusals("x", output):
                raise backend.invalid("bad")
            try:
                raise CliError("caught")
            except CliError:
                pass

            def call(client, out):
                raise CliError("inside the handler")

            backend.run("x", output, (), call)
            backend.run("x", output, (), lambda c, o: (_ for _ in ()).throw(CliError("x")))

        @app.command("leaks")
        def leaks(output):
            try:
                raise CliError("not caught by this handler")
            except KeyError:
                raise CliError("nor this one")

        def helper():
            raise CliError("not a command")
        """
    )
    builders = {"CliError", "invalid"}
    assert _unhandled(source, builders) == [
        ("bare", 5),
        ("bare", 6),
        ("leaks", 26),
        ("leaks", 28),
    ]
