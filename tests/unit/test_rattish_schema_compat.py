"""Refusal, soundness and boolean-schema cases for Rattish's schema compatibility check."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]

from gofer.rattish.diagnostics import RattishCompileError
from gofer.rattish.schema_compat import (
    instance_matches_schema,
    schema_accepts_schema,
    unsupported_profile_paths,
)
from tests.unit.test_rattish_hardening import compile_source

Schema = dict[str, Any] | bool

_FORMATS = Draft202012Validator.FORMAT_CHECKER


def _allows(schema: Schema, value: Any) -> bool:
    return bool(Draft202012Validator(schema, format_checker=_FORMATS).is_valid(value))


def _object(properties: dict[str, Schema], **extra: Any) -> dict[str, Any]:
    return {"type": "object", "properties": properties, **extra}


INTEGER = {"type": "integer"}
STRING = {"type": "string"}

# Every refusal names a value the source allows and the destination rejects, so the
# refusal is a real gap and not just caution. Format refusals use the format checker.
REFUSALS: list[tuple[str, Schema, Schema, Any]] = [
    ("destination enum, typed source", {"enum": ["a", "b"]}, STRING, "c"),
    ("typed destination enum, typed source", {"type": "string", "enum": ["a"]}, STRING, "c"),
    ("destination const, typed source", {"const": "a"}, STRING, "c"),
    ("typed destination const, typed source", {"type": "integer", "const": 1}, INTEGER, 2),
    (
        "missing required property",
        _object({"n": INTEGER}, required=["n"]),
        _object({"n": INTEGER}),
        {},
    ),
    (
        "property schema refused",
        _object({"n": INTEGER}, required=["n"]),
        _object({"n": STRING}, required=["n"]),
        {"n": "x"},
    ),
    (
        "source property true against an integer property",
        _object({"n": INTEGER}, required=["n"]),
        _object({"n": True}, required=["n"]),
        {"n": "x"},
    ),
    (
        "source property {} against an integer property",
        _object({"n": INTEGER}, required=["n"]),
        _object({"n": {}}, required=["n"]),
        {"n": "x"},
    ),
    (
        "destination property false",
        _object({"n": False}),
        _object({"n": {}}, required=["n"]),
        {"n": 1},
    ),
    (
        "destination property missing from an open source",
        _object({"n": INTEGER}),
        {"type": "object"},
        {"n": "x"},
    ),
    (
        "extra property against additionalProperties false",
        _object({}, additionalProperties=False),
        _object({"extra": INTEGER}, additionalProperties=False),
        {"extra": 1},
    ),
    (
        "extra property against an additionalProperties schema",
        _object({}, additionalProperties=STRING),
        _object({"extra": INTEGER}, additionalProperties=False),
        {"extra": 1},
    ),
    (
        "true extra property against an additionalProperties schema",
        _object({}, additionalProperties=STRING),
        _object({"extra": True}, additionalProperties=False),
        {"extra": 1},
    ),
    (
        "open source against additionalProperties false",
        _object({}, additionalProperties=False),
        {"type": "object"},
        {"extra": 1},
    ),
    (
        "additionalProperties true against an additionalProperties schema",
        _object({}, additionalProperties=STRING),
        _object({}, additionalProperties=True),
        {"extra": 1},
    ),
    (
        "additionalProperties schema against a narrower one",
        _object({}, additionalProperties=STRING),
        _object({}, additionalProperties=INTEGER),
        {"extra": 1},
    ),
    ("false destination, any source", False, {}, 1),
    ("false destination, true source", False, True, 1),
    ("false destination, typed source", False, INTEGER, 1),
    ("typed destination, true source", INTEGER, True, "x"),
    ("typed destination, {} source", INTEGER, {}, "x"),
    ("integer destination, number source", INTEGER, {"type": "number"}, 0.5),
    (
        "true items against integer items",
        {"type": "array", "items": INTEGER},
        {"type": "array", "items": True},
        ["x"],
    ),
    (
        "missing items against integer items",
        {"type": "array", "items": INTEGER},
        {"type": "array"},
        ["x"],
    ),
    (
        "items false against items {}",
        {"type": "array", "items": False},
        {"type": "array", "items": {}},
        [1],
    ),
    (
        "inclusive lower bound too low",
        {"type": "integer", "minimum": 1},
        {"type": "integer", "minimum": 0},
        0,
    ),
    ("lower bound missing", {"type": "integer", "minimum": 0}, INTEGER, -1),
    (
        "exclusive lower bound against an equal inclusive one",
        {"type": "number", "exclusiveMinimum": 0},
        {"type": "number", "minimum": 0},
        0,
    ),
    (
        "exclusive lower bound too low",
        {"type": "number", "exclusiveMinimum": 1},
        {"type": "number", "exclusiveMinimum": 0},
        0.5,
    ),
    (
        "inclusive upper bound too high",
        {"type": "integer", "maximum": 10},
        {"type": "integer", "maximum": 11},
        11,
    ),
    ("upper bound missing", {"type": "integer", "maximum": 10}, INTEGER, 11),
    (
        "exclusive upper bound against an equal inclusive one",
        {"type": "number", "exclusiveMaximum": 10},
        {"type": "number", "maximum": 10},
        10,
    ),
    (
        "exclusive upper bound too high",
        {"type": "number", "exclusiveMaximum": 10},
        {"type": "number", "exclusiveMaximum": 11},
        10.5,
    ),
    (
        "minLength too short",
        {"type": "string", "minLength": 2},
        {"type": "string", "minLength": 1},
        "a",
    ),
    ("minLength missing", {"type": "string", "minLength": 1}, STRING, ""),
    (
        "maxLength too long",
        {"type": "string", "maxLength": 2},
        {"type": "string", "maxLength": 3},
        "abc",
    ),
    ("maxLength missing", {"type": "string", "maxLength": 2}, STRING, "abc"),
    (
        "maxItems too many",
        {"type": "array", "maxItems": 2},
        {"type": "array", "maxItems": 3},
        [1, 2, 3],
    ),
    ("maxItems missing", {"type": "array", "maxItems": 2}, {"type": "array"}, [1, 2, 3]),
    (
        "minItems too few",
        {"type": "array", "minItems": 1},
        {"type": "array"},
        [],
    ),
    (
        "pattern mismatch",
        {"type": "string", "pattern": "^a"},
        {"type": "string", "pattern": "^b"},
        "b",
    ),
    ("pattern missing", {"type": "string", "pattern": "^a"}, STRING, "b"),
    (
        "format mismatch",
        {"type": "string", "format": "date"},
        {"type": "string", "format": "email"},
        "a@b",
    ),
    ("format missing", {"type": "string", "format": "date"}, STRING, "not-a-date"),
    (
        "anyOf destination types miss the source type",
        {"anyOf": [STRING, {"type": "null"}]},
        INTEGER,
        1,
    ),
    (
        "anyOf source has a branch the destination refuses",
        STRING,
        {"anyOf": [STRING, INTEGER]},
        1,
    ),
    (
        "anyOf on both sides with a missing type",
        {"anyOf": [STRING, {"type": "null"}]},
        {"anyOf": [STRING, INTEGER]},
        1,
    ),
    (
        "const source outside the destination",
        {"type": "string", "enum": ["a"]},
        {"const": "b"},
        "b",
    ),
    ("enum source outside the destination", INTEGER, {"enum": [1, "x"]}, "x"),
]


@pytest.mark.parametrize(
    ("destination", "source", "witness"),
    [pytest.param(dst, src, witness, id=name) for name, dst, src, witness in REFUSALS],
)
def test_schema_check_refuses_a_source_the_destination_does_not_cover(
    destination: Schema, source: Schema, witness: Any
) -> None:
    assert _allows(source, witness)
    assert not _allows(destination, witness)
    assert not schema_accepts_schema(destination, source)


ACCEPTED: list[tuple[str, Schema, Schema]] = [
    ("empty destination", {}, STRING),
    ("true destination", True, INTEGER),
    ("true destination, true source", True, True),
    ("empty destination, true source", {}, True),
    ("false source", INTEGER, False),
    ("false destination, false source", False, False),
    ("integer into number", {"type": "number"}, INTEGER),
    (
        "true destination property",
        _object({"n": True}, required=["n"]),
        _object({"n": INTEGER}, required=["n"]),
    ),
    (
        "{} destination property, true source property",
        _object({"n": {}}, required=["n"]),
        _object({"n": True}, required=["n"]),
    ),
    (
        "true destination property missing from an open source",
        _object({"n": True}),
        {"type": "object"},
    ),
    (
        "false source property against a false destination",
        _object({}, additionalProperties=False),
        _object({"n": False}, additionalProperties=False),
    ),
    (
        "closed object into a closed object",
        _object({"n": {"type": "number"}}, required=["n"], additionalProperties=False),
        _object({"n": INTEGER}, required=["n"], additionalProperties=False),
    ),
    (
        "extra property into an additionalProperties schema",
        _object({}, additionalProperties={"type": "number"}),
        _object({"extra": INTEGER}, additionalProperties=False),
    ),
    (
        "additionalProperties schema into additionalProperties true",
        _object({}, additionalProperties=True),
        _object({}, additionalProperties=INTEGER),
    ),
    (
        "additionalProperties schema into an {} destination property",
        _object({"n": {}}),
        _object({}, additionalProperties=INTEGER),
    ),
    (
        "integer items into true items",
        {"type": "array", "items": True},
        {"type": "array", "items": INTEGER},
    ),
    ("missing items into {} items", {"type": "array", "items": {}}, {"type": "array"}),
    (
        "false items into integer items",
        {"type": "array", "items": INTEGER},
        {"type": "array", "items": False},
    ),
    (
        "exclusive lower bound into an inclusive one",
        {"type": "number", "minimum": 0},
        {"type": "number", "exclusiveMinimum": 0},
    ),
    (
        "equal exclusive upper bounds",
        {"type": "number", "exclusiveMaximum": 10},
        {"type": "number", "exclusiveMaximum": 10},
    ),
    (
        "exclusive upper bound into an inclusive one",
        {"type": "number", "maximum": 10},
        {"type": "number", "exclusiveMaximum": 10},
    ),
    (
        "narrower string lengths",
        {"type": "string", "minLength": 1, "maxLength": 3},
        {"type": "string", "minLength": 2, "maxLength": 2},
    ),
    (
        "fewer items",
        {"type": "array", "minItems": 1, "maxItems": 3},
        {"type": "array", "minItems": 1, "maxItems": 2},
    ),
    (
        "same pattern and format",
        {"type": "string", "pattern": "^2", "format": "date"},
        {"type": "string", "pattern": "^2", "format": "date"},
    ),
    ("anyOf destination covers the source", {"anyOf": [STRING, INTEGER]}, INTEGER),
    ("anyOf destination with a true branch", {"anyOf": [INTEGER, True]}, STRING),
    (
        "anyOf source into a type list",
        {"type": ["integer", "null"]},
        {"anyOf": [INTEGER, {"type": "null"}]},
    ),
    ("enum source inside the destination", {"type": "string", "enum": ["a", "b"]}, {"enum": ["a"]}),
    ("const source inside the destination", {"type": "integer", "minimum": 1}, {"const": 2}),
]

# A fixed pool of values covering every JSON type and the edges the cases above use.
VALUE_POOL: list[Any] = [
    None,
    False,
    True,
    -1,
    0,
    0.5,
    1,
    2,
    9,
    10,
    10.5,
    11,
    "",
    "a",
    "ab",
    "abc",
    "b",
    "a@b",
    "2026-12-08",
    "not-a-date",
    [],
    [1],
    ["x"],
    [1, 2],
    [1, 2, 3],
    [None],
    {},
    {"n": 1},
    {"n": 0.5},
    {"n": "x"},
    {"n": None},
    {"extra": 1},
    {"extra": "x"},
    {"n": 1, "extra": 1},
]


@pytest.mark.parametrize(
    ("destination", "source"),
    [pytest.param(dst, src, id=name) for name, dst, src in ACCEPTED],
)
def test_every_pool_value_an_accepted_source_allows_validates_against_the_destination(
    destination: Schema, source: Schema
) -> None:
    assert schema_accepts_schema(destination, source)
    allowed = [value for value in VALUE_POOL if _allows(source, value)]
    if source is not False:
        assert allowed, "the pool has no value this source allows"
    validator = Draft202012Validator(destination, format_checker=_FORMATS)
    for value in allowed:
        assert validator.is_valid(value), value


@pytest.mark.parametrize(
    ("destination", "source"),
    [
        pytest.param(_object({}), {"type": "object", "properties": ["n"]}, id="properties list"),
        pytest.param(
            _object({"n": INTEGER}),
            {"type": "object", "properties": {"n": 3}},
            id="property not a schema",
        ),
        pytest.param(
            {"type": "object", "properties": {"n": 3}},
            _object({}, additionalProperties=INTEGER),
            id="destination junk",
        ),
        pytest.param(
            _object({}, additionalProperties=3), {"type": "object"}, id="additional not a schema"
        ),
        pytest.param(
            {"type": "array", "items": INTEGER},
            {"type": "array", "items": 3},
            id="items not a schema",
        ),
        pytest.param(STRING, {"anyOf": []}, id="empty source anyOf"),
    ],
)
def test_malformed_schemas_are_refused(destination: Schema, source: Schema) -> None:
    assert not schema_accepts_schema(destination, source)


def test_unsupported_profile_paths_walks_every_nested_schema() -> None:
    schema = {
        "type": "object",
        "properties": {"n": {"type": "string", "minContains": 1}, "flag": True},
        "additionalProperties": {"type": "array", "items": {"uniqueItems": True}},
        "anyOf": [{"not": {}}, False],
        "if": {},
    }

    assert unsupported_profile_paths(schema) == [
        ("if",),
        ("properties", "n", "minContains"),
        ("additionalProperties", "items", "uniqueItems"),
        ("anyOf", 0, "not"),
    ]


def test_instance_check_refuses_an_unresolvable_reference() -> None:
    assert not instance_matches_schema({"$ref": "https://example.test/missing"}, 1)


def _workflow_with_n_property(n_schema: str) -> str:
    return f"""Rattish: 1
Workflow:
  name: Boolean property output
  outputs:
    result:
      from: node.writer.output
      schema: {{"type":"object","properties":{{"n":{{"type":"integer"}}}},"required":["n"]}}
Node writer:
  type: agent
  provider: codex
  output-schema: {{
    "type": "object",
    "properties": {{"n": {n_schema}}},
    "required": ["n"],
    "additionalProperties": false
  }}
  prompt: Count the cats
"""


@pytest.mark.parametrize("n_schema", ["true", "{}"])
def test_workflow_output_refuses_an_unconstrained_agent_property(
    tmp_path: Path, n_schema: str
) -> None:
    with pytest.raises(RattishCompileError) as caught:
        compile_source(_workflow_with_n_property(n_schema), tmp_path)

    assert "RATTISH_OUTPUT_TYPE_MISMATCH" in {item.code for item in caught.value.diagnostics}


def test_workflow_output_accepts_an_integer_agent_property(tmp_path: Path) -> None:
    ir = compile_source(_workflow_with_n_property('{"type": "integer"}'), tmp_path)

    assert [output["name"] for output in ir["workflow"]["outputs"]] == ["result"]
