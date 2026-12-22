"""On-disk storage policy for registered Rattish workflows."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import TYPE_CHECKING

from gofer.utils.atomic_output import (
    atomic_binary_output,
    mkdir_without_links,
    open_binary_input,
    scandir_without_links,
    unlink_without_links,
)

if TYPE_CHECKING:
    from gofer.rattish.workspaces import RegistrySnapshot


def registered_workflow_root(
    workflow_id: str,
    registry_dir: Path,
    *,
    registry: RegistrySnapshot | None = None,
) -> Path | None:
    """Return the canonical workspace for a registered workflow ID.

    Only workflows in a project's .raticode folder own one. A workflow found elsewhere in
    a project returns None, so its builds, run records and agent memory go to the app's
    data folder instead of the project's source tree. registry is a listing already taken
    for this request; without one the registry is read here.
    """
    from gofer.rattish.workspaces import RattishWorkspaceError, find_registered_workflow

    try:
        workflow = (
            registry.find(workflow_id)
            if registry is not None
            else find_registered_workflow(workflow_id, registry_dir=registry_dir)
        )
    except RattishWorkspaceError:
        return None
    if not workflow.managed:
        # Found elsewhere in the project: its run files stay in the app's data folder.
        return None
    return workflow.workflow_root.expanduser().resolve()


def registered_source_root(
    source_path: Path,
    registry_dir: Path,
    *,
    registry: RegistrySnapshot | None = None,
) -> Path | None:
    """Return the canonical workspace when source_path is a registered entrypoint.

    registry is a listing already taken for this request; without one the registry
    is read here.
    """
    from gofer.rattish.workspaces import RattishWorkspaceError, RegistrySnapshot

    resolved_source = source_path.expanduser().resolve()
    if registry is None:
        try:
            registry = RegistrySnapshot.read(registry_dir)
        except RattishWorkspaceError:
            return None
    workflow = registry.by_entrypoint.get(resolved_source)
    if workflow is None or not workflow.managed:
        # Found elsewhere in the project: its run files stay in the app's data folder.
        return None
    return workflow.workflow_root.expanduser().resolve()


def workflow_owned_directory(
    workflow_id: str,
    registry_dir: Path,
    directory: str,
    *,
    registry: RegistrySnapshot | None = None,
) -> Path | None:
    """Return a directory below the registered workflow workspace."""
    root = registered_workflow_root(workflow_id, registry_dir, registry=registry)
    return root / directory if root is not None else None


def migrate_legacy_directory(source: Path, destination: Path) -> None:
    """Move an old app-data directory into a registered workflow workspace."""
    if not source.exists():
        return
    try:
        # Both roots can live in user-editable projects. Copy through pinned,
        # link-free paths and publish exclusively so a concurrent migration
        # cannot overwrite a newer destination record.
        with scandir_without_links(source) as entries:
            mkdir_without_links(destination)
            for entry in entries:
                path = source / entry.name
                target = destination / entry.name
                if entry.is_dir(follow_symlinks=False):
                    migrate_legacy_directory(path, target)
                elif entry.is_file(follow_symlinks=False):
                    try:
                        with open_binary_input(path) as input_file:
                            metadata = os.fstat(input_file.fileno())
                            # Preserve the age used by log ordering and retention.
                            with atomic_binary_output(
                                target,
                                exclusive=True,
                                timestamps_ns=(metadata.st_atime_ns, metadata.st_mtime_ns),
                            ) as output:
                                shutil.copyfileobj(input_file, output, 1024 * 1024)
                        unlink_without_links(path)
                    except FileExistsError:
                        continue
        unlink_without_links(source, directory=True)
    except OSError:
        return
