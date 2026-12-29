from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from gofer.rattish.workspaces import (
    DEFAULT_RATICODE_IGNORE,
    RattishWorkspaceError,
    RegisteredWorkflow,
    create_registered_workflow,
    discover_project_workflows,
    find_registered_workflow,
    list_registered_workflows,
)


def test_create_registered_workflow_uses_project_raticode_layout(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    registry = tmp_path / "app-data"

    workflow = create_registered_workflow(project, "Review PR", registry_dir=registry)

    expected_root = project / ".raticode" / "review-pr"
    assert workflow.workflow_id == "review-pr"
    assert workflow.project_root == project
    assert workflow.workflow_root == expected_root
    assert workflow.entrypoint == expected_root / "workflow.rattish"
    assert workflow.entrypoint.read_text(encoding="utf-8") == (
        'Rattish: 1\n\nWorkflow:\n  name: "Review PR"\n'
    )
    assert (expected_root / "workflow.metadata.json").read_text(encoding="utf-8").endswith("\n")
    assert (expected_root / ".raticodeignore").read_text(
        encoding="utf-8"
    ) == DEFAULT_RATICODE_IGNORE
    artifacts = list((expected_root / "compiled").glob("*.json"))
    assert len(artifacts) == 1
    assert not (registry / "radish" / "artifacts").exists()
    artifact = json.loads(artifacts[0].read_text(encoding="utf-8"))
    assert artifact["ir"]["workflow"]["id"] == "review-pr"
    assert find_registered_workflow("REVIEW-PR", registry_dir=registry) == workflow


def test_workflow_ids_are_allocated_globally_and_projects_remain_groupable(tmp_path: Path) -> None:
    first_project = tmp_path / "first-project"
    second_project = tmp_path / "second-project"
    first_project.mkdir()
    second_project.mkdir()
    registry = tmp_path / "app-data"

    first = create_registered_workflow(first_project, "Build", registry_dir=registry)
    second = create_registered_workflow(second_project, "Build", registry_dir=registry)
    third = create_registered_workflow(first_project, "Build", registry_dir=registry)

    assert [first.workflow_id, second.workflow_id, third.workflow_id] == [
        "build",
        "build-2",
        "build-3",
    ]
    registered = list_registered_workflows(registry_dir=registry)
    assert {item.project_root for item in registered} == {first_project, second_project}
    registry_document = json.loads(
        (registry / "radish" / "workspace-registry.json").read_text(encoding="utf-8")
    )
    assert [item["id"] for item in registry_document["workflows"]] == [
        "build",
        "build-3",
        "build-2",
    ]


def test_create_registered_workflow_does_not_modify_an_existing_directory(
    tmp_path: Path,
) -> None:
    project = tmp_path / "project"
    existing = project / ".raticode" / "build"
    existing.mkdir(parents=True)
    marker = existing / "keep.txt"
    marker.write_text("keep", encoding="utf-8")

    workflow = create_registered_workflow(project, "Build", registry_dir=tmp_path / "app-data")

    assert workflow.workflow_id == "build-2"
    assert marker.read_text(encoding="utf-8") == "keep"


def test_create_registered_workflow_requires_an_existing_project_folder(tmp_path: Path) -> None:
    with pytest.raises(RattishWorkspaceError, match="does not exist"):
        create_registered_workflow(
            tmp_path / "missing",
            "Build",
            registry_dir=tmp_path / "app-data",
        )


def test_discover_registered_workflows_only_in_managed_workspaces(
    tmp_path: Path,
) -> None:
    project = tmp_path / "project"
    raticode_workflow = project / ".raticode" / "review"
    custom_workflow = project / "automations" / "daily"
    ignored_workflow = project / "node_modules" / "dependency"
    for directory in (raticode_workflow, custom_workflow, ignored_workflow):
        directory.mkdir(parents=True)
    source = 'Rattish: 1\n\nWorkflow:\n  name: "Existing"\n'
    (raticode_workflow / "workflow.rattish").write_text(source, encoding="utf-8")
    (raticode_workflow / "helper.rattish").write_text(source, encoding="utf-8")
    (custom_workflow / "daily.rattish").write_text(source, encoding="utf-8")
    (ignored_workflow / "ignored.rattish").write_text(source, encoding="utf-8")
    registry = tmp_path / "app-data"

    first = discover_project_workflows(project, registry_dir=registry).workflows
    second = discover_project_workflows(project, registry_dir=registry).workflows

    assert [(workflow.workflow_id, workflow.entrypoint) for workflow in first] == [
        ("review", raticode_workflow / "workflow.rattish"),
    ]
    assert second == first
    assert list_registered_workflows(registry_dir=registry) == tuple(
        sorted(first, key=lambda workflow: (str(workflow.project_root), workflow.workflow_id))
    )
    assert (raticode_workflow / "workflow.rattish").read_text(encoding="utf-8") == source


def test_discovery_keeps_previous_project_file_registrations(
    tmp_path: Path,
) -> None:
    project = tmp_path / "project"
    workflow_root = project / ".raticode" / "kept"
    stray_root = project / "fixtures" / "mistaken-workflow"
    other_project = tmp_path / "other-project"
    other_root = other_project / ".raticode" / "existing-workflow"
    for directory in (workflow_root, stray_root, other_root):
        directory.mkdir(parents=True)
    source = 'Rattish: 1\n\nWorkflow:\n  name: "Existing"\n'
    (workflow_root / "workflow.rattish").write_text(source, encoding="utf-8")
    (stray_root / "workflow.rattish").write_text(source, encoding="utf-8")
    (other_root / "workflow.rattish").write_text(source, encoding="utf-8")
    registry = tmp_path / "app-data"
    registry_path = registry / "radish" / "workspace-registry.json"
    registry_path.parent.mkdir(parents=True)
    registry_path.write_text(
        json.dumps(
            {
                "registry_version": 1,
                "workflows": [
                    {
                        "id": "stray",
                        "name": "Stray",
                        "project_root": str(project),
                        "workflow_root": str(stray_root),
                        "entrypoint": str(stray_root / "workflow.rattish"),
                        "created_at": "2026-09-01T00:00:00+00:00",
                    },
                    {
                        "id": "other",
                        "name": "Other",
                        "project_root": str(other_project),
                        "workflow_root": str(other_root),
                        "entrypoint": str(other_root / "workflow.rattish"),
                        "created_at": "2026-09-01T00:00:00+00:00",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    discovered = discover_project_workflows(project, registry_dir=registry).workflows

    # A workflow.rattish outside .raticode is a project workflow now, and an earlier
    # registration of it keeps its ID.
    assert [(workflow.workflow_id, workflow.workflow_root) for workflow in discovered] == [
        ("kept", workflow_root),
        ("stray", stray_root),
    ]
    assert [
        (workflow.workflow_id, workflow.workflow_root)
        for workflow in list_registered_workflows(registry_dir=registry)
    ] == [("other", other_root), ("kept", workflow_root), ("stray", stray_root)]
    persisted = json.loads(registry_path.read_text(encoding="utf-8"))
    assert [item["id"] for item in persisted["workflows"]] == ["other", "kept", "stray"]
    assert (stray_root / "workflow.rattish").read_text(encoding="utf-8") == source


@pytest.mark.parametrize("action", ["create", "install", "discover"])
def test_workspace_operations_reject_linked_workspace_roots(tmp_path: Path, action: str) -> None:
    from gofer.rattish.workspaces import install_registered_workflow

    project = tmp_path / "project"
    project.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (project / ".raticode").symlink_to(outside, target_is_directory=True)
    stage = tmp_path / "stage"
    stage.mkdir()
    (stage / "workflow.rattish").write_text("Rattish: 1\n\nWorkflow:\n  name: test\n")
    with pytest.raises((OSError, RattishWorkspaceError)):
        if action == "create":
            create_registered_workflow(project, "test", registry_dir=tmp_path / "data")
        elif action == "install":
            install_registered_workflow(
                project, stage, "test", "test", registry_dir=tmp_path / "data"
            )
        else:
            discover_project_workflows(project, registry_dir=tmp_path / "data").workflows
    assert list(outside.iterdir()) == []


@pytest.mark.parametrize(
    "relative_path",
    [
        "first.rattish",
        "automations/daily.rattish",
        "node_modules/package/workflow.rattish",
        ".raticode/first.rattish",
        ".raticode/workflow.rattish",
        ".raticode/custom/first.rattish",
        ".raticode/custom/child/workflow.rattish",
        ".taskurotta/custom/workflow.rattish",
        ".raticode/custom/workflow.rad",
    ],
)
def test_project_open_ignores_unmanaged_sources(tmp_path: Path, relative_path: str):
    from gofer.ui.api import open_project_payload

    project = tmp_path / "project"
    source = project / relative_path
    source.parent.mkdir(parents=True)
    content = "Rattish: 1\nWorkflow:\n  name: Unrelated\n"
    source.write_text(content)
    registry = tmp_path / "data"
    assert open_project_payload(project, registry_dir=registry)["workflows"] == []
    assert list_registered_workflows(registry_dir=registry) == ()
    assert source.read_text() == content


def test_managed_workflow_opens_without_metadata(tmp_path: Path):
    from gofer.ui.api import open_project_payload, open_rattish_document_payload

    project = tmp_path / "project"
    source = project / ".raticode" / "rem-created" / "workflow.rattish"
    source.parent.mkdir(parents=True)
    source.write_text("Rattish: 1\nWorkflow:\n  name: Created by Rem\n")
    registry = tmp_path / "data"
    payload = open_project_payload(project, registry_dir=registry)
    assert len(payload["workflows"]) == 1
    workflow = list_registered_workflows(registry_dir=registry)[0]
    open_rattish_document_payload(workflow.workflow_id, registry)


def test_discovery_does_not_follow_project_directory_or_file_links(tmp_path: Path):
    project = tmp_path / "project"
    project.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    source = outside / "workflow.rattish"
    source.write_text("Rattish: 1\nWorkflow:\n  name: Outside\n")
    (project / "linked").symlink_to(outside, target_is_directory=True)
    (project / "linked.rattish").symlink_to(source)
    assert discover_project_workflows(project, registry_dir=tmp_path / "data").workflows == ()


def test_registry_reads_reuse_one_parse_until_the_file_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gofer.rattish import workspaces

    project = tmp_path / "project"
    project.mkdir()
    registry = tmp_path / "app-data"
    create_registered_workflow(project, "Nightly", registry_dir=registry)
    loads: list[Path] = []
    parse = workspaces._parse_registry

    def counting(path: Path) -> dict[str, object]:
        loads.append(path)
        return parse(path)

    monkeypatch.setattr(workspaces, "_parse_registry", counting)
    monkeypatch.setattr(workspaces, "_registry_cache", {})
    # Run monitoring looks workflows up many times a second; one parse serves them.
    for _ in range(5):
        assert [w.workflow_id for w in list_registered_workflows(registry_dir=registry)] == [
            "nightly"
        ]
    assert len(loads) == 1
    # Each caller gets its own copy, so a change made before saving can't leak.
    first = workspaces._read_registry(registry)
    first["workflows"].clear()
    assert len(workspaces._read_registry(registry)["workflows"]) == 1
    # Saving the registry is seen at once.
    create_registered_workflow(project, "Weekly", registry_dir=registry)
    assert {w.workflow_id for w in list_registered_workflows(registry_dir=registry)} == {
        "nightly",
        "weekly",
    }
    reads = len(loads)
    # The window reads the list as often as the cache window ends; that isn't a new parse.
    monkeypatch.setattr(workspaces, "REGISTRY_CACHE_SECONDS", 0.0)
    list_registered_workflows(registry_dir=registry)
    assert len(loads) == reads


def test_a_workspace_moved_on_disk_is_noticed_while_the_registry_is_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gofer.rattish import workspaces

    project = tmp_path / "project"
    project.mkdir()
    registry = tmp_path / "app-data"
    create_registered_workflow(project, "Nightly", registry_dir=registry)
    (project / ".raticode").rename(project / ".taskurotta")
    path = registry / "radish" / "workspace-registry.json"
    path.write_text(
        path.read_text(encoding="utf-8").replace(".raticode", ".taskurotta"), encoding="utf-8"
    )
    before = workspaces._read_registry(registry)["workflows"][0]
    assert ".taskurotta" in before["entrypoint"]

    (project / ".taskurotta").rename(project / ".raticode")
    monkeypatch.setattr(workspaces, "REGISTRY_CACHE_SECONDS", 0.0)

    [moved] = list_registered_workflows(registry_dir=registry)
    assert moved.entrypoint == project / ".raticode" / "nightly" / "workflow.rattish"
    assert ".taskurotta" not in path.read_text(encoding="utf-8")


def test_a_registry_saved_during_a_read_is_seen_by_the_next_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gofer.rattish import workspaces

    project = tmp_path / "project"
    project.mkdir()
    registry = tmp_path / "app-data"
    create_registered_workflow(project, "Nightly", registry_dir=registry)
    monkeypatch.setattr(workspaces, "_registry_cache", {})
    parse = workspaces._parse_registry

    def overtaken(path: Path) -> dict[str, object]:
        document = parse(path)
        monkeypatch.setattr(workspaces, "_parse_registry", parse)
        create_registered_workflow(project, "Weekly", registry_dir=registry)
        return document

    monkeypatch.setattr(workspaces, "_parse_registry", overtaken)
    assert len(workspaces._read_registry(registry)["workflows"]) == 1
    assert len(workspaces._read_registry(registry)["workflows"]) == 2


def _registered_ids(registry: Path) -> list[str]:
    """IDs in the raw registry file, including ones a listing would hide."""
    path = registry / "radish" / "workspace-registry.json"
    if not path.exists():
        return []
    return [item["id"] for item in json.loads(path.read_text(encoding="utf-8"))["workflows"]]


@pytest.mark.parametrize(
    ("link_kind", "message"),
    [
        ("directory", "Imported workflow contains a directory link"),
        ("file", "Imported workflow contains a non-regular file"),
    ],
)
def test_install_registered_workflow_refuses_staged_links(
    tmp_path: Path, link_kind: str, message: str
) -> None:
    from gofer.rattish.workspaces import install_registered_workflow

    project = tmp_path / "project"
    project.mkdir()
    registry = tmp_path / "data"
    stage = tmp_path / "stage"
    stage.mkdir()
    (stage / "workflow.rattish").write_text("Rattish: 1\n\nWorkflow:\n  name: Review\n")
    outside = tmp_path / "outside"
    outside.mkdir()
    secret = outside / "secret.txt"
    secret.write_text("private data")
    if link_kind == "directory":
        (stage / "linked").symlink_to(outside, target_is_directory=True)
    else:
        (stage / "notes.txt").symlink_to(secret)

    with pytest.raises(RattishWorkspaceError) as refused:
        install_registered_workflow(project, stage, "Review", "review", registry_dir=registry)

    assert str(refused.value) == message
    workspace = project / ".raticode"
    assert not workspace.exists() or list(workspace.iterdir()) == []
    assert _registered_ids(registry) == []
    assert secret.read_text() == "private data"


def test_delete_registered_workflow_refuses_folder_replaced_by_link(tmp_path: Path) -> None:
    from gofer.rattish.workspaces import delete_registered_workflow

    project = tmp_path / "project"
    project.mkdir()
    registry = tmp_path / "data"
    workflow = create_registered_workflow(project, "Review", registry_dir=registry)
    moved = tmp_path / "moved"
    workflow.workflow_root.rename(moved)
    workflow.workflow_root.symlink_to(moved, target_is_directory=True)

    with pytest.raises(RattishWorkspaceError) as refused:
        delete_registered_workflow("review", registry_dir=registry)

    assert str(refused.value) == (
        f"Refusing to delete workflow outside its project: {workflow.entrypoint}"
    )
    assert (moved / "workflow.rattish").is_file()
    assert (moved / "workflow.metadata.json").is_file()
    assert workflow.workflow_root.is_symlink()
    assert _registered_ids(registry) == ["review"]


def test_delete_standalone_workflow_removes_its_file_and_metadata(tmp_path: Path) -> None:
    from gofer.rattish.workspaces import delete_registered_workflow

    project = tmp_path / "project"
    folder = project / "automations" / "daily"
    folder.mkdir(parents=True)
    source = folder / "workflow.rattish"
    source.write_text('Rattish: 1\n\nWorkflow:\n  name: "Daily"\n', encoding="utf-8")
    metadata = folder / "workflow.metadata.json"
    metadata.write_text("{}", encoding="utf-8")
    neighbour = folder / "notes.txt"
    neighbour.write_text("project file", encoding="utf-8")
    registry = tmp_path / "data"
    (workflow,) = discover_project_workflows(project, registry_dir=registry).workflows
    assert not workflow.managed

    deleted = delete_registered_workflow(workflow.workflow_id, registry_dir=registry)

    assert deleted.entrypoint == source
    assert not source.exists()
    assert not metadata.exists()
    assert neighbour.read_text(encoding="utf-8") == "project file"
    assert _registered_ids(registry) == []


def _rewrite_registry(registry: Path, change: Callable[[dict[str, Any]], None]) -> None:
    """Edit the raw registry file, replacing it so the read cache sees a new file."""
    path = registry / "radish" / "workspace-registry.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    change(document)
    staged = path.with_suffix(".staged")
    staged.write_text(json.dumps(document), encoding="utf-8")
    staged.replace(path)


def test_listing_resolves_each_project_once_but_rechecks_every_workflow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path.resolve() / "project"
    project.mkdir()
    registry = tmp_path / "data"
    for name in ("First", "Second", "Third"):
        create_registered_workflow(project, name, registry_dir=registry)
    resolve = Path.resolve
    resolved: list[Path] = []

    def counted(path: Path, strict: bool = False) -> Path:
        resolved.append(path)
        return resolve(path, strict=strict)

    monkeypatch.setattr(Path, "resolve", counted)
    for _ in range(2):
        resolved.clear()
        workflows = list_registered_workflows(registry_dir=registry)
        assert len(workflows) == 3
        assert resolved.count(project) == 1
        for workflow in workflows:
            assert workflow.workflow_root in resolved
            assert workflow.entrypoint in resolved


def test_find_registered_workflow_checks_only_entries_with_its_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gofer.rattish import workspaces

    project = tmp_path / "project"
    project.mkdir()
    registry = tmp_path / "data"
    for name in ("One", "Two", "Three", "Four", "Five"):
        create_registered_workflow(project, name, registry_dir=registry)
    checked: list[str] = []
    check = workspaces._registered_workflow_is_in_workspace

    def counting(workflow: RegisteredWorkflow, **kwargs: Any) -> bool:
        checked.append(workflow.workflow_id)
        return check(workflow, **kwargs)

    monkeypatch.setattr(workspaces, "_registered_workflow_is_in_workspace", counting)

    found = find_registered_workflow("THREE", registry_dir=registry)

    assert found.workflow_id == "three"
    assert checked == ["three"]
    # The whole listing still checks every registration.
    checked.clear()
    assert len(list_registered_workflows(registry_dir=registry)) == 5
    assert len(checked) == 5


def test_find_registered_workflow_refuses_folder_replaced_by_link(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    registry = tmp_path / "data"
    workflow = create_registered_workflow(project, "Review", registry_dir=registry)
    assert find_registered_workflow("review", registry_dir=registry) == workflow
    moved = tmp_path / "moved"
    workflow.workflow_root.rename(moved)
    workflow.workflow_root.symlink_to(moved, target_is_directory=True)

    # The link checks run on every lookup, even while the registry read is cached.
    with pytest.raises(RattishWorkspaceError) as refused:
        find_registered_workflow("review", registry_dir=registry)

    assert str(refused.value) == "Registered workflow not found: review"
    assert _registered_ids(registry) == ["review"]


def test_find_registered_workflow_refuses_a_duplicated_id(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    registry = tmp_path / "data"
    create_registered_workflow(project, "Build", registry_dir=registry)
    create_registered_workflow(project, "Deploy", registry_dir=registry)

    def duplicate(document: dict[str, Any]) -> None:
        document["workflows"][1]["id"] = "build"

    _rewrite_registry(registry, duplicate)

    with pytest.raises(RattishWorkspaceError) as refused:
        find_registered_workflow("BUILD", registry_dir=registry)

    assert str(refused.value) == "Workflow ID is registered more than once: BUILD"
    with pytest.raises(RattishWorkspaceError, match="Registered workflow not found: deploy"):
        find_registered_workflow("deploy", registry_dir=registry)
