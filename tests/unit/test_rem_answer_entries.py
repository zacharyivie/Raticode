"""Reading a self-work worker's JSON answer block one entry at a time (rem_answer_entries)."""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from gofer.ui.rem_answer_entries import (
    Score,
    answer_block,
    cut_list,
    cut_text,
    label,
    read_entry,
)
from gofer.ui.rem_self_work import read_proposal, read_ranking


def fenced(body: str, fence: str = "```json") -> str:
    return f"{fence}\n{body}\n```"


# --- answer_block ---------------------------------------------------------------------


def test_answer_block_without_a_block_says_so() -> None:
    data, error = answer_block("Nothing to report.", ("tickets",), "ticket rankings")
    assert data is None
    assert error == "The answer has no fenced ```json block with the ticket rankings."


def test_answer_block_with_invalid_json_in_the_only_block_names_the_parser_error() -> None:
    data, error = answer_block(fenced('{"tickets": [1,]}'), ("tickets",), "rankings")
    assert data is None
    assert error.startswith("The last ```json block isn't valid JSON: ")


def test_answer_block_falls_back_to_an_earlier_usable_block() -> None:
    text = fenced('{"tickets": [{"ticket_id": "a"}]}') + "\nlater:\n" + fenced('{"tickets": [}')
    data, error = answer_block(text, ("tickets",), "rankings")
    assert error == ""
    assert data == {"tickets": [{"ticket_id": "a"}]}


def test_answer_block_without_any_key_names_the_first_key() -> None:
    data, error = answer_block(fenced('{"other": []}'), ("proposals", "duplicates"), "proposals")
    assert data is None
    assert error == 'The last ```json block has no "proposals" list.'


def test_answer_block_refuses_a_key_that_is_not_a_list() -> None:
    text = fenced('{"proposals": [], "duplicates": {"a": 1}}')
    data, error = answer_block(text, ("proposals", "duplicates"), "proposals")
    assert data is None
    assert error == '"duplicates" in the ```json block is not a list.'


def test_answer_block_reads_an_uppercase_or_bare_fence() -> None:
    for fence in ("```JSON", "```"):
        data, error = answer_block(fenced('{"tickets": []}', fence), ("tickets",), "rankings")
        assert (data, error) == ({"tickets": []}, "")


# --- cut_text --------------------------------------------------------------------------


def test_cut_text_strips_and_cuts_text() -> None:
    assert cut_text("  abcdef  ", 3) == "abc"


def test_cut_text_joins_a_list_of_text_without_blank_lines() -> None:
    assert cut_text(["one", "  ", "two"], 100) == "one\ntwo"


def test_cut_text_leaves_other_values_for_validation() -> None:
    assert cut_text(5, 3) == 5
    assert cut_text(None, 3) is None
    assert cut_text(["a", 1], 3) == ["a", 1]


# --- cut_list --------------------------------------------------------------------------


def test_cut_list_leaves_out_items_that_are_not_text() -> None:
    value, notes = cut_list(["a", {"b": 1}, None, True, 3], 10, 50, field="waits_for")
    assert value == ["a", "3"]
    assert notes == ["waits_for: left out 3 items that isn't text"]


def test_cut_list_cuts_long_items_after_a_sentence() -> None:
    value, notes = cut_list(["First part. Second part runs long."], 5, 15, field="done_when")
    assert value == ["First part."]
    assert notes == ["done_when: cut 1 item to 15 characters"]


def test_cut_list_keeps_the_first_items_of_too_many() -> None:
    value, notes = cut_list(["a", "b", "c", "d"], 2, 50, field="waits_for")
    assert value == ["a", "b"]
    assert notes == ["waits_for: kept the first 2 of 4 items"]


def test_cut_list_reads_a_string_one_item_per_line_and_flattens_spaces() -> None:
    value, notes = cut_list("one  two\n\n three ", 5, 50)
    assert value == ["one two", "three"]
    assert notes == []


def test_cut_list_whole_keeps_everything_for_validation_to_refuse() -> None:
    items = ["a", {"b": 1}, "x" * 80, "c"]
    value, notes = cut_list(items, 2, 10, whole=True)
    assert value == items
    assert notes == []


def test_cut_list_leaves_a_value_that_is_not_a_list_for_validation() -> None:
    assert cut_list({"a": 1}, 2, 10) == ({"a": 1}, [])


# --- read_entry ------------------------------------------------------------------------


class Sample(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str = Field(min_length=1, max_length=20)
    note: str = Field(default="", max_length=50)
    score: Score | None = None
    rank: Score = 3
    tags: Annotated[list[Annotated[str, Field(max_length=10)]], Field(max_length=2)] = Field(
        default_factory=list
    )


def read(raw: object, **kwargs: object) -> tuple[Sample | None, str, list[str]]:
    return read_entry(raw, Sample, required=("name",), noun="sample", **kwargs)  # type: ignore[arg-type]


def test_read_entry_notes_a_null_optional_field() -> None:
    entry, reason, repairs = read({"name": "x", "note": None})
    assert entry is not None and entry.note == ""
    assert reason == ""
    assert repairs == ["note: Input should be a valid string; used the default"]


def test_read_entry_accepts_null_where_the_field_allows_it() -> None:
    entry, _, repairs = read({"name": "x", "score": None})
    assert entry is not None and entry.score is None
    assert repairs == []


def test_read_entry_notes_a_wrong_type_optional_field() -> None:
    entry, _, repairs = read({"name": "x", "note": ["not", {"text": 1}], "rank": "high"})
    assert entry is not None
    assert (entry.note, entry.rank) == ("", 3)
    assert repairs == [
        "note: Input should be a valid string; used the default",
        "rank: Input should be a valid integer, unable to parse string as an integer; "
        "used the default",
    ]


def test_read_entry_refuses_true_or_false_as_a_score() -> None:
    entry, _, repairs = read({"name": "x", "score": True, "rank": False})
    assert entry is not None
    assert (entry.score, entry.rank) == (None, 3)
    assert repairs == [
        "score: Input should be a whole number, not true or false; used the default",
        "rank: Input should be a whole number, not true or false; used the default",
    ]


def test_read_entry_still_reads_a_numeric_string_score() -> None:
    entry, _, repairs = read({"name": "x", "score": "4"})
    assert entry is not None and entry.score == 4
    assert repairs == []


def test_read_entry_drops_the_entry_when_a_required_field_fails() -> None:
    entry, reason, repairs = read({"name": "", "note": None})
    assert entry is None
    assert reason == "name: String should have at least 1 character"
    assert repairs == []


def test_read_entry_drops_an_entry_that_is_not_an_object() -> None:
    assert read(["name"]) == (None, "sample: not a JSON object", [])


def test_read_entry_cuts_text_and_lists_and_notes_the_list_cut() -> None:
    entry, _, repairs = read(
        {"name": "  long name over twenty characters ", "tags": ["a", "b", "c"]},
        text={"name": 20},
        lists={"tags": (2, 10)},
    )
    assert entry is not None
    assert entry.name == "long name over twent"
    assert entry.tags == ["a", "b"]
    assert repairs == ["tags: kept the first 2 of 3 items"]


def test_read_entry_reads_a_required_list_whole_or_not_at_all() -> None:
    entry, reason, repairs = read_entry(
        {"name": "x", "tags": ["a", "b", "c"]},
        Sample,
        required=("name", "tags"),
        lists={"tags": (2, 10)},
        noun="sample",
    )
    assert entry is None
    assert reason.startswith("tags: List should have at most 2 items")
    assert repairs == []


# --- label -----------------------------------------------------------------------------


def test_label_flattens_and_cuts_text() -> None:
    assert label({"title": "  a\n  b  c "}, "title") == "a b c"
    assert label({"title": "x" * 300}, "title", 10) == "x" * 10


def test_label_names_a_number_but_not_a_bool_or_other_value() -> None:
    assert label({"ticket_id": 42}, "ticket_id") == "42"
    assert label({"ticket_id": True}, "ticket_id") == ""
    assert label({"ticket_id": ["a"]}, "ticket_id") == ""
    assert label("not an object", "ticket_id") == ""


# --- research proposals and rankings ---------------------------------------------------

BASE = {"title": "x", "type": "develop", "waits_for": [], "conflicts_with": []}


def test_a_null_proposal_objective_is_noted_as_a_repair() -> None:
    proposal, reason, repairs = read_proposal({**BASE, "objective": None})
    assert proposal is not None and proposal.objective == ""
    assert reason == ""
    assert len(repairs) == 1 and repairs[0].startswith("objective: ")


def test_true_proposal_scores_fall_back_and_are_noted() -> None:
    proposal, _, repairs = read_proposal({**BASE, "impact": True, "relevance": True})
    assert proposal is not None
    assert (proposal.impact, proposal.relevance) == (None, None)
    assert len(repairs) == 2
    assert repairs[0].startswith("impact: ") and repairs[1].startswith("relevance: ")


def test_a_true_ranking_score_drops_the_ranking() -> None:
    result = read_ranking(
        fenced(
            '{"tickets": [{"ticket_id": "a", "impact": true, "relevance": 2},'
            ' {"ticket_id": "b", "impact": 4, "relevance": 5}]}'
        )
    )
    assert result is not None
    assert [(t.ticket_id, t.impact, t.relevance) for t in result.tickets] == [("b", 4, 5)]
    assert result.dropped == [
        {"ticket_id": "a", "reason": "impact: Input should be a whole number, not true or false"}
    ]
