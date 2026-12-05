"""Readable argument checks for the stdio tool servers (gofer.ui.tool_arguments)."""

from __future__ import annotations

from typing import Any

import pytest

from gofer.ui.tool_arguments import MAX_PROBLEMS, argument_problems


def _one(prop: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": {"x": prop}}


@pytest.mark.parametrize(
    ("kind", "wrong", "expected"),
    [
        ("string", 7, "x must be a string; got a whole number."),
        ("integer", "7", "x must be a whole number; got a string."),
        ("number", "1.5", "x must be a number; got a string."),
        ("boolean", "yes", "x must be true or false; got a string."),
        ("null", 0, "x must be null; got a whole number."),
        ("array", 1.5, "x must be an array; got a number."),
        ("object", None, "x must be an object; got null."),
    ],
)
def test_a_wrong_type_names_the_expected_and_received_kind(
    kind: str, wrong: Any, expected: str
) -> None:
    assert argument_problems(_one({"type": kind}), {"x": wrong}) == [expected]


def test_true_is_refused_for_an_integer() -> None:
    assert argument_problems(_one({"type": "integer"}), {"x": True}) == [
        "x must be a whole number; got a boolean."
    ]


def test_a_float_with_no_fraction_is_still_refused_for_an_integer() -> None:
    # jsonschema would accept 3.0 as an integer, but handlers use the value as an
    # int (slicing, range, limits), and 3.0 there raises or misbehaves. Refusing it
    # here keeps a float from reaching that code.
    assert argument_problems(_one({"type": "integer"}), {"x": 3.0}) == [
        "x must be a whole number; got a number."
    ]


def test_enum_tells_true_from_1() -> None:
    schema = _one({"enum": [1, 2]})
    assert argument_problems(schema, {"x": 1}) == []
    assert argument_problems(schema, {"x": True}) == ["x must be one of 1, 2; got true."]
    assert argument_problems(_one({"enum": [True]}), {"x": 1}) == ["x must be one of true; got 1."]


def test_minimum_and_maximum() -> None:
    schema = _one({"type": "integer", "minimum": 1, "maximum": 50})
    assert argument_problems(schema, {"x": 1}) == []
    assert argument_problems(schema, {"x": 50}) == []
    assert argument_problems(schema, {"x": 0}) == ["x must be at least 1; got 0."]
    assert argument_problems(schema, {"x": 51}) == ["x must be at most 50; got 51."]


def test_a_missing_nested_required_key_is_named_by_its_path() -> None:
    schema = _one(
        {
            "type": "object",
            "properties": {"field": {"type": "string"}, "value": {"type": "string"}},
            "required": ["field"],
        }
    )
    assert argument_problems(schema, {"x": {"value": "a"}}) == [
        "x.field is required: pass a string."
    ]


def test_unknown_keys_at_the_top_level() -> None:
    schema = {
        "type": "object",
        "properties": {"path": {"type": "string"}, "limit": {"type": "integer"}},
        "additionalProperties": False,
    }
    assert argument_problems(schema, {"path": "a", "colour": "red", "bold": True}) == [
        "Unknown arguments bold, colour; this tool takes path, limit."
    ]


def test_unknown_keys_nested() -> None:
    schema = _one(
        {
            "type": "object",
            "properties": {"field": {"type": "string"}},
            "additionalProperties": False,
        }
    )
    assert argument_problems(schema, {"x": {"field": "a", "colour": "red"}}) == [
        "x has unknown keys colour; it takes field."
    ]


def test_an_item_type_error_names_the_item_number() -> None:
    schema = _one({"type": "array", "items": {"type": "string"}})
    assert argument_problems(schema, {"x": ["a", "b", 3]}) == [
        "x must be an array of strings; item 3 is a whole number."
    ]


def test_at_most_five_problems_are_returned() -> None:
    keys = [f"k{n}" for n in range(8)]
    schema = {
        "type": "object",
        "properties": {key: {"type": "string"} for key in keys},
        "required": keys,
    }
    problems = argument_problems(schema, {})
    assert MAX_PROBLEMS == 5
    assert problems == [f"k{n} is required: pass a string." for n in range(5)]


IDS_SCHEMA = _one({"type": "array", "items": {"type": "string"}})


def test_one_string_for_a_list_of_strings_is_told_to_wrap_it() -> None:
    problems = argument_problems(IDS_SCHEMA, {"x": "a"})
    assert problems == [
        "x must be an array of strings; got a string. Wrap a single item in an array."
    ]
    assert "not JSON text" not in problems[0]


def test_json_text_for_a_list_is_told_to_send_the_value_itself() -> None:
    problems = argument_problems(IDS_SCHEMA, {"x": '["a"]'})
    assert problems == [
        "x must be an array of strings; got a string. Send the value itself, not JSON text."
    ]
    assert "Wrap" not in problems[0]


def test_json_text_for_an_object_is_told_to_send_the_value_itself() -> None:
    schema = _one({"type": "object"})
    assert argument_problems(schema, {"x": '{"a": 1}'}) == [
        "x must be an object; got a string. Send the value itself, not JSON text."
    ]
    assert argument_problems(schema, {"x": "plain"}) == ["x must be an object; got a string."]


def test_no_wrap_hint_when_the_items_would_refuse_the_value() -> None:
    schema = _one({"type": "array", "items": {"type": "string", "enum": ["md", "html"]}})
    assert argument_problems(schema, {"x": "docx"}) == [
        "x must be an array of strings; got a string."
    ]
    assert argument_problems(_one({"type": "array", "items": {"type": "integer"}}), {"x": 3}) == [
        "x must be an array of whole numbers; got a whole number. Wrap a single item in an array."
    ]


@pytest.mark.parametrize(
    ("prop", "value", "fragment"),
    [
        ({"type": "string", "maxLength": 3}, "abcdef", "is too long"),
        ({"type": "string", "pattern": "^[a-z]+$"}, "ABC", "does not match"),
        (
            {"oneOf": [{"type": "string"}, {"type": "string", "minLength": 1}]},
            "abc",
            "valid under each of",
        ),
        ({"const": "on"}, "off", "'on' was expected"),
    ],
)
def test_jsonschema_fallback_covers_other_keywords_labelled_with_the_path(
    prop: dict[str, Any], value: Any, fragment: str
) -> None:
    schema = _one({"type": "array", "items": prop})
    problems = argument_problems(schema, {"x": [value]})
    assert len(problems) == 1
    assert problems[0].startswith("x[0]: ")
    assert fragment in problems[0]
    assert problems[0].endswith(".")


def test_the_fallback_only_runs_when_the_readable_checks_pass() -> None:
    schema = {
        "type": "object",
        "properties": {"name": {"type": "string", "maxLength": 2}, "n": {"type": "integer"}},
    }
    assert argument_problems(schema, {"name": "long", "n": "1"}) == [
        "n must be a whole number; got a string."
    ]
    assert argument_problems(schema, {"name": "ok", "n": 1}) == []
