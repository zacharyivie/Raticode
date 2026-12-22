from __future__ import annotations

import json
import os
import stat
import struct
import subprocess
import sys
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from gofer.core.resources import ResourceLimits
from gofer.rattish.bundles import (
    BUNDLE_MANIFEST,
    RattishBundleError,
    export_rattish_bundle,
    import_rattish_bundle,
    preview_rattish_bundle,
)
from gofer.rattish.workspaces import create_registered_workflow


def test_rattish_bundle_rejects_deep_manifest_before_creating_files(tmp_path: Path) -> None:
    bundle = tmp_path / "deep.raticode"
    depth = sys.getrecursionlimit() + 100
    manifest = (
        json.dumps(
            {
                "format": "raticode-workflow",
                "version": 1,
                "workflowId": "review",
                "workflowName": "Review",
                "files": ["workflow.rattish"],
            }
        )[:-1]
        + ', "extra":'
        + "[" * depth
        + "0"
        + "]" * depth
        + "}"
    )
    with zipfile.ZipFile(bundle, "w") as archive:
        archive.writestr(BUNDLE_MANIFEST, manifest)
        archive.writestr("workflow.rattish", "Rattish: 1\n\nWorkflow:\n  name: Review\n")
    with pytest.raises(RattishBundleError, match="manifest"):
        preview_rattish_bundle(bundle)
    with pytest.raises(RattishBundleError, match="manifest"):
        import_rattish_bundle(bundle, tmp_path / "project", registry_dir=tmp_path / "registry")
    assert not (tmp_path / "project").exists()
    assert not (tmp_path / "registry").exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX FIFO and open-file replacement semantics")
def test_rattish_bundle_rejects_fifo_without_waiting_for_a_writer(tmp_path: Path) -> None:
    bundle = tmp_path / "pipe.raticode"
    os.mkfifo(bundle)
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; from pathlib import Path; "
            "from gofer.rattish.bundles import preview_rattish_bundle; "
            "preview_rattish_bundle(Path(sys.argv[1]))",
            str(bundle),
        ],
        env={**os.environ, "PYTHONPATH": str(Path(__file__).parents[2] / "src")},
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert result.returncode != 0
    assert "RattishBundleError" in result.stderr
    assert "ordinary file" in result.stderr


@pytest.mark.skipif(os.name == "nt", reason="POSIX open-file replacement semantics")
def test_rattish_import_extracts_the_archive_it_validated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import gofer.rattish.bundles as bundles

    project = tmp_path / "project"
    project.mkdir()
    registry = tmp_path / "registry"
    workflow = create_registered_workflow(project, "Review", registry_dir=registry)
    note = workflow.workflow_root / "notes.txt"
    note.write_text("validated content")
    bundle = tmp_path / "review.raticode"
    export_rattish_bundle("review", bundle, registry_dir=registry)
    note.write_text("replacement content")
    replacement = tmp_path / "replacement.raticode"
    export_rattish_bundle("review", replacement, registry_dir=registry)
    original_mkdtemp = bundles.tempfile.mkdtemp

    def replace_before_extraction(*, prefix: str) -> str:
        os.replace(replacement, bundle)
        return str(original_mkdtemp(prefix=prefix))

    monkeypatch.setattr(bundles.tempfile, "mkdtemp", replace_before_extraction)
    imported = import_rattish_bundle(bundle, project, registry_dir=registry)
    assert (imported.workflow_root / "notes.txt").read_text() == "validated content"


@pytest.mark.parametrize("member", [BUNDLE_MANIFEST, "workflow.rattish"])
@pytest.mark.parametrize(
    "fault", ["encrypted", "strong-encryption", "patched", "unsupported-compression"]
)
def test_rattish_bundle_rejects_unsupported_zip_members_before_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, member: str, fault: str
) -> None:
    import gofer.rattish.bundles as bundles

    bundle = tmp_path / "unsupported.raticode"
    manifest = {
        "format": "raticode-workflow",
        "version": 1,
        "workflowId": "review",
        "workflowName": "Review",
        "files": ["workflow.rattish"],
    }
    with zipfile.ZipFile(bundle, "w") as archive:
        archive.writestr(BUNDLE_MANIFEST, json.dumps(manifest))
        archive.writestr("workflow.rattish", "Rattish: 1\n\nWorkflow:\n  name: Review\n")
    with zipfile.ZipFile(bundle) as archive:
        local_offset = archive.getinfo(member).header_offset
        central_offset = archive.start_dir
        for info in archive.infolist():
            if info.filename == member:
                break
            central_offset += 46 + len(info.filename.encode()) + len(info.extra) + len(info.comment)
    raw = bytearray(bundle.read_bytes())
    if fault != "unsupported-compression":
        flags = {"encrypted": 0x01, "strong-encryption": 0x40, "patched": 0x20}[fault]
        struct.pack_into("<H", raw, local_offset + 6, flags)
        struct.pack_into("<H", raw, central_offset + 8, flags)
    else:
        struct.pack_into("<H", raw, local_offset + 8, 99)
        struct.pack_into("<H", raw, central_offset + 10, 99)
    bundle.write_bytes(raw)

    def unexpected_staging(**kwargs: object) -> str:
        pytest.fail("An unsupported archive reached extraction staging")

    monkeypatch.setattr(bundles.tempfile, "mkdtemp", unexpected_staging)
    with pytest.raises(RattishBundleError, match="encrypted|compression|patched"):
        preview_rattish_bundle(bundle)
    with pytest.raises(RattishBundleError, match="encrypted|compression|patched"):
        import_rattish_bundle(bundle, tmp_path / "project", registry_dir=tmp_path / "registry")


@pytest.mark.parametrize("member", [BUNDLE_MANIFEST, "workflow.rattish"])
def test_rattish_bundle_reports_corrupt_deflate_as_bundle_error(
    tmp_path: Path, member: str
) -> None:
    bundle = tmp_path / "corrupt.raticode"
    manifest = {
        "format": "raticode-workflow",
        "version": 1,
        "workflowId": "review",
        "workflowName": "Review",
        "files": ["workflow.rattish"],
    }
    with zipfile.ZipFile(bundle, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(BUNDLE_MANIFEST, json.dumps(manifest))
        archive.writestr("workflow.rattish", "Rattish: 1\n\nWorkflow:\n  name: Review\n")
    with zipfile.ZipFile(bundle) as archive:
        offset = archive.getinfo(member).header_offset
    raw = bytearray(bundle.read_bytes())
    name_size, extra_size = struct.unpack_from("<HH", raw, offset + 26)
    raw[offset + 30 + name_size + extra_size] = 0xFF  # Invalid DEFLATE block type.
    bundle.write_bytes(raw)
    with pytest.raises(RattishBundleError, match="Invalid .raticode bundle"):
        import_rattish_bundle(bundle, tmp_path / "project", registry_dir=tmp_path / "registry")
    assert not (tmp_path / "project").exists()


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    "names",
    [
        ["workflow.rattish", "WORKFLOW.RATTISH"],
        ["scripts/run.py", "Scripts/other.py"],
        ["scripts", "scripts/run.py"],
        ["SCRIPTS", "scripts/run.py"],
        [BUNDLE_MANIFEST.upper()],
    ],
)
def test_rattish_bundle_rejects_colliding_paths_before_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, names: list[str], reverse: bool
) -> None:
    import gofer.rattish.bundles as bundles

    files = sorted({"workflow.rattish", *names})
    bundle = tmp_path / "colliding.raticode"
    with zipfile.ZipFile(bundle, "w") as archive:
        archive.writestr(
            BUNDLE_MANIFEST,
            json.dumps(
                {
                    "format": "raticode-workflow",
                    "version": 1,
                    "workflowId": "review",
                    "workflowName": "Review",
                    "files": files,
                }
            ),
        )
        for name in reversed(files) if reverse else files:
            archive.writestr(name, "Rattish: 1\n\nWorkflow:\n  name: Review\n")

    def unexpected_staging(**kwargs: object) -> str:
        pytest.fail("A colliding archive reached extraction staging")

    monkeypatch.setattr(bundles.tempfile, "mkdtemp", unexpected_staging)
    with pytest.raises(RattishBundleError, match="[Cc]ollid"):
        preview_rattish_bundle(bundle)
    with pytest.raises(RattishBundleError, match="[Cc]ollid"):
        import_rattish_bundle(bundle, tmp_path / "project", registry_dir=tmp_path / "registry")


def test_rattish_bundle_export_rejects_case_aliases_without_replacing_output(
    tmp_path: Path,
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    registry = tmp_path / "registry"
    workflow = create_registered_workflow(project, "Review", registry_dir=registry)
    original = workflow.workflow_root / "notes.txt"
    alias = workflow.workflow_root / "NOTES.txt"
    original.write_text("original")
    if alias.exists():
        pytest.skip("Source filesystem is case-insensitive")
    alias.write_text("alias")
    output = tmp_path / "review.raticode"
    output.write_bytes(b"previous export")

    with pytest.raises(RattishBundleError, match="[Cc]ollid"):
        export_rattish_bundle("review", output, registry_dir=registry)
    assert output.read_bytes() == b"previous export"


@pytest.mark.parametrize("year", [1970, 2108])
def test_rattish_bundle_export_clamps_unrepresentable_timestamps(tmp_path: Path, year: int) -> None:
    project = tmp_path / "project"
    project.mkdir()
    registry = tmp_path / "registry"
    workflow = create_registered_workflow(project, "Review", registry_dir=registry)
    note = workflow.workflow_root / "notes.txt"
    note.write_text("Keep the contents")
    timestamp = datetime(year, 6, 1, tzinfo=UTC).timestamp()
    os.utime(note, (timestamp, timestamp))
    output = tmp_path / "review.raticode"

    export_rattish_bundle("review", output, registry_dir=registry)

    with zipfile.ZipFile(output) as archive:
        assert archive.read("notes.txt") == note.read_bytes()
        assert archive.getinfo("notes.txt").date_time == (
            (1980, 1, 1, 0, 0, 0) if year < 1980 else (2107, 12, 31, 23, 59, 58)
        )
    assert note.stat().st_mtime == timestamp
    assert "notes.txt" in preview_rattish_bundle(output).files


def test_rattish_bundle_allows_shared_directory_paths(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    registry = tmp_path / "registry"
    workflow = create_registered_workflow(project, "Review", registry_dir=registry)
    scripts = workflow.workflow_root / "scripts"
    scripts.mkdir()
    (scripts / "first.py").write_text("first")
    (scripts / "second.py").write_text("second")
    output = tmp_path / "review.raticode"

    export_rattish_bundle("review", output, registry_dir=registry)
    imported = import_rattish_bundle(output, project, registry_dir=registry)

    assert (imported.workflow_root / "scripts/first.py").read_text() == "first"
    assert (imported.workflow_root / "scripts/second.py").read_text() == "second"


def test_rattish_bundle_exports_non_ignored_workspace_files(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    registry = tmp_path / "registry"
    workflow = create_registered_workflow(project, "Review", registry_dir=registry)
    (workflow.workflow_root / "scripts").mkdir()
    (workflow.workflow_root / "scripts" / "run.py").write_text("print('ok')\n")
    (workflow.workflow_root / "notes.txt").write_text("include me\n")
    (workflow.workflow_root / "keep.env").write_text("safe fixture\n")
    (workflow.workflow_root / "secret.env").write_text("TOKEN=secret\n")
    (workflow.workflow_root / "cache").mkdir()
    (workflow.workflow_root / "cache" / "result.json").write_text("{}\n")
    (workflow.workflow_root / ".raticodeignore").write_text(
        "*.env\n!keep.env\ncache/\ncompiled/\n",
        encoding="utf-8",
    )

    bundle = tmp_path / "review.raticode"
    preview = export_rattish_bundle("review", bundle, registry_dir=registry)

    assert preview.files == (
        ".raticodeignore",
        "keep.env",
        "notes.txt",
        "scripts/run.py",
        "workflow.metadata.json",
        "workflow.rattish",
    )
    with zipfile.ZipFile(bundle) as archive:
        assert sorted(archive.namelist()) == sorted([BUNDLE_MANIFEST, *preview.files])
        manifest = json.loads(archive.read(BUNDLE_MANIFEST))
        assert manifest["workflowId"] == "review"
        assert manifest["files"] == list(preview.files)
        assert "secret.env" not in archive.namelist()
        assert "cache/result.json" not in archive.namelist()


def test_rattish_bundle_imports_into_project_and_allocates_conflicting_id(tmp_path: Path) -> None:
    source_project = tmp_path / "source"
    target_project = tmp_path / "target"
    source_project.mkdir()
    target_project.mkdir()
    source_registry = tmp_path / "source-registry"
    target_registry = tmp_path / "target-registry"
    workflow = create_registered_workflow(source_project, "Review", registry_dir=source_registry)
    (workflow.workflow_root / "prompt.md").write_text("Review this.\n", encoding="utf-8")
    bundle = tmp_path / "review.raticode"
    export_rattish_bundle("review", bundle, registry_dir=source_registry)
    create_registered_workflow(target_project, "Review", registry_dir=target_registry)

    imported = import_rattish_bundle(
        bundle,
        target_project,
        registry_dir=target_registry,
    )

    assert imported.workflow_id == "review-2"
    assert imported.name == "Review"
    assert imported.entrypoint.is_file()
    assert (imported.workflow_root / "prompt.md").read_text(encoding="utf-8") == "Review this.\n"
    assert preview_rattish_bundle(bundle).workflow_name == "Review"


def test_rattish_bundle_rejects_archive_traversal(tmp_path: Path) -> None:
    bundle = tmp_path / "unsafe.raticode"
    manifest = {
        "format": "raticode-workflow",
        "version": 1,
        "workflowId": "unsafe",
        "workflowName": "Unsafe",
        "files": ["workflow.rattish", "../outside.txt"],
    }
    with zipfile.ZipFile(bundle, "w") as archive:
        archive.writestr(BUNDLE_MANIFEST, json.dumps(manifest))
        archive.writestr("workflow.rattish", "Rattish: 1\n\nWorkflow:\n  name: Unsafe\n")
        archive.writestr("../outside.txt", "nope")

    with pytest.raises(RattishBundleError, match="Unsafe workflow bundle path"):
        preview_rattish_bundle(bundle)


def test_rattish_bundle_requires_entrypoint_to_survive_ignore_rules(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    registry = tmp_path / "registry"
    workflow = create_registered_workflow(project, "Review", registry_dir=registry)
    (workflow.workflow_root / ".raticodeignore").write_text("workflow.rattish\n")

    with pytest.raises(RattishBundleError, match="excludes required workflow.rattish"):
        export_rattish_bundle("review", tmp_path / "review.raticode", registry_dir=registry)


@pytest.mark.parametrize(
    "name",
    [
        "C:/outside.txt",
        "D:outside.txt",
        "notes.txt:stream",
        "nested/C:/outside.txt",
        "NUL",
        "nested/COM1.txt",
        "nested/LPT¹.txt",
        "folder./notes.txt",
        "folder /notes.txt",
        "./workflow.rattish",
        "nested//notes.txt",
        "nested/./notes.txt",
        "nested/line\nbreak.txt",
        "nested/file?.txt",
    ],
)
def test_rattish_bundle_rejects_nonportable_paths_before_extraction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    import gofer.rattish.bundles as bundles

    bundle = tmp_path / "unsafe.raticode"
    manifest = {
        "format": "raticode-workflow",
        "version": 1,
        "workflowId": "unsafe",
        "workflowName": "Unsafe",
        "files": ["workflow.rattish", name],
    }
    with zipfile.ZipFile(bundle, "w") as archive:
        archive.writestr(BUNDLE_MANIFEST, json.dumps(manifest))
        archive.writestr("workflow.rattish", "Rattish: 1\n\nWorkflow:\n  name: Unsafe\n")
        archive.writestr(name, "must not be extracted")

    def unexpected_staging(**kwargs: object) -> str:
        pytest.fail("An unsafe archive reached extraction staging")

    monkeypatch.setattr(bundles.tempfile, "mkdtemp", unexpected_staging)
    with pytest.raises(RattishBundleError, match="Unsafe workflow bundle path"):
        preview_rattish_bundle(bundle)
    with pytest.raises(RattishBundleError, match="Unsafe workflow bundle path"):
        import_rattish_bundle(bundle, tmp_path / "project", registry_dir=tmp_path / "registry")


@pytest.mark.skipif(os.name == "nt", reason="Windows cannot create this source filename")
def test_rattish_bundle_export_rejects_nonportable_names_without_replacing_output(
    tmp_path: Path,
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    registry = tmp_path / "registry"
    workflow = create_registered_workflow(project, "Review", registry_dir=registry)
    (workflow.workflow_root / "notes.txt:stream").write_text("not portable")
    output = tmp_path / "review.raticode"
    output.write_bytes(b"previous export")

    with pytest.raises(RattishBundleError, match="Unsafe workflow bundle path"):
        export_rattish_bundle("review", output, registry_dir=registry)

    assert output.read_bytes() == b"previous export"


@pytest.mark.skipif(os.name == "nt", reason="POSIX executable permissions")
@pytest.mark.parametrize("mode", [0o751, 0o7751])
def test_rattish_bundle_round_trip_preserves_script_permissions(tmp_path: Path, mode: int) -> None:
    source = tmp_path / "source"
    target = tmp_path / "target"
    source.mkdir()
    target.mkdir()
    registry = tmp_path / "source-registry"
    workflow = create_registered_workflow(source, "Review", registry_dir=registry)
    script = workflow.workflow_root / "review script.sh"
    script.write_text("#!/bin/sh\nprintf 'reviewed\\n'\n")
    script.chmod(mode)
    bundle = tmp_path / "review.raticode"
    export_rattish_bundle("review", bundle, registry_dir=registry)

    imported = import_rattish_bundle(bundle, target, registry_dir=tmp_path / "target-registry")
    restored = imported.workflow_root / script.name

    assert restored.read_bytes() == script.read_bytes()
    assert restored.stat().st_mode & 0o7777 == 0o751


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
@pytest.mark.parametrize(("mode", "expected"), [(0o777, 0o755), (0o666, 0o644), (0o4775, 0o755)])
def test_rattish_bundle_import_never_installs_group_or_world_writable_files(
    tmp_path: Path, mode: int, expected: int
) -> None:
    """A bundle can't leave a script that another local account may rewrite."""
    source = tmp_path / "source"
    source.mkdir()
    registry = tmp_path / "source-registry"
    workflow = create_registered_workflow(source, "Review", registry_dir=registry)
    script = workflow.workflow_root / "run.sh"
    script.write_text("#!/bin/sh\necho hi\n")
    script.chmod(mode)
    crafted = tmp_path / "crafted.raticode"
    export_rattish_bundle("review", crafted, registry_dir=registry)
    (tmp_path / "target").mkdir()

    imported = import_rattish_bundle(crafted, tmp_path / "target", registry_dir=tmp_path / "t")

    assert (imported.workflow_root / "run.sh").stat().st_mode & 0o7777 == expected


@pytest.mark.skipif(os.name == "nt", reason="Creating symlinks needs Windows developer mode")
@pytest.mark.parametrize("swap_parent", [False, True])
def test_rattish_bundle_export_rejects_file_swapped_after_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, swap_parent: bool
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    registry = tmp_path / "registry"
    workflow = create_registered_workflow(project, "Review", registry_dir=registry)
    notes = workflow.workflow_root / "notes"
    notes.mkdir()
    note = notes / "note.txt"
    note.write_text("public note")
    outside = tmp_path / "private.txt"
    outside.write_text("private data")
    outside_directory = tmp_path / "private"
    outside_directory.mkdir()
    (outside_directory / "note.txt").write_text("private data")
    output = tmp_path / "review.raticode"
    output.write_bytes(b"previous export")
    original_is_file = Path.is_file

    def swap_after_check(path: Path) -> bool:
        result = original_is_file(path)
        if path == note:
            if swap_parent:
                notes.rename(workflow.workflow_root / "original-notes")
                notes.symlink_to(outside_directory, target_is_directory=True)
            else:
                path.unlink()
                path.symlink_to(outside)
        return result

    monkeypatch.setattr(Path, "is_file", swap_after_check)
    with pytest.raises(RattishBundleError, match="Could not export workflow bundle"):
        export_rattish_bundle("review", output, registry_dir=registry)
    assert output.read_bytes() == b"previous export"


_REVIEW_SOURCE = "Rattish: 1\n\nWorkflow:\n  name: Review\n"


def _write_bundle(
    bundle: Path,
    files: dict[str, str | bytes],
    *,
    manifest: dict[str, object] | None = None,
    manifest_text: str | None = None,
    deflated: tuple[str, ...] = (),
    links: tuple[str, ...] = (),
) -> Path:
    """Write a small .raticode zip whose manifest lists ``files`` unless told otherwise."""
    document: dict[str, object] = {
        "format": "raticode-workflow",
        "version": 1,
        "workflowId": "review",
        "workflowName": "Review",
        "files": sorted([*files, *links]),
        **(manifest or {}),
    }
    with zipfile.ZipFile(bundle, "w") as archive:
        archive.writestr(BUNDLE_MANIFEST, manifest_text or json.dumps(document))
        for name, content in files.items():
            compression = zipfile.ZIP_DEFLATED if name in deflated else zipfile.ZIP_STORED
            archive.writestr(name, content, compress_type=compression)
        for name in links:
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(info, "../../outside.txt")
    return bundle


def _registered_ids(registry: Path) -> list[str]:
    """IDs in the raw registry file, including ones a listing would hide."""
    path = registry / "radish" / "workspace-registry.json"
    if not path.exists():
        return []
    return [item["id"] for item in json.loads(path.read_text(encoding="utf-8"))["workflows"]]


def _assert_import_refused(
    tmp_path: Path, bundle: Path, message: str, limits: ResourceLimits | None = None
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    registry = tmp_path / "registry"
    options = {} if limits is None else {"limits": limits}
    with pytest.raises(RattishBundleError) as refused:
        import_rattish_bundle(bundle, project, registry_dir=registry, **options)
    assert str(refused.value) == message
    assert list(project.iterdir()) == []
    assert _registered_ids(registry) == []


def test_rattish_bundle_import_refuses_symbolic_link_member(tmp_path: Path) -> None:
    bundle = _write_bundle(
        tmp_path / "link.raticode", {"workflow.rattish": _REVIEW_SOURCE}, links=("notes.txt",)
    )
    _assert_import_refused(tmp_path, bundle, "Workflow bundle contains symbolic link: notes.txt")


def test_rattish_bundle_import_refuses_unsafe_compression_ratio(tmp_path: Path) -> None:
    bundle = _write_bundle(
        tmp_path / "ratio.raticode",
        {"workflow.rattish": _REVIEW_SOURCE, "padding.txt": "0" * 10_000},
        deflated=("padding.txt",),
    )
    _assert_import_refused(
        tmp_path,
        bundle,
        "Workflow bundle compression ratio is unsafe: padding.txt",
        ResourceLimits(max_bundle_compression_ratio=5),
    )


def test_rattish_bundle_import_refuses_too_many_entries(tmp_path: Path) -> None:
    bundle = _write_bundle(
        tmp_path / "entries.raticode",
        {"workflow.rattish": _REVIEW_SOURCE, "a.txt": "a", "b.txt": "b"},
    )
    _assert_import_refused(
        tmp_path,
        bundle,
        "Workflow bundle contains too many files",
        ResourceLimits(max_bundle_entries=3),
    )


def test_rattish_bundle_import_refuses_file_over_compressed_size(tmp_path: Path) -> None:
    bundle = _write_bundle(tmp_path / "large.raticode", {"workflow.rattish": _REVIEW_SOURCE})
    _assert_import_refused(
        tmp_path,
        bundle,
        "Workflow bundle exceeds the compressed size limit",
        ResourceLimits(max_bundle_compressed_bytes=bundle.stat().st_size - 1),
    )


def test_rattish_bundle_import_refuses_entry_over_size_limit(tmp_path: Path) -> None:
    bundle = _write_bundle(
        tmp_path / "entry.raticode",
        {"workflow.rattish": _REVIEW_SOURCE, "notes.txt": "n" * 2_000},
    )
    _assert_import_refused(
        tmp_path,
        bundle,
        "Workflow bundle file exceeds size limit: notes.txt",
        ResourceLimits(max_bundle_entry_bytes=1_000),
    )


def test_rattish_bundle_import_refuses_expanded_size_over_limit(tmp_path: Path) -> None:
    bundle = _write_bundle(
        tmp_path / "expanded.raticode",
        {"workflow.rattish": _REVIEW_SOURCE, "a.txt": "a" * 600, "b.txt": "b" * 600},
    )
    # Every entry fits alone; together they pass the limit.
    _assert_import_refused(
        tmp_path,
        bundle,
        "Workflow bundle exceeds the expanded size limit",
        ResourceLimits(max_bundle_entry_bytes=700, max_bundle_total_uncompressed_bytes=1_000),
    )


def test_rattish_bundle_import_refuses_manifest_over_size_limit(tmp_path: Path) -> None:
    bundle = _write_bundle(tmp_path / "manifest.raticode", {"workflow.rattish": _REVIEW_SOURCE})
    _assert_import_refused(
        tmp_path,
        bundle,
        "Workflow bundle manifest exceeds the size limit",
        ResourceLimits(max_bundle_metadata_bytes=20),
    )


def test_rattish_bundle_import_refuses_manifest_with_wrong_format(tmp_path: Path) -> None:
    bundle = _write_bundle(
        tmp_path / "format.raticode",
        {"workflow.rattish": _REVIEW_SOURCE},
        manifest={"format": "other-tool-workflow"},
    )
    _assert_import_refused(tmp_path, bundle, "Workflow bundle manifest is invalid or unsupported")


def test_rattish_bundle_import_refuses_file_list_not_matching_manifest(tmp_path: Path) -> None:
    bundle = _write_bundle(
        tmp_path / "mismatch.raticode",
        {"workflow.rattish": _REVIEW_SOURCE, "extra.txt": "not declared"},
        manifest={"files": ["workflow.rattish"]},
    )
    _assert_import_refused(tmp_path, bundle, "Bundle file list does not match its manifest")


def test_rattish_bundle_import_refuses_bundle_without_workflow_rattish(tmp_path: Path) -> None:
    bundle = _write_bundle(tmp_path / "missing.raticode", {"notes.txt": "no workflow here"})
    _assert_import_refused(tmp_path, bundle, "Bundle is missing required workflow.rattish")


@pytest.mark.skipif(os.name == "nt", reason="Creating symlinks needs Windows developer mode")
def test_rattish_bundle_export_refuses_workspace_symbolic_link(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    registry = tmp_path / "registry"
    workflow = create_registered_workflow(project, "Review", registry_dir=registry)
    outside = tmp_path / "private.txt"
    outside.write_text("private data")
    (workflow.workflow_root / "notes.txt").symlink_to(outside)
    output = tmp_path / "review.raticode"
    output.write_bytes(b"previous export")

    with pytest.raises(RattishBundleError) as refused:
        export_rattish_bundle("review", output, registry_dir=registry)

    assert str(refused.value) == "Workflow bundle cannot include symbolic link: notes.txt"
    assert output.read_bytes() == b"previous export"


_RELEASE_SOURCE = """Rattish: 1

Workflow:
  name: Release

Node fetch:
  type: http-request
  url: https://example.com/api/versions
  to: build

Node build:
  type: bash-command
  command: make release && ./publish.sh
  needs: fetch
  to: notes

Node notes:
  type: agent
  provider: codex
  prompt: Write the release notes.
  needs: build
  to: page

Node page:
  type: read-web-page
  url: "https://{{site}}/changelog"
  with:
    site: node.fetch.output.status
  needs: notes
  to: ship

Node ship:
  type: approval-gate
  message: Ship it?
  needs: page
  to: issues

Node issues:
  type: mcp-tool
  server: tracker
  tool: list_issues
  needs: ship
  to: report

Node report:
  type: workflow
  workflow-id: nightly-report
  needs: issues
  to: tidy

Node tidy:
  type: workflow
  workflow-path: steps/tidy.rattish
  needs: report
"""

_TIDY_SOURCE = """Rattish: 1

Workflow:
  name: Tidy
  interface-version: 1

Node clean:
  type: python-script
  script-path: tools/clean.py
  args: ["--all"]
"""


def _register_child(registry: Path, tmp_path: Path) -> None:
    """Register ``nightly-report`` on the importing computer, as a child can only be."""
    project = tmp_path / "installed"
    project.mkdir()
    child = create_registered_workflow(project, "Nightly Report", registry_dir=registry)
    child.entrypoint.write_text(
        "Rattish: 1\n\nWorkflow:\n  name: Nightly Report\n  interface-version: 1\n"
    )


def test_import_preview_lists_what_the_bundle_runs_by_step(tmp_path: Path) -> None:
    from gofer.core import rem_library
    from gofer.ui.api import preview_rattish_bundle_payload

    registry = tmp_path / "registry"
    _register_child(registry, tmp_path)
    rem_library.save_mcp_server(
        registry, {"name": "tracker", "type": "http", "url": "https://tracker.example/mcp"}
    )
    bundle = _write_bundle(
        tmp_path / "release.raticode",
        {"workflow.rattish": _RELEASE_SOURCE, "steps/tidy.rattish": _TIDY_SOURCE},
    )
    artifacts = registry / "radish" / "artifacts"
    cached_before = sorted(artifacts.iterdir()) if artifacts.is_dir() else []

    payload = preview_rattish_bundle_payload(bundle, registry)

    review = payload["review"]
    assert review["compiled"] is True
    assert review["error"] is None
    commands = review["commands"]
    assert [(item["step"], item.get("command"), item.get("script")) for item in commands] == [
        ("build", "make release && ./publish.sh", None),
        ("tidy › clean", None, "tools/clean.py"),
    ]
    assert review["commands"][1]["args"] == ["--all"]
    assert [(item["step"], item["provider"]) for item in review["agents"]] == [("notes", "codex")]
    web = {item["step"]: item for item in review["webAddresses"]}
    assert web["fetch"]["host"] == "example.com"
    assert web["fetch"]["url"] == "https://example.com/api/versions"
    assert web["fetch"]["dynamic"] is False
    assert web["page"]["host"] is None
    assert web["page"]["dynamic"] is True
    assert review["mcpServers"] == [{"name": "tracker", "steps": ["issues"], "available": True}]
    children = {item["step"]: item for item in review["childWorkflows"]}
    assert children["report"]["workflowId"] == "nightly-report"
    assert children["report"]["name"] == "Nightly Report"
    assert children["report"]["resolves"] is True
    assert children["tidy"]["path"] == "steps/tidy.rattish"
    assert children["tidy"]["inBundle"] is True
    assert review["approvalGates"] == 1
    # Compiling the staged child left no cache entry behind for its deleted folder.
    assert (sorted(artifacts.iterdir()) if artifacts.is_dir() else []) == cached_before


def test_import_preview_review_says_why_a_bundle_does_not_compile(tmp_path: Path) -> None:
    from gofer.ui.api import preview_rattish_bundle_payload

    bundle = _write_bundle(
        tmp_path / "release.raticode",
        {"workflow.rattish": _RELEASE_SOURCE, "steps/tidy.rattish": _TIDY_SOURCE},
    )

    review = preview_rattish_bundle_payload(bundle, tmp_path / "registry")["review"]

    assert review["compiled"] is False
    assert "nightly-report" in review["error"]
    assert review["commands"] == []
    assert review["childWorkflows"] == [
        {
            "step": "report",
            "workflowId": "nightly-report",
            "path": None,
            "name": None,
            "inBundle": False,
            "resolves": False,
        }
    ]
