"""The workflow run journal: reading torn and bad lines, folding entries, failed writes."""

from __future__ import annotations

import errno
import json
import logging
import os
from pathlib import Path
from typing import Any

import pytest

from gofer.rattish import run_journal
from gofer.rattish.run_journal import (
    JOURNAL_SUFFIX,
    RunJournal,
    fold_into,
    journal_line,
    journal_path,
    read_entries,
    remove_journal,
)


def _event(sequence: Any) -> dict[str, Any]:
    return {"sequence": sequence, "kind": "node_finished"}


def _line(sequence: Any, node_run: dict[str, Any] | None = None) -> bytes:
    return journal_line(_event(sequence), node_run)


def _document(*sequences: int) -> dict[str, Any]:
    return {
        "events": [_event(sequence) for sequence in sequences],
        "runs": [],
        "latest_node_outputs": {"earlier": "kept"},
    }


def test_journal_path_sits_beside_the_record_in_its_real_folder(tmp_path: Path) -> None:
    real = tmp_path / "runs"
    real.mkdir()
    linked = tmp_path / "linked"
    linked.symlink_to(real, target_is_directory=True)

    path = journal_path(linked / "run-1.json")

    assert path == real.resolve() / f"run-1{JOURNAL_SUFFIX}"


def test_journal_line_is_one_canonical_json_line() -> None:
    line = journal_line({"sequence": 1}, None)

    assert line.endswith(b"\n") and line.count(b"\n") == 1
    assert json.loads(line) == {"event": {"sequence": 1}, "node_run": None}


def test_journal_line_refuses_values_json_cannot_hold() -> None:
    with pytest.raises((TypeError, ValueError)):
        journal_line({"sequence": 1, "value": object()}, None)


# read_entries


def test_read_entries_of_a_missing_journal_is_none(tmp_path: Path) -> None:
    assert read_entries(tmp_path / "missing.journal") is None


def test_read_entries_returns_every_whole_line_in_order(tmp_path: Path) -> None:
    path = tmp_path / "run.journal"
    path.write_bytes(_line(1) + _line(2, {"node_id": "a"}))

    entries = read_entries(path)

    assert entries == [
        {"event": _event(1), "node_run": None},
        {"event": _event(2), "node_run": {"node_id": "a"}},
    ]


def test_read_entries_drops_a_torn_last_line(tmp_path: Path) -> None:
    path = tmp_path / "run.journal"
    whole = _line(1) + _line(2)
    torn = _line(3)[:-5]  # A runner killed mid-write leaves no newline.
    path.write_bytes(whole + torn)

    entries = read_entries(path)

    assert [entry["event"]["sequence"] for entry in entries or []] == [1, 2]


def test_read_entries_drops_a_whole_last_line_without_its_newline(tmp_path: Path) -> None:
    path = tmp_path / "run.journal"
    path.write_bytes(_line(1) + _line(2).rstrip(b"\n"))

    assert [entry["event"]["sequence"] for entry in read_entries(path) or []] == [1]


@pytest.mark.parametrize(
    "bad_line",
    [
        pytest.param(b'{"event": {"sequence": 2}', id="bad-json"),
        pytest.param(b'[{"event": {"sequence": 2}}]', id="not-an-object"),
        pytest.param(b'{"event": 2}', id="event-not-an-object"),
        pytest.param(b'{"node_run": null}', id="no-event"),
        pytest.param(b'{"event": {"sequence": 2, "name": "\xff\xfe\x80"}}', id="not-utf-8"),
    ],
)
def test_read_entries_stops_at_the_first_line_that_is_not_an_entry(
    tmp_path: Path, bad_line: bytes
) -> None:
    path = tmp_path / "run.journal"
    path.write_bytes(_line(1) + bad_line + b"\n" + _line(3))

    entries = read_entries(path)

    # The good line after the bad one is not read either.
    assert entries == [{"event": _event(1), "node_run": None}]


def test_read_entries_refuses_a_linked_journal(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere.journal"
    target.write_bytes(_line(1))
    path = tmp_path / "run.journal"
    path.symlink_to(target)

    assert read_entries(path) is None


# fold_into


def test_fold_into_adds_entries_after_the_last_event(tmp_path: Path) -> None:
    document = _document(1, 2)
    entries = [
        {"event": _event(3), "node_run": {"node_id": "a", "outcome": "success", "output": 3}},
        {"event": _event(4), "node_run": None},
    ]

    assert fold_into(document, entries) is True

    assert [event["sequence"] for event in document["events"]] == [1, 2, 3, 4]
    assert document["runs"] == [{"node_id": "a", "outcome": "success", "output": 3}]
    assert document["latest_node_outputs"] == {"earlier": "kept", "a": 3}


def test_fold_into_skips_entries_at_or_before_the_last_sequence() -> None:
    document = _document(1, 2, 3)
    entries = [
        {"event": _event(2), "node_run": {"node_id": "old", "outcome": "success", "output": 2}},
        {"event": _event(3), "node_run": None},
        {"event": _event(4), "node_run": None},
    ]

    assert fold_into(document, entries) is True

    assert [event["sequence"] for event in document["events"]] == [1, 2, 3, 4]
    assert document["runs"] == []
    assert "old" not in document["latest_node_outputs"]


def test_fold_into_with_only_saved_entries_adds_nothing() -> None:
    document = _document(1, 2)

    assert fold_into(document, [{"event": _event(1)}, {"event": _event(2)}]) is False
    assert len(document["events"]) == 2


def test_fold_into_skips_entries_without_a_whole_number_sequence() -> None:
    document = _document(1)
    entries = [
        {"event": _event("2"), "node_run": None},
        {"event": {"kind": "no_sequence"}, "node_run": None},
        {"event": _event(2), "node_run": None},
    ]

    assert fold_into(document, entries) is True
    assert [event.get("sequence") for event in document["events"]] == [1, 2]


def test_fold_into_stops_at_a_gap_in_the_sequence() -> None:
    document = _document(1)
    entries = [
        {"event": _event(2), "node_run": None},
        {"event": _event(4), "node_run": {"node_id": "b", "outcome": "success", "output": 4}},
        {"event": _event(5), "node_run": None},
    ]

    assert fold_into(document, entries) is True

    assert [event["sequence"] for event in document["events"]] == [1, 2]
    assert document["runs"] == []
    assert "b" not in document["latest_node_outputs"]


def test_fold_into_with_a_gap_first_adds_nothing() -> None:
    document = _document(1)

    assert fold_into(document, [{"event": _event(3), "node_run": None}]) is False
    assert len(document["events"]) == 1


def test_fold_into_an_empty_record_starts_at_sequence_one() -> None:
    document = _document()

    assert fold_into(document, [{"event": _event(1), "node_run": None}]) is True
    assert document["events"] == [_event(1)]


def test_fold_into_counts_events_without_a_sequence_by_position() -> None:
    document = _document()
    document["events"] = [{"kind": "a"}, {"kind": "b"}]

    assert fold_into(document, [{"event": _event(2)}, {"event": _event(3)}]) is True
    assert document["events"][-1] == _event(3)
    assert len(document["events"]) == 3


def test_a_failed_node_run_is_kept_but_does_not_replace_its_latest_output() -> None:
    document = _document(1)
    document["latest_node_outputs"]["a"] = "first success"
    failed = {"node_id": "a", "outcome": "failure", "output": "broken"}

    assert fold_into(document, [{"event": _event(2), "node_run": failed}]) is True

    assert document["runs"] == [failed]
    assert document["latest_node_outputs"]["a"] == "first success"


@pytest.mark.parametrize("missing", ["events", "runs", "latest_node_outputs"])
def test_fold_into_a_document_missing_a_part_returns_false(missing: str) -> None:
    document = _document(1)
    del document[missing]
    before = json.dumps(document, sort_keys=True)

    assert fold_into(document, [{"event": _event(2), "node_run": None}]) is False
    assert json.dumps(document, sort_keys=True) == before


@pytest.mark.parametrize(
    ("part", "value"),
    [("events", {}), ("runs", None), ("latest_node_outputs", [])],
)
def test_fold_into_a_document_with_a_wrong_part_returns_false(part: str, value: Any) -> None:
    document = _document(1)
    document[part] = value

    assert fold_into(document, [{"event": _event(2), "node_run": None}]) is False


# RunJournal


def test_run_journal_appends_lines_to_a_private_file(tmp_path: Path) -> None:
    record = tmp_path / "run-1.json"
    journal = RunJournal(record)
    try:
        journal.append(_line(1))
        journal.append(_line(2, {"node_id": "a"}))
    finally:
        journal.close()

    assert journal.path == journal_path(record)
    assert os.stat(journal.path).st_mode & 0o777 == 0o600
    assert [entry["event"]["sequence"] for entry in read_entries(journal.path) or []] == [1, 2]


def test_run_journal_starts_over_an_old_journal(tmp_path: Path) -> None:
    record = tmp_path / "run-1.json"
    journal_path(record).write_bytes(_line(1) + _line(2))

    journal = RunJournal(record)
    journal.append(_line(5))
    journal.close()

    assert [entry["event"]["sequence"] for entry in read_entries(journal.path) or []] == [5]


def test_run_journal_keeps_writing_after_a_short_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_write = os.write
    sizes: list[int] = []

    def one_byte_at_a_time(descriptor: int, data: Any) -> int:
        sizes.append(len(data))
        return real_write(descriptor, bytes(data[:1]))

    journal = RunJournal(tmp_path / "run-1.json")
    monkeypatch.setattr(run_journal.os, "write", one_byte_at_a_time)
    line = _line(1)
    journal.append(line)
    monkeypatch.undo()
    journal.close()

    assert journal.path.read_bytes() == line
    assert len(sizes) == len(line)


def test_a_failed_write_warns_closes_the_journal_and_stops_later_appends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    journal = RunJournal(tmp_path / "run-1.json")
    journal.append(_line(1))
    descriptor = journal._descriptor
    assert descriptor is not None
    calls: list[int] = []
    closed: list[int] = []
    real_close = os.close

    def disk_full(fd: int, data: Any) -> int:
        calls.append(fd)
        raise OSError(errno.ENOSPC, "No space left on device")

    def track_close(fd: int) -> None:
        closed.append(fd)
        real_close(fd)

    monkeypatch.setattr(run_journal.os, "write", disk_full)
    monkeypatch.setattr(run_journal.os, "close", track_close)

    with caplog.at_level(logging.WARNING, logger=run_journal.__name__):
        journal.append(_line(2))
        journal.append(_line(3))

    assert calls == [descriptor]  # The append after the failure didn't write.
    assert closed == [descriptor]
    assert journal._descriptor is None
    warnings = [record for record in caplog.records if record.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "Stopped writing run journal run-1.journal" in warnings[0].getMessage()
    assert "No space left on device" in warnings[0].getMessage()
    monkeypatch.undo()
    # What was written before the failure is still there to fold.
    assert [entry["event"]["sequence"] for entry in read_entries(journal.path) or []] == [1]


def test_closing_twice_and_a_failed_close_are_quiet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal = RunJournal(tmp_path / "run-1.json")
    descriptor = journal._descriptor
    assert descriptor is not None

    def close_fails(fd: int) -> None:
        raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr(run_journal.os, "close", close_fails)
    journal.close()
    monkeypatch.undo()
    os.close(descriptor)  # The fake close left it open.

    assert journal._descriptor is None
    journal.close()
    journal.append(_line(1))
    assert journal.path.read_bytes() == b""


def test_a_link_at_the_journal_path_is_refused_and_its_target_is_unchanged(
    tmp_path: Path,
) -> None:
    record = tmp_path / "run-1.json"
    target = tmp_path / "precious.txt"
    target.write_bytes(b"keep me\n")
    os.chmod(target, 0o644)
    link = journal_path(record)
    link.symlink_to(target)

    with pytest.raises(OSError) as raised:
        RunJournal(record)

    assert raised.value.errno == errno.ELOOP
    assert target.read_bytes() == b"keep me\n"
    assert os.stat(target).st_mode & 0o777 == 0o644
    assert link.is_symlink()


def test_finish_closes_and_deletes_the_journal(tmp_path: Path) -> None:
    journal = RunJournal(tmp_path / "run-1.json")
    journal.append(_line(1))

    journal.finish()

    assert journal._descriptor is None
    assert not journal.path.exists()
    journal.append(_line(2))
    assert not journal.path.exists()


# remove_journal


def test_remove_journal_of_a_missing_file_is_quiet(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG, logger=run_journal.__name__):
        remove_journal(tmp_path / "missing.journal")

    assert caplog.records == []


def test_remove_journal_logs_other_errors(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    path = tmp_path / "run-1.journal"
    path.mkdir()  # Unlinking a folder fails with something other than "not found".

    with caplog.at_level(logging.WARNING, logger=run_journal.__name__):
        remove_journal(path)

    assert path.is_dir()
    assert len(caplog.records) == 1
    assert caplog.records[0].levelno == logging.WARNING
    assert caplog.records[0].getMessage().startswith("Could not delete run journal run-1.journal:")


def test_remove_journal_does_not_delete_through_a_linked_folder(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    real = tmp_path / "runs"
    real.mkdir()
    kept = real / "run-1.journal"
    kept.write_bytes(_line(1))
    linked = tmp_path / "linked"
    linked.symlink_to(real, target_is_directory=True)

    with caplog.at_level(logging.WARNING, logger=run_journal.__name__):
        remove_journal(linked / "run-1.journal")

    assert kept.exists()
    assert "Could not delete run journal run-1.journal" in caplog.text
