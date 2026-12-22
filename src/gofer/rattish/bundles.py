"""Portable bundles for registered Rattish workflow workspaces."""

from __future__ import annotations

import fnmatch
import json
import lzma
import os
import shutil
import stat
import tempfile
import time
import zipfile
import zlib
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Any

from gofer.core.resources import DEFAULT_RESOURCE_LIMITS, ResourceLimits
from gofer.rattish.path_globs import match_path_parts
from gofer.rattish.workspaces import (
    DEFAULT_RATICODE_IGNORE,
    SAFE_FILE_MODE_MASK,
    WORKFLOW_ENTRYPOINT,
    WORKFLOW_IGNORE,
    RegisteredWorkflow,
    find_registered_workflow,
    install_registered_workflow,
)
from gofer.utils.atomic_output import atomic_binary_output, open_binary_input
from gofer.utils.brand_compat import (
    LEGACY_BUNDLE_FORMATS,
    LEGACY_WORKFLOW_IGNORES,
)
from gofer.utils.paths import chosen_destination

BUNDLE_EXTENSION = ".raticode"
BUNDLE_MANIFEST = "raticode.bundle.json"
BUNDLE_VERSION = 1
_WINDOWS_DEVICES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    "CONIN$",
    "CONOUT$",
    *(f"{prefix}{number}" for prefix in ("COM", "LPT") for number in "123456789¹²³"),
}


class RattishBundleError(ValueError):
    """Raised when a Rattish workflow bundle cannot be exported or imported."""


@dataclass(frozen=True, slots=True)
class RattishBundlePreview:
    workflow_id: str
    workflow_name: str
    files: tuple[str, ...]
    # What the workflow runs (``bundle_review``), when the preview compiled it.
    review: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "workflowId": self.workflow_id,
            "workflowName": self.workflow_name,
            "files": list(self.files),
        }
        if self.review is not None:
            payload["review"] = self.review
        return payload


def export_rattish_bundle(
    workflow_id: str,
    output_path: Path,
    *,
    registry_dir: Path,
) -> RattishBundlePreview:
    workflow = find_registered_workflow(workflow_id, registry_dir=registry_dir)
    output_path = chosen_destination(output_path)
    if output_path.suffix.lower() != BUNDLE_EXTENSION:
        output_path = output_path.with_name(f"{output_path.name}{BUNDLE_EXTENSION}")
    workflow_root = workflow.workflow_root.resolve()
    if output_path == workflow_root or workflow_root in output_path.parents:
        raise RattishBundleError("Export the bundle outside the workflow folder")

    files = _portable_workspace_files(workflow)
    included = {relative for _, relative in files}
    if included.intersection({BUNDLE_MANIFEST, *LEGACY_BUNDLE_FORMATS}):
        raise RattishBundleError(f"Workflow contains reserved bundle file {BUNDLE_MANIFEST}")
    _validate_bundle_path_collisions([BUNDLE_MANIFEST, *included])

    preview = RattishBundlePreview(workflow.workflow_id, workflow.name, tuple(sorted(included)))
    manifest = {
        "format": "raticode-workflow",
        "version": BUNDLE_VERSION,
        "workflowId": workflow.workflow_id,
        "workflowName": workflow.name,
        "files": list(preview.files),
    }
    try:
        with atomic_binary_output(output_path) as output:
            with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr(BUNDLE_MANIFEST, json.dumps(manifest, indent=2) + "\n")
                for source, relative in files:
                    with open_binary_input(source) as input_file:
                        metadata = os.fstat(input_file.fileno())
                        # ZIP's DOS timestamp cannot represent dates outside this
                        # range. Clamp archive metadata without touching the source.
                        timestamp = time.localtime(metadata.st_mtime)[:6]
                        if timestamp[0] < 1980:
                            timestamp = (1980, 1, 1, 0, 0, 0)
                        elif timestamp[0] > 2107:
                            timestamp = (2107, 12, 31, 23, 59, 58)
                        info = zipfile.ZipInfo(relative, timestamp)
                        info.compress_type = zipfile.ZIP_DEFLATED
                        info.external_attr = metadata.st_mode << 16
                        info.file_size = metadata.st_size
                        with archive.open(info, "w") as target:
                            shutil.copyfileobj(input_file, target, 1024 * 1024)
    except (OSError, zipfile.BadZipFile) as exc:
        raise RattishBundleError(f"Could not export workflow bundle: {exc}") from exc
    return preview


def preview_rattish_bundle(
    bundle_path: Path,
    *,
    limits: ResourceLimits = DEFAULT_RESOURCE_LIMITS,
    data_dir: Path | None = None,
) -> RattishBundlePreview:
    """Check a bundle without importing it.

    With ``data_dir``, the workflow is also unpacked into a temporary folder and compiled
    there, without running anything, and ``review`` lists what it would run.
    """
    with _open_validated_bundle(bundle_path, limits) as archive:
        preview = _preview_archive(archive, limits)
        if data_dir is None:
            return preview
        from gofer.rattish.bundle_review import review_staged_workflow

        with _staged_archive(archive, preview, "raticode-preview-") as staged_root:
            review = review_staged_workflow(staged_root, data_dir)
    return replace(preview, review=review)


def _preview_archive(archive: zipfile.ZipFile, limits: ResourceLimits) -> RattishBundlePreview:
    manifest = _read_manifest(archive, limits)
    manifest_name = _manifest_name(archive)
    names = tuple(sorted(name for name in archive.namelist() if name != manifest_name))
    declared = tuple(sorted(manifest["files"]))
    if names != declared:
        raise RattishBundleError("Bundle file list does not match its manifest")
    if WORKFLOW_ENTRYPOINT not in names and "workflow.rad" not in names:
        raise RattishBundleError(f"Bundle is missing required {WORKFLOW_ENTRYPOINT}")
    return RattishBundlePreview(manifest["workflowId"], manifest["workflowName"], names)


def import_rattish_bundle(
    bundle_path: Path,
    project_root: Path,
    *,
    registry_dir: Path,
    limits: ResourceLimits = DEFAULT_RESOURCE_LIMITS,
) -> RegisteredWorkflow:
    with _open_validated_bundle(bundle_path, limits) as archive:
        preview = _preview_archive(archive, limits)
        return _install_archive(archive, preview, project_root, registry_dir)


def _install_archive(
    archive: zipfile.ZipFile,
    preview: RattishBundlePreview,
    project_root: Path,
    registry_dir: Path,
) -> RegisteredWorkflow:
    with _staged_archive(archive, preview, "raticode-import-") as staged_root:
        return install_registered_workflow(
            project_root,
            staged_root,
            preview.workflow_name,
            preview.workflow_id,
            registry_dir=registry_dir,
        )


@contextmanager
def _staged_archive(
    archive: zipfile.ZipFile, preview: RattishBundlePreview, prefix: str
) -> Iterator[Path]:
    """The bundle's files unpacked into a temporary folder, removed afterwards."""
    staging_parent = Path(tempfile.mkdtemp(prefix=prefix))
    staged_root = staging_parent / "workflow"
    staged_root.mkdir()
    try:
        for name in preview.files:
            info = archive.getinfo(name)
            destination = staged_root / PurePosixPath(name)
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(name) as source, destination.open("wb") as target:
                shutil.copyfileobj(source, target)
                # Keep scripts executable, but never restore setuid/setgid,
                # sticky or group/other write bits supplied by an archive: a
                # world-writable script lets another local account change what
                # the workflow runs.
                mode = info.external_attr >> 16
                if os.name != "nt" and info.create_system == 3 and stat.S_ISREG(mode):
                    os.fchmod(target.fileno(), mode & SAFE_FILE_MODE_MASK)
        yield staged_root
    except (OSError, zipfile.BadZipFile) as exc:
        raise RattishBundleError(f"Could not import workflow bundle: {exc}") from exc
    finally:
        shutil.rmtree(staging_parent, ignore_errors=True)


def duplicate_rattish_workspace(
    workflow_id: str,
    name: str,
    *,
    registry_dir: Path,
) -> RegisteredWorkflow:
    """Copy a workflow beside the original with the same files a bundle would carry."""
    workflow = find_registered_workflow(workflow_id, registry_dir=registry_dir)
    files = _portable_workspace_files(workflow)
    staging_parent = Path(tempfile.mkdtemp(prefix="raticode-duplicate-"))
    staged_root = staging_parent / "workflow"
    staged_root.mkdir()
    try:
        for source, relative in files:
            destination = staged_root / PurePosixPath(relative)
            destination.parent.mkdir(parents=True, exist_ok=True)
            with open_binary_input(source) as input_file, destination.open("wb") as target:
                shutil.copyfileobj(input_file, target, 1024 * 1024)
                if os.name != "nt":
                    os.fchmod(
                        target.fileno(),
                        os.fstat(input_file.fileno()).st_mode & SAFE_FILE_MODE_MASK,
                    )
        return install_registered_workflow(
            workflow.project_root,
            staged_root,
            name,
            name,
            registry_dir=registry_dir,
        )
    except OSError as exc:
        raise RattishBundleError(f"Could not duplicate workflow: {exc}") from exc
    finally:
        shutil.rmtree(staging_parent, ignore_errors=True)


def _portable_workspace_files(workflow: RegisteredWorkflow) -> list[tuple[Path, str]]:
    """Workspace files that may leave the workflow folder, honoring .raticodeignore."""
    ignore_path = workflow.workflow_root / WORKFLOW_IGNORE
    for ignore_name in LEGACY_WORKFLOW_IGNORES:
        if not ignore_path.exists():
            ignore_path = workflow.workflow_root / ignore_name
    patterns = _read_ignore_patterns(ignore_path)
    nested: set[Path] = set()
    if not workflow.managed:
        # A workflow found elsewhere in a project shares its folder with project files.
        if workflow.workflow_root.resolve() == workflow.project_root.resolve():
            raise RattishBundleError(
                "Move this workflow into its own folder first: it sits at the top of its "
                "project, so the bundle would carry the whole project."
            )
        if not ignore_path.is_file():
            patterns = _parse_ignore_patterns(DEFAULT_RATICODE_IGNORE.splitlines())
        # Folders below it that hold their own workflow are separate workflows.
        nested = {
            entry.parent
            for entry in workflow.workflow_root.rglob(WORKFLOW_ENTRYPOINT)
            if entry.parent != workflow.workflow_root
        }
    files: list[tuple[Path, str]] = []
    for path in sorted(workflow.workflow_root.rglob("*")):
        relative = path.relative_to(workflow.workflow_root).as_posix()
        if nested and any(path == folder or folder in path.parents for folder in nested):
            continue
        if relative in LEGACY_WORKFLOW_IGNORES and relative != ignore_path.name:
            continue
        if _is_ignored(relative, path.is_dir(), patterns):
            continue
        if path.is_symlink():
            raise RattishBundleError(f"Workflow bundle cannot include symbolic link: {relative}")
        if path.is_file():
            _validate_bundle_path(relative)
            files.append(
                (path, WORKFLOW_IGNORE if relative in LEGACY_WORKFLOW_IGNORES else relative)
            )
    if WORKFLOW_ENTRYPOINT not in {relative for _, relative in files}:
        raise RattishBundleError(f"{WORKFLOW_IGNORE} excludes required {WORKFLOW_ENTRYPOINT}")
    return files


def _read_ignore_patterns(path: Path) -> tuple[tuple[str, bool], ...]:
    if not path.is_file():
        return ()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as exc:
        raise RattishBundleError(f"Could not read {path}: {exc}") from exc
    return _parse_ignore_patterns(lines)


def _parse_ignore_patterns(lines: Iterable[str]) -> tuple[tuple[str, bool], ...]:
    patterns: list[tuple[str, bool]] = []
    for raw in lines:
        line = raw.rstrip()
        if not line or line.lstrip().startswith("#"):
            continue
        negated = line.startswith("!")
        pattern = line[1:] if negated else line
        if pattern:
            patterns.append((pattern.replace("\\", "/"), negated))
    return tuple(patterns)


def _is_ignored(relative: str, is_directory: bool, patterns: tuple[tuple[str, bool], ...]) -> bool:
    ignored = False
    for pattern, negated in patterns:
        directory_pattern = pattern.endswith("/")
        normalized = pattern.lstrip("/").rstrip("/")
        if not normalized:
            continue
        path_parts = PurePosixPath(relative).parts
        pattern_parts = PurePosixPath(normalized).parts
        if "/" in normalized:
            path_candidates = [path_parts]
            if directory_pattern:
                path_candidates = [path_parts[:index] for index in range(1, len(path_parts) + 1)]
                if not is_directory:
                    path_candidates = path_candidates[:-1]
            matched = any(
                match_path_parts(candidate, pattern_parts) for candidate in path_candidates
            )
        else:
            segment_candidates = (
                path_parts if is_directory or not directory_pattern else path_parts[:-1]
            )
            matched = any(fnmatch.fnmatchcase(part, normalized) for part in segment_candidates)
        if matched:
            ignored = not negated
    return ignored


def _validate_bundle_path(name: str) -> None:
    """Require one portable relative spelling before joining a native path."""
    safe = PurePosixPath(name)
    if (
        not name
        or not safe.parts
        or safe.is_absolute()
        or ".." in safe.parts
        or safe.as_posix() != name
        or any(character in name for character in '\\:<>"|?*')
        or any(ord(character) < 32 for character in name)
        or any(
            part.endswith((".", " "))
            or part.partition(".")[0].rstrip(" ").upper() in _WINDOWS_DEVICES
            for part in safe.parts
        )
    ):
        raise RattishBundleError(f"Unsafe workflow bundle path: {name}")


@contextmanager
def _open_validated_bundle(
    bundle_path: Path,
    limits: ResourceLimits,
) -> Iterator[zipfile.ZipFile]:
    path = bundle_path.expanduser().resolve()
    try:
        with open_binary_input(path) as source:
            if os.fstat(source.fileno()).st_size > limits.max_bundle_compressed_bytes:
                raise RattishBundleError("Workflow bundle exceeds the compressed size limit")
            with zipfile.ZipFile(source) as archive:
                _validate_archive(archive, limits)
                yield archive
    except (OSError, zipfile.BadZipFile, EOFError, zlib.error, lzma.LZMAError) as exc:
        raise RattishBundleError(f"Invalid .raticode bundle: {exc}") from exc


def _validate_archive(archive: zipfile.ZipFile, limits: ResourceLimits) -> None:
    infos = archive.infolist()
    if len(infos) > limits.max_bundle_entries:
        raise RattishBundleError("Workflow bundle contains too many files")
    _validate_bundle_path_collisions(info.filename for info in infos)
    names: set[str] = set()
    total = 0
    for info in infos:
        name = info.filename
        _validate_bundle_path(name)
        if info.orig_filename != name or name in names:
            raise RattishBundleError(f"Unsafe workflow bundle path: {name}")
        if stat.S_ISLNK(info.external_attr >> 16):
            raise RattishBundleError(f"Workflow bundle contains symbolic link: {name}")
        if info.flag_bits & (0x01 | 0x40):
            raise RattishBundleError(f"Workflow bundle contains encrypted file: {name}")
        if info.flag_bits & 0x20:
            raise RattishBundleError(f"Workflow bundle contains unsupported patched file: {name}")
        if info.compress_type not in {
            zipfile.ZIP_STORED,
            zipfile.ZIP_DEFLATED,
        }:
            # ZipExtFile's BZIP2/LZMA paths decompress without an output limit,
            # so forged size headers can bypass the expanded-size checks.
            raise RattishBundleError(f"Workflow bundle uses unsupported compression: {name}")
        if info.file_size > limits.max_bundle_entry_bytes:
            raise RattishBundleError(f"Workflow bundle file exceeds size limit: {name}")
        total += info.file_size
        if total > limits.max_bundle_total_uncompressed_bytes:
            raise RattishBundleError("Workflow bundle exceeds the expanded size limit")
        if (
            info.compress_size
            and info.file_size / info.compress_size > limits.max_bundle_compression_ratio
        ):
            raise RattishBundleError(f"Workflow bundle compression ratio is unsafe: {name}")
        names.add(name)


def _validate_bundle_path_collisions(names: Iterable[str]) -> None:
    """Keep files and implied directories distinct on case-insensitive filesystems."""
    spellings: dict[str, str] = {}
    files: set[str] = set()
    directories: set[str] = set()
    for name in names:
        _validate_bundle_path(name)
        parts = PurePosixPath(name).parts
        for length in range(1, len(parts) + 1):
            spelling = "/".join(parts[:length])
            key = spelling.casefold()
            previous = spellings.setdefault(key, spelling)
            is_file = length == len(parts)
            if previous != spelling or key in files or (is_file and key in directories):
                raise RattishBundleError(f"Colliding workflow bundle paths: {previous}, {name}")
            (files if is_file else directories).add(key)


def _manifest_name(archive: zipfile.ZipFile) -> str:
    names = set(archive.namelist()).intersection({BUNDLE_MANIFEST, *LEGACY_BUNDLE_FORMATS})
    if len(names) != 1:
        raise RattishBundleError("Workflow bundle must contain exactly one supported manifest")
    return names.pop()


def _read_manifest(archive: zipfile.ZipFile, limits: ResourceLimits) -> dict[str, Any]:
    try:
        manifest_name = _manifest_name(archive)
        info = archive.getinfo(manifest_name)
        if info.file_size > limits.max_bundle_metadata_bytes:
            raise RattishBundleError("Workflow bundle manifest exceeds the size limit")
        with archive.open(info) as source:
            manifest = json.loads(source.read(info.file_size + 1).decode("utf-8"))
    except (KeyError, UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise RattishBundleError("Workflow bundle has no valid manifest") from exc
    pending: list[tuple[Any, int]] = [(manifest, 0)]
    while pending:
        value, depth = pending.pop()
        if depth > 64:
            raise RattishBundleError("Workflow bundle manifest nesting is too deep")
        if isinstance(value, dict):
            pending.extend((item, depth + 1) for item in value.values())
        elif isinstance(value, list):
            pending.extend((item, depth + 1) for item in value)
    if (
        not isinstance(manifest, dict)
        or manifest.get("format") != (LEGACY_BUNDLE_FORMATS.get(manifest_name, "raticode-workflow"))
        or manifest.get("version") != BUNDLE_VERSION
        or not isinstance(manifest.get("workflowId"), str)
        or not isinstance(manifest.get("workflowName"), str)
        or not isinstance(manifest.get("files"), list)
        or not all(isinstance(item, str) for item in manifest["files"])
    ):
        raise RattishBundleError("Workflow bundle manifest is invalid or unsupported")
    return manifest
