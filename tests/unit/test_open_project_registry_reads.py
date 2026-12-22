"""Opening a project reads the workflow registry once for all of its compiles."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest

from gofer.rattish import workspaces
from gofer.rattish.workspaces import list_registered_workflows
from gofer.ui.api import open_project_payload

CHILD = """Rattish: 1
Workflow:
  name: Child
  interface-version: 1
  inputs:
    message:
      schema: {"type": "string"}
      required: true
  outputs:
    result:
      from: node.run.output.stdout
      schema: {"type": "string"}
Node run:
  type: bash-command
  command: printf child
"""


def _parent(name: str, reference: str) -> str:
    return f"""Rattish: 1
Workflow:
  name: {name}
Node child:
  type: workflow
  {reference}
  with:
    message: "hello"
"""


def _plain(name: str) -> str:
    return f"Rattish: 1\nWorkflow:\n  name: {name}\n"


def _write(path: Path, source: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return path


def _count_registry_reads(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    reads: list[Path] = []
    read = workspaces._read_registry

    def counting(registry_dir: Path) -> dict[str, Any]:
        reads.append(registry_dir)
        return read(registry_dir)

    monkeypatch.setattr(workspaces, "_read_registry", counting)
    return reads


def test_open_project_reads_the_registry_at_most_twice_for_five_workflows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "project"
    raticode = project / ".raticode"
    _write(raticode / "child" / "workflow.rattish", CHILD)
    # Referenced subflows, by registered ID and by project path, reuse the same listing.
    _write(raticode / "by-id" / "workflow.rattish", _parent("By ID", "workflow-id: child"))
    _write(
        raticode / "by-path" / "workflow.rattish",
        _parent("By path", "workflow-path: .raticode/child/workflow.rattish"),
    )
    _write(raticode / "plain" / "workflow.rattish", _plain("Plain"))
    _write(project / "tools" / "workflow.rattish", _plain("Tools"))
    registry = tmp_path / "data"
    reads = _count_registry_reads(monkeypatch)

    payload = open_project_payload(project, registry_dir=registry)

    assert len(reads) <= 2, f"read the registry {len(reads)} times"
    workflows = {item["id"]: item for item in payload["workflows"]}
    assert len(workflows) == 5
    assert {item["status"] for item in workflows.values()} == {"Ready"}
    assert workflows["by-id"]["nodeCount"] == 1
    # Managed workflows still keep their builds in their own folder, found through the
    # shared listing; the workflow outside .raticode keeps them in the app's data folder.
    for name in ("child", "by-id", "by-path", "plain"):
        assert list((raticode / name / "compiled").glob("*.json")), name
    assert not (project / "tools" / "compiled").exists()
    assert list((registry / "radish" / "artifacts").glob("*.json"))

    # Opening again serves the cached builds with the same single listing.
    reads.clear()
    again = open_project_payload(project, registry_dir=registry)
    assert len(reads) <= 2, f"read the registry {len(reads)} times"
    assert [item["status"] for item in again["workflows"]] == ["Ready"] * 5


@pytest.mark.parametrize("folder", [".raticode/escape", "tools"])
def test_workflow_whose_folder_becomes_a_link_out_of_the_project_is_refused(
    tmp_path: Path, folder: str
) -> None:
    from gofer.rattish.workspaces import RegistrySnapshot

    project = tmp_path / "project"
    escape_source = CHILD.replace("name: Child", "name: Escape")
    _write(project / folder / "workflow.rattish", escape_source)
    _write(
        project / ".raticode" / "parent" / "workflow.rattish",
        _parent("Parent", "workflow-id: placeholder"),
    )
    registry = tmp_path / "data"
    first = open_project_payload(project, registry_dir=registry)
    escape = next(item for item in first["workflows"] if item["name"] == "Escape")
    parent_source = project / ".raticode" / "parent" / "workflow.rattish"
    parent_source.write_text(_parent("Parent", f"workflow-id: {escape['id']}"), encoding="utf-8")
    before = open_project_payload(project, registry_dir=registry)
    assert {item["name"]: item["status"] for item in before["workflows"]} == {
        "Escape": "Ready",
        "Parent": "Ready",
    }

    # After registration, the folder is swapped for a link to a folder outside the project.
    outside = tmp_path / "outside"
    _write(outside / "workflow.rattish", escape_source)
    shutil.rmtree(project / folder)
    (project / folder).symlink_to(outside, target_is_directory=True)

    for _ in range(2):
        payload = open_project_payload(project, registry_dir=registry)
        ids = {item["id"] for item in payload["workflows"]}
        assert escape["id"] not in ids
        parent = next(item for item in payload["workflows"] if item["name"] == "Parent")
        # The parent can't reach it by ID either: the shared listing refused it.
        assert parent["status"] == "Error"
        assert escape["id"] in parent["validationError"]
        assert escape["id"] not in {
            w.workflow_id for w in RegistrySnapshot.read(registry).workflows
        }
        assert escape["id"] not in {
            w.workflow_id for w in list_registered_workflows(registry_dir=registry)
        }
    assert not list(outside.glob("compiled/*.json"))


def test_registry_snapshot_matches_a_fresh_listing(tmp_path: Path) -> None:
    from gofer.rattish.workspaces import RegistrySnapshot

    project = tmp_path / "project"
    _write(project / ".raticode" / "first" / "workflow.rattish", _plain("First"))
    _write(project / "tools" / "workflow.rattish", _plain("Tools"))
    registry = tmp_path / "data"
    open_project_payload(project, registry_dir=registry)

    snapshot = RegistrySnapshot.read(registry)

    assert snapshot.workflows == list_registered_workflows(registry_dir=registry)
    assert set(snapshot.by_entrypoint) == {
        (project / ".raticode" / "first" / "workflow.rattish").resolve(),
        (project / "tools" / "workflow.rattish").resolve(),
    }
    for path, workflow in snapshot.by_entrypoint.items():
        assert workflow.entrypoint.resolve() == path
    assert snapshot.find("FIRST").workflow_id == "first"
    with pytest.raises(workspaces.RattishWorkspaceError):
        snapshot.find("missing")


def _five_workflow_project(tmp_path: Path) -> tuple[Path, Path]:
    project = tmp_path / "project"
    raticode = project / ".raticode"
    _write(raticode / "child" / "workflow.rattish", CHILD)
    _write(raticode / "by-id" / "workflow.rattish", _parent("By ID", "workflow-id: child"))
    for name in ("first", "second"):
        _write(raticode / name / "workflow.rattish", _plain(name.title()))
    _write(project / "tools" / "workflow.rattish", _plain("Tools"))
    registry = tmp_path / "data"
    open_project_payload(project, registry_dir=registry)
    return project, registry


def test_workflow_listing_reads_the_registry_once_for_every_workflow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rem's chat lists workflows on every reply; each compile used to reread the registry."""
    from gofer.ui.api import list_workflow_payloads

    _, registry = _five_workflow_project(tmp_path)
    reads = _count_registry_reads(monkeypatch)

    payload = list_workflow_payloads(registry)

    assert len(reads) == 1, f"read the registry {len(reads)} times"
    assert {item["name"]: item["status"] for item in payload["workflows"]} == {
        "Child": "Ready",
        "By ID": "Ready",
        "First": "Ready",
        "Second": "Ready",
        "Tools": "Ready",
    }


def test_workflow_listing_checks_installed_assets_once_per_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gofer.rattish import artifacts
    from gofer.ui.api import list_workflow_payloads

    project, registry = _five_workflow_project(tmp_path)
    checks: list[Path] = []
    identify = artifacts._asset_identity

    def counted(paths: list[Path]) -> artifacts.AssetIdentity:
        checks.extend(paths)
        return identify(paths)

    monkeypatch.setattr(artifacts, "_asset_identity", counted)

    def check_listing(payload: dict[str, Any]) -> None:
        assert len(payload["workflows"]) == 5
        for asset in ("ir.schema.json", "bash-command.json", "claude-code.json"):
            assert sum(path.name == asset for path in checks) == 1
        checks.clear()

    check_listing(open_project_payload(project, registry_dir=registry))
    check_listing(list_workflow_payloads(registry))


def test_finding_a_runs_workflow_reads_the_registry_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gofer.ui.api import _rattish_run_directory, rattish_run_workflow_id

    project, registry = _five_workflow_project(tmp_path)
    workflows = list_registered_workflows(registry_dir=registry)
    last = workflows[-1]
    run_id = "20261214T000000000000Z-000000000001"
    folder = _rattish_run_directory(registry, last.workflow_id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{run_id}.json").write_text("{}", encoding="utf-8")
    reads = _count_registry_reads(monkeypatch)

    assert rattish_run_workflow_id(run_id, registry) == last.workflow_id
    assert len(reads) == 1, f"read the registry {len(reads)} times for {len(workflows)}"


def test_rems_workflow_listing_is_reused_until_what_it_read_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gofer.ui import api

    project, registry = _five_workflow_project(tmp_path)
    first = api.reused_workflow_payloads(registry)
    reads = _count_registry_reads(monkeypatch)

    # Nothing changed: the same listing, without reading the registry or compiling.
    assert api.reused_workflow_payloads(registry) is first
    assert reads == []

    # An edited source is listed as it now reads.
    _write(project / ".raticode" / "first" / "workflow.rattish", _plain("Renamed first"))
    edited = api.reused_workflow_payloads(registry)
    assert "Renamed first" in {item["name"] for item in edited["workflows"]}
    assert edited == api.list_workflow_payloads(registry)

    # A new registration rewrites the registry file, so it shows at once too.
    other = tmp_path / "other"
    _write(other / ".raticode" / "new" / "workflow.rattish", _plain("Brand new"))
    open_project_payload(other, registry_dir=registry)
    assert "Brand new" in {
        item["name"] for item in api.reused_workflow_payloads(registry)["workflows"]
    }

    # And never older than REUSED_LISTING_SECONDS, whatever the stamps say.
    reused = api.reused_workflow_payloads(registry)
    assert api.reused_workflow_payloads(registry) is reused
    monkeypatch.setattr(api, "REUSED_LISTING_SECONDS", 0.0)
    assert api.reused_workflow_payloads(registry) is not reused
