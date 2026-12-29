"""What the workflow list says about each workflow, kept while its file is unchanged.

The desktop window reads the list at launch and every 2 seconds. Compiling each workflow
for it, even from the compiled files, took about 3 s of Python at launch and 0.3 s on
every read with 112 workflows, and other requests waited for Python meanwhile.

A summary is reused only while its registration, the stamp of its ``workflow.rattish``
(inode, size, modification and change times) and the installed schemas and contracts are
the ones it was made from. A workflow that calls others or names a schema file is never
kept, since those files can change alone. Nor is a failure to read or write a file, except
a file that isn't there. A file changed within the last ``SETTLED_SECONDS`` isn't kept yet:
on a disk with coarse times another edit could leave the same stamp.

Summaries are also saved in the data folder for the next launch. They count only for the
same Raticode version, compiler and installed files. Running, opening or editing a
workflow never reads them.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import OrderedDict
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from gofer.rattish import compiler
from gofer.rattish.artifacts import (
    AssetIdentity,
    CompilationAssets,
    RattishArtifactError,
    may_read_other_files,
)
from gofer.rattish.workspaces import RegisteredWorkflow
from gofer.utils.atomic_output import replace_file
from gofer.utils.logging import get_logger
from gofer.utils.version import installed_version

log = get_logger(__name__)

SUMMARIES_FILE = "workflow-summaries.json"
# Raise it when WorkflowSummary's fields or what they hold change.
SUMMARIES_VERSION = 1
SETTLED_SECONDS = 2.0
# Far above any real registry: a list longer than this would miss on every read.
SUMMARY_LIMIT = 4096

# Inode, size, modification and change time.
SourceStamp = tuple[int, ...]
# The stamp of a file that isn't there.
MISSING: SourceStamp = ()


@dataclass(frozen=True, slots=True)
class WorkflowSummary:
    name: str
    managed: bool
    node_count: int = 0
    route_count: int = 0
    inputs: dict[str, Any] = field(default_factory=dict)
    validation_error: str | None = None


@dataclass(frozen=True, slots=True)
class _Kept:
    stamp: SourceStamp
    installed: AssetIdentity
    summary: WorkflowSummary


_kept: OrderedDict[tuple[Path, RegisteredWorkflow], _Kept] = OrderedDict()
# Each data folder's saved file as last read or written, one record per workflow, and the
# installed files it counts for.
_saved: dict[Path, tuple[AssetIdentity, dict[str, dict[str, Any]]]] = {}
# Data folders with a summary the saved file doesn't have yet.
_unsaved: set[Path] = set()
_lock = threading.Lock()


def source_stamp(workflow: RegisteredWorkflow) -> SourceStamp | None:
    """What the workflow's file looks like now, or None when it can't be told."""
    if workflow.entrypoint.suffix != ".rattish":
        # Reading an older workflow.rad renames it.
        return None
    try:
        stat = workflow.entrypoint.stat()
    except FileNotFoundError:
        return MISSING
    except OSError:
        return None
    return (stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


def recall(
    data_dir: Path,
    workflow: RegisteredWorkflow,
    stamp: SourceStamp | None,
    assets: CompilationAssets,
) -> WorkflowSummary | None:
    """The summary made from exactly this file and registration, if there is one."""
    installed = _installed(assets)
    if stamp is None or installed is None:
        return None
    key = (data_dir, workflow)
    with _lock:
        kept = _kept.get(key)
        if kept is not None and kept.stamp == stamp and kept.installed == installed:
            _kept.move_to_end(key)
            return kept.summary
    record = _saved_records(data_dir, installed).get(_record_key(workflow))
    if record is None or record["stamp"] != list(stamp):
        return None
    summary = WorkflowSummary(**record["summary"])
    _keep(key, _Kept(stamp, installed, summary))
    return summary


def remember(
    data_dir: Path,
    workflow: RegisteredWorkflow,
    stamp: SourceStamp | None,
    assets: CompilationAssets,
    summary: WorkflowSummary,
) -> None:
    """Keep a summary made after ``stamp`` was taken, unless its file may still change."""
    installed = _installed(assets)
    if stamp is None or installed is None:
        return
    if stamp:
        changed = max(stamp[2], stamp[3]) / 1e9
        if time.time() - changed < SETTLED_SECONDS or may_read_other_files(workflow.entrypoint):
            return
    if source_stamp(workflow) == stamp:
        _keep((data_dir, workflow), _Kept(stamp, installed, summary))
        with _lock:
            _unsaved.add(data_dir)


def save(
    data_dir: Path, workflows: Iterable[RegisteredWorkflow], assets: CompilationAssets
) -> None:
    """Save the listed workflows' summaries when one is new or changed, or one was removed."""
    installed = _installed(assets)
    if installed is None:
        return
    listed = {_record_key(workflow): workflow for workflow in workflows}
    # A deleted workflow's name, paths and inputs don't stay in the file.
    removed = _saved_records(data_dir, installed).keys() - listed.keys()
    records: dict[str, dict[str, Any]] = {}
    with _lock:
        if not removed and data_dir not in _unsaved:
            return
        _unsaved.discard(data_dir)
        for key, workflow in listed.items():
            kept = _kept.get((data_dir, workflow))
            if kept is not None and kept.installed == installed:
                records[key] = {
                    "stamp": list(kept.stamp),
                    "summary": asdict(kept.summary),
                }
    try:
        document = {"made_with": _made_with(installed), "workflows": records}
        replace_file(_summaries_path(data_dir), json.dumps(document).encode("utf-8"))
    except OSError as exc:
        # The next launch compiles them again; this process has them in memory.
        log.debug("Couldn't save the workflow list for the next launch: %s", exc)
    with _lock:
        _saved[data_dir] = (installed, records)


def _keep(key: tuple[Path, RegisteredWorkflow], kept: _Kept) -> None:
    with _lock:
        _kept[key] = kept
        _kept.move_to_end(key)
        while len(_kept) > SUMMARY_LIMIT:
            _kept.popitem(last=False)


def _installed(assets: CompilationAssets) -> AssetIdentity | None:
    try:
        return assets.installed_identity
    except (OSError, RattishArtifactError):
        # Compiling reports what is missing.
        return None


def _summaries_path(data_dir: Path) -> Path:
    return data_dir / "radish" / SUMMARIES_FILE


def _record_key(workflow: RegisteredWorkflow) -> str:
    return json.dumps(
        [
            workflow.workflow_id,
            workflow.name,
            str(workflow.project_root),
            str(workflow.workflow_root),
            str(workflow.entrypoint),
        ]
    )


def _saved_records(data_dir: Path, installed: AssetIdentity) -> dict[str, dict[str, Any]]:
    """The records an earlier process saved, read from disk once per data folder."""
    with _lock:
        saved = _saved.get(data_dir)
    if saved is not None and saved[0] == installed:
        return saved[1]
    try:
        document = json.loads(_summaries_path(data_dir).read_bytes())
        records = document["workflows"] if document["made_with"] == _made_with(installed) else {}
        for record in records.values():
            WorkflowSummary(**record["summary"])
            if not isinstance(record["stamp"], list):
                raise TypeError("stamp")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        records = {}
    with _lock:
        _saved[data_dir] = (installed, records)
    return records


@lru_cache(maxsize=2)
def _made_with(installed: AssetIdentity) -> str:
    """Fingerprint of the app, the compiler and the installed files' contents.

    Contents rather than identities: a packaged app unpacks them again on each launch.
    A source checkout keeps its version while the compiler's code changes, so that code
    counts too; a packaged app has no source files and goes by its version.
    """
    digest = hashlib.sha256(
        json.dumps(
            [SUMMARIES_VERSION, installed_version(), compiler.RATTISH_COMPILER_VERSION]
        ).encode()
    )
    code = sorted(Path(compiler.__file__).parent.glob("*.py"))
    for path in [*(path for path, *_ in installed), *code]:
        content = path.read_bytes()
        digest.update(f"\n{path.parent.name}/{path.name} {len(content)}\n".encode())
        digest.update(content)
    return digest.hexdigest()
