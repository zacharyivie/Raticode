"""A lone '=' or '!' in a route condition and an empty '-' list item get a diagnostic.

These once hung the condition tokenizer forever or tripped an internal assert,
so the editor's analysis returned a 500 instead of showing a problem.

Node names with İ, ı, ſ or the Kelvin sign once matched the case-insensitive
header pattern: the first three crashed the compiler's AST check and the Kelvin
sign compiled as a plain 'k'.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from gofer.rattish.compiler import CompileContext, RattishCompiler
from gofer.rattish.diagnostics import RattishParseError
from gofer.rattish.formatter import format_rattish
from gofer.rattish.parser import parse_rattish, parse_rattish_recovering
from tests.helpers.time_limit import finishes_within

_ROUTED = """Rattish: 1
Workflow:
  name: demo
Node t:
  type: bash-command
  command: echo hi
  to:
    - u when {condition}
Node u:
  type: bash-command
  command: echo u
  needs: t
"""

_HTTP = """Rattish: 1
Workflow:
  name: demo
Node fetch:
  type: http-request
  url: https://example.com
  expected-statuses:
    -
"""

# (source, 1-based line, 1-based column, message fragment, suggestions)
BAD_SOURCES: dict[str, tuple[str, int, int, str, tuple[str, ...]]] = {
    "lone-equals": (
        _ROUTED.format(condition="node.t.status = ok"),
        8,
        28,
        "use '==' to compare",
        ("==",),
    ),
    "lone-bang": (
        _ROUTED.format(condition="!node.t.ok"),
        8,
        14,
        "use 'not' to negate or '!=' to compare",
        ("not", "!="),
    ),
    "empty-tags-item": (
        _ROUTED.format(condition="node.t.ok").replace(
            "  name: demo\n", "  name: demo\n  tags:\n    -\n"
        ),
        5,
        5,
        "List item '-' needs a value.",
        (),
    ),
    "empty-expected-statuses-item": (_HTTP, 8, 5, "List item '-' needs a value.", ()),
}


@pytest.mark.parametrize("case", sorted(BAD_SOURCES))
def test_parse_rattish_reports_lone_symbols_and_empty_list_items(case: str) -> None:
    source, line, column, message, suggestions = BAD_SOURCES[case]

    with finishes_within(2), pytest.raises(RattishParseError) as raised:
        parse_rattish(source)

    [diagnostic] = raised.value.diagnostics
    assert message in diagnostic.message
    assert (diagnostic.span.start.line, diagnostic.span.start.column) == (line, column)
    assert diagnostic.span.end.column == column + 1
    assert diagnostic.suggestions == suggestions


@pytest.mark.parametrize("case", sorted(BAD_SOURCES))
def test_parse_rattish_recovering_reports_lone_symbols_and_empty_list_items(case: str) -> None:
    source, line, column, message, _suggestions = BAD_SOURCES[case]

    with finishes_within(2):
        result = parse_rattish_recovering(source)

    assert [
        (item.span.start.line, item.span.start.column)
        for item in result.diagnostics
        if message in item.message
    ] == [(line, column)]


@pytest.mark.parametrize("case", sorted(BAD_SOURCES))
def test_format_rattish_rejects_lone_symbols_and_empty_list_items(case: str) -> None:
    source, _line, _column, message, _suggestions = BAD_SOURCES[case]

    with finishes_within(2), pytest.raises(RattishParseError) as raised:
        format_rattish(source)

    assert any(message in item.message for item in raised.value.diagnostics)


@pytest.mark.parametrize(
    "condition",
    [
        'node.t.status == "success"',
        'node.t.status != "success"',
        "not node.t.ok",
        "node.t.count >= 2",
    ],
)
def test_two_character_operators_and_not_still_parse(condition: str) -> None:
    with finishes_within(2):
        parse_rattish(_ROUTED.format(condition=condition))


_RATTISH_ROOT = Path(__file__).parents[2] / "rattish"

_NAMED = """Rattish: 1
Workflow:
  name: demo
Node {name}:
  type: bash-command
  command: echo hi
"""

# Letters Python's case-insensitive matching pairs with ASCII ones: İ and ı with
# 'i', ſ with 's' and the Kelvin sign with 'k'.
NON_ASCII_NAMES = {
    "dotted-capital-i": "\u0130nbox",
    "dotless-small-i": "\u0131nbox",
    "long-s": "\u017fend",
    "kelvin-sign": "\u212aeep",
}


@pytest.mark.parametrize("case", sorted(NON_ASCII_NAMES))
def test_parse_rattish_rejects_non_ascii_letters_in_node_names(case: str) -> None:
    with finishes_within(2), pytest.raises(RattishParseError) as raised:
        parse_rattish(_NAMED.format(name=NON_ASCII_NAMES[case]))

    [diagnostic] = raised.value.diagnostics
    assert diagnostic.code == "RATTISH_UNEXPECTED_DECLARATION"
    assert (diagnostic.span.start.line, diagnostic.span.start.column) == (4, 1)
    assert diagnostic.suggestions == (
        "Rattish names use only the letters a-z, digits and hyphens.",
    )


@pytest.mark.parametrize("case", sorted(NON_ASCII_NAMES))
def test_parse_rattish_recovering_reports_non_ascii_letters_in_node_names(case: str) -> None:
    with finishes_within(2):
        result = parse_rattish_recovering(_NAMED.format(name=NON_ASCII_NAMES[case]))

    assert [(item.code, item.span.start.line) for item in result.diagnostics] == [
        ("RATTISH_UNEXPECTED_DECLARATION", 4)
    ]
    assert result.ast is not None
    assert result.ast["nodes"] == []


def test_kelvin_sign_node_name_does_not_compile_as_keep(tmp_path: Path) -> None:
    compiler = RattishCompiler.from_paths(
        schema_root=_RATTISH_ROOT / "schemas",
        contract_paths=[_RATTISH_ROOT / "contracts" / "bash-command.json"],
    )

    with pytest.raises(RattishParseError) as raised:
        compiler.compile(_NAMED.format(name="\u212aeep"), CompileContext("kelvin", tmp_path))

    assert [item.code for item in raised.value.diagnostics] == ["RATTISH_UNEXPECTED_DECLARATION"]
    assert compiler.compile(_NAMED.format(name="keep"), CompileContext("keep", tmp_path)).ir


def test_duration_with_long_s_unit_is_not_a_duration() -> None:
    source = _NAMED.format(name="slow") + "  timeout: 5\u017f\n"

    with finishes_within(2):
        ast = parse_rattish(source)

    [timeout] = [
        entry for entry in ast["nodes"][0]["entries"] if entry["name"]["canonical"] == "timeout"
    ]
    assert timeout["value"]["kind"] != "duration"
