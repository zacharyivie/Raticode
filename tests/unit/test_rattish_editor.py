from __future__ import annotations

import json
from pathlib import Path

import pytest

from gofer.rattish.editor import (
    RattishEditorError,
    RattishEditorService,
    RattishRevisionConflict,
)
from gofer.rattish.workspaces import create_registered_workflow, find_registered_workflow


def registered_editor(tmp_path: Path) -> tuple[RattishEditorService, Path, Path]:
    data_dir = tmp_path / "data"
    project = tmp_path / "project"
    project.mkdir()
    workflow = create_registered_workflow(project, "Editor Test", registry_dir=data_dir)
    return RattishEditorService(), data_dir, workflow.entrypoint


def valid_source(name: str = "Editor Test") -> str:
    return f"""Rattish: 1
Workflow:
  name: {json.dumps(name)}
Node prepare:
  type: bash-command
  command: echo ready
  to: finish
Node finish:
  type: bash-command
  command: echo done
  needs: prepare
"""


def test_open_document_returns_revisions_metadata_and_empty_preflight(
    tmp_path: Path,
) -> None:
    service, data_dir, _ = registered_editor(tmp_path)

    document = service.open_document("editor-test", data_dir=data_dir)

    assert document["dirty"] is False
    assert document["sourceRevision"] == document["savedRevision"]
    assert document["metadata"]["metadataVersion"] == 1
    assert document["compilation"]["state"] == "valid"
    assert document["preflight"]["ready"] is False
    assert document["runnable"] is False


def test_recovering_analysis_keeps_valid_and_invalid_nodes(tmp_path: Path) -> None:
    service, data_dir, _ = registered_editor(tmp_path)
    source = """Rattish: 1
Workflow:
  name: Recovery
Node broken:
  type: bash-command
  command
Node valid:
  type: bash-command
  command: echo valid
"""

    document = service.analyze_document("editor-test", source, data_dir=data_dir)

    assert document["dirty"] is True
    assert document["compilation"]["state"] == "invalid"
    assert document["runnable"] is False
    assert {node["id"]: node["status"] for node in document["graph"]["nodes"]} == {
        "valid": "valid",
        "broken": "invalid",
    }
    valid = next(node for node in document["graph"]["nodes"] if node["id"] == "valid")
    assert valid["contractAvailable"] is True
    assert document["invalidRegions"][0]["source"].startswith("Node broken:")


def test_semantic_errors_return_graph_without_partial_ir(tmp_path: Path) -> None:
    service, data_dir, _ = registered_editor(tmp_path)
    source = """Rattish: 1
Workflow:
  name: Unresolved route
Node start:
  type: bash-command
  command: echo start
  to: missing
"""

    document = service.analyze_document("editor-test", source, data_dir=data_dir)

    assert document["compilation"]["state"] == "invalid"
    assert document["graph"]["edges"][0]["status"] == "unresolved"
    assert "RATTISH_UNRESOLVED_NODE" in {
        diagnostic["code"] for diagnostic in document["diagnostics"]
    }
    assert document["graph"]["nodes"][0]["configuration"] is None


def test_analysis_retains_last_valid_fingerprint(tmp_path: Path) -> None:
    service, data_dir, _ = registered_editor(tmp_path)
    valid = service.analyze_document("editor-test", valid_source(), data_dir=data_dir)

    invalid = service.analyze_document(
        "editor-test",
        valid_source().replace("command: echo done", "command"),
        data_dir=data_dir,
    )

    assert valid["compilation"]["fingerprint"]
    assert invalid["compilation"]["fingerprint"] is None
    assert invalid["compilation"]["lastValidFingerprint"] == valid["compilation"]["fingerprint"]


def test_save_allows_invalid_source_and_rejects_stale_revision(tmp_path: Path) -> None:
    service, data_dir, entrypoint = registered_editor(tmp_path)
    opened = service.open_document("editor-test", data_dir=data_dir)
    invalid_source = opened["source"] + "Node broken:\n  type\n"

    saved = service.save_document(
        "editor-test",
        invalid_source,
        opened["sourceRevision"],
        data_dir=data_dir,
    )

    assert entrypoint.read_text(encoding="utf-8") == invalid_source
    assert saved["compilation"]["state"] == "invalid"
    assert saved["dirty"] is False
    with pytest.raises(RattishRevisionConflict) as caught:
        service.save_document(
            "editor-test",
            valid_source(),
            opened["sourceRevision"],
            data_dir=data_dir,
        )
    assert caught.value.resource == "source"


def test_valid_save_updates_registry_name_without_changing_id(tmp_path: Path) -> None:
    service, data_dir, _ = registered_editor(tmp_path)
    opened = service.open_document("editor-test", data_dir=data_dir)

    saved = service.save_document(
        "editor-test",
        valid_source("Renamed Display"),
        opened["sourceRevision"],
        data_dir=data_dir,
    )
    registered = find_registered_workflow("editor-test", registry_dir=data_dir)

    assert saved["workflow"]["name"] == "Renamed Display"
    assert registered.workflow_id == "editor-test"
    assert registered.name == "Renamed Display"


def test_metadata_save_validates_schema_and_revision(tmp_path: Path) -> None:
    service, data_dir, _ = registered_editor(tmp_path)
    opened = service.open_document("editor-test", data_dir=data_dir)
    metadata = opened["metadata"]
    metadata["canvas"]["nodes"]["prepare"] = {"x": 40, "y": 80}

    saved = service.save_metadata(
        "editor-test",
        metadata,
        opened["metadataRevision"],
        data_dir=data_dir,
    )

    assert saved["metadata"]["canvas"]["nodes"]["prepare"] == {"x": 40, "y": 80}
    with pytest.raises(RattishRevisionConflict):
        service.save_metadata(
            "editor-test",
            metadata,
            opened["metadataRevision"],
            data_dir=data_dir,
        )
    invalid = json.loads(json.dumps(saved["metadata"]))
    invalid["canvas"]["zoom"] = 0
    with pytest.raises(RattishEditorError, match="invalid workflow metadata"):
        service.save_metadata(
            "editor-test",
            invalid,
            saved["metadataRevision"],
            data_dir=data_dir,
        )


def saved_editor(tmp_path: Path, source: str) -> tuple[RattishEditorService, Path, str]:
    """An editor whose workflow file holds source, with that source's revision."""
    service, data_dir, _ = registered_editor(tmp_path)
    opened = service.open_document("editor-test", data_dir=data_dir)
    saved = service.save_document(
        "editor-test", source, opened["sourceRevision"], data_dir=data_dir
    )
    return service, data_dir, saved["sourceRevision"]


def test_duplicate_node_appends_a_renamed_copy_at_byte_offsets(tmp_path: Path) -> None:
    # Non-ASCII text before the end makes byte offsets differ from character offsets.
    source = valid_source().replace("echo ready", 'echo "café ☕"')
    service, data_dir, revision = saved_editor(tmp_path, source)

    result = service.mutate_document(
        "editor-test",
        [{"kind": "duplicate_node", "node": "prepare", "name": "prepare-copy"}],
        revision,
        data_dir=data_dir,
    )

    copy = 'Node prepare-copy:\n  type: bash-command\n  command: echo "café ☕"\n  to: finish\n'
    end = len(source.encode("utf-8"))
    assert end == len(source) + 3
    assert result["source"] == source + "\n" + copy
    assert result["sourceEdits"] == [{"startOffset": end, "endOffset": end, "text": "\n" + copy}]
    assert result["compilation"]["state"] == "valid"


def test_duplicate_node_without_a_final_line_ending_adds_a_blank_line(
    tmp_path: Path,
) -> None:
    source = valid_source().rstrip("\n")
    service, data_dir, revision = saved_editor(tmp_path, source)

    result = service.mutate_document(
        "editor-test",
        [{"kind": "duplicate_node", "node": "Prepare", "name": "Prepare-Again"}],
        revision,
        data_dir=data_dir,
    )

    copy = "Node Prepare-Again:\n  type: bash-command\n  command: echo ready\n  to: finish\n"
    end = len(source.encode("utf-8"))
    assert result["source"] == source + "\n\n" + copy
    assert result["sourceEdits"] == [{"startOffset": end, "endOffset": end, "text": "\n\n" + copy}]


@pytest.mark.parametrize("taken", ["finish", "PREPARE"])
def test_duplicate_node_refuses_a_taken_name(tmp_path: Path, taken: str) -> None:
    service, data_dir, revision = saved_editor(tmp_path, valid_source())

    with pytest.raises(RattishEditorError, match=f"Node '{taken}' already exists"):
        service.mutate_document(
            "editor-test",
            [{"kind": "duplicate_node", "node": "prepare", "name": taken}],
            revision,
            data_dir=data_dir,
        )

    assert service.open_document("editor-test", data_dir=data_dir)["source"] == valid_source()


def test_duplicate_node_refuses_a_non_ascii_name(tmp_path: Path) -> None:
    service, data_dir, revision = saved_editor(tmp_path, valid_source())

    with pytest.raises(RattishEditorError, match="Node name must be a Rattish identifier"):
        service.mutate_document(
            "editor-test",
            [{"kind": "duplicate_node", "node": "prepare", "name": "préparer"}],
            revision,
            data_dir=data_dir,
        )

    assert service.open_document("editor-test", data_dir=data_dir)["source"] == valid_source()


def test_remove_field_deletes_the_whole_line(tmp_path: Path) -> None:
    source = valid_source().replace(
        "  command: echo done\n", '  command: echo "fini ✓"\n  shell: bash\n'
    )
    service, data_dir, revision = saved_editor(tmp_path, source)

    result = service.mutate_document(
        "editor-test",
        [{"kind": "remove_field", "target": {"node": "Finish"}, "field": "SHELL"}],
        revision,
        data_dir=data_dir,
    )

    line = "  shell: bash\n"
    start = source.encode("utf-8").index(line.encode("utf-8"))
    assert result["source"] == source.replace(line, "")
    assert result["sourceEdits"] == [
        {"startOffset": start, "endOffset": start + len(line), "text": ""}
    ]


def test_remove_field_on_a_missing_field_changes_nothing(tmp_path: Path) -> None:
    service, data_dir, revision = saved_editor(tmp_path, valid_source())

    for target in ({"node": "finish"}, "workflow"):
        result = service.mutate_document(
            "editor-test",
            [{"kind": "remove_field", "target": target, "field": "shell"}],
            revision,
            data_dir=data_dir,
        )

        assert result["source"] == valid_source()
        assert result["sourceRevision"] == revision
        assert result["sourceEdits"] == []
