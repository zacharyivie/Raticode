"""Report records, provenance and series helpers that live outside the BrainLibrary class.

The module functions reach the library's methods and state through the instance at call
time, so a patch on the library (or a replaced cache) is what they use.
"""

from __future__ import annotations

import hashlib
import threading
import time
from typing import Any

from gofer.ui import brain_artifacts, brain_graph, brain_series
from gofer.ui.rem_home_store import RemHomeStore
from tests.helpers.brain_library import REPO, build_brain, doc_at, html, write
from tests.helpers.brain_library import library as library  # noqa: F401 - fixture


def test_record_artifact_calls_library_methods_through_the_instance(library, tmp_path, monkeypatch):
    brain, root = build_brain(library, tmp_path)
    path = write(root, "reports/rem/Reports/Raticode/split.html", html("Split check", "Body"))
    made: list[str] = []
    original = library._artifact_record

    def artifact_record(*args: Any) -> dict[str, Any]:
        record: dict[str, Any] = original(*args)
        made.append(record["artifactPath"])
        return record

    monkeypatch.setattr(library, "_artifact_record", artifact_record)
    record = brain_artifacts.record_artifact(
        library, path, {"savedVia": "rem_task", "projectRoot": REPO}, question="Why split?"
    )
    assert record is not None and record["question"] == "Why split?"
    assert made == ["reports/rem/Reports/Raticode/split.html"]
    # The delegate on the class returns the stored record, not a second one.
    assert library.record_artifact(path, {"savedVia": "rem_task"})["id"] == record["id"]
    assert made == ["reports/rem/Reports/Raticode/split.html"]
    assert library.record_artifact(tmp_path / "elsewhere.html", {}) is None


def test_backfill_check_reads_the_receipts_state_at_call_time(library, tmp_path, monkeypatch):
    brain, _root = build_brain(library, tmp_path)
    calls: list[tuple[str, bool]] = []
    monkeypatch.setattr(
        library,
        "backfill_provenance",
        lambda brain_id, *, conversations, runs=None: calls.append((brain_id, conversations)),
    )
    library._receipts_seen = {}
    library._maybe_backfill(brain["id"])
    library._maybe_backfill(brain["id"])
    assert calls == [(brain["id"], True)]
    # A fresh receipts map makes the next check a first one again.
    library._receipts_seen = {}
    brain_artifacts.maybe_backfill(library, brain["id"])
    assert calls == [(brain["id"], True), (brain["id"], True)]


def test_backfill_reads_rem_runs_outside_the_library_lock(library, tmp_path, monkeypatch):
    brain, root = build_brain(library, tmp_path)
    entered, release = threading.Event(), threading.Event()
    original = brain_graph.receipts

    def slow_receipts(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        entered.set()
        release.wait(10)
        return original(*args, **kwargs)

    monkeypatch.setattr(brain_graph, "receipts", slow_receipts)
    backfill = threading.Thread(
        target=library.backfill_provenance, args=(brain["id"],), kwargs={"conversations": True}
    )
    backfill.start()
    other = write(root, "reports/rem/Reports/Raticode/other.html", html("Other", "Body"))
    done: list[str] = []

    def read_and_save() -> None:
        library.snapshot()
        done.append("snapshot")
        library.record_artifact(other, {"savedVia": "rem_task"})
        done.append("saved")

    try:
        assert entered.wait(10)
        started = time.monotonic()
        worker = threading.Thread(target=read_and_save)
        worker.start()
        worker.join(1)
        assert done == ["snapshot", "saved"]
        assert time.monotonic() - started < 1
    finally:
        release.set()
        backfill.join(10)
        worker.join(10)
    assert not backfill.is_alive()


def save_receipt(store: RemHomeStore, run_id: str, path: Any) -> None:
    """A Rem run that saved `path`, written like the save_report tool writes it."""
    with store.connect() as db:
        store.put(
            db,
            "runs",
            {
                "id": run_id,
                "task_id": "task-1",
                "occurrence": run_id,
                "state": "succeeded",
                "thread_id": f"thread-{run_id}",
                "recipe": {"project_dir": REPO},
                "config": {"provider": "claude_code", "model": "claude-opus-5-5"},
                "finished_at": "2026-12-01T10:00:00+00:00",
                "artifacts": [
                    {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
                ],
            },
        )
        store.event(db, "artifact.saved", {"run_id": run_id, "path": str(path)})


def test_backfill_reads_only_runs_named_by_new_saved_report_events(library, tmp_path, monkeypatch):
    brain, root = build_brain(library, tmp_path)
    store = RemHomeStore(library.folder.parent)
    with store.connect() as db:
        store.put(db, "tasks", {"id": "task-1", "title": "Audit search"})
    save_receipt(store, "run-1", root / "reports/rem/Reports/Raticode/search.html")
    reads: list[Any] = []
    original = brain_graph.receipts

    def spy(data_dir: Any, runs: Any = None) -> list[dict[str, Any]]:
        reads.append(None if runs is None else set(runs))
        return original(data_dir, runs)

    monkeypatch.setattr(brain_graph, "receipts", spy)

    def provenance(path: str) -> dict[str, Any]:
        reports = library.entities("reports", brain["id"])
        return next(r for r in reports if r["artifactPath"] == path).get("provenance") or {}

    library._maybe_backfill(brain["id"])
    assert reads == [None]
    first = provenance("reports/rem/Reports/Raticode/search.html")
    assert first["runId"] == "run-1" and first["taskTitle"] == "Audit search"

    # Rem writes that save no report: a task edit, other events, a run without artifacts.
    with store.connect() as db:
        store.put(db, "tasks", {"id": "task-1", "title": "Audit search again"})
        store.put(
            db,
            "runs",
            {"id": "run-2", "task_id": "task-1", "occurrence": "run-2", "state": "failed"},
        )
        store.event(db, "run.updated", {"run_id": "run-2"})
    library._maybe_backfill(brain["id"])
    assert reads == [None]

    digest = "reports/rem/youtube/digest.md"
    save_receipt(store, "run-3", root / digest)
    library._maybe_backfill(brain["id"])
    assert reads == [None, {"run-3"}]
    attached = provenance(digest)
    assert attached["runId"] == "run-3" and attached["source"] == "receipt"
    assert attached["taskTitle"] == "Audit search again" and attached["hashMatches"] is True
    assert doc_at(library, digest)["origin"] == "agent"
    # Nothing new since: no run is read again.
    library._maybe_backfill(brain["id"])
    assert reads == [None, {"run-3"}]


def test_receipts_skip_malformed_runs_and_read_only_the_runs_asked_for(tmp_path):
    root = tmp_path / "brain"
    first = write(root, "a.html", html("A", "Body"))
    second = write(root, "b.html", html("B", "Body"))
    store = RemHomeStore(tmp_path)
    with store.connect() as db:
        store.put(db, "tasks", {"id": "task-1", "title": "From the task"})
    save_receipt(store, "run-1", first)
    save_receipt(store, "run-2", second)
    with store.connect() as db:
        db.execute("INSERT INTO runs VALUES('bad','task-1','bad','failed','{not json')")
        db.execute("INSERT INTO tasks VALUES('broken','{not json')")
    assert sorted(r["runId"] for r in brain_graph.receipts(tmp_path)) == ["run-1", "run-2"]
    [only] = brain_graph.receipts(tmp_path, {"run-2"})
    assert only["path"] == str(second) and only["taskTitle"] == "From the task"
    assert only["at"] == "2026-12-01T10:00:00+00:00" and only["model"] == "claude-opus-5-5"
    assert brain_graph.receipts(tmp_path, set()) == []
    newest, runs = brain_graph.saved_runs(tmp_path, None)
    assert runs is None and newest > 0
    assert brain_graph.saved_runs(tmp_path, newest) == (newest, set())
    # A log that restarted below what was seen asks for a full read.
    assert brain_graph.saved_runs(tmp_path, newest + 100) == (newest, None)
    assert brain_graph.saved_runs(tmp_path / "missing", 7) == (7, set())


def test_series_and_archive_caches_stay_on_the_library(library, tmp_path, monkeypatch):
    brain, _root = build_brain(library, tmp_path)
    key = (brain["id"],)
    index = library.series_index([brain["id"]])
    archived = library.unused_archive([brain["id"]])
    assert library._series[key][1] is index
    assert set(library._unused_archive[key][1]) == archived

    def unexpected(*args: Any) -> Any:
        raise AssertionError("a cached revision must not reread document headers")

    monkeypatch.setattr(library, "document_headers", unexpected)
    assert brain_series.library_series_index(library, [brain["id"]]) is index
    assert brain_series.unused_archive(library, [brain["id"]]) == archived
    # Replacing the cache on the instance is what the next call reads.
    library._series = {key: (library.revision(), {"doc-x": {"seriesId": "s"}})}
    assert library.series_index([brain["id"]]) == {"doc-x": {"seriesId": "s"}}
