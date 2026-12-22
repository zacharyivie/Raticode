"""Projects, provenance, connections, combined search and topics in the Second Brain."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from gofer.ui.brain_documents import extract
from gofer.ui.brain_graph import (
    folder_project,
    project_key,
    project_root,
    receipts,
    root_name,
    windows,
)
from gofer.ui.brain_library import BrainLibrary
from tests.helpers.brain_library import (
    GRAPH_TIMEOUT,
    REPO,
    build_brain,
    doc_at,
    html,
    topic_brain,
    wait_idle,
    write,
)
from tests.helpers.brain_library import library as library  # noqa: F401 - fixture


def receipt_store(data_dir: Path, artifacts: list[dict[str, Any]], project_dir: str) -> None:
    db = sqlite3.connect(data_dir / "rem-home.sqlite3")
    db.executescript(
        "CREATE TABLE runs(id TEXT, task TEXT, occurrence TEXT, state TEXT, body TEXT);"
        "CREATE TABLE tasks(id TEXT, body TEXT);"
    )
    db.execute("INSERT INTO tasks VALUES('task-1', ?)", (json.dumps({"title": "Audit search"}),))
    db.execute(
        "INSERT INTO runs VALUES('run-1','task-1','','succeeded',?)",
        (
            json.dumps(
                {
                    "id": "run-1",
                    "task_id": "task-1",
                    "thread_id": "thread-task",
                    "recipe": {"type": "research", "project_dir": project_dir},
                    "config": {"provider": "claude_code", "model": "claude-opus-5-5"},
                    "finished_at": "2026-11-05T10:00:00+00:00",
                    "artifacts": artifacts,
                }
            ),
        ),
    )
    db.commit()
    db.close()


@pytest.mark.parametrize("folder", ["notes#2", "q?x"])
def test_receipts_open_the_store_in_a_folder_named_with_uri_characters(tmp_path, folder):
    # A raw "file:" URI cuts the path at # or ?: it opened (or created) the wrong file.
    data_dir = tmp_path / folder
    data_dir.mkdir()
    receipt_store(data_dir, [{"path": "/brain/report.html", "sha256": "abc"}], str(REPO))
    before = sorted(path.name for path in tmp_path.iterdir())

    [receipt] = receipts(data_dir)

    assert (receipt["path"], receipt["runId"], receipt["taskTitle"]) == (
        "/brain/report.html",
        "run-1",
        "Audit search",
    )
    assert folder in before
    assert sorted(path.name for path in tmp_path.iterdir()) == before
    assert sorted(path.name for path in data_dir.iterdir()) == ["rem-home.sqlite3"]


def test_project_names_roots_and_report_folders():
    assert project_key("Agent Evolution Trading") == project_key("agent-evolution-trading")
    assert project_root(f"{REPO}/.worktrees/connected-second-brain") == REPO
    assert root_name(REPO) == "Raticode"
    assert root_name("/p/Raticode Mobile/raticode-mobile") == "Raticode Mobile"
    assert root_name(f"{REPO}/mobile/android") == "Raticode Mobile"
    assert root_name(f"{REPO}/.worktrees/move/mobile/android") == "Raticode Mobile"
    assert root_name(f"{REPO}/.worktrees/move/docs") == "Raticode"
    assert root_name("/p/agent-evolution-trading") == "agent-evolution-trading"
    assert folder_project("Reports/Raticode/x.html") == "Raticode"
    assert folder_project("reports/rem/Reports/Raticode/x.html") == "Raticode"
    assert folder_project("reports/rem/raticode/x.md") == "raticode"
    assert folder_project("Second Brain/Reports/Taskurotta/x.html") == "Taskurotta"
    assert folder_project("Reports/loose.html") == ""
    assert folder_project("Notes/x.md") == ""


def test_html_meta_names_project_and_keywords():
    value = extract(
        b'<html><head><meta name="project" content="Raticode">'
        b'<meta name="keywords" content="semantic search, topics"></head><body>x</body></html>',
        ".html",
    )
    assert value["project"] == "Raticode"
    assert value["tags"] == ["semantic search", "topics"]


def test_windows_group_short_passages_and_keep_block_ids():
    doc = {
        "title": "T",
        "blocks": [{"id": f"b{i}", "text": "word " * 40} for i in range(12)],
    }
    parts = windows(doc)
    assert len(parts) < 12
    assert [block for _, blocks, _ in parts for block in blocks] == [f"b{i}" for i in range(12)]
    assert all(text.startswith("T\n") for _, _, text in parts)


def test_projects_join_folders_aliases_roots_and_explain_each_assignment(library, tmp_path):
    brain, root = build_brain(library, tmp_path)
    before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
    library.put(
        "projects",
        {
            "id": "project-raticode",
            "brainId": brain["id"],
            "name": "Raticode",
            "aliases": ["Taskurotta"],
            "roots": [REPO],
        },
    )
    result = library.projects(brain["id"])
    by_name = {project["name"]: project for project in result["projects"]}
    assert "Taskurotta" not in by_name and "raticode" not in by_name
    raticode = by_name["Raticode"]
    assignments = result["assignments"]
    release = assignments[doc_at(library, "Reports/Taskurotta/release.html")["id"]]
    assert release["projectId"] == raticode["id"] and release["basis"] == "folder"
    meta = assignments[doc_at(library, "Notes/meta.html")["id"]]
    assert meta["projectId"] == raticode["id"] and meta["basis"] == "written"
    lab = assignments[doc_at(library, "Notes/vectors.md")["id"]]
    assert by_name["Agent Lab"]["id"] == lab["projectId"] and lab["basis"] == "written"
    assert doc_at(library, "Inbox/loose.md")["id"] in result["unassigned"]
    # The archived thread ran in a worktree of the Raticode repository.
    thread = next(t for t in result["conversations"] if t["threadId"] == "thread-1")
    assert thread["projectId"] == raticode["id"]
    assert raticode["counts"]["conversations"] == 1
    assert raticode["counts"]["reports"] >= 3
    after = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
    assert {k: v for k, v in after.items() if ".raticode" not in str(k)} == {
        k: v for k, v in before.items() if ".raticode" not in str(k)
    }


def test_backfill_creates_task_records_once_and_never_edits_files(library, tmp_path):
    brain, root = build_brain(library, tmp_path)
    target = root / "reports/rem/Reports/Raticode/search.html"
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    receipt_store(
        tmp_path / "app",
        [
            {"path": str(target), "sha256": digest, "epoch": 0},
            {"path": str(root / "reports/rem/gone.html"), "sha256": "0" * 64, "epoch": 0},
            {"path": str(root / "Reports/Raticode/x.html"), "sha256": "1", "superseded": True},
        ],
        REPO,
    )
    original = target.read_bytes()
    first = library.backfill_provenance(brain["id"], conversations=True)
    assert first["created"] == 1 and first["skipped"] == 1
    record = next(
        r for r in library.entities("reports") if r["artifactPath"].endswith("search.html")
    )
    provenance = record["provenance"]
    assert provenance["savedVia"] == "rem_task" and provenance["hashMatches"] is True
    assert provenance["taskTitle"] == "Audit search" and provenance["projectRoot"] == REPO
    assert record["external"] and record["provider"] == "Rem task"
    assert doc_at(library, record["artifactPath"])["origin"] == "agent"
    again = library.backfill_provenance(brain["id"], conversations=True)
    assert again["created"] == 0 and again["updated"] == 0
    assert target.read_bytes() == original
    projects = library.projects(brain["id"])
    assignment = projects["assignments"][doc_at(library, record["artifactPath"])["id"]]
    assert assignment["basis"] == "observed" and "Audit search" in assignment["detail"]


def test_backfill_links_thread_reports_from_the_conversation_archive(library, tmp_path):
    brain, root = build_brain(library, tmp_path)
    doc = doc_at(library, "Reports/Raticode/org-audit.html")
    library.put(
        "reports",
        library._artifact_record(brain, doc["path"], doc["title"], {}) | {"provenance": {}},
    )
    result = library.backfill_provenance(brain["id"], conversations=True)
    assert result["updated"] == 1
    record = next(r for r in library.entities("reports") if r["artifactPath"] == doc["path"])
    assert record["provenance"]["threadId"] == "thread-1"
    assert record["provenance"]["basis"] == "conversation"


def test_record_artifact_registers_live_task_reports(library, tmp_path):
    brain, root = build_brain(library, tmp_path)
    path = write(root, "reports/rem/Reports/Raticode/new.html", html("New finding", "Body"))
    record = library.record_artifact(
        path, {"savedVia": "rem_task", "taskTitle": "Find things", "projectRoot": REPO}
    )
    assert record and record["title"] == "New finding" and record["external"]
    assert library.record_artifact(path, {"savedVia": "rem_task"})["id"] == record["id"]
    assert library.record_artifact(tmp_path / "elsewhere.html", {}) is None


def test_combined_search_fuses_document_ranks(library, tmp_path, monkeypatch):
    root = tmp_path / "brain"
    write(root, "a.md", "# A\n\nalpha appears here.\n")
    write(root, "b.md", "# B\n\nsomething unrelated in words.\n")
    write(root, "c.md", "# C\n\nalpha and the meaning we want.\n")
    brain = library.open({"root": str(root)})
    wait_idle(library, timeout=GRAPH_TIMEOUT)
    current = library.brain(brain["id"])
    current["settings"]["semantic"] = True
    library.put_brain(current)

    def vector(text: str) -> list[float]:
        return [1.0, 0.0] if ("meaning" in text or "unrelated" in text) else [0.0, 1.0]

    monkeypatch.setattr(library, "_embed_many", lambda texts, *a: [vector(t) for t in texts])
    monkeypatch.setattr(library, "_embedding", lambda *a, **k: [1.0, 0.0])
    library.embed(brain["id"], threading.Event())
    with library.connect() as db:
        stored = db.execute("SELECT dim, length(data) FROM embeddings LIMIT 1").fetchone()
    assert tuple(stored) == (2, 8)
    titles = {doc["id"]: doc["title"] for doc in library.entities("documents")}
    hybrid = library.search({"brainId": brain["id"], "query": "alpha", "mode": "hybrid"})["hits"]
    assert titles[hybrid[0]["docId"]] == "C"
    assert hybrid[0]["fusedFrom"] == ["content", "meaning"]
    assert {titles[hit["docId"]] for hit in hybrid} == {"A", "B", "C"}
    semantic = library.search({"brainId": brain["id"], "query": "alpha", "mode": "semantic"})
    assert {titles[hit["docId"]] for hit in semantic["hits"]} == {"B", "C"}
    exact = library.search({"brainId": brain["id"], "query": "alpha", "mode": "exact"})
    assert {titles[hit["docId"]] for hit in exact["hits"]} == {"A", "C"}


def test_project_and_topic_records_are_validated(library, tmp_path):
    brain, _ = build_brain(library, tmp_path)
    saved = library.mutate(
        {
            "kind": "projects",
            "id": "project-1",
            "item": {
                "brainId": brain["id"],
                "name": "Raticode",
                "aliases": ["Taskurotta", "Raticode", " "],
                "roots": [REPO + "/"],
            },
        }
    )
    stored = library.entity("projects", "project-1")
    assert saved is not None and stored["aliases"] == ["Taskurotta"] and stored["roots"] == [REPO]
    with pytest.raises(ValueError, match="absolute"):
        library.mutate(
            {
                "kind": "projects",
                "id": "project-2",
                "item": {"brainId": brain["id"], "name": "X", "roots": ["relative"]},
            }
        )
    with pytest.raises(ValueError, match="Name the topic"):
        library.mutate({"kind": "topics", "id": "t", "item": {"brainId": brain["id"], "name": ""}})


def test_rem_thread_tools_record_reads_use_combined_search_and_save_history(
    library, tmp_path, monkeypatch
):
    from gofer.ui import second_brain

    brain, root = build_brain(library, tmp_path)
    current = library.brain(brain["id"])
    current["settings"].update(allowCloud=True, semantic=True)
    library.put_brain(current)
    plain = doc_at(library, "Notes/plain.md")
    searched: list[str] = []
    original = BrainLibrary.search

    def spy(self, params):
        searched.append(params.get("mode", "exact"))
        return original(self, {**params, "mode": "exact"})

    monkeypatch.setattr(BrainLibrary, "search", spy)
    embedded: list[str] = []

    class Model:
        """Stands in for the local embedding model, which tests never download."""

        def embed(self, texts):
            embedded.extend(texts)
            return (np.array([1.0, 0.0], dtype=np.float32) for _ in texts)

        query_embed = embed

    monkeypatch.setattr(BrainLibrary, "_local_model", lambda self: Model())

    def serve(call, definitions, rules, name):
        call("search", {"query": "cosine"})
        call("read_note", {"documentId": plain["id"]})
        call("save_note", {"path": "Reports/Raticode/thread.md", "content": "# Thread\n\nBody."})

    monkeypatch.setattr(second_brain, "serve_stdio", serve)
    second_brain.serve_registered_brains(
        tmp_path / "app",
        [brain["id"]],
        "md",
        "auto",
        {"threadId": "thread-7", "projectRoot": REPO, "provider": "codex", "model": "gpt"},
    )
    assert searched == ["hybrid"]
    assert embedded, "the combined search used no vectors"
    used = library.connections(plain["id"])["usedBy"]
    assert [(item["kind"], item["basis"], item["threadId"]) for item in used] == [
        ("thread", "observed", "thread-7")
    ]
    record = next(r for r in library.entities("reports") if r["artifactPath"].endswith("thread.md"))
    assert record["provenance"]["threadId"] == "thread-7"
    assert record["provenance"]["projectRoot"] == REPO and record["model"] == "gpt"


def test_task_report_hook_registers_records_without_failing_the_save(library, tmp_path):
    from types import SimpleNamespace

    from gofer.ui.rem_home_artifacts import record_artifact

    brain, root = build_brain(library, tmp_path)
    path = write(root, "reports/rem/Reports/Raticode/hook.html", html("Hook report", "Body"))
    run = {
        "id": "run-5",
        "task_id": "task-5",
        "thread_id": "thread-5",
        "recipe": {"title": "Check hooks", "project_dir": REPO},
        "config": {"provider": "claude_code", "model": "claude-opus-5-5"},
    }
    record_artifact(
        SimpleNamespace(brain_library=library, data_dir=tmp_path / "app"), run, path, "x"
    )
    record = next(r for r in library.entities("reports") if r["artifactPath"].endswith("hook.html"))
    assert record["provenance"]["taskTitle"] == "Check hooks" and record["title"] == "Hook report"

    class Broken:
        def record_artifact(self, *args):
            raise RuntimeError("database locked")

    # A failure to register is logged; the report itself stays saved.
    record_artifact(SimpleNamespace(brain_library=Broken(), data_dir=tmp_path), run, path, "x")


def cited_brain(library: BrainLibrary, tmp_path: Path, name: str = "brain") -> dict[str, Any]:
    """A brain readable by Rem, with one note whose passages share a sentence."""
    root = tmp_path / name
    write(
        root,
        "Notes/findings.md",
        "# Findings\n\n## Search\n\nVector search ranks by cosine. Shared closing line.\n\n"
        "## Signing\n\nRelease builds are notarized. Shared closing line.\n",
    )
    brain = library.open({"root": str(root)})
    wait_idle(library, timeout=GRAPH_TIMEOUT)
    current = library.brain(brain["id"])
    current["settings"].update(allowCloud=True)
    library.put_brain(current)
    return library.brain(brain["id"])


def note_doc(library: BrainLibrary, brain: dict[str, Any]) -> dict[str, Any]:
    return next(
        doc
        for doc in library.entities("documents", brain["id"])
        if doc["path"] == "Notes/findings.md"
    )


def block_with(doc: dict[str, Any], text: str) -> str:
    return str(next(block["id"] for block in doc["blocks"] if text in block["text"]))


def test_evidence_without_a_passage_uses_the_one_that_contains_the_quote(library, tmp_path):
    brain = cited_brain(library, tmp_path)
    doc = note_doc(library, brain)
    entry = {"docId": doc["id"], "quote": "ranks by cosine"}
    library.validate_evidence(entry)
    assert entry["blockId"] == block_with(doc, "ranks by cosine")
    assert entry["version"] == doc["version"] and entry["snapshot"]
    # Several passages contain it: the error names each candidate.
    search, signing = block_with(doc, "cosine"), block_with(doc, "notarized")
    with pytest.raises(ValueError, match="appears in 2 passages") as several:
        library.validate_evidence({"docId": doc["id"], "quote": "Shared closing line."})
    assert search in str(several.value) and signing in str(several.value)
    # Giving the passage settles it.
    chosen = {"docId": doc["id"], "blockId": signing, "quote": "Shared closing line."}
    library.validate_evidence(chosen)
    assert chosen["version"] == doc["version"]
    # No passage contains it: the closest passages are named instead.
    with pytest.raises(ValueError, match="contains the quote exactly") as none:
        library.validate_evidence({"docId": doc["id"], "quote": "builds are signed"})
    assert f"Closest passages: {signing}" in str(none.value)
    with pytest.raises(ValueError, match="version is unavailable"):
        library.validate_evidence({"docId": doc["id"], "version": "old", "quote": "cosine"})


def test_task_report_in_a_brain_keeps_checked_citations_and_its_title(library, tmp_path):
    from types import SimpleNamespace

    from gofer.ui.rem_home_artifacts import record_artifact

    brain = cited_brain(library, tmp_path)
    other = cited_brain(library, tmp_path, "unselected")
    doc, foreign = note_doc(library, brain), note_doc(library, other)
    path = write(
        Path(brain["root"]), "reports/rem/Reports/Raticode/cited.html", html("Guess", "Body")
    )
    run = {
        "id": "run-9",
        "task_id": "task-9",
        "recipe": {"title": "Research search", "project_dir": REPO},
        "config": {
            "provider": "claude_code",
            "model": "claude-opus-5-5",
            "brain": {"enabled": True, "root": brain["root"], "brainIds": [brain["id"]]},
        },
    }
    reply = record_artifact(
        SimpleNamespace(brain_library=library, data_dir=tmp_path / "app"),
        run,
        path,
        "x",
        {
            "title": "How search ranks",
            "question": "How does search rank results?",
            "evidence": [
                {"docId": doc["id"], "quote": "ranks by cosine"},
                {"docId": doc["id"], "quote": "Shared closing line."},
                {"docId": foreign["id"], "quote": "ranks by cosine"},
                {"docId": doc["id"], "quote": "notarized", "extra": "x"},
                {
                    "docId": doc["id"],
                    "blockId": block_with(doc, "notarized"),
                    "version": doc["version"],
                    "quote": "Release builds are notarized.",
                },
            ],
        },
    )
    marks = reply["evidence"]
    assert [mark["status"] for mark in marks] == [
        "cited",
        "rejected",
        "rejected",
        "rejected",
        "cited",
    ]
    assert marks[0]["found"] == ["blockId", "version"] and "found" not in marks[4]
    assert "appears in 2 passages" in marks[1]["error"]
    # A brain the task can't read is refused without naming its passages.
    assert "brains you can read" in marks[2]["error"]
    assert block_with(foreign, "cosine") not in marks[2]["error"]
    assert "Unknown evidence field: extra" in marks[3]["error"]
    assert "Saved with 2 of 5 citations" in reply["note"]

    record = next(
        r for r in library.entities("reports") if r["artifactPath"].endswith("cited.html")
    )
    assert record["title"] == "How search ranks"
    assert record["question"] == "How does search rank results?"
    # Numbers follow the entries as given, so the report's [5] still points at entry 5.
    assert [(c["n"], c["blockId"], c["state"]) for c in record["citations"]] == [
        (1, block_with(doc, "cosine"), "unreviewed"),
        (5, block_with(doc, "notarized"), "unreviewed"),
    ]
    assert record["sourceVersions"] == [{"docId": doc["id"], "version": doc["version"]}]
    # The cited note shows the report in Connections and in Library health.
    used = library.connections(doc["id"])["usedBy"]
    assert {"kind": "report", "basis": "cited", "count": 2}.items() <= used[0].items()
    assert used[0]["title"] == "How search ranks"
    shown = next(d for d in library.snapshot()["documents"] if d["id"] == doc["id"])
    assert shown["citationReview"] is True

    # A Library refresh that registered the receipt first still gets the citations.
    late = write(Path(brain["root"]), "reports/rem/late.html", html("Late", "Body"))
    receipt = library._artifact_record(
        brain, "reports/rem/late.html", "Late", {"savedVia": "rem_task", "source": "receipt"}
    )
    library.put("reports", receipt)
    record_artifact(
        SimpleNamespace(brain_library=library, data_dir=tmp_path / "app"),
        run,
        late,
        "x",
        {"evidence": [{"docId": doc["id"], "quote": "ranks by cosine"}]},
    )
    assert len(library.entity("reports", receipt["id"])["citations"]) == 1


def test_thread_save_note_finds_passages_and_marks_bad_entries(library, tmp_path, monkeypatch):
    from gofer.ui import second_brain
    from gofer.ui.report_outputs import CITATION_RULES

    brain = cited_brain(library, tmp_path)
    doc = note_doc(library, brain)
    seen: dict[str, Any] = {}

    def serve(call, definitions, rules, name):
        save_note = next(item for item in definitions if item["name"] == "save_note")
        seen["description"] = save_note["description"]
        seen["required"] = save_note["inputSchema"]["properties"]["evidence"]["items"]["required"]
        seen["rules"] = call("rules", {})
        seen["saved"] = call(
            "save_note",
            {
                "path": "Reports/cited.md",
                "content": "# Cited\n\nSearch ranks by cosine [1].",
                "title": "Cited thread note",
                "evidence": [
                    {"docId": doc["id"], "quote": "ranks by cosine"},
                    {"docId": doc["id"], "quote": "never written down"},
                ],
            },
        )

    monkeypatch.setattr(second_brain, "serve_stdio", serve)
    second_brain.serve_registered_brains(tmp_path / "app", [brain["id"]], "md", "auto")
    # The citation rules are in the turn prompt and the rules tool, not the description.
    assert CITATION_RULES in seen["rules"] and CITATION_RULES not in seen["description"]
    assert "evidence, title and question" in seen["description"]
    assert "rem_artifacts.save_report take the same evidence" in seen["rules"]
    assert seen["required"] == ["docId", "quote"]
    saved = seen["saved"]
    assert Path(saved["path"]).is_file()
    assert [mark["status"] for mark in saved["evidence"]] == ["cited", "rejected"]
    assert "Saved with 1 of 2 citations" in saved["note"]
    record = next(r for r in library.entities("reports") if r["artifactPath"] == "Reports/cited.md")
    assert record["title"] == "Cited thread note"
    assert [(c["n"], c["blockId"]) for c in record["citations"]] == [(1, block_with(doc, "cosine"))]


def test_linked_worktrees_resolve_to_their_repository(tmp_path):
    repo = tmp_path / "Raticode"
    worktree = tmp_path / "browser-update"
    (repo / ".git/worktrees/browser-update").mkdir(parents=True)
    worktree.mkdir()
    (worktree / ".git").write_text(f"gitdir: {repo}/.git/worktrees/browser-update\n")
    assert project_root(str(worktree)) == str(repo)
    assert project_root(str(tmp_path / "plain")) == str(tmp_path / "plain")


def test_brains_with_meaning_on_but_no_vectors_reembed_once(library, tmp_path):
    brain = topic_brain(library, tmp_path)
    current = library.brain(brain["id"])
    assert library._needs_embedding(current) is False  # related meaning is off
    library._embedding_checked.clear()
    current["settings"]["semantic"] = True
    library.put_brain(current)
    assert library._needs_embedding(library.brain(brain["id"])) is True
    assert library._needs_embedding(library.brain(brain["id"])) is False
