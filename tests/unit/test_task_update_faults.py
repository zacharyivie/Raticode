"""A task update records which of its fields failed, and code fixes the faults it safely can.

The 28 Nov audit found 9.4% of task updates needed a repair that re-sends the whole
prompt, with nothing saying which field failed. Each call now keeps the failing fields'
locations and error types (never their values), and faults that need no judgment are
fixed in code instead of asking the model again.
"""

from __future__ import annotations

import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from gofer.core.turn_context import answer_faults, fault_location, rem_calls
from gofer.core.usage_ledger import record_rem_call, record_rem_call_faults, usage_db
from gofer.ui.rem_home_models import TaskUpdate, mend_task_update
from tests.unit.test_cli_api_commands import backend as backend  # noqa: F401
from tests.unit.test_cli_api_commands import ok, run
from tests.unit.test_rem_home import home as home  # noqa: F401

SECRET = "private-words-0451"


def _replies(home: Any, *replies: dict[str, Any]) -> list[str]:
    """Make the chat model answer with replies in turn; returns the prompts it got."""
    pending = iter(replies)
    prompts: list[str] = []

    def generate(prompt: str, config: dict[str, Any], cancel: Any) -> dict[str, Any]:
        prompts.append(prompt)
        return next(pending)

    home.generate = generate
    return prompts


def _update(home: Any) -> TaskUpdate:
    update: TaskUpdate = home._task_update(
        "Write the update.", {"provider": "codex"}, threading.Event(), run_id="run-7"
    )
    return update


def _rows(data: Path) -> list[tuple[Any, ...]]:
    with usage_db(data) as db:
        return [tuple(row) for row in db.execute("SELECT * FROM usage_turn_context")]


def test_mechanical_faults_are_fixed_in_code_with_no_second_model_call(home) -> None:  # noqa: F811
    prompts = _replies(
        home,
        {
            "summary": "The check passes and the change is on dev.",
            "needs_user": "false",
            "details": None,
            "suggestions": "Show me the diff",
            "mood": "pleased",
        },
    )
    update = _update(home)
    assert len(prompts) == 1
    assert update.summary == "The check passes and the change is on dev."
    assert (update.needs_user, update.details, update.suggestions) == (
        False,
        "",
        ["Show me the diff"],
    )
    found = rem_calls(home.data_dir, call="task_update")
    [call] = found["calls"]
    assert (call["attempt"], call["failed"]) == ("first", False)
    assert call["faults"] == [
        {"loc": "needs_user", "type": "bool_type", "fixed": True},
        {"loc": "details", "type": "string_type", "fixed": True},
        {"loc": "suggestions", "type": "list_type", "fixed": True},
        {"loc": "mood", "type": "extra_forbidden", "fixed": True},
    ]
    [kind] = found["by_kind"]
    assert kind["reasked"] == 0
    assert {(f["loc"], f["calls"], f["fixed"]) for f in kind["faults"]} == {
        ("needs_user", 1, 1),
        ("details", 1, 1),
        ("suggestions", 1, 1),
        ("mood", 1, 1),
    }


def test_a_question_without_its_decision_request_is_dropped_not_asked_again(
    home,  # noqa: F811
) -> None:
    # The likely cause the audit named: the rules never mentioned decision_request.
    prompts = _replies(
        home,
        {
            "summary": "The change is on dev.",
            "needs_user": True,
            "user_question": "Should I also update the phone app?",
        },
    )
    update = _update(home)
    assert len(prompts) == 1
    assert (update.needs_user, update.user_question, update.decision_request) == (
        False,
        "",
        None,
    )
    assert update.summary == "The change is on dev."
    [call] = rem_calls(home.data_dir, call="task_update")["calls"]
    assert call["faults"] == [{"loc": "(answer)", "type": "value_error", "fixed": True}]


def test_a_repair_records_the_failing_field_and_type_but_no_input(home) -> None:  # noqa: F811
    prompts = _replies(
        home,
        {"summary": "", "details": f"It found {SECRET}.", f"note {SECRET}": SECRET},
        {"summary": "The task finished.", "details": "All checks passed."},
    )
    update = _update(home)
    assert update.summary == "The task finished."
    assert len(prompts) == 2 and "Validation details" in prompts[1]
    assert SECRET not in prompts[1].split("Validation details", 1)[1]
    found = rem_calls(home.data_dir, call="task_update")
    repair, first = found["calls"]
    assert (first["attempt"], repair["attempt"]) == ("first", "repair")
    # The made-up key is dropped in code; the empty summary needs the model.
    assert first["faults"] == [
        {"loc": "summary", "type": "string_too_short", "fixed": False},
        {"loc": "?", "type": "extra_forbidden", "fixed": True},
    ]
    assert repair["faults"] == []
    [kind] = found["by_kind"]
    assert kind["reasked"] == 1
    assert [(f["loc"], f["type"], f["calls"], f["fixed"]) for f in kind["faults"]] == [
        ("?", "extra_forbidden", 1, 1),
        ("summary", "string_too_short", 1, 0),
    ]
    assert not any(SECRET in str(value) for row in _rows(home.data_dir) for value in row)


def test_a_repair_that_still_fails_records_its_own_faults(home) -> None:  # noqa: F811
    _replies(home, {"summary": "Done.", "needs_user": "perhaps"}, {"needs_user": False})
    with pytest.raises(ValidationError):
        _update(home)
    repair, first = rem_calls(home.data_dir, call="task_update")["calls"]
    assert first["faults"] == [{"loc": "needs_user", "type": "bool_type", "fixed": False}]
    assert repair["failed"] is True
    assert repair["faults"] == [{"loc": "summary", "type": "missing", "fixed": False}]


def test_mend_drops_entries_that_are_not_text_and_leaves_meaning_alone() -> None:
    raw = {"summary": "Done.", "suggestions": [3, "Open it", None], "files": ["/a", 7]}
    with pytest.raises(ValidationError) as caught:
        TaskUpdate.model_validate(raw)
    errors = caught.value.errors()
    mended, fixed = mend_task_update(raw, errors)
    assert fixed == set(range(len(errors)))
    assert TaskUpdate.model_validate(mended).suggestions == ["Open it"]
    assert mended["files"] == ["/a"]
    # Nothing code can't judge is touched: a missing summary or a needs_user of
    # "perhaps" stays for the model.
    for wrong in ({"needs_user": "perhaps", "summary": "x"}, {"details": "x"}):
        with pytest.raises(ValidationError) as caught:
            TaskUpdate.model_validate(wrong)
        assert mend_task_update(wrong, caught.value.errors()) == (wrong, set())


def test_a_decision_edit_in_an_update_is_still_refused_by_the_model() -> None:
    # Code drops the unknown key before validation; the model itself still forbids it,
    # so nothing that validates TaskUpdate directly can carry one.
    payload = {"summary": "Done.", "decision_edits": [{"id": "D-1"}]}
    with pytest.raises(ValidationError) as caught:
        TaskUpdate.model_validate(payload)
    mended, fixed = mend_task_update(payload, caught.value.errors())
    assert fixed == {0} and "decision_edits" not in mended


def test_fault_records_keep_only_field_names_indexes_and_error_types() -> None:
    assert fault_location(("suggestions", 2)) == "suggestions.2"
    assert fault_location(()) == "(answer)"
    assert fault_location((f"key with {SECRET} in it",)) == "?"
    faults = answer_faults(
        [
            {"loc": ("summary",), "type": "string_too_short", "input": SECRET, "msg": SECRET},
            {"loc": ("summary",), "type": "string_too_short"},
            {"loc": ("x",), "type": f"Bad {SECRET}"},
        ],
        fixed={1},
    )
    assert faults == [
        {"loc": "summary", "type": "string_too_short", "fixed": False},
        {"loc": "summary", "type": "string_too_short", "fixed": True},
    ]


def test_an_older_ledger_gains_the_faults_column(tmp_path: Path) -> None:
    db = sqlite3.connect(tmp_path / "usage.sqlite3")
    db.execute(
        """CREATE TABLE usage_turn_context (
        id TEXT PRIMARY KEY, thread_id TEXT, run_id TEXT, provider TEXT, model TEXT,
        observed_at TEXT NOT NULL, resumed INTEGER NOT NULL DEFAULT 0, parts TEXT NOT NULL,
        call TEXT, attempt TEXT, failed INTEGER NOT NULL DEFAULT 0, rules_version TEXT)"""
    )
    db.execute(
        "INSERT INTO usage_turn_context VALUES "
        "('old', NULL, NULL, 'codex', NULL, ?, 0, '[]', 'task_update', 'first', 0, NULL)",
        (datetime.now(UTC).isoformat(),),
    )
    db.execute("PRAGMA user_version=8")
    db.commit()
    db.close()
    found = rem_calls(tmp_path)
    assert found["calls"][0]["faults"] == []
    assert found["by_kind"][0]["faults"] == []
    record_rem_call_faults("old", [{"loc": "summary", "type": "missing", "fixed": False}], tmp_path)
    assert rem_calls(tmp_path)["by_kind"][0]["faults"] == [
        {"loc": "summary", "type": "missing", "calls": 1, "fixed": 0}
    ]


def test_cli_shows_which_fields_failed(backend) -> None:  # noqa: F811
    config = {"provider": "claude_code", "model": "sonnet"}
    for fixed in (True, False):
        last = record_rem_call(
            "task_update", "x" * 40, "rules", None, config=config, data_dir=backend.data
        )
        record_rem_call_faults(
            last, [{"loc": "needs_user", "type": "bool_type", "fixed": fixed}], backend.data
        )
    found = ok("rem", "context", "--call", "task_update", "--format", "json")
    assert found["by_kind"][0]["faults"] == [
        {"loc": "needs_user", "type": "bool_type", "calls": 2, "fixed": 1}
    ]
    code, text, _ = run("rem", "context", "--format", "text", json_output=False)
    assert code == 0
    assert "invalid needs_user (bool_type)  2 calls  1 fixed without asking again" in text
