"""Persistent, local-first Second Brain workspace service.

Portable research metadata lives in each writable brain. Search indexes, model
weights, task receipts, grants and provider credentials stay in application data.
"""

from __future__ import annotations

import copy
import hashlib
import importlib
import importlib.util
import json
import logging
import os
import posixpath
import re
import secrets
import shutil
import sqlite3
import sys
import threading
import uuid
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from html import escape
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple
from urllib.parse import unquote, urlparse

if TYPE_CHECKING:
    from gofer.core.agent import AgentResult
    from gofer.core.provider_profiles import ResolvedProviderSettings


from gofer.core.sqlite_busy import database_busy
from gofer.ui.brain_backups import (
    backup_settings,
    backup_warning,
    probe_folder,
    validate_backup,
)
from gofer.ui.brain_documents import (
    EXTENSIONS,
    MAX_ENTRIES,
    MAX_MANIFEST,
    checked_archive,
    extract,
    html_reader_stale,
    nearby_pictures,
    ocr_pdf,
    preview_html,
    quote_selector,
    read_source,
    reanchor,
    safe_relative,
    source_path,
    validate_portable,
    validate_settings,
)
from gofer.ui.brain_folders import (
    LEFT_OUT_REFUSAL,
    LIST_AFTER,
    apply_rule,
    checked_rules,
    is_left_out,
    left_out_folder,
    lowered_folder,
)
from gofer.ui.brain_origin import (
    ORIGIN_AUTHORED,
    ORIGIN_IMPORTED,
    archive_names,
    is_archive_attachment,
)
from gofer.ui.brain_pdf import PdfReaderNotStarted
from gofer.ui.brain_summaries import (
    apply_summary,
    checked_summary,
    clean_summary,
    file_summary,
    summary_stale,
)
from gofer.ui.report_links import LinkCheck, RealPaths
from gofer.utils.atomic_output import atomic_binary_output, open_binary_input
from gofer.utils.git_pointer import gitfile_folder
from gofer.utils.instants import stored_instant
from gofer.utils.logging import RepeatingFailure
from gofer.utils.paths import restrict_to_owner
from gofer.utils.sql_ids import rows_for_ids

log = logging.getLogger(__name__)

KINDS = (
    "documents",
    "collections",
    "savedSearches",
    "reports",
    "citations",
    "jobs",
    "projects",
    "topics",
)

# Tables whose rows the library snapshot shows. A write to any of them moves the
# library revision, so polls that already have the current one skip the snapshot.
REVISED_TABLES = frozenset({"brains", "entities", "tasks", "preferences"})
# Bump to scan every indexed brain once more after the origin rules change.
ORIGIN_LABELS = 1
_WRITE_ACTIONS = frozenset({sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE})
# Library health's filesystem checks (link targets, folder permissions) are reused
# for this long unless Library health opens or a scan finishes.
HEALTH_RECHECK_SECONDS = 60.0
# How long a library connection waits for another writer before "database is locked".
BUSY_TIMEOUT = 30.0
# How long the background check waits for another writer when it starts a refresh. It holds
# the library's lock while it waits, and it looks again in 15 seconds, so it gives up early.
REFRESH_BUSY_TIMEOUT = 1.0
# Report records save_note couldn't store because the library was busy. The desktop's
# background check stores them (BrainLibrary.apply_pending_reports).
PENDING_REPORTS = "pending-reports"
# Exact search ranks a document by the sum of its best few passage scores, with a
# title match counting this many times a match in the passage text.
BEST_PASSAGES = 3
TITLE_WEIGHT = 5.0
# Exact search lifts recent documents a little: its first RECENCY_WINDOW documents are
# ranked again by 1/(RANK_FUSION_K + match rank) + RECENCY_WEIGHT/(RANK_FUSION_K +
# recency rank), so match scores and dates are never compared directly. The weight was
# tuned on 861 requests from Rem's task history (scripts/brain-search-test-set.py): 0.6 to
# 0.7 raised top-5 and MRR for both task prompts and Rem's own searches; 1.0 and above
# lowered task-prompt top-5.
RECENCY_WINDOW = 30
RECENCY_WEIGHT = 0.7
RANK_FUSION_K = 60


def now() -> str:
    return datetime.now(UTC).isoformat()


def appeared_at(dates: Mapping[str, Any] | None) -> datetime | None:
    """When a document appeared: the earlier of its added and modified dates."""
    times = []
    for key in ("added", "modified"):
        value = (dates or {}).get(key)
        parsed = stored_instant(value) if isinstance(value, str) else None
        if parsed:
            times.append(parsed)
    return min(times) if times else None


def _shared_ranks(values: Mapping[str, Any]) -> dict[str, int]:
    """1-based ranks, highest value first; equal values share the better rank."""
    ordered = sorted(values.values(), reverse=True)
    first: dict[Any, int] = {}
    for rank, value in enumerate(ordered, start=1):
        first.setdefault(value, rank)
    return {key: first[value] for key, value in values.items()}


def recency_lift(
    doc_ids: Sequence[str],
    match_scores: Mapping[str, float],
    appeared: Mapping[str, datetime | None],
    weight: float | None = None,
) -> list[str]:
    """Documents in match order with the first RECENCY_WINDOW ranked again for recency.

    Each of those documents scores 1/(k + match rank) + weight/(k + recency rank), k = 60.
    The recency rank orders the window by the day of ``appeared``, newest first; documents
    from the same day share a rank, and documents with no date rank after the dated ones.
    Equal match scores share a match rank, so of two equal matches the newer lists first.
    Documents past the window keep their order.
    """
    weight = RECENCY_WEIGHT if weight is None else weight
    window = list(dict.fromkeys(doc_ids))[:RECENCY_WINDOW]
    if len(window) < 2 or weight <= 0:
        return list(doc_ids)
    match = _shared_ranks({doc_id: match_scores.get(doc_id, 0.0) for doc_id in window})
    # Recency counts whole days (UTC), so files copied or cloned together a moment apart
    # share a rank instead of being ordered by noise.
    days = {}
    for doc_id in window:
        time_value = appeared.get(doc_id)
        days[doc_id] = time_value.astimezone(UTC).date().toordinal() if time_value else -1
    recency = _shared_ranks(days)
    place = {doc_id: index for index, doc_id in enumerate(window)}
    lifted = sorted(
        window,
        key=lambda doc_id: (
            -(1 / (RANK_FUSION_K + match[doc_id]) + weight / (RANK_FUSION_K + recency[doc_id])),
            place[doc_id],
        ),
    )
    chosen = set(window)
    return lifted + [doc_id for doc_id in doc_ids if doc_id not in chosen]


def identifier(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


def encode(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def lighten(doc: dict[str, Any]) -> None:
    """Swap a snapshot document's passages and stored history for their sizes.

    The view keeps passages in its own cache keyed by document version and fetches
    them with the ``passages`` action, so a poll after one change no longer carries
    every document's text.
    """
    blocks = doc.pop("blocks", None) or []
    versions = doc.pop("versions", None) or []
    doc["passageCount"] = len(blocks)
    doc["versionCount"] = len(versions)
    # Bytes of the stored history as the backup dialog estimates it.
    doc["historySize"] = (
        len(json.dumps(versions, ensure_ascii=False, separators=(",", ":")).encode())
        if versions
        else 0
    )


def write_json(path: Path, value: Any) -> None:
    with atomic_binary_output(path) as handle:
        handle.write(encode(value).encode("utf-8"))


# Whether a database error means another connection held the library too long.
library_busy = database_busy


def queue_pending_report(folder: Path, report: dict[str, Any]) -> Path:
    """Keep a report record the library couldn't store, for its background check.

    `folder` is the library's data folder (BrainLibrary.folder). The file is private
    to this account: it holds the report's question and cited passages.
    """
    pending = folder / PENDING_REPORTS
    pending.mkdir(mode=0o700, parents=True, exist_ok=True)
    if sys.platform != "win32":
        pending.chmod(0o700)
    path = pending / f"{report['id']}.json"
    with atomic_binary_output(path, exclusive=True) as handle:
        handle.write(encode({"version": 1, "report": report}).encode("utf-8"))
    return path


def pending_reports(folder: Path) -> list[tuple[Path, dict[str, Any] | None]]:
    """Queued report records, oldest first; None for a file that can't be read."""
    pending = folder / PENDING_REPORTS
    try:
        files = sorted(
            (path for path in pending.iterdir() if path.suffix == ".json" and path.is_file()),
            key=lambda path: (path.stat().st_mtime_ns, path.name),
        )
    except OSError:
        return []
    found: list[tuple[Path, dict[str, Any] | None]] = []
    for path in files:
        try:
            with open_binary_input(path) as handle:
                body = json.loads(handle.read(MAX_MANIFEST))
            report = body["report"] if body.get("version") == 1 else None
            if not isinstance(report, dict) or not all(
                isinstance(report.get(key), str)
                for key in ("id", "brainId", "artifactPath", "outputHash")
            ):
                report = None
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            report = None
        found.append((path, report))
    return found


def default_settings(metadata: str = "portable") -> dict[str, Any]:
    return {
        "metadata": metadata,
        "semantic": False,
        "embeddings": "local",
        "allowCloud": False,
        "formats": {"markdown": True, "html": True, "text": True, "pdf": True, "ocr": False},
        "ocrLanguage": "eng",
        "obsidian": True,
        "zotero": False,
    }


EVIDENCE_FIELDS = ("docId", "blockId", "version", "quote")
# How many passage IDs an evidence error names.
CANDIDATE_LIMIT = 8


def locate_quote(doc: dict[str, Any], blocks: dict[str, str], quote: str) -> str:
    """The ID of the one passage in `blocks` that contains `quote` exactly.

    Zero or several matches raise an error that names the candidate passages: the
    passages that contain the quote, or the closest ones by shared words.
    """
    matches = [block_id for block_id, text in blocks.items() if quote in text]
    if len(matches) == 1:
        return matches[0]
    title = doc.get("title") or doc.get("path") or doc.get("id", "")
    if matches:
        shown = ", ".join(matches[:CANDIDATE_LIMIT])
        extra = len(matches) - CANDIDATE_LIMIT
        more = f" and {extra} more" if extra > 0 else ""
        raise ValueError(
            f"The quote appears in {len(matches)} passages of “{title}”: {shown}{more}. "
            "Add the blockId of the passage you mean, or quote more of it."
        )
    words = set(re.findall(r"\w+", quote.casefold()))
    scored = sorted(
        (
            (-len(words & set(re.findall(r"\w+", text.casefold()))), index, block_id)
            for index, (block_id, text) in enumerate(blocks.items())
        ),
    )
    closest = [block_id for score, _, block_id in scored[:3] if score < 0]
    hint = f" Closest passages: {', '.join(closest)}." if closest else ""
    raise ValueError(
        f"No passage of “{title}” contains the quote exactly.{hint} Copy the quote from "
        "read_note without changing it."
    )


def evidence_entry(reference: Any) -> dict[str, str]:
    """An evidence entry with only the known fields, each a string; raises when malformed."""
    if not isinstance(reference, dict):
        raise ValueError("An evidence entry must be an object with docId and quote")
    extra = sorted(set(reference) - set(EVIDENCE_FIELDS))
    if extra:
        raise ValueError(f"Unknown evidence field: {', '.join(extra)}")
    entry = {key: reference[key] for key in EVIDENCE_FIELDS if reference.get(key) is not None}
    if any(not isinstance(value, str) for value in entry.values()):
        raise ValueError("Evidence fields must be text")
    if not entry.get("docId"):
        raise ValueError("An evidence entry needs the docId that read_note returned")
    if not entry.get("quote"):
        raise ValueError("An evidence entry needs the exact quote it cites")
    return entry


def evidence_reply(citations: list[dict[str, Any]], marks: list[dict[str, Any]]) -> dict[str, Any]:
    """What a save tool adds to its reply: each evidence entry's mark, and a summary."""
    if not marks:
        return {}
    rejected = sum(mark["status"] == "rejected" for mark in marks)
    if not rejected:
        return {"evidence": marks}
    return {
        "evidence": marks,
        "note": (
            f"Saved with {len(citations)} of {len(marks)} citations. {rejected} evidence "
            f"{'entry was' if rejected == 1 else 'entries were'} left out; each one's error "
            "says why. Fix them and save a new copy to keep every citation."
        ),
    }


# The record kinds that can hold evidence, the only ones ``evidence_references`` reads.
EVIDENCE_KINDS = ("citations", "reports", "collections")


def evidence_references(library: dict[str, Any]) -> list[dict[str, Any]]:
    references = list(library.get("citations", []))
    references += [item for report in library.get("reports", []) for item in report["citations"]]
    references += [
        item
        for collection in library.get("collections", [])
        for section in collection["sections"]
        for item in section["items"]
    ]
    for collection in library.get("collections", []):
        for field in ("comparison", "comparisonDraft"):
            comparison = collection.get(field) or {}
            references += [
                cell for row in comparison.get("rows", []) for cell in row["cells"].values() if cell
            ]
            references += [
                side
                for conflict in comparison.get("conflicts", [])
                for side in (conflict["left"], conflict["right"])
            ]
    return references


def linked_path(doc: dict[str, Any], link: str) -> str:
    return safe_relative(
        posixpath.normpath(posixpath.join(doc["folder"], unquote(link.split("#")[0])))
    )


@dataclass(frozen=True)
class LinkTargets:
    """A brain's present documents, keyed the three ways a link can name one."""

    by_path: dict[str, list[dict[str, Any]]]
    # Markdown files by their path without ".md", for links written without it.
    by_md_path: dict[str, list[dict[str, Any]]]
    by_stem: dict[str, list[dict[str, Any]]]


def link_targets(documents: list[dict[str, Any]]) -> LinkTargets:
    targets = LinkTargets({}, {}, {})
    for item in documents:
        if item.get("missing"):
            continue
        path = item["path"]
        targets.by_path.setdefault(path, []).append(item)
        if path.endswith(".md"):
            targets.by_md_path.setdefault(path[: -len(".md")], []).append(item)
        targets.by_stem.setdefault(Path(path).stem, []).append(item)
    return targets


def linked_document(doc: dict[str, Any], link: str, targets: LinkTargets) -> str | None:
    try:
        # Web addresses and in-page anchors never name a document in the brain.
        if link.startswith("#") or urlparse(link).scheme:
            return None
        relative = linked_path(doc, link)
    except ValueError:
        return None
    # Vault links may be rooted at the brain rather than at the document folder.
    vault_relative = link.split("#", 1)[0]
    matches = targets.by_path.get(relative) or targets.by_path.get(vault_relative, [])
    if not matches and not Path(link).suffix:
        # A document named more than one way still counts once.
        found = {
            id(item): item
            for item in (
                *targets.by_md_path.get(relative, []),
                *targets.by_md_path.get(vault_relative, []),
                *(targets.by_stem.get(link, []) if "/" not in link else []),
            )
        }
        matches = list(found.values())
    return matches[0]["id"] if len(matches) == 1 else None


def git_folder(root: Path) -> Path | None:
    """Return the brain's Git folder, following a ``.git`` file to a separate one."""
    marker = root / ".git"
    try:
        if marker.is_dir():
            return marker
        named = gitfile_folder(marker)
        if named is None:
            return None
        folder = named.resolve()
        # Only a real Git folder (or a worktree's): a .git file pointing at some other
        # folder must never get its permissions changed.
        real = (folder / "HEAD").is_file() and (
            (folder / "objects").is_dir() or (folder / "commondir").is_file()
        )
    except OSError:
        return None
    return folder if real else None


def open_to_others(root: Path) -> list[dict[str, Any]]:
    """List the brain folder and its Git folder when other accounts can read them.

    A Git folder inside a private brain folder is unreachable, so it only counts when
    the brain folder is open too or the Git folder lives elsewhere. Windows has no
    POSIX modes to check.
    """
    if sys.platform == "win32":
        return []
    try:
        mode = root.stat().st_mode & 0o777
    except OSError:
        return []
    found = []
    if mode & 0o077:
        found.append({"part": "folder", "path": str(root), "mode": mode})
    git = git_folder(root)
    if git is not None:
        try:
            git_mode = git.stat().st_mode & 0o777
        except OSError:
            git_mode = 0
        if git_mode & 0o077 and (mode & 0o077 or not git.is_relative_to(root)):
            found.append({"part": "git", "path": str(git), "mode": git_mode})
    return found


def restrict_brain(root: Path) -> list[dict[str, Any]]:
    """Apply the owner-only folder rule to a brain and its separate Git folder.

    Returns what other accounts can still read, such as a folder another account owns.
    """
    for item in open_to_others(root):
        restrict_to_owner(Path(item["path"]))
    return open_to_others(root)


def disk_fingerprint(root: Path, relative: str) -> str | None:
    """A brain file's scan fingerprint as it is now, or None when it isn't a plain file."""
    try:
        path = source_path(root, relative)
        if path.is_symlink() or not path.is_file():
            return None
        info = path.stat()
    except (OSError, ValueError):
        return None
    return f"{info.st_mtime_ns}:{info.st_size}"


def search_passages(doc: dict[str, Any]) -> list[tuple[str, str, str]]:
    """A document's search passages (block ID, title, text), none when left out of search."""
    if doc["extraction"] != "ready" or doc.get("excluded"):
        return []
    return [(block["id"], doc["title"], block["text"]) for block in doc["blocks"]]


class Published(NamedTuple):
    """What publishing a scan wrote: document rows, rows removed, passage sets redone."""

    written: list[str]
    deleted: list[str]
    passages: list[str]

    def __bool__(self) -> bool:
        return bool(self.written or self.deleted or self.passages)


def publish_documents(
    db: sqlite3.Connection, brain_id: str, documents: list[dict[str, Any]]
) -> Published:
    """Make a brain's stored documents and search passages match a scan's documents.

    A row is written only when its encoded body differs from the stored one, and a
    document's passages only when they differ from the passages stored for it, so a
    scan that found nothing new writes nothing. Rows the scan no longer has are removed.
    Run inside the publishing transaction.
    """
    stored = {
        str(row[0]): str(row[1])
        for row in db.execute(
            "SELECT id,body FROM entities WHERE kind='documents' AND brain=?", (brain_id,)
        )
    }
    passages: dict[str, list[tuple[str, str, str]]] = {}
    for row in db.execute(
        "SELECT doc,block,title,content FROM passages WHERE brain=? ORDER BY rowid", (brain_id,)
    ):
        passages.setdefault(str(row[0]), []).append((row[1], row[2], row[3]))
    result = Published([], [], [])
    present = set()
    for doc in documents:
        present.add(doc["id"])
        body = encode(doc)
        previous = stored.get(doc["id"])
        if previous is None:
            db.execute(
                "INSERT INTO entities VALUES('documents',?,?,?)", (doc["id"], brain_id, body)
            )
            result.written.append(doc["id"])
        elif previous != body:
            db.execute(
                "UPDATE entities SET body=? WHERE kind='documents' AND id=?", (body, doc["id"])
            )
            result.written.append(doc["id"])
        wanted = search_passages(doc)
        if passages.get(doc["id"], []) != wanted:
            db.execute("DELETE FROM passages WHERE brain=? AND doc=?", (brain_id, doc["id"]))
            db.executemany(
                "INSERT INTO passages VALUES(?,?,?,?,?)",
                [(brain_id, doc["id"], *passage) for passage in wanted],
            )
            result.passages.append(doc["id"])
    for doc_id in stored.keys() - present:
        db.execute("DELETE FROM entities WHERE kind='documents' AND id=?", (doc_id,))
        result.deleted.append(doc_id)
    for doc_id in passages.keys() - present:
        db.execute("DELETE FROM passages WHERE brain=? AND doc=?", (brain_id, doc_id))
        result.passages.append(doc_id)
    return result


def merge_stored(
    root: Path,
    scanned: set[str],
    touched: list[dict[str, Any]],
    stored: list[dict[str, Any]],
    left_out: Iterable[str] = (),
) -> tuple[dict[str, tuple[str, bool]], set[str]]:
    """Fold the rows another process published during a scan into the scan's documents.

    ``touched`` is changed in place; ``stored`` is the brain's rows read inside the
    publish transaction, ``scanned`` the paths this scan listed.

    - A document the scan found new, at a path that now has a stored row, takes that
      row's ID, versions and metadata, so citations and reports that name it still do.
    - A stored row whose file changed again after the scan read it, and still matches
      the file on disk, stays as stored: the scan's copy is older.
    - A stored row for a file on disk that wasn't in the scan's list (saved after the
      scan walked the folder) is kept, unless it sits in a ``left_out`` folder (another
      brain's private folder), which the scan skips on purpose.

    Returns the adopted documents (scan ID -> stored ID and whether the stored version
    became an earlier version) and the IDs whose stored row was kept.
    """
    by_id = {doc["id"]: doc for doc in stored}
    by_path = {doc["path"]: doc for doc in stored if not doc.get("missing")}
    scan_ids = {doc["id"] for doc in touched}
    adopted: dict[str, tuple[str, bool]] = {}
    for doc in touched:
        row = by_path.get(doc["path"])
        if doc.get("missing") or doc["id"] in by_id or not row or row["id"] in scan_ids:
            continue
        versions = copy.deepcopy(row.get("versions", []))
        versioned = row.get("version") != doc["version"]
        if versioned:
            versions.insert(
                0,
                {
                    "hash": row["version"],
                    "at": row["dates"]["modified"],
                    "note": "Source changed",
                    "blocks": {block["id"]: block["text"] for block in row.get("blocks", [])},
                },
            )
        adopted[doc["id"]] = (row["id"], versioned)
        doc.update(
            id=row["id"],
            versions=versions,
            metadata=copy.deepcopy(row.get("metadata", {})),
            dates={**doc["dates"], "added": row["dates"].get("added", doc["dates"]["added"])},
        )
        # What the other process said about the file (a report Rem saved, its notes).
        for key in ("type", "origin", "annotations"):
            if key in row:
                doc[key] = row[key]
    kept: set[str] = set()
    for index, doc in enumerate(touched):
        row = by_id.get(doc["id"])
        if (
            doc.get("missing")
            or not row
            or row.get("missing")
            or row["path"] != doc["path"]
            or not row.get("fingerprint")
            or row["fingerprint"] == doc.get("fingerprint")
        ):
            continue
        if disk_fingerprint(root, doc["path"]) == row["fingerprint"]:
            touched[index] = copy.deepcopy(row)
            kept.add(row["id"])
    positions = {doc["id"]: index for index, doc in enumerate(touched)}
    skipped = tuple(f"{folder}/" for folder in left_out)
    for row in stored:
        if row["path"] in scanned or row.get("missing") or row["path"].startswith(skipped):
            continue
        position = positions.get(row["id"])
        if position is not None and not touched[position].get("missing"):
            continue
        if (
            Path(row["path"]).suffix.lower() not in EXTENSIONS
            or disk_fingerprint(root, row["path"]) is None
        ):
            continue
        if position is None:
            touched.append(copy.deepcopy(row))
        else:
            touched[position] = copy.deepcopy(row)
        kept.add(row["id"])
    return adopted, kept


class DocumentHeaders(Mapping[str, dict[str, Any]]):
    """Document headers read on first use and remembered, limited to some brains.

    ``replacement_status`` follows replacedBy links through a mapping. This one reads
    each linked document's header when the chain reaches it, instead of every document.
    """

    def __init__(
        self,
        library: BrainLibrary,
        brain_ids: Sequence[str],
        known: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        self._library = library
        self._brain_ids = list(brain_ids)
        self._cache: dict[str, dict[str, Any] | None] = dict(known or {})

    def _load(self, doc_id: object) -> dict[str, Any] | None:
        if not isinstance(doc_id, str):
            return None
        if doc_id not in self._cache:
            self._cache[doc_id] = self._library.document_headers(self._brain_ids, [doc_id]).get(
                doc_id
            )
        return self._cache[doc_id]

    def __getitem__(self, doc_id: str) -> dict[str, Any]:
        header = self._load(doc_id)
        if header is None:
            raise KeyError(doc_id)
        return header

    def __contains__(self, doc_id: object) -> bool:
        return self._load(doc_id) is not None

    def __iter__(self) -> Iterator[str]:
        return iter([key for key, value in self._cache.items() if value is not None])

    def __len__(self) -> int:
        return sum(value is not None for value in self._cache.values())


class BrainLibrary:
    def __init__(
        self,
        data_dir: Path,
        *,
        start: bool = True,
        recover: bool = True,
        generate: Callable[..., dict[str, Any]] | None = None,
    ) -> None:
        self.folder = data_dir / "second-brains"
        self.folder.mkdir(parents=True, exist_ok=True)
        self.database = self.folder / "library.sqlite3"
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.cancel: dict[str, threading.Event] = {}
        self.workers: list[threading.Thread] = []
        self.generate = generate or self._provider_generate
        self.model: Any = None
        self.model_lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(2)
        self._scan_pending: set[str] = set()
        self.deferred_scans: set[str] = set()
        self.deferred_jobs: set[str] = set()
        # Matrices rebuilt from stored vectors when a brain's index or vectors change.
        self._vector_cache: dict[str, Any] = {}
        self._vector_epoch: dict[str, int] = {}
        self._topic_cache: dict[str, Any] = {}
        # Per brain, how far into Rem's event log the last provenance check read.
        self._receipts_seen: dict[str, int] = {}
        self._embedding_checked: set[str] = set()
        self._restricted: set[str] = set()
        # Long-passage fingerprints per document version, for report families.
        self._passage_cache: dict[tuple[str, str], set[str]] = {}
        # Poll tokens: the stored library revision, this process, and an epoch that
        # moves when something outside the database the snapshot shows changes
        # (health found by filesystem checks, folder availability, capabilities).
        self._session = secrets.token_hex(4)
        self._outside_epoch = 0
        self._outside_digest = ""
        self._outside_rest = ""
        self._availability: tuple[tuple[str, bool], ...] | None = None
        # Filesystem results for Library health, reused until the next recheck.
        self._fs_checked_at: float | None = None
        self._fs_force = False
        self._fs_generation = 0
        self._link_checks: dict[tuple[str, str, str], LinkCheck] = {}
        self._exists: dict[str, bool] = {}
        # True/False, or the reason a path is unsafe (source_path's ValueError).
        self._sources: dict[tuple[str, str], bool | str] = {}
        self._open_checks: dict[str, list[dict[str, Any]]] = {}
        self._twin_checks: dict[str, list[tuple[str, str]]] = {}
        self._real_paths = RealPaths()
        self._health_cache: (
            tuple[Any, list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]] | None
        ) = None
        # Replaced and check-by headers per brain selection, valid for one library revision.
        self._flagged_headers: dict[tuple[str, ...], tuple[int, dict[str, dict[str, Any]]]] = {}
        self._unused_archive: dict[tuple[str, ...], tuple[int, frozenset[str]]] = {}
        # Dated report series per brain selection, valid for one library revision.
        self._series: dict[tuple[str, ...], tuple[int, dict[str, dict[str, Any]]]] = {}
        # Each brain's stored path -> scan fingerprint, valid for one library revision.
        self._scan_fingerprints: dict[str, tuple[int, dict[str, str | None], bool]] = {}
        # The connection of this thread's open read_snapshot, if any.
        self._reader = threading.local()
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS brains(id TEXT PRIMARY KEY, root TEXT UNIQUE, body TEXT);
                CREATE TABLE IF NOT EXISTS entities(kind TEXT, id TEXT, brain TEXT, body TEXT,
                    PRIMARY KEY(kind,id));
                CREATE INDEX IF NOT EXISTS entity_brain ON entities(brain,kind);
                CREATE VIRTUAL TABLE IF NOT EXISTS passages USING fts5(
                    brain UNINDEXED, doc UNINDEXED, block UNINDEXED, title, content,
                    tokenize='unicode61 remove_diacritics 2');
                CREATE TABLE IF NOT EXISTS vectors(brain TEXT, doc TEXT, block TEXT, version TEXT,
                    body TEXT, PRIMARY KEY(brain,doc,block));
                CREATE TABLE IF NOT EXISTS embeddings(brain TEXT, doc TEXT, window TEXT,
                    blocks TEXT, version TEXT, dim INTEGER, data BLOB,
                    PRIMARY KEY(brain,doc,window));
                CREATE TABLE IF NOT EXISTS observations(brain TEXT, doc TEXT, version TEXT,
                    kind TEXT, actor TEXT, body TEXT, at TEXT,
                    PRIMARY KEY(brain,doc,kind,actor));
                CREATE TABLE IF NOT EXISTS topic_state(brain TEXT PRIMARY KEY, body TEXT);
                CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, body TEXT);
                CREATE TABLE IF NOT EXISTS preferences(key TEXT PRIMARY KEY, body TEXT);
                CREATE TABLE IF NOT EXISTS external_sources(brain TEXT, id TEXT, body TEXT,
                    PRIMARY KEY(brain,id));
                CREATE TABLE IF NOT EXISTS library_revision(
                    id INTEGER PRIMARY KEY CHECK(id=1), value INTEGER NOT NULL);
                INSERT OR IGNORE INTO library_revision VALUES(1,0);
            """)
            for row in db.execute("SELECT id,body FROM tasks") if recover else []:
                task = json.loads(row[1])
                if task["state"] == "running":
                    task.update(
                        state="failed",
                        error="Raticode stopped before this task finished. Retry the operation.",
                        finishedAt=now(),
                    )
                    db.execute("UPDATE tasks SET body=? WHERE id=?", (encode(task), row[0]))
        self.monitor = threading.Thread(
            target=self._monitor, daemon=True, name="second-brain-monitor"
        )
        if start:
            self.monitor.start()

    @contextmanager
    def connect(self, busy_timeout: float | None = None) -> Iterator[sqlite3.Connection]:
        """A connection whose writes to the snapshot's tables move the library revision.

        The revision moves in the same transaction as the write, so a reader never sees
        new rows under an old revision. Every process that opens the library (the UI
        server, Rem's Second Brain tools) shares the stored revision.

        Inside ``read_snapshot`` on the same thread, this is the snapshot's connection.
        ``busy_timeout`` is how long to wait for another writer, ``BUSY_TIMEOUT`` if left out.
        """
        shared = getattr(self._reader, "db", None)
        if shared is not None:
            yield shared
            return
        db = sqlite3.connect(
            self.database, timeout=BUSY_TIMEOUT if busy_timeout is None else busy_timeout
        )
        db.row_factory = sqlite3.Row
        wrote = False

        def watch(action: int, table: str | None, *_: str | None) -> int:
            nonlocal wrote
            if action in _WRITE_ACTIONS and table in REVISED_TABLES:
                wrote = True
            return sqlite3.SQLITE_OK

        db.set_authorizer(watch)
        try:
            with db:
                yield db
                if wrote:
                    db.execute("UPDATE library_revision SET value=value+1 WHERE id=1")
        finally:
            db.close()

    def in_shared_connection(self) -> bool:
        """Whether this thread is inside ``read_snapshot`` or ``write_transaction``."""
        return getattr(self._reader, "db", None) is not None

    @contextmanager
    def write_transaction(self) -> Iterator[sqlite3.Connection]:
        """Run this thread's library reads and writes in one BEGIN IMMEDIATE transaction.

        The write lock is taken before the first read, so no other process (Rem's Second
        Brain tools, another window) can write between what this block reads and what it
        writes. Every ``connect`` on this thread inside the block uses the same
        connection. Nested blocks share the outer transaction. The revision moves once,
        at commit, when anything the snapshot shows was written.
        """
        shared = getattr(self._reader, "db", None)
        if shared is not None:
            if not getattr(self._reader, "writing", False):
                raise RuntimeError("A library write can't start inside a read snapshot")
            yield shared
            return
        db = sqlite3.connect(self.database, timeout=BUSY_TIMEOUT, isolation_level=None)
        db.row_factory = sqlite3.Row
        wrote = False

        def watch(action: int, table: str | None, *_: str | None) -> int:
            nonlocal wrote
            if action in _WRITE_ACTIONS and table in REVISED_TABLES:
                wrote = True
            return sqlite3.SQLITE_OK

        db.set_authorizer(watch)
        try:
            db.execute("BEGIN IMMEDIATE")
            self._reader.db = db
            self._reader.writing = True
            try:
                yield db
                if wrote:
                    db.execute("UPDATE library_revision SET value=value+1 WHERE id=1")
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise
        finally:
            self._reader.db = None
            self._reader.writing = False
            db.close()

    def edit_document(self, doc_id: str, edit: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
        """Change some fields of one stored document and leave the rest as stored.

        ``edit`` changes the record read inside one immediate transaction, so a re-index
        another process publishes meanwhile keeps its own fields (passages, versions)
        and this edit keeps its own.
        """
        with self.write_transaction() as db:
            row = db.execute(
                "SELECT body FROM entities WHERE kind='documents' AND id=?", (doc_id,)
            ).fetchone()
            if row is None:
                raise ValueError("Library item is no longer available")
            doc = dict(json.loads(row[0]))
            edit(doc)
            db.execute(
                "UPDATE entities SET body=? WHERE kind='documents' AND id=?",
                (encode(doc), doc_id),
            )
        return doc

    def edit_fields(
        self, doc_id: str, before: dict[str, Any], after: dict[str, Any]
    ) -> dict[str, Any]:
        """Store only the top-level fields that differ between ``before`` and ``after``."""
        changed = {key: after[key] for key in after if after[key] != before.get(key)}
        removed = [key for key in before if key not in after]

        def edit(doc: dict[str, Any]) -> None:
            doc.update(copy.deepcopy(changed))
            for key in removed:
                doc.pop(key, None)

        return self.edit_document(doc_id, edit)

    @contextmanager
    def read_snapshot(self) -> Iterator[None]:
        """Run this thread's library reads on one connection in one read transaction.

        Under WAL, every read inside sees the database as it was when the block began,
        even when another process publishes a re-index meanwhile, so a search and the
        documents it loads agree. Writes inside are refused. Nested blocks share the
        outer snapshot.
        """
        if getattr(self._reader, "db", None) is not None:
            yield
            return
        db = sqlite3.connect(self.database, timeout=BUSY_TIMEOUT)
        db.row_factory = sqlite3.Row
        self._reader.writing = False

        def read_only(action: int, *_: str | None) -> int:
            return sqlite3.SQLITE_DENY if action in _WRITE_ACTIONS else sqlite3.SQLITE_OK

        try:
            db.execute("BEGIN")
            # A WAL read transaction takes its snapshot at the first read, not at BEGIN.
            db.execute("SELECT value FROM library_revision WHERE id=1").fetchone()
            db.set_authorizer(read_only)
            self._reader.db = db
            yield
        finally:
            self._reader.db = None
            try:
                db.rollback()
            finally:
                db.close()

    def revision(self) -> int:
        """The library revision: it goes up on every write to brains, entities, tasks
        and view preferences."""
        with self.connect() as db:
            row = db.execute("SELECT value FROM library_revision WHERE id=1").fetchone()
        return int(row[0]) if row else 0

    def _token(self, revision: int) -> str:
        return f"{revision}.{self._session}.{self._outside_epoch}"

    def _brain_availability(self) -> tuple[tuple[str, bool], ...]:
        """Which brain folders exist, without decoding the brain records."""
        from gofer.ui.brain_health import brain_availability

        return brain_availability(self)

    def recheck_health(self) -> None:
        """Run Library health's filesystem checks again on the next snapshot."""
        from gofer.ui.brain_health import recheck_health

        recheck_health(self)

    def _fs_due(self) -> bool:
        from gofer.ui.brain_health import fs_due

        return fs_due(self)

    def _fs_window(self) -> None:
        """Forget filesystem results once a minute, or when a recheck was asked for."""
        from gofer.ui.brain_health import fs_window

        fs_window(self)

    def _check_link(self, link: str, root: Path, folder: Path) -> LinkCheck:
        from gofer.ui.brain_health import cached_link_check

        return cached_link_check(self, link, root, folder)

    def _path_exists(self, path: Path | str) -> bool:
        from gofer.ui.brain_health import path_exists

        return path_exists(self, path)

    def _source_exists(self, root: Path, relative: str) -> bool:
        """Whether a file inside the brain exists; ValueError for an unsafe path."""
        from gofer.ui.brain_health import source_exists

        return source_exists(self, root, relative)

    def _open_to_others(self, root: Path) -> list[dict[str, Any]]:
        from gofer.ui.brain_health import cached_open_check

        return cached_open_check(self, root)

    def poll(
        self, known: str = "", *, recheck: bool = False, passages: bool = False
    ) -> dict[str, Any]:
        """The library for a client that already has the snapshot at ``known``.

        While nothing changed it answers ``{unchanged, revision}`` without decoding
        entities or running health, like Rem home's polled views (``rem_poll_result``).
        Library health's filesystem checks still run at most once a minute, or right
        away after ``recheck``, on their own; only a new answer runs health again.
        """
        from gofer.ui.brain_health import recheck_unchanged

        if recheck:
            self.recheck_health()
        if known:
            revision = self.revision()
            if (
                self._token(revision) == known
                and self._brain_availability() == self._availability
                and (not self._fs_due() or recheck_unchanged(self, revision))
            ):
                return {"unchanged": True, "revision": known}
        payload = self.snapshot(passages=passages)
        if known and payload["revision"] == known:
            return {"unchanged": True, "revision": known}
        return payload

    def close(self) -> None:
        self.stop.set()
        for cancel in list(self.cancel.values()):
            cancel.set()
        if self.monitor.is_alive():
            self.monitor.join(timeout=3)
        for worker in self.workers:
            worker.join(timeout=2)

    def brains(self) -> list[dict[str, Any]]:
        with self.connect() as db:
            return [
                json.loads(row[0]) for row in db.execute("SELECT body FROM brains ORDER BY rowid")
            ]

    def brain(self, brain_id: str) -> dict[str, Any]:
        with self.connect() as db:
            row = db.execute("SELECT body FROM brains WHERE id=?", (brain_id,)).fetchone()
        if row is None:
            raise ValueError("Second Brain is no longer registered")
        brain = dict(json.loads(row[0]))
        root = Path(brain["root"])
        if root.exists() and root.resolve() != root:
            raise ValueError(
                "The brain folder changed to a symbolic link. Locate the original folder again."
            )
        return brain

    def put_brain(self, brain: dict[str, Any]) -> None:
        with self.connect() as db:
            db.execute(
                (
                    "INSERT INTO brains VALUES(?,?,?) ON CONFLICT(id) DO UPDATE S"
                    "ET root=excluded.root,body=excluded.body"
                ),
                (brain["id"], brain["root"], encode(brain)),
            )

    def entities(self, kind: str, brain_id: str | None = None) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT body FROM entities WHERE kind=?" + (" AND brain=?" if brain_id else ""),
                (kind, brain_id) if brain_id else (kind,),
            )
            return [json.loads(row[0]) for row in rows]

    def entity(self, kind: str, entity_id: str) -> dict[str, Any]:
        with self.connect() as db:
            row = db.execute(
                "SELECT body FROM entities WHERE kind=? AND id=?", (kind, entity_id)
            ).fetchone()
        if row is None:
            raise ValueError("Library item is no longer available")
        return dict(json.loads(row[0]))

    def documents(self, ids: Iterable[str], brain_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
        """Decode only the named documents that belong to the given brains."""
        wanted = list(dict.fromkeys(ids))
        found: dict[str, dict[str, Any]] = {}
        if not wanted or not brain_ids:
            return found
        with self.connect() as db:
            for row in rows_for_ids(
                db,
                "SELECT body FROM entities WHERE kind='documents' AND brain IN ("
                + ",".join("?" for _ in brain_ids)
                + ") AND id IN ({ids})",
                wanted,
                before=brain_ids,
            ):
                doc = json.loads(row[0])
                found[doc["id"]] = doc
        return found

    def passages(self, ids: Any, *, history: bool = False) -> dict[str, Any]:
        """The current passages of the named documents, for the view's passage cache.

        The snapshot leaves passages and stored history out (``lighten``). Each document
        comes back with the version its passages belong to, and with its stored
        versions when ``history`` is set. IDs that are gone, or whose brain's folder is
        unavailable, are listed in ``missing`` so the view can drop them.
        """
        if not isinstance(ids, list) or not all(isinstance(item, str) for item in ids):
            raise ValueError("Expected a list of document IDs")
        wanted = list(dict.fromkeys(ids))
        available = [brain["id"] for brain in self.brains() if Path(brain["root"]).is_dir()]
        found = self.documents(wanted, available)
        documents = []
        for doc_id in wanted:
            doc = found.get(doc_id)
            if doc is None:
                continue
            item = {
                "id": doc_id,
                "brainId": doc["brainId"],
                "version": doc["version"],
                "blocks": doc.get("blocks") or [],
            }
            if history:
                item["versions"] = doc.get("versions") or []
            documents.append(item)
        return {"documents": documents, "missing": [item for item in wanted if item not in found]}

    def documents_at(self, path: str, brain_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
        """The documents stored at a brain-relative path, decoding only those rows.

        ``encode`` writes the top-level path as ``"path": <json string>``, so a text
        search skips the other rows before SQLite parses any JSON.
        """
        if not path or not brain_ids:
            return {}
        fragment = '"path": ' + json.dumps(path, ensure_ascii=False)
        with self.connect() as db:
            rows = db.execute(
                "SELECT body FROM entities WHERE kind='documents' AND brain IN ("
                + ",".join("?" for _ in brain_ids)
                + ") AND instr(body, ?) > 0 AND json_extract(body, '$.path') = ?",
                (*brain_ids, fragment, path),
            ).fetchall()
        return {doc["id"]: doc for doc in (json.loads(row[0]) for row in rows)}

    def document_headers(
        self,
        brain_ids: Sequence[str],
        ids: Iterable[str] | None = None,
        *,
        flagged: bool = False,
    ) -> dict[str, dict[str, Any]]:
        """Document fields that search results and status need, without block text.

        Keyed by document ID in brain order, then storage order. ``ids`` limits the
        rows; ``flagged`` keeps only documents marked replaced or given a check-by date.
        """
        if not brain_ids:
            return {}
        # Searches check every document for replaced and check-by marks. Remember the
        # answer until anything in the library is written (any process moves the revision).
        cache_key = tuple(brain_ids) if flagged and ids is None else None
        revision = self.revision() if cache_key else 0
        cached = self._flagged_headers.get(cache_key) if cache_key else None
        if cached and cached[0] == revision:
            return copy.deepcopy(cached[1])
        columns = (
            "SELECT id, brain, json_extract(body, '$.path'), json_extract(body, '$.title'),"
            " json_extract(body, '$.version'), json_extract(body, '$.type'),"
            " json_extract(body, '$.dates.modified'),"
            " json_extract(body, '$.replacedBy.docId'), json_extract(body, '$.checkBy'),"
            " json_extract(body, '$.origin'), json_extract(body, '$.missing'),"
            " json_extract(body, '$.excluded'), json_extract(body, '$.notSeries'),"
            " json_extract(body, '$.summary')"
            " FROM entities WHERE kind='documents' AND brain IN ("
            + ",".join("?" for _ in brain_ids)
            + ")"
        )
        if flagged:
            columns += " AND (instr(body, '\"replacedBy\"') > 0 OR instr(body, '\"checkBy\"') > 0)"
        order = {brain_id: index for index, brain_id in enumerate(brain_ids)}
        rows: list[Any] = []
        with self.connect() as db:
            if ids is None:
                rows = db.execute(columns + " ORDER BY rowid", tuple(brain_ids)).fetchall()
            else:
                rows = list(
                    rows_for_ids(
                        db, columns + " AND id IN ({ids}) ORDER BY rowid", ids, before=brain_ids
                    )
                )
        rows.sort(key=lambda row: order.get(row[1], len(order)))
        headers: dict[str, dict[str, Any]] = {}
        for row in rows:
            header = {
                "id": row[0],
                "brainId": row[1],
                "path": row[2] or "",
                "title": row[3] or "",
                "version": row[4] or "",
                "type": row[5] or "",
                "dates": {"modified": row[6] or ""},
                "origin": row[9] or ORIGIN_AUTHORED,
            }
            if row[7]:
                header["replacedBy"] = {"docId": row[7]}
            if row[8]:
                header["checkBy"] = row[8]
            if row[13]:
                header["summary"] = row[13]
            for column, key in ((10, "missing"), (11, "excluded"), (12, "notSeries")):
                if row[column]:
                    header[key] = True
            if not flagged or row[7] or row[8]:
                headers[row[0]] = header
        if cache_key:
            self._flagged_headers[cache_key] = (revision, copy.deepcopy(headers))
        return headers

    def document_ids(self, ids: Iterable[str], brain_ids: Sequence[str]) -> set[str]:
        """Which of these documents exist in the given brains, without decoding any."""
        wanted = list(dict.fromkeys(ids))
        found: set[str] = set()
        if not wanted or not brain_ids:
            return found
        with self.connect() as db:
            found.update(
                row[0]
                for row in rows_for_ids(
                    db,
                    "SELECT id FROM entities WHERE kind='documents' AND brain IN ("
                    + ",".join("?" for _ in brain_ids)
                    + ") AND id IN ({ids})",
                    wanted,
                    before=brain_ids,
                )
            )
        return found

    def header_lookup(
        self, brain_ids: Sequence[str], known: dict[str, dict[str, Any]] | None = None
    ) -> DocumentHeaders:
        """A mapping that reads document headers one at a time, for replacedBy chains."""
        return DocumentHeaders(self, brain_ids, known)

    def put(self, kind: str, item: dict[str, Any]) -> None:
        with self.connect() as db:
            db.execute(
                (
                    "INSERT INTO entities VALUES(?,?,?,?) ON CONFLICT(kind,id) DO"
                    " UPDATE SET brain=excluded.brain,body=excluded.body"
                ),
                (kind, item["id"], item["brainId"], encode(item)),
            )

    def _portable(self, brain_id: str, documents: list[dict[str, Any]] | None = None) -> None:
        """Write the brain's portable copy of its records, ``.raticode/brain.json``.

        ``documents`` are the brain's documents exactly as stored, from a caller that just
        wrote them, so they aren't all read and decoded again.
        """
        brain = self.brain(brain_id)
        if brain["settings"]["metadata"] != "portable":
            return
        path = source_path(Path(brain["root"]), ".raticode/brain.json")
        path.parent.mkdir(exist_ok=True)
        # Text snapshots are evidence, not regenerable caches. Do not export grants or secrets.
        library = {
            kind: self._in_stored_order(brain_id, documents)
            if kind == "documents" and documents is not None
            else self.entities(kind, brain_id)
            for kind in KINDS
        }
        # Project names and topic names are newer records. Leave them out until used,
        # so older Raticode builds can still open brains that don't have any.
        for kind in ("projects", "topics"):
            if not library[kind]:
                del library[kind]
        for doc in library["documents"]:
            doc.pop("fileIdentity", None)
            doc.pop("fingerprint", None)
        for job in library["jobs"]:
            job.pop("provider", None)
        external_ids = {ref["docId"] for ref in evidence_references(library)} - {
            doc["id"] for doc in library["documents"]
        }
        with self.connect() as db:
            stored = {
                row[0]: json.loads(row[1])
                for row in db.execute(
                    "SELECT id,body FROM external_sources WHERE brain=?", (brain_id,)
                )
            }
            # Decode only the cited documents from other brains, not every document.
            for doc_id in external_ids:
                try:
                    stored[doc_id] = self.entity("documents", doc_id)
                except ValueError:
                    continue
            external = [doc for key, doc in stored.items() if key in external_ids]
            for doc in external:
                db.execute(
                    "INSERT OR REPLACE INTO external_sources VALUES(?,?,?)",
                    (brain_id, doc["id"], encode(doc)),
                )
        for doc in external:
            doc.pop("fingerprint", None)
            doc.pop("fileIdentity", None)
        write_json(
            path,
            {
                "format": "raticode-brain",
                "version": 1,
                "brain": {key: brain[key] for key in ("id", "name", "color", "settings")},
                "library": library,
                "externalSources": external,
            },
        )

    def _in_stored_order(
        self, brain_id: str, documents: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Copies of a brain's documents in the order ``entities`` lists them, so brain.json
        keeps its order whichever way it was written."""
        by_id = {doc["id"]: doc for doc in documents}
        with self.connect() as db:
            rows = db.execute(
                "SELECT id FROM entities WHERE kind='documents' AND brain=? ORDER BY rowid",
                (brain_id,),
            ).fetchall()
        return [dict(by_id[row[0]]) for row in rows]

    def open(self, params: dict[str, Any]) -> dict[str, Any]:
        raw = Path(str(params.get("root", ""))).expanduser()
        if not raw.is_absolute():
            raise ValueError("Choose an absolute brain folder")
        if params.get("create"):
            raw.mkdir(parents=True, exist_ok=False)
            if params.get("starter", True):
                for name in ("Inbox", "Captures", "Reports"):
                    (raw / name).mkdir()
        root = raw.resolve(strict=True)
        if not root.is_dir():
            raise ValueError("Choose a folder")
        # Brains hold notes and research that may quote private material. Library
        # health warns when this could not make the folder private.
        restrict_brain(root)
        with self.lock:
            for brain in self.brains():
                if Path(brain["root"]) == root:
                    return brain
            metadata = source_path(root, ".raticode/brain.json")
            portable: dict[str, Any] = {}
            if metadata.is_file():
                # Metadata has a separate bound because historical passages may exceed note size.
                portable = json.loads(read_source(root, ".raticode/brain.json", MAX_MANIFEST))
                validate_portable(portable)
            seed = portable.get("brain", {})
            brain_id = str(params.get("id") or seed.get("id") or identifier("brain"))
            if any(brain["id"] == brain_id for brain in self.brains()):
                raise ValueError(
                    "This brain identity is already open. Locate it or import an independent copy."
                )
            for kind in KINDS:
                occupied = {item["id"] for item in self.entities(kind)}
                if any(
                    item["id"] in occupied for item in portable.get("library", {}).get(kind, [])
                ):
                    raise ValueError(
                        "A record identity is already registered. Import an independent copy."
                    )
            brain = {
                "id": brain_id,
                "name": str(params.get("name") or seed.get("name") or root.name),
                "root": str(root),
                "state": "available",
                "lastOpened": now(),
                "color": seed.get("color", "indigo"),
                "settings": {
                    **default_settings(str(params.get("metadata", "portable"))),
                    **seed.get("settings", {}),
                    "metadata": params.get("metadata")
                    or seed.get("settings", {}).get("metadata", "portable"),
                    "allowCloud": False,
                    "semantic": False,
                },
                "index": {
                    "state": "updating",
                    "progress": 0,
                    "asOf": now(),
                    "documents": 0,
                    "passages": 0,
                    "pending": 0,
                    "failed": 0,
                    "generation": 0,
                },
            }
            validate_settings(brain["settings"])
            self.put_brain(brain)
            with self.connect() as db:
                for doc in portable.get("externalSources", []):
                    db.execute(
                        "INSERT OR REPLACE INTO external_sources VALUES(?,?,?)",
                        (brain_id, doc["id"], encode(doc)),
                    )
            for kind in KINDS:
                for item in portable.get("library", {}).get(kind, []):
                    item["brainId"] = brain_id
                    if kind == "documents":
                        safe_relative(str(item["path"]))
                        item.pop("fileIdentity", None)
                        item.pop("fingerprint", None)
                    if kind == "jobs":
                        item["enabled"] = False
                        item.pop("provider", None)
                    self.put(kind, item)
            try:
                self._portable(brain_id)
            except OSError:
                # Do not leave a half-open registry after a permissions or disk failure.
                with self.connect() as db:
                    db.execute("DELETE FROM brains WHERE id=?", (brain_id,))
                    db.execute("DELETE FROM entities WHERE brain=?", (brain_id,))
                    db.execute("DELETE FROM external_sources WHERE brain=?", (brain_id,))
                raise
        self.start_task("index", {"brainId": brain_id}, label=f"Indexing {brain['name']}")
        return brain

    def _brain_states(self) -> list[dict[str, Any]]:
        """The brains with what a snapshot adds: whether the folder exists, and its backups."""
        moment = datetime.now(UTC)
        brains = self.brains()
        for brain in brains:
            brain["state"] = "available" if Path(brain["root"]).is_dir() else "unavailable"
            brain["backup"] = backup_settings(brain)
            brain["backupWarning"] = backup_warning(brain, moment)
        return brains

    def _capabilities(self) -> dict[str, Any]:
        from gofer.core.provider_profiles import load_provider_profiles
        from gofer.ui.brain_privacy import research_profiles

        return {
            "pdf": importlib.util.find_spec("pypdf") is not None,
            "ocr": bool(shutil.which("tesseract") and shutil.which("pdftoppm")),
            "semantic": importlib.util.find_spec("fastembed") is not None,
            "home": str(Path.home()),
            "embeddingProfiles": [
                name
                for name, profile in load_provider_profiles(self.folder.parent).items()
                if profile.subscription == "openai_api"
            ],
            "researchProfiles": research_profiles(self.folder.parent),
        }

    def _beyond_health(
        self, brains: list[dict[str, Any]], capabilities: dict[str, Any] | None = None
    ) -> str:
        """What a snapshot shows, health aside, that can change without a library write."""
        return json.dumps(
            [
                [[b["id"], b["state"], b.get("backupWarning")] for b in brains],
                self._capabilities() if capabilities is None else capabilities,
            ],
            sort_keys=True,
            default=str,
        )

    def snapshot(self, *, passages: bool = False) -> dict[str, Any]:
        """The whole library for the Second Brain view.

        Documents carry their version, passage count and stored-history size, and leave
        their passages and stored versions to the ``passages`` action, unless
        ``passages`` asks for them here: the view's fallback when that action fails.
        """
        with self.lock:
            # Read before the rows: a write landing meanwhile leaves this snapshot
            # tagged with the older revision, so the next poll fetches it again.
            revision = self.revision()
            self._fs_window()
            brains = self._brain_states()
            available = [brain["id"] for brain in brains if brain["state"] == "available"]
            payload: dict[str, Any] = {
                kind: [item for item in self.entities(kind) if item["brainId"] in available]
                for kind in KINDS
            }
            payload["brains"] = brains
            needs_review = {
                citation["docId"]
                for report in payload["reports"]
                for citation in report["citations"]
                if citation["state"] != "found"
            }
            for doc in payload["documents"]:
                doc["citationReview"] = doc["id"] in needs_review
            with self.connect() as db:
                tasks = [
                    json.loads(row[0])
                    for row in db.execute("SELECT body FROM tasks ORDER BY rowid DESC LIMIT 100")
                ]
                pref = db.execute("SELECT body FROM preferences WHERE key='view'").fetchone()
            view = json.loads(pref[0]) if pref else {}
            availability = tuple((brain["id"], brain["state"] == "available") for brain in brains)
            # Health depends on the rows, which folders exist, today's date (check-by
            # reminders) and the filesystem results of the current recheck window.
            key = (revision, availability, date.today(), self._fs_generation)
            if self._health_cache is not None and self._health_cache[0] == key:
                health = copy.deepcopy(self._health_cache[1])
                payload["families"] = copy.deepcopy(self._health_cache[2])
                payload["series"] = copy.deepcopy(self._health_cache[3])
            else:
                from gofer.ui.brain_series import detect_series

                health = self.health(payload)
                payload["series"] = detect_series(payload["documents"])
                self._health_cache = (
                    key,
                    copy.deepcopy(health),
                    copy.deepcopy(payload["families"]),
                    copy.deepcopy(payload["series"]),
                )
            # Health and series read the passages; the view fetches them on its own.
            if not passages:
                for doc in payload["documents"]:
                    lighten(doc)
            capabilities = self._capabilities()
            self._outside_rest = self._beyond_health(brains, capabilities)
            outside = hashlib.sha256(
                json.dumps([health, self._outside_rest], sort_keys=True, default=str).encode()
            ).hexdigest()
            if outside != self._outside_digest:
                self._outside_digest = outside
                self._outside_epoch += 1
            self._availability = availability
            payload.update(
                brains=brains,
                tasks=tasks,
                health=health,
                loaded=True,
                **view,
                capabilities=capabilities,
                revision=self._token(revision),
            )
            return payload

    def scan(
        self,
        brain_id: str,
        cancel: threading.Event | None = None,
        progress: Callable[[float], None] | None = None,
    ) -> dict[str, Any]:
        try:
            return self._scan(brain_id, cancel, progress)
        finally:
            # Files came and went: Library health checks links again right away.
            self.recheck_health()

    def _scan(
        self,
        brain_id: str,
        cancel: threading.Event | None,
        progress: Callable[[float], None] | None,
    ) -> dict[str, Any]:
        brain = self.brain(brain_id)
        root = Path(brain["root"])
        if not root.is_dir():
            raise ValueError("Brain folder is unavailable")
        private_inside = self.private_brains_inside(brain)
        with self.lock:
            previous = self.entities("documents", brain_id)
            by_path = {doc["path"]: doc for doc in previous}
            paths: list[str] = []
            for parent, dirs, files in os.walk(root, followlinks=False):
                dirs[:] = sorted(
                    d
                    for d in dirs
                    if not d.startswith(".")
                    and not (Path(parent) / d).is_symlink()
                    and Path(parent) / d not in private_inside
                )
                for name in sorted(files):
                    path = Path(parent) / name
                    if path.suffix.lower() in EXTENSIONS and not path.is_symlink():
                        paths.append(path.relative_to(root).as_posix())
                        if len(paths) > MAX_ENTRIES:
                            raise ValueError("Brain exceeds the 20,000 document limit")
            missing = [doc for doc in previous if doc["path"] not in paths]
        # Reports this workspace generated are kept out of new evidence by default.
        # Files Rem saved are agent knowledge: labelled, but still usable as evidence.
        artifacts = {
            path: "agent" if report.get("external") else "generated"
            for report in self.entities("reports", brain_id)
            for path in (report["artifactPath"], report["artifactPath"] + ".html")
        }
        # Files attached in Rem conversations are outside text, like captures. A
        # document that already says where it came from keeps that.
        archives = archive_names(root)

        def origin_for(relative: str, previous: str | None) -> str:
            if is_archive_attachment(relative, archives) and previous in {None, ORIGIN_AUTHORED}:
                return ORIGIN_IMPORTED
            return previous or ORIGIN_AUTHORED

        touched: list[dict[str, Any]] = []
        added: list[str] = []
        changed: list[str] = []
        rewritten: dict[str, tuple[str, list[dict[str, Any]], list[dict[str, Any]]]] = {}
        # Path -> the title a newer reader replaced on the same file version.
        retitled: dict[str, str] = {}
        # Once the PDF reader fails to start, later PDFs in this scan wait for the next one.
        pdf_reader_down = False
        for index, relative in enumerate(paths):
            if cancel and cancel.is_set():
                raise InterruptedError("Indexing cancelled")
            old = by_path.get(relative)
            info = source_path(root, relative).stat()
            fingerprint = f"{info.st_mtime_ns}:{info.st_size}"
            file_identity = f"{info.st_dev}:{info.st_ino}"
            if not old and info.st_ino:
                renamed = [doc for doc in missing if doc.get("fileIdentity") == file_identity]
                if len(renamed) == 1:
                    old = renamed[0]
                    missing.remove(old)
            if (
                old
                and not old.get("missing")
                and old.get("fingerprint") == fingerprint
                and old.get("extraction") != "pending"
                and not html_reader_stale(old)
                and not summary_stale(old)
            ):
                touched.append({**old, "origin": origin_for(relative, old.get("origin"))})
                continue
            digest = (old or {}).get("version") or hashlib.sha256(relative.encode()).hexdigest()
            try:
                data = read_source(root, relative)
                digest = hashlib.sha256(data).hexdigest()
                if not old:
                    candidates = [doc for doc in missing if doc["version"] == digest]
                    if len(candidates) == 1:
                        old = candidates[0]
                        missing.remove(old)
                extension = Path(relative).suffix.lower()
                format_key = {"note": "markdown", "html": "html", "text": "text", "pdf": "pdf"}[
                    EXTENSIONS[extension]
                ]
                if pdf_reader_down and extension == ".pdf":
                    raise PdfReaderNotStarted
                extracted = (
                    extract(
                        data,
                        extension,
                        encoding=(old or {}).get("encoding", "utf-8"),
                        obsidian=brain["settings"].get("obsidian", True),
                        cancel=cancel,
                    )
                    if brain["settings"]["formats"].get(format_key)
                    else {"blocks": [], "extraction": "excluded"}
                )
                error = ""
            except InterruptedError:
                # Cancelled while a PDF was being read: not a failure of that file.
                raise
            except PdfReaderNotStarted as exc:
                # The reader never started, so the PDF wasn't read: pending is read again
                # on the next scan instead of being skipped until the file changes.
                pdf_reader_down = True
                extracted = {"blocks": [], "extraction": "pending"}
                error = str(exc)
            except Exception as exc:
                # A PDF that ran out of time or memory lands here too. Its fingerprint is
                # stored below, so later scans skip it until the file changes.
                extracted = {"blocks": [], "extraction": "failed"}
                error = str(exc)[:1000]
            stamp = datetime.fromtimestamp(info.st_mtime, UTC).isoformat()
            document_id = old["id"] if old else identifier("doc")
            versions = copy.deepcopy((old or {}).get("versions", []))
            if old and old["version"] != digest:
                versions.insert(
                    0,
                    {
                        "hash": old["version"],
                        "at": old["dates"]["modified"],
                        "note": "Source changed",
                        "blocks": {block["id"]: block["text"] for block in old["blocks"]},
                    },
                )
                changed.append(document_id)
            elif not old:
                added.append(document_id)
            metadata = (old or {}).get("metadata", {})
            url = metadata.get("url", extracted.get("url", ""))
            doc = {
                **(old or {}),
                "id": document_id,
                "brainId": brain_id,
                "path": relative,
                "folder": str(Path(relative).parent).replace(".", "", 1)
                if Path(relative).parent == Path(".")
                else Path(relative).parent.as_posix(),
                "type": (old or {}).get("type", EXTENSIONS[Path(relative).suffix.lower()]),
                "title": metadata.get("title") or extracted.get("title") or Path(relative).stem,
                "author": metadata.get("author", extracted.get("author", "")),
                "tags": metadata.get("tags", extracted.get("tags", [])),
                "project": metadata.get("project", extracted.get("project", "")),
                "fileProject": extracted.get("project", ""),
                "organization": extracted.get("organization", ""),
                "source": {
                    "url": url,
                    "domain": urlparse(url).hostname or "",
                    "doi": metadata.get("doi", extracted.get("doi", "")),
                },
                "dates": {
                    **(old or {}).get("dates", {}),
                    "added": (old or {}).get("dates", {}).get("added", now()),
                    "modified": stamp,
                    "published": metadata.get("published", extracted.get("published", "")),
                },
                "version": digest,
                "size": info.st_size,
                "fingerprint": fingerprint,
                "fileIdentity": file_identity,
                "blocks": extracted["blocks"],
                "versions": versions,
                "extraction": extracted["extraction"],
                "error": error,
                "reading": (old or {}).get(
                    "reading", {"read": False, "starred": False, "reviewed": False}
                ),
                "origin": origin_for(relative, (old or {}).get("origin")),
                "inbox": (old or {}).get("inbox", relative.startswith("Inbox/")),
                "excluded": (old or {}).get("wasExcluded", False)
                if (old or {}).get("missing")
                else (old or {}).get("excluded", False),
                "annotations": (old or {}).get("annotations", 0),
                "metadata": metadata,
                "encoding": (old or {}).get("encoding", "utf-8"),
                "links": extracted.get("links", []),
                "cites": [],
                "related": [],
                "concepts": [],
                "missing": False,
            }
            if "reader" in extracted:
                doc["reader"] = extracted["reader"]
            else:
                doc.pop("reader", None)
            if "summaryReader" in extracted:
                doc["summaryReader"] = extracted["summaryReader"]
            else:
                doc.pop("summaryReader", None)
            apply_summary(
                doc,
                (str(extracted.get("summary") or ""), str(extracted.get("summarySource") or "")),
            )
            # Preserve OCR against an unchanged source on subsequent scans.
            if old and old.get("ocrVersion") == digest:
                doc.update(blocks=old["blocks"], extraction=old["extraction"], ocrVersion=digest)
            if old and old["version"] == digest and old.get("blocks") != doc["blocks"]:
                # Same file read differently (a newer reader): its passages got new IDs.
                rewritten[document_id] = (digest, old.get("blocks") or [], doc["blocks"])
            if old and old["version"] == digest and old.get("title") != doc["title"]:
                retitled[relative] = str(old.get("title") or "")
            if relative in artifacts:
                doc.update(type="report", origin=artifacts[relative])
            touched.append(doc)
            if progress:
                progress(90 * (index + 1) / max(1, len(paths)))
        # Publish in one immediate transaction: no other process (Rem's Second Brain
        # tools, another window) can write between the fresh read below and the publish.
        with self.lock, self.write_transaction() as db:
            brain = self.brain(brain_id)
            if Path(brain["root"]) != root:
                raise ValueError("Brain moved during indexing. Retrying at the new location.")
            references = self._referenced_documents(brain_id)
            present_ids = {doc["id"] for doc in touched}
            for doc in previous:
                if doc["id"] not in present_ids and doc["id"] in references:
                    touched.append(
                        {
                            **doc,
                            "missing": True,
                            "wasExcluded": doc.get("wasExcluded", doc.get("excluded", False)),
                            "excluded": True,
                            "inbox": False,
                            "extraction": "unavailable",
                        }
                    )
            stored = self.entities("documents", brain_id)
            adopted, kept_newer = merge_stored(
                root,
                set(paths),
                touched,
                stored,
                [folder.relative_to(root).as_posix() for folder in private_inside],
            )
            added = [doc_id for doc_id in added if doc_id not in adopted]
            changed += [doc_id for doc_id, versioned in adopted.values() if versioned]
            for doc_id in kept_newer:
                rewritten.pop(doc_id, None)
            retitled = {
                path: title
                for path, title in retitled.items()
                if not any(doc["path"] == path and doc["id"] in kept_newer for doc in touched)
            }
            targets = link_targets(touched)
            for doc in touched:
                # Sorted: a set of IDs has another order in each process, which would make an
                # unchanged document look changed and be written again.
                found = {linked_document(doc, link, targets) for link in doc.get("links", [])}
                doc["cites"] = sorted(doc_id for doc_id in found if doc_id)
            # Extraction can overlap UI edits. Preserve the latest mutable metadata at publication.
            fresh = {doc["id"]: doc for doc in stored}
            for doc in touched:
                saved = fresh.get(doc["id"])
                if saved:
                    for key in (
                        "reading",
                        "inbox",
                        "excluded",
                        "ignoredIssues",
                        "metadata",
                        "replacedBy",
                        "checkBy",
                        "notSeries",
                    ):
                        if key in saved and not (
                            saved.get("missing")
                            and not doc.get("missing")
                            and key in {"inbox", "excluded"}
                        ):
                            doc[key] = saved[key]
                    for key in ("title", "author", "tags", "project"):
                        if key in saved.get("metadata", {}):
                            doc[key] = saved["metadata"][key]
                    apply_summary(doc)
            # Folder rules as saved now: a new file in a left-out folder is never indexed.
            rules = brain["settings"].get("folderRules")
            for doc in touched:
                apply_rule(doc, rules)
            # Publish one generation atomically; readers keep the preceding generation
            # during extraction. Only rows that differ from what is stored are written.
            wrote = publish_documents(db, brain_id, touched)
            for doc_id in rewritten:
                # Stored vectors name the old passage IDs; the next embedding pass redoes them.
                db.execute("DELETE FROM embeddings WHERE brain=? AND doc=?", (brain_id, doc_id))
            ready = {
                "state": "ready",
                "progress": 100,
                "documents": len(touched),
                "passages": sum(len(doc["blocks"]) for doc in touched),
                "pending": sum(doc["extraction"] in {"pending", "ocr"} for doc in touched),
                "failed": sum(doc["extraction"] == "failed" for doc in touched),
                # Brains indexed before attachments were labelled scan once more.
                "origins": ORIGIN_LABELS,
            }
            generation = brain["index"]["generation"]
            if wrote:
                brain["index"] = {**ready, "asOf": now(), "generation": generation + 1}
                self.put_brain(brain)
            elif {
                key: value
                for key, value in brain["index"].items()
                if key not in {"asOf", "generation"}
            } != ready:
                # Nothing in the brain changed, but its index state did (an earlier
                # failure, a refresh marked as updating): same generation, now ready.
                brain["index"] = {**ready, "asOf": now(), "generation": generation}
                self.put_brain(brain)
            for brain_with_evidence in self._reanchor_evidence(rewritten) - {brain_id}:
                self._portable(brain_with_evidence)
            if wrote:
                self._resolve_citations(brain_id)
            self._retitle_reports(brain_id, retitled, touched)
            if wrote:
                # brain.json is written under the same write lock, so a publish from
                # another process can't land between this generation and its copy.
                self._portable(brain_id, touched)
        if brain["settings"].get("semantic"):
            self.embed(brain_id, cancel or threading.Event())
        if brain["settings"]["formats"].get("ocr"):
            scans = [doc["id"] for doc in touched if doc["extraction"] == "ocr"]
            if scans and shutil.which("tesseract"):
                self.start_task(
                    "ocr",
                    {
                        "brainId": brain_id,
                        "docIds": scans,
                        "language": brain["settings"]["ocrLanguage"],
                    },
                )
        generated = {doc["id"] for doc in touched if doc["origin"] == "generated"}
        self._event_jobs(brain_id, [item for item in added if item not in generated], changed)
        return {"documents": len(touched), "added": len(added), "changed": len(changed)}

    def _retitle_reports(
        self, brain_id: str, retitled: dict[str, str], touched: list[dict[str, Any]]
    ) -> None:
        """Give report records the title a newer reader found in their unchanged file.

        Only a record whose title is still the one the file gave before changes: a title
        the save call or the user chose stays.
        """
        if not retitled:
            return
        titles = {doc["path"]: doc["title"] for doc in touched if doc["path"] in retitled}
        for report in self.entities("reports", brain_id):
            path = str(report.get("artifactPath") or "")
            path = path if path in titles else path + ".html"
            if path not in titles:
                continue
            old = retitled[path]
            if report.get("title") in {old, old[:300]} and titles[path]:
                report["title"] = titles[path][:300]
                self.put("reports", report)

    def _reanchor_evidence(
        self, rewritten: dict[str, tuple[str, list[dict[str, Any]], list[dict[str, Any]]]]
    ) -> set[str]:
        """Re-find evidence on documents whose current version was read again.

        ``rewritten`` maps a document ID to its version, old passages and new passages.
        Evidence pinned to an earlier version reads that version's stored passages and
        is left alone. Returns the brains whose records changed.
        """
        if not rewritten:
            return set()
        old_text = {
            doc_id: {block["id"]: block["text"] for block in old}
            for doc_id, (_, old, _) in rewritten.items()
        }

        def fix(evidence: dict[str, Any]) -> bool:
            entry = rewritten.get(str(evidence.get("docId", "")))
            if not entry or evidence.get("version", entry[0]) != entry[0]:
                return False
            return reanchor(evidence, old_text[evidence["docId"]], entry[2])

        brains: set[str] = set()
        for kind in EVIDENCE_KINDS:
            for item in self.entities(kind):
                if kind == "citations":
                    evidence = [item]
                else:
                    evidence = evidence_references({kind: [item]})
                # Every reference is fixed, so no short-circuit here.
                if any([fix(reference) for reference in evidence]):
                    self.put(kind, item)
                    brains.add(item["brainId"])
        for doc_id, (version, _, _) in rewritten.items():
            self._passage_cache.pop((doc_id, version), None)
        return brains

    def _resolve_citations(self, brain_id: str) -> None:
        reports = self.entities("reports")
        brain_ids = [brain["id"] for brain in self.brains()]
        # Most citations only need their document's version. Whole documents, which hold
        # every passage and earlier version, are decoded for the few that need passages.
        headers = self.document_headers(
            brain_ids, {citation["docId"] for report in reports for citation in report["citations"]}
        )
        decoded: dict[str, list[dict[str, Any]]] = {}

        def passages(doc_id: str) -> list[dict[str, Any]]:
            if doc_id not in decoded:
                decoded[doc_id] = self.entity("documents", doc_id)["blocks"]
            return decoded[doc_id]

        for report in reports:
            before = encode(report["citations"])
            for citation in report["citations"]:
                doc = headers.get(citation["docId"])
                if not doc or doc.get("missing"):
                    citation["state"] = "unavailable"
                elif doc["version"] != citation["version"]:
                    matches = [
                        block for block in passages(doc["id"]) if citation["quote"] in block["text"]
                    ]
                    citation["state"] = "changed" if len(matches) == 1 else "relocate"
                elif citation["state"] in {"unavailable", "changed", "relocate"} and (
                    # Re-reading the same version can leave a quote with no passage.
                    not citation.get("blockId")
                    or any(block["id"] == citation["blockId"] for block in passages(doc["id"]))
                ):
                    citation["state"] = "unreviewed"
            if encode(report["citations"]) != before:
                self.put("reports", report)

    def _referenced_documents(self, brain_id: str) -> set[str]:
        references = {
            item["docId"]
            for item in evidence_references({kind: self.entities(kind) for kind in EVIDENCE_KINDS})
        }
        references |= {
            item["docId"]
            for collection in self.entities("collections", brain_id)
            for section in collection["sections"]
            for item in section["items"]
        }
        references |= {
            item["docId"]
            for report in self.entities("reports", brain_id)
            for item in report["sourceVersions"]
        }
        return references

    def health(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        from gofer.ui.brain_health import health

        return health(self, payload)

    def _lifecycle_health(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        """Replaced-by suggestions for report families, and check-by reminders."""
        from gofer.ui.brain_health import lifecycle_health

        return lifecycle_health(self, payload)

    def access_health(self, brains: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Folder-level problems: brain folders, or their Git folders, other accounts can
        read, and case-only twin files a backup can't hold."""
        from gofer.ui.brain_health import access_health

        return access_health(self, brains)

    def absolute_links(
        self, brain_id: str, *, apply: bool = False, expected: Any = None
    ) -> dict[str, Any]:
        from gofer.ui.brain_health import absolute_links

        return absolute_links(self, brain_id, apply=apply, expected=expected)

    def mutate(self, params: dict[str, Any]) -> dict[str, Any]:
        kind, item_id = str(params.get("kind")), str(params.get("id", ""))
        if kind not in KINDS:
            raise ValueError("Unknown library item type")
        with self.lock:
            existing = next((item for item in self.entities(kind) if item["id"] == item_id), None)
            item = copy.deepcopy(params.get("item") or {})
            brain_id = str((existing or item).get("brainId", ""))
            brain = self.brain(brain_id)
            if not Path(brain["root"]).is_dir():
                raise ValueError("Brain folder is unavailable")
            if params.get("delete"):
                if kind == "documents":
                    if not existing:
                        raise ValueError("Document does not exist")
                    # Recoverable deletion, even where a native desktop trash API is unavailable.
                    source = source_path(Path(brain["root"]), existing["path"])
                    trash = source_path(
                        Path(brain["root"]),
                        f".raticode/trash/{uuid.uuid4().hex}/{Path(existing['path']).name}",
                    )
                    trash.parent.mkdir(parents=True)
                    source.rename(trash)
                with self.connect() as db:
                    db.execute("DELETE FROM entities WHERE kind=? AND id=?", (kind, item_id))
                    if kind == "documents":
                        db.execute("DELETE FROM passages WHERE doc=?", (item_id,))
                        db.execute("DELETE FROM vectors WHERE doc=?", (item_id,))
                if kind == "documents" and item_id in self._referenced_documents(brain_id):
                    assert existing is not None
                    self.put(
                        kind,
                        {
                            **existing,
                            "missing": True,
                            "excluded": True,
                            "inbox": False,
                            "extraction": "unavailable",
                        },
                    )
                    self._resolve_citations(brain_id)
                self._portable(brain_id)
                if kind == "citations" and existing:
                    self._count_annotations(existing["docId"])
                    self._portable(brain_id)
                return {"id": item_id, "deleted": True}
            if not item_id or len(item_id) > 150 or not isinstance(item, dict):
                raise ValueError("Invalid library item")
            item.update(id=item_id, brainId=brain_id)
            if kind == "documents":
                if not existing:
                    raise ValueError("Documents are created by indexing or capture")
                original = existing
                editable = {
                    "title",
                    "author",
                    "tags",
                    "project",
                    "reading",
                    "inbox",
                    "excluded",
                    "encoding",
                    "ignoredIssues",
                    "checkBy",
                    "summary",
                }
                patch = {key: value for key, value in item.items() if key in editable}
                # Every document edit sends the excluded flag it shows; only a change is
                # the user's own choice, which a folder rule then no longer undoes.
                if "excluded" in patch:
                    patch["excluded"] = bool(patch["excluded"])
                    if patch["excluded"] == bool(existing.get("excluded")):
                        del patch["excluded"]
                    else:
                        folder = left_out_folder(
                            existing["path"], brain["settings"].get("folderRules")
                        )
                        if folder and not patch["excluded"]:
                            raise ValueError(
                                f"This file is in {folder}, which is left out of search. "
                                "Change that folder's rule in Brain settings › Folders."
                            )
                        existing = {
                            key: value for key, value in existing.items() if key != "excludedBy"
                        }
                # Every document edit sends the summary it shows; only a different one
                # sets (or, when empty, clears) the summary chosen in Edit metadata.
                wanted = checked_summary(patch.pop("summary")) if "summary" in patch else None
                if "checkBy" in patch:
                    from gofer.ui.brain_families import check_by

                    patch["checkBy"] = check_by(patch["checkBy"])
                metadata = {
                    **existing.get("metadata", {}),
                    **{
                        key: patch[key]
                        for key in ("title", "author", "tags", "project")
                        if key in patch
                    },
                }
                if wanted is not None and wanted != clean_summary(existing.get("summary")):
                    # A summary the same as the file's own is no edit.
                    if wanted and wanted != file_summary(existing)[0]:
                        metadata["summary"] = wanted
                    else:
                        metadata.pop("summary", None)
                if "dates" in item:
                    metadata["published"] = item["dates"].get("published", "")
                if "source" in item:
                    metadata.update(
                        {key: str(item["source"].get(key, "")) for key in ("url", "doi")}
                    )
                item = {
                    **existing,
                    **patch,
                    "metadata": metadata,
                    "source": {
                        **existing["source"],
                        "url": metadata.get("url", existing["source"].get("url", "")),
                        "doi": metadata.get("doi", existing["source"].get("doi", "")),
                        "domain": urlparse(
                            metadata.get("url", existing["source"].get("url", ""))
                        ).hostname
                        or "",
                    },
                    "dates": {
                        **existing["dates"],
                        "published": metadata.get(
                            "published", existing["dates"].get("published", "")
                        ),
                    },
                }
                apply_summary(item)
                # Store only the fields this edit changed, in one immediate transaction:
                # a re-index another process publishes meanwhile keeps its passages and
                # versions. Passages are rebuilt from the record as stored.
                with self.write_transaction() as db:
                    stored = self.edit_fields(item_id, original, item)
                    if "excluded" in patch or "title" in patch:
                        db.execute("DELETE FROM passages WHERE doc=?", (item_id,))
                        if not stored.get("excluded") and stored["extraction"] == "ready":
                            for block in stored["blocks"]:
                                db.execute(
                                    "INSERT INTO passages VALUES(?,?,?,?,?)",
                                    (
                                        brain_id,
                                        item_id,
                                        block["id"],
                                        stored["title"],
                                        block["text"],
                                    ),
                                )
                    if any(item.get(key) != existing.get(key) for key in ("excluded", "title")):
                        db.execute("DELETE FROM vectors WHERE doc=?", (item_id,))
                    self._portable(brain_id)
                if brain["settings"].get("semantic") and any(
                    item.get(key) != existing.get(key) for key in ("excluded", "title")
                ):
                    self.start_task("index", {"brainId": brain_id, "force": True})
                return stored
            elif kind == "citations":
                self.validate_evidence(item)
            elif kind == "collections":
                for section in item.get("sections", []):
                    for evidence in section.get("items", []):
                        self.validate_evidence(evidence)
                item["updated"] = now()
            elif kind == "reports":
                if not existing:
                    raise ValueError("Reports must be created by the report generator")
                old_citations = {citation["id"]: citation for citation in existing["citations"]}
                for citation in item.get("citations", []):
                    old = old_citations.get(citation["id"])
                    if not old or any(
                        citation.get(key) != old.get(key)
                        for key in ("docId", "blockId", "version", "quote")
                    ):
                        self.validate_evidence(citation)
                # Immutable provenance and authored artifact; only evidence review is mutable.
                item = {
                    **existing,
                    "claims": item.get("claims", existing["claims"]),
                    "citations": item.get("citations", existing["citations"]),
                    "draft": bool(item.get("draft", existing.get("draft", False))),
                }
                if existing.get("draft") and not item["draft"]:
                    if any(not claim.get("reviewed") for claim in item["claims"]) or any(
                        c["state"] != "found" for c in item["citations"]
                    ):
                        raise ValueError("Review all claims and citations before publishing")
                    for doc_id in self.documents_at(existing["artifactPath"], [brain_id]):
                        self.edit_document(doc_id, lambda doc: doc.update(inbox=False))
            elif kind == "projects":
                name = str(item.get("name") or "").strip()
                aliases = item.get("aliases", [])
                roots = item.get("roots", [])
                if not 1 <= len(name) <= 120:
                    raise ValueError("A project needs a name under 120 characters")
                if not isinstance(aliases, list) or len(aliases) > 40:
                    raise ValueError("A project can have up to 40 other names")
                if not isinstance(roots, list) or len(roots) > 20:
                    raise ValueError("A project can have up to 20 folders")
                if any(not isinstance(root, str) or not Path(root).is_absolute() for root in roots):
                    raise ValueError("Project folders must be absolute paths")
                item = {
                    "id": item_id,
                    "brainId": brain_id,
                    "name": name,
                    "aliases": sorted(
                        {str(alias).strip()[:120] for alias in aliases if str(alias).strip()}
                        - {name}
                    ),
                    "roots": sorted({str(root).rstrip("/") for root in roots}),
                    "color": str(item.get("color") or "")[:20],
                }
            elif kind == "topics":
                name = str(item.get("name") or "").strip()
                members = item.get("members", [])
                if not 1 <= len(name) <= 80:
                    raise ValueError("Name the topic in under 80 characters")
                if not isinstance(members, list) or not all(isinstance(m, str) for m in members):
                    raise ValueError("A named topic lists its documents")
                item = {"id": item_id, "brainId": brain_id, "name": name, "members": members}
            elif kind == "jobs":
                from gofer.ui.brain_job_sources import source_rules

                item["sourceRules"] = source_rules(
                    item,
                    self.entities("collections", brain_id),
                    self.entities("savedSearches", brain_id),
                )
                if existing:
                    for key in ("seenVersions", "lastSuccessfulRunAt", "lastRun", "lastScheduled"):
                        if key in existing:
                            item[key] = existing[key]
                safe_relative(str(item.get("destination", "Summaries")))
                limits = item.get("limits", {})
                trigger = item.get("trigger", {})
                if item.get("recipe") not in {
                    "summarize-new",
                    "digest",
                    "refresh-comparison",
                } or trigger.get("kind") not in {"manual", "schedule", "added", "changed"}:
                    raise ValueError("Choose a supported research recipe and trigger")
                if trigger["kind"] == "schedule":
                    from zoneinfo import ZoneInfo

                    if trigger.get("day") not in {
                        "Every day",
                        "Weekdays",
                        "Mondays",
                        "Fridays",
                    } or not re.fullmatch(
                        r"(?:[01]\d|2[0-3]):[0-5]\d", str(trigger.get("time", ""))
                    ):
                        raise ValueError("Choose a valid schedule day and time")
                    ZoneInfo(trigger.get("timezone", "UTC"))
                if (
                    not 1 <= int(limits.get("documents", 10)) <= 100
                    or not 1 <= int(limits.get("turns", 3)) <= 10
                ):
                    raise ValueError("Job limits must be 1–100 documents and 1–10 turns")
                provider = item.get("provider", {})
                item["provider"] = {
                    key: provider[key]
                    for key in ("id", "model", "profile", "effort")
                    if key in provider
                }
                if item.get("enabled") and not item.get("provider"):
                    raise ValueError("Choose a Rem provider before enabling this job")
            self.put(kind, item)
            if kind == "citations":
                self._count_annotations(item["docId"])
            self._portable(brain_id)
            return item

    def _count_annotations(self, doc_id: str) -> None:
        """Store a document's citation count, writing only that field."""
        with self.write_transaction():
            count = sum(citation["docId"] == doc_id for citation in self.entities("citations"))
            self.edit_document(doc_id, lambda doc: doc.update(annotations=count))

    def confirm_replacement(self, older_id: str, newer_id: str) -> dict[str, Any]:
        """Mark older_id as replaced by newer_id, or clear the mark when newer_id is empty.

        The link is stored on the document record and written to the brain's portable
        metadata. The report files themselves are not changed.
        """
        from gofer.ui.brain_families import newest_replacement

        # One immediate transaction from the checks to brain.json, writing only the mark:
        # a re-index another process publishes meanwhile keeps both.
        with self.lock, self.write_transaction():
            older = self.entity("documents", older_id)
            brain = self.brain(older["brainId"])
            if not Path(brain["root"]).is_dir():
                raise ValueError("Brain folder is unavailable")
            mark: dict[str, Any] | None = None
            if newer_id:
                newer = self.entity("documents", newer_id)
                if newer["brainId"] != older["brainId"]:
                    raise ValueError("A report can only be replaced by one in the same brain")
                if newer_id == older_id:
                    raise ValueError("A report can't replace itself")
                by_id = {doc["id"]: doc for doc in self.entities("documents", older["brainId"])}
                if older_id in newest_replacement(newer, by_id):
                    raise ValueError(
                        "That report is already marked as replaced by this one. "
                        "Clear that mark first."
                    )
                mark = {"docId": newer_id, "at": now()}

            def replace(doc: dict[str, Any]) -> None:
                if mark is None:
                    doc.pop("replacedBy", None)
                else:
                    doc["replacedBy"] = mark

            older = self.edit_document(older_id, replace)
            self._portable(older["brainId"])
            return older

    def validate_evidence(self, evidence: dict[str, Any]) -> dict[str, Any]:
        doc = self.entity("documents", str(evidence.get("docId", "")))
        version = evidence.get("version") or doc["version"]
        blocks = (
            {block["id"]: block["text"] for block in doc["blocks"]}
            if version == doc["version"]
            else next(
                (entry["blocks"] for entry in doc["versions"] if entry["hash"] == version), {}
            )
        )
        block_id = evidence.get("blockId", "")
        if block_id and block_id not in blocks:
            raise ValueError("Evidence passage is not present in the pinned source version")
        quote = evidence.get("quote")
        if not block_id and quote:
            # A quote without a passage: use the one passage that contains it.
            if not blocks and version != doc["version"]:
                raise ValueError(
                    "That source version is unavailable. Leave version out to use the current one."
                )
            block_id = locate_quote(doc, blocks, quote)
            evidence["blockId"] = block_id
        if block_id and quote is None:
            evidence["quote"] = blocks[block_id]
            quote = evidence["quote"]
        if quote is not None:
            if not quote or quote not in blocks.get(block_id, ""):
                raise ValueError("Citation text does not match its source passage")
            text = blocks[block_id]
            evidence.update(selector=quote_selector(text, quote), snapshot=text)
        evidence["version"] = version
        return doc

    def resolve_evidence(
        self, entries: Any, readable: Callable[[str], object]
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Check the evidence a Rem task or thread gave with a saved report.

        `readable(brain_id)` raises ValueError when the saver may not read that brain;
        it runs before the passages are looked at, so an error never names passages
        from another brain. Each entry is checked with validate_evidence, which finds
        the passage for a quote given without blockId. A bad entry is marked and left
        out instead of failing the save. Returns the citations to record and one mark
        per entry, numbered as given so the report's [n] references still match.
        """
        if entries is None:
            return [], []
        if not isinstance(entries, list):
            return [], [{"n": 0, "status": "rejected", "error": "evidence must be a list"}]
        citations: list[dict[str, Any]] = []
        marks: list[dict[str, Any]] = []
        for index, reference in enumerate(entries[:500]):
            n = index + 1
            try:
                entry = evidence_entry(reference)
                given = {key for key in ("blockId", "version") if entry.get(key)}
                try:
                    cited = self.entity("documents", entry["docId"])
                    readable(cited["brainId"])
                except ValueError:
                    raise ValueError(
                        f"{entry['docId']} isn't a document in the brains you can read. "
                        "Use the documentId that search or read_note returned."
                    ) from None
                if is_left_out(cited):
                    # Checked before the quote, so a save can't test what the file says.
                    raise ValueError(LEFT_OUT_REFUSAL)
                self.validate_evidence(entry)
            except (ValueError, KeyError, TypeError) as exc:
                marks.append(
                    {
                        "n": n,
                        "status": "rejected",
                        **(
                            {"docId": reference["docId"]}
                            if isinstance(reference, dict)
                            and isinstance(reference.get("docId"), str)
                            else {}
                        ),
                        "error": str(exc),
                    }
                )
                continue
            citations.append({**entry, "id": f"c-{n}", "n": n, "state": "unreviewed"})
            marks.append(
                {
                    "n": n,
                    "status": "cited",
                    "docId": entry["docId"],
                    "blockId": entry["blockId"],
                    "version": entry["version"],
                    **({"found": sorted({"blockId", "version"} - given)} if len(given) < 2 else {}),
                }
            )
        if len(entries) > 500:
            marks.append({"n": 501, "status": "rejected", "error": "Only 500 citations are kept"})
        return citations, marks

    def update_brain(self, params: dict[str, Any]) -> dict[str, Any]:
        backup_patch = params["patch"].get("backup")
        if isinstance(backup_patch, dict) and backup_patch.get("folder"):
            # Checked outside the lock: a slow or sleeping drive must not hold up the library.
            brain = self.brain(str(params["id"]))
            chosen = validate_backup(backup_patch, Path(brain["root"]))["folder"]
            if chosen != backup_settings(brain)["folder"]:
                probe_folder(Path(chosen))
        with self.lock:
            brain = self.brain(str(params["id"]))
            patch = params["patch"]
            reindex = False
            if "root" in patch and patch["root"] != brain["root"]:
                root = Path(patch["root"]).resolve(strict=True)
                portable = json.loads(read_source(root, ".raticode/brain.json", MAX_MANIFEST))
                if portable.get("brain", {}).get("id") != brain["id"]:
                    raise ValueError("The selected folder has a different brain identity")
                brain["root"] = str(root)
                reindex = True
            brain["name"] = str(patch.get("name", brain["name"]))
            rules_changed = False
            if "settings" in patch:
                settings = {**brain["settings"], **patch["settings"]}
                validate_settings(settings)
                # Left out of brain.json until used, so older Raticode builds can still
                # open brains that have no folder rules.
                rules = checked_rules(settings.pop("folderRules", None))
                if rules:
                    settings["folderRules"] = rules
                rules_changed = rules != (brain["settings"].get("folderRules") or {})
                if settings.get("semantic") and importlib.util.find_spec("fastembed") is None:
                    raise ValueError(
                        "Local semantic search requires the packaged FastEmbed component"
                    )
                if settings.get("embeddings") == "cloud" and not settings.get("allowCloud"):
                    raise ValueError("Allow cloud processing before enabling cloud embeddings")
                reindex = reindex or any(
                    settings.get(key) != brain["settings"].get(key)
                    for key in (
                        "semantic",
                        "embeddings",
                        "embeddingProfile",
                        "embeddingModel",
                        "formats",
                        "obsidian",
                    )
                )
                extraction_changed = any(
                    settings.get(key) != brain["settings"].get(key)
                    for key in ("formats", "obsidian")
                )
                revoked_cloud = brain["settings"].get("allowCloud") and not settings.get(
                    "allowCloud"
                )
                brain["settings"] = settings
                if revoked_cloud:
                    for task in self.snapshot()["tasks"]:
                        if (
                            task["state"] == "running"
                            and task["kind"] in {"report", "job", "compare"}
                            and brain["id"] in task.get("sourceBrainIds", [task["brainId"]])
                            and not task.get("localProvider")
                        ):
                            event = self.cancel.get(task["id"])
                            if event:
                                event.set()
                if extraction_changed:
                    for doc in self.entities("documents", brain["id"]):
                        doc["fingerprint"] = ""
                        self.put("documents", doc)
            if "backup" in patch:
                previous = backup_settings(brain)
                brain["backup"] = validate_backup(patch["backup"], Path(brain["root"]))
                if brain["backup"]["enabled"] and not previous["enabled"]:
                    # The 7-day warning counts from here until the first verified backup.
                    brain["backupStatus"] = {**brain.get("backupStatus", {}), "enabledAt": now()}
            brain["lastOpened"] = patch.get("lastOpened", brain["lastOpened"])
            self.put_brain(brain)
            if (
                rules_changed
                and self._apply_folder_rules(brain)
                and brain["settings"].get("semantic")
            ):
                # Files back in search need their meaning vectors.
                reindex = True
            self._portable(brain["id"])
        if reindex:
            self.start_task("index", {"brainId": brain["id"], "force": True})
        return brain

    def _apply_folder_rules(self, brain: dict[str, Any]) -> int:
        """Leave documents out of search, or put them back, after the folder rules changed.

        Only library records and the search index change; files are never touched.
        Returns how many documents changed.
        """
        rules = brain["settings"].get("folderRules")
        changed = 0
        with self.connect() as db:
            for doc in self.entities("documents", brain["id"]):
                if not apply_rule(doc, rules):
                    continue
                changed += 1
                db.execute(
                    "UPDATE entities SET body=? WHERE kind='documents' AND id=?",
                    (encode(doc), doc["id"]),
                )
                db.execute("DELETE FROM passages WHERE doc=?", (doc["id"],))
                db.execute("DELETE FROM vectors WHERE doc=?", (doc["id"],))
                if not doc.get("excluded") and doc["extraction"] == "ready":
                    for block in doc["blocks"]:
                        db.execute(
                            "INSERT INTO passages VALUES(?,?,?,?,?)",
                            (brain["id"], doc["id"], block["id"], doc["title"], block["text"]),
                        )
        return changed

    def folder_rules(self, brain_ids: Sequence[str]) -> dict[str, dict[str, str]]:
        """Each brain's folder rules, for brains that have any."""
        return {
            brain_id: rules
            for brain_id in brain_ids
            if (rules := self.brain(brain_id)["settings"].get("folderRules"))
        }

    def request(self, action: str, params: dict[str, Any]) -> Any:
        if action == "snapshot":
            return self.poll(
                str(params.get("revision") or ""),
                recheck=bool(params.get("recheck")),
                passages=params.get("passages") is True,
            )
        if action == "open":
            return self.open(params)
        if action == "update_brain":
            return self.update_brain(params)
        if action == "mutate":
            return self.mutate(params)
        if action == "preferences":
            with self.connect() as db:
                db.execute(
                    "INSERT OR REPLACE INTO preferences VALUES('view',?)",
                    (
                        encode(
                            {
                                key: params[key]
                                for key in ("activeBrainId", "views")
                                if key in params
                            }
                        ),
                    ),
                )
            return {}
        if action == "remove":
            with self.lock, self.connect() as db:
                self.brain(str(params["id"]))
                for task in self.snapshot()["tasks"]:
                    if (
                        params["id"] in task.get("sourceBrainIds", [task["brainId"]])
                        and task["id"] in self.cancel
                    ):
                        self.cancel[task["id"]].set()
                db.execute("DELETE FROM brains WHERE id=?", (params["id"],))
                db.execute("DELETE FROM entities WHERE brain=?", (params["id"],))
                db.execute("DELETE FROM passages WHERE brain=?", (params["id"],))
                db.execute("DELETE FROM vectors WHERE brain=?", (params["id"],))
                db.execute("DELETE FROM embeddings WHERE brain=?", (params["id"],))
                db.execute("DELETE FROM observations WHERE brain=?", (params["id"],))
                db.execute("DELETE FROM topic_state WHERE brain=?", (params["id"],))
                self._vector_cache.pop(params["id"], None)
                db.execute("DELETE FROM external_sources WHERE brain=?", (params["id"],))
            return {}
        if action == "task":
            return self.start_task(str(params["kind"]), params, label=params.get("label"))
        if action == "report_sources":
            docs, selection = self._report_sources({**params, "sourceSelection": "auto"})
            return {
                **selection,
                "sources": [
                    {key: doc[key] for key in ("id", "brainId", "title", "path", "version")}
                    for doc in docs
                ],
            }
        if action == "job_sources":
            job = copy.deepcopy(params["job"])
            if job.get("id"):
                existing_job = next(
                    (item for item in self.entities("jobs") if item["id"] == job["id"]), {}
                )
                for key in ("seenVersions", "lastSuccessfulRunAt"):
                    if key in existing_job:
                        job[key] = existing_job[key]
            docs, _ = self._job_sources(job, datetime.now(UTC))
            count = min(int(job.get("limits", {}).get("documents", 10)), 100)
            if job["recipe"] == "summarize-new":
                count = min(count, int(job.get("limits", {}).get("turns", 3)))
            count = max(0, count)
            return {
                "eligibleCount": len(docs),
                "selectedCount": min(len(docs), count),
                "remainingCount": max(0, len(docs) - count),
                "sources": [
                    {key: doc[key] for key in ("id", "title", "path")} for doc in docs[:count]
                ],
            }
        if action == "cancel":
            task = self.task(str(params["id"]))
            if task["state"] == "running" and task["id"] in self.cancel:
                self.cancel[task["id"]].set()
            return task
        if action == "dismiss":
            with self.connect() as db:
                if self.task(str(params["id"]))["state"] == "running":
                    raise ValueError("Cancel a task before dismissing it")
                db.execute("DELETE FROM tasks WHERE id=?", (params["id"],))
            return {}
        if action == "import_preview":
            manifest, entries = checked_archive(Path(params["path"]))
            lib = manifest["library"]
            versions = sum(len(doc.get("versions", [])) for doc in lib.get("documents", []))
            existing = {doc["version"] for doc in self.entities("documents")}
            registered = next(
                (b for b in self.brains() if b["id"] == manifest["brain"]["id"]), None
            )
            return {
                # Whether this package's brain is registered here, and whether its folder
                # is still there: a brain whose folder is gone can be restored over.
                "registered": {
                    "name": registered["name"],
                    "root": registered["root"],
                    "available": Path(registered["root"]).is_dir(),
                }
                if registered
                else None,
                "name": manifest["brain"]["name"],
                "format": "Raticode brain package v1",
                "exported": manifest.get("exported", ""),
                "size": sum(entry.file_size for entry in entries),
                "counts": [[kind, len(lib.get(kind, []))] for kind in KINDS]
                + [["Retained source versions", versions]],
                "unsupported": [
                    [entry.filename, "Kept as an attachment"]
                    for entry in entries
                    if entry.filename.startswith("files/")
                    and Path(entry.filename).suffix.lower() not in EXTENSIONS
                ],
                "duplicates": sum(doc["version"] in existing for doc in lib.get("documents", [])),
                "conflicts": [],
                "losses": [],
            }
        if action == "original":
            doc = self.entity("documents", str(params["id"]))
            brain = self.brain(doc["brainId"])
            data = read_source(Path(brain["root"]), doc["path"])
            if Path(doc["path"]).suffix.lower() == ".pdf":
                import base64

                return {"mime": "application/pdf", "data": base64.b64encode(data).decode()}
            html = Path(doc["path"]).suffix.lower() in {".html", ".htm"}
            content = data.decode(doc.get("encoding", "utf-8"))
            if not html:
                return {"mime": "text/plain", "content": content}
            # Pictures in the document's own folder, which the view draws in as data: URIs.
            # A private brain's folder inside this one keeps its pictures to itself.
            pictures, left = nearby_pictures(
                Path(brain["root"]), doc["path"], content, self.private_brains_inside(brain)
            )
            return {
                "mime": "text/html",
                "content": preview_html(content),
                "pictures": pictures,
                "picturesLeftOut": left,
            }
        if action == "ignore_health":
            issues = {issue["id"]: issue for issue in self.snapshot()["health"]}
            with self.lock, self.write_transaction():
                # brain.json holds documents but not the brain's own ignored issues, so
                # write it once for each brain with an edited document.
                changed: dict[str, None] = {}
                for issue_id in params["ids"]:
                    if issue_id in issues and "brainId" in issues[issue_id]:
                        brain = self.brain(issues[issue_id]["brainId"])
                        brain["ignoredIssues"] = list(
                            set(brain.get("ignoredIssues", []) + [issue_id])
                        )
                        self.put_brain(brain)
                    elif issue_id in issues:

                        def ignore(doc: dict[str, Any], issue: str = issue_id) -> None:
                            doc["ignoredIssues"] = list(set(doc.get("ignoredIssues", []) + [issue]))

                        doc = self.edit_document(issues[issue_id]["docId"], ignore)
                        changed[doc["brainId"]] = None
                for brain_id in changed:
                    self._portable(brain_id)
            return {}
        if action == "backup_estimate":
            return self.backup_estimate(str(params["brainId"]))
        if action == "absolute_links_preview":
            return self.absolute_links(str(params["brainId"]))
        if action == "restrict_access":
            brain = self.brain(str(params["brainId"]))
            remaining = restrict_brain(Path(brain["root"]))
            self.recheck_health()
            return {"remaining": [item["path"] for item in remaining]}
        if action == "search":
            return self.search(params)
        if action == "passages":
            return self.passages(params.get("ids"), history=params.get("history") is True)
        if action == "report_families":
            from gofer.ui.brain_families import report_families

            return report_families(self.entities("documents", str(params["brainId"])))
        if action == "confirm_replacement":
            return self.confirm_replacement(
                str(params.get("olderId", "")), str(params.get("newerId", ""))
            )
        if action == "clear_replacement":
            return self.confirm_replacement(str(params.get("docId", "")), "")
        if action == "mark_series":
            return self.mark_series(
                str(params.get("seriesId", "")), params.get("notSeries", True) is not False
            )
        if action == "related":
            doc = self.entity("documents", str(params["id"]))
            return [item["docId"] for item in self._similar(doc) if not item["revision"]][:5]
        if action == "projects":
            return self.projects(str(params["brainId"]))
        if action == "connections":
            return self.connections(str(params["id"]))
        if action == "topics":
            return self.topics(str(params["brainId"]))
        if action == "topic_layout":
            return self.topic_layout(str(params["brainId"]), str(params["topicId"]))
        if action == "backfill_provenance":
            return self.backfill_provenance(str(params["brainId"]), conversations=True)
        raise ValueError("Unknown Second Brain action")

    # ------------------------------------------------ projects, provenance, topics

    def _similar(self, doc: dict[str, Any]) -> list[dict[str, Any]]:
        from gofer.ui.brain_connections import similar_documents

        return similar_documents(self, doc)

    def projects(self, brain_id: str) -> dict[str, Any]:
        from gofer.ui.brain_connections import projects

        return projects(self, brain_id)

    def connections(self, doc_id: str) -> dict[str, Any]:
        """Everything known about one document, each relationship labelled with its basis."""
        from gofer.ui.brain_connections import connections

        return connections(self, doc_id)

    def topics(self, brain_id: str) -> dict[str, Any]:
        from gofer.ui.brain_connections import topics

        return topics(self, brain_id)

    def topic_layout(self, brain_id: str, topic_id: str) -> dict[str, Any]:
        from gofer.ui.brain_connections import topic_layout

        return topic_layout(self, brain_id, topic_id)

    def _artifact_record(
        self, brain: dict[str, Any], relative: str, title: str, provenance: dict[str, Any]
    ) -> dict[str, Any]:
        from gofer.ui.brain_artifacts import artifact_record

        return artifact_record(self, brain, relative, title, provenance)

    @staticmethod
    def _describe_artifact(
        record: dict[str, Any],
        title: str,
        question: str,
        citations: list[dict[str, Any]] | None,
    ) -> None:
        """Put the title, question and checked citations a save call gave on its record."""
        from gofer.ui.brain_artifacts import describe_artifact

        describe_artifact(record, title, question, citations)

    def record_artifact(
        self,
        path: Path,
        provenance: dict[str, Any],
        *,
        title: str = "",
        question: str = "",
        citations: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any] | None:
        """Register a report a Rem task saved into a registered brain, with how it was made."""
        from gofer.ui.brain_artifacts import record_artifact

        return record_artifact(
            self, path, provenance, title=title, question=question, citations=citations
        )

    def apply_pending_reports(self) -> int:
        """Store the report records save_note queued while the library was busy."""
        from gofer.ui.brain_artifacts import apply_pending_reports

        return apply_pending_reports(self)

    def _apply_pending_report(self, report: dict[str, Any]) -> int | None:
        """1 when stored, 0 when dropped, None to try again later."""
        from gofer.ui.brain_artifacts import apply_pending_report

        return apply_pending_report(self, report)

    def observe(self, doc: dict[str, Any], kind: str, actor: dict[str, Any]) -> None:
        """Remember that a Rem thread read a document (one row per thread and document)."""
        from gofer.ui.brain_artifacts import observe

        observe(self, doc, kind, actor)

    def _maybe_backfill(self, brain_id: str) -> None:
        from gofer.ui.brain_artifacts import maybe_backfill

        maybe_backfill(self, brain_id)

    def backfill_provenance(
        self, brain_id: str, *, conversations: bool, runs: Collection[str] | None = None
    ) -> dict[str, int]:
        """Attach provenance to existing reports. Never edits files or replaces known facts."""
        from gofer.ui.brain_artifacts import backfill_provenance

        return backfill_provenance(self, brain_id, conversations=conversations, runs=runs)

    def task(self, task_id: str) -> dict[str, Any]:
        with self.connect() as db:
            row = db.execute("SELECT body FROM tasks WHERE id=?", (task_id,)).fetchone()
        if row is None:
            raise ValueError("Task not found")
        return dict(json.loads(row[0]))

    def _task_update(self, task_id: str, **patch: Any) -> None:
        with self.lock, self.connect() as db:
            task = self.task(task_id)
            task.update(patch)
            db.execute("UPDATE tasks SET body=? WHERE id=?", (encode(task), task_id))

    def start_task(
        self,
        kind: str,
        params: dict[str, Any],
        *,
        label: str | None = None,
        busy_timeout: float | None = None,
    ) -> dict[str, Any]:
        """Record a task and start its worker thread. ``busy_timeout`` is as for ``connect``."""
        operations = {
            "index",
            "ocr",
            "encoding",
            "capture",
            "import",
            "export",
            "report",
            "job",
            "bibliography",
            "repair-link",
            "repair-absolute-links",
            "add-files",
            "compare",
            "backup",
        }
        if kind not in operations:
            raise ValueError("Unknown Second Brain operation")
        with self.lock:
            if len(self.cancel) >= 16:
                raise ValueError(
                    "Too many Second Brain tasks are queued. Wait for a task to finish."
                )
            brain_id = str(params.get("brainId", ""))
            if brain_id:
                self.brain(brain_id)
            if kind == "job":
                active = next(
                    (
                        task
                        for task in self.snapshot()["tasks"]
                        if task["state"] == "running" and task.get("jobId") == params.get("jobId")
                    ),
                    None,
                )
                if active:
                    if params.get("event"):
                        self.deferred_jobs.add(str(params["jobId"]))
                    return dict(active)
            if kind == "backup":
                active = next(
                    (
                        task
                        for task in self.snapshot()["tasks"]
                        if task["state"] == "running"
                        and task["kind"] == "backup"
                        and task["brainId"] == brain_id
                    ),
                    None,
                )
                if active:
                    return dict(active)
            if kind == "index":
                if brain_id in self._scan_pending:
                    if params.get("force"):
                        self.deferred_scans.add(brain_id)
                    return next(
                        task
                        for task in self.snapshot()["tasks"]
                        if task["kind"] == "index"
                        and task["brainId"] == brain_id
                        and task["state"] == "running"
                    )
            from gofer.ui.brain_privacy import provider_is_local

            fields = {
                "brainId",
                "docId",
                "docIds",
                "path",
                "paths",
                "destination",
                "identity",
                "duplicates",
                "purpose",
                "snapshots",
                "verify",
                "conversations",
                "scheduled",
                "acceptSmaller",
                "collectionId",
                "provider",
                "question",
                "format",
                "length",
                "audience",
                "template",
                "scope",
                "coverage",
                "sourceSelection",
                "sourceRelevance",
                "sourceLimit",
                "includeGenerated",
                "otherBrains",
                "revisionOf",
                "blockIds",
                "language",
                "encoding",
                "old",
                "target",
                "expected",
                "export",
                "title",
                "url",
                "excerpt",
                "label",
                "jobId",
                "event",
                "force",
                "review",
                "allowCloudForTask",
                "turnBudget",
                "filters",
            }
            request = copy.deepcopy({key: value for key, value in params.items() if key in fields})
            if kind == "job" and not request.get("provider"):
                request["provider"] = self.entity("jobs", params["jobId"]).get("provider", {})
            request["provider"] = {
                key: value
                for key, value in request.get("provider", {}).items()
                if key in {"id", "model", "profile", "effort"}
            }
            source_brains = [brain_id, *params.get("otherBrains", [])]
            source_brains += [
                self.entity("documents", item)["brainId"] for item in params.get("docIds", [])
            ]
            task: dict[str, Any] = {
                "id": identifier("task"),
                "kind": kind,
                "label": label or kind.replace("-", " ").capitalize(),
                "brainId": brain_id,
                "steps": ["Preparing", "Processing", "Publishing"],
                "step": 0,
                "progress": 0,
                "state": "running",
                "startedAt": now(),
                "jobId": params.get("jobId"),
                "sourceBrainIds": list(set(source_brains)),
                "localProvider": provider_is_local(request["provider"], self.folder.parent),
                "request": {**request, "kind": kind, "brainId": brain_id, "label": label},
            }
            with self.connect(busy_timeout) as db:
                db.execute("INSERT INTO tasks VALUES(?,?)", (task["id"], encode(task)))
            if kind == "index":
                # Only once the task is stored: a mark left by a failed start would keep
                # this brain from being refreshed again until Raticode restarts.
                self._scan_pending.add(brain_id)
            cancel = threading.Event()
            self.cancel[task["id"]] = cancel
            worker = threading.Thread(
                target=self._run_task,
                args=(task, request, cancel),
                daemon=True,
                name=f"second-brain-{kind}",
            )
            self.workers = [thread for thread in self.workers if thread.is_alive()]
            self.workers.append(worker)
            worker.start()
            return task

    def _run_task(
        self, task: dict[str, Any], params: dict[str, Any], cancel: threading.Event
    ) -> None:
        task_id = task["id"]

        def progress(value: float) -> None:
            self._task_update(task_id, progress=value, step=1)

        acquired = False
        try:
            while not self.slots.acquire(timeout=0.2):
                if cancel.is_set() or self.stop.is_set():
                    raise InterruptedError("Task cancelled while waiting for a worker")
            acquired = True
            if cancel.is_set() or self.stop.is_set():
                raise InterruptedError("Task cancelled before processing")
            kind = task["kind"]
            self._task_update(task_id, progress=1)
            if kind == "index":
                result = self.scan(task["brainId"], cancel, progress)
            elif kind == "import":
                result = self.import_package(params, cancel, progress)
            elif kind == "export":
                result = self.export_package(params, cancel, progress)
            elif kind == "backup":
                result = self.backup(params, cancel, progress)
            elif kind == "capture":
                result = self.capture(params, cancel)
            elif kind == "report":
                result = self.report(params, cancel, progress)
            elif kind == "job":
                result = self.run_job(params, cancel, progress)
            elif kind == "compare":
                result = self.compare(params, cancel)
            elif kind == "add-files":
                brain = self.brain(params["brainId"])
                root = Path(brain["root"])
                copied = []
                for path in params.get("paths", []):
                    source = Path(path)
                    if (
                        not source.is_file()
                        or source.is_symlink()
                        or source.stat().st_size > 32 * 1024 * 1024
                    ):
                        raise ValueError("Choose a regular source file of at most 32 MB")
                    if cancel.is_set():
                        raise InterruptedError("Adding files cancelled")
                    target = source_path(
                        root, f"Inbox/{source.stem}-{uuid.uuid4().hex[:8]}{source.suffix}"
                    )
                    target.parent.mkdir(exist_ok=True)
                    with (
                        open_binary_input(source) as incoming,
                        atomic_binary_output(target, exclusive=True) as outgoing,
                    ):
                        shutil.copyfileobj(incoming, outgoing)
                    copied.append(target.name)
                self.scan(brain["id"], cancel)
                result = {"files": copied}
            elif kind == "bibliography":
                from gofer.ui.brain_bibliography import bibliography_operation

                result = bibliography_operation(self, params)
            elif kind == "repair-absolute-links":
                result = self.absolute_links(
                    task["brainId"], apply=True, expected=params.get("expected")
                )
                result["index"] = self.scan(task["brainId"], cancel, progress)
            elif kind == "repair-link":
                doc = self.entity("documents", params["docId"])
                root = Path(self.brain(doc["brainId"])["root"])
                data = read_source(root, doc["path"]).decode(doc.get("encoding", "utf-8"))
                link_target = safe_relative(params["target"])
                source_path(root, link_target).resolve(strict=True)
                old = str(params["old"])
                if old not in doc.get("links", []):
                    raise ValueError("The link is not present in this document")
                markdown_target = posixpath.relpath(link_target, doc.get("folder") or ".")
                from urllib.parse import quote

                repaired = re.sub(
                    r"\[\[" + re.escape(old) + r"(?=[|#]|\]\])",
                    lambda _: f"[[{link_target}",
                    data,
                ).replace(f"]({old})", f"]({quote(markdown_target, safe='/#')})")
                if Path(doc["path"]).suffix.lower() in {".html", ".htm"}:
                    # HTML reports link with href and src attributes.
                    for attribute in ("href", "src"):
                        for mark in ('"', "'"):
                            repaired = repaired.replace(
                                f"{attribute}={mark}{escape(old, quote=True)}{mark}",
                                f"{attribute}={mark}{quote(markdown_target, safe='/#')}{mark}",
                            ).replace(
                                f"{attribute}={mark}{old}{mark}",
                                f"{attribute}={mark}{quote(markdown_target, safe='/#')}{mark}",
                            )
                if repaired == data:
                    raise ValueError("Choose a link that can be repaired in the original document")
                with atomic_binary_output(source_path(root, doc["path"])) as handle:
                    handle.write(repaired.encode(doc.get("encoding", "utf-8")))
                result = self.scan(doc["brainId"], cancel, progress)
            else:
                docs = params.get("docIds") or [params["docId"]]
                for index, doc_id in enumerate(docs):
                    doc = self.entity("documents", doc_id)
                    brain = self.brain(doc["brainId"])
                    source_data = read_source(Path(brain["root"]), doc["path"])
                    if hashlib.sha256(source_data).hexdigest() != doc["version"]:
                        raise ValueError(
                            "Source changed. Refresh the library before extracting it."
                        )
                    old_blocks = doc.get("blocks") or []
                    if kind == "ocr":
                        blocks = ocr_pdf(source_data, str(params.get("language", "eng")), cancel)
                        doc.update(
                            blocks=blocks, extraction="ready", ocrVersion=doc["version"], error=""
                        )
                    else:
                        encoding = str(params.get("encoding", "utf-8"))
                        extracted = extract(
                            source_data,
                            Path(doc["path"]).suffix.lower(),
                            encoding=encoding,
                            cancel=cancel,
                        )
                        doc.update(
                            blocks=extracted["blocks"],
                            extraction=extracted["extraction"],
                            encoding=encoding,
                            error="",
                        )
                        if "reader" in extracted:
                            doc["reader"] = extracted["reader"]
                        apply_summary(
                            doc,
                            (extracted.get("summary", ""), extracted.get("summarySource", "")),
                        )
                    with self.lock:
                        self.put("documents", doc)
                        if old_blocks != doc["blocks"]:
                            rewritten = {doc_id: (doc["version"], old_blocks, doc["blocks"])}
                            with self.connect() as db:
                                db.execute(
                                    "DELETE FROM embeddings WHERE brain=? AND doc=?",
                                    (doc["brainId"], doc_id),
                                )
                            for brain_id in self._reanchor_evidence(rewritten) - {doc["brainId"]}:
                                self._portable(brain_id)
                    progress(90 * (index + 1) / len(docs))
                result = self.scan(task["brainId"], cancel, progress)
            self._task_update(
                task_id, state="done", progress=100, step=2, result=result, finishedAt=now()
            )
        except InterruptedError as exc:
            self._task_update(task_id, state="cancelled", error=str(exc), finishedAt=now())
        except Exception as exc:
            log.warning("Second Brain %s task %s failed", task["kind"], task_id, exc_info=True)
            # Record the failure on its brain or job before the receipt reports it,
            # so a client that sees the failed task never reads stale state.
            try:
                if task["kind"] == "index":
                    try:
                        brain = self.brain(task["brainId"])
                        brain["index"].update(state="failed", error=str(exc))
                        self.put_brain(brain)
                    except ValueError:
                        pass
                if task["kind"] == "backup":
                    try:
                        self._backup_status(
                            task["brainId"],
                            lastAttempt={"at": now(), "state": "failed", "error": str(exc)},
                        )
                    except ValueError:
                        pass
                if task["kind"] == "job" and params.get("jobId"):
                    try:
                        job = self.entity("jobs", params["jobId"])
                        job["lastRun"] = {"at": now(), "status": "failed", "detail": str(exc)}
                        self.put("jobs", job)
                    except ValueError:
                        pass
            finally:
                self._task_update(task_id, state="failed", error=str(exc), finishedAt=now())
        finally:
            if acquired:
                self.slots.release()
            with self.lock:
                self._scan_pending.discard(task["brainId"]) if task["kind"] == "index" else None
                self.cancel.pop(task_id, None)
                rescan = task["kind"] == "index" and task["brainId"] in self.deferred_scans
                if rescan:
                    self.deferred_scans.discard(task["brainId"])
                job_id = params.get("jobId")
                rerun = job_id in self.deferred_jobs
                self.deferred_jobs.discard(job_id)
            if rescan and not self.stop.is_set():
                try:
                    self.start_task("index", {"brainId": task["brainId"]})
                except ValueError:
                    pass
            if rerun and not self.stop.is_set():
                try:
                    job = self.entity("jobs", str(job_id))
                    if job["enabled"]:
                        self.start_task("job", {"brainId": job["brainId"], "jobId": job_id})
                except ValueError:
                    pass

    def embed(self, brain_id: str, cancel: threading.Event) -> None:
        """Embed changed documents in windows of a few hundred words, stored as float32."""
        from gofer.ui.brain_search import embed_documents

        embed_documents(self, brain_id, cancel)

    def _local_model(self) -> Any:
        from gofer.ui.brain_search import local_model

        return local_model(self)

    def _embed_many(
        self, texts: list[str], brain: dict[str, Any], cancel: threading.Event
    ) -> list[list[float]]:
        from gofer.ui.brain_search import embed_many

        return embed_many(self, texts, brain, cancel)

    def _embedding(
        self, text: str, brain: dict[str, Any], cancel: threading.Event, *, query: bool = False
    ) -> list[float]:
        from gofer.ui.brain_search import embedding

        return embedding(self, text, brain, cancel, query=query)

    def _vectors(self, brain_id: str) -> dict[str, Any]:
        """Stored window vectors for current document versions, as one float32 matrix."""
        from gofer.ui.brain_search import window_vectors

        return window_vectors(self, brain_id)

    def _doc_vectors(self, brain_id: str) -> dict[str, Any]:
        """Document vectors for similarity: local meaning when on, otherwise shared words."""
        from gofer.ui.brain_search import doc_vectors

        return doc_vectors(self, brain_id)

    def search(self, params: dict[str, Any]) -> dict[str, Any]:
        from gofer.ui.brain_search import search

        return search(self, params)

    def _lift_recent(
        self, exact: list[dict[str, Any]], scores: Mapping[str, float], brains: Sequence[str]
    ) -> list[dict[str, Any]]:
        from gofer.ui.brain_search import lift_recent

        return lift_recent(self, exact, scores, brains)

    def _query_library(self, parsed: dict[str, Any]) -> dict[str, Any]:
        """The collections, citations, reports and brains a parsed query's clauses read."""
        from gofer.ui.brain_search import query_library

        return query_library(self, parsed)

    def _query_matches(
        self, parsed: dict[str, Any], doc_ids: Iterable[str], brains: Sequence[str]
    ) -> set[str]:
        from gofer.ui.brain_search import passing_documents

        return passing_documents(self, parsed, doc_ids, brains)

    def _filter_listing(self, parsed: dict[str, Any], brains: list[str]) -> dict[str, Any]:
        """A query with only fields and exclusions lists matching documents, newest first."""
        from gofer.ui.brain_search import filter_listing

        return filter_listing(self, parsed, brains)

    def _search_reply(
        self, ordered: list[dict[str, Any]], brains: list[str], *, group: bool = False
    ) -> dict[str, Any]:
        from gofer.ui.brain_search import search_reply

        return search_reply(self, ordered, brains, group=group)

    def lowered_documents(self, brain_ids: Sequence[str], ids: Iterable[str]) -> dict[str, str]:
        """Which of these documents a folder rule lists after other results, by folder."""
        rules = self.folder_rules(brain_ids)
        if not any(rule == LIST_AFTER for each in rules.values() for rule in each.values()):
            return {}
        found: dict[str, str] = {}
        for doc_id, header in self.document_headers(list(rules), ids).items():
            folder = lowered_folder(header["path"], rules.get(header["brainId"]))
            if folder:
                found[doc_id] = folder
        return found

    def series_index(self, brain_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
        """Each document's place in a dated report series, remembered for one revision."""
        from gofer.ui.brain_series import library_series_index

        return library_series_index(self, brain_ids)

    def mark_series(self, series_id: str, not_series: bool) -> dict[str, Any]:
        """Mark a detected series "Not a series", or undo that mark."""
        from gofer.ui.brain_series import mark_series

        return mark_series(self, series_id, not_series)

    def unused_archive(self, brain_ids: Sequence[str]) -> set[str]:
        """``unused_archive_documents`` for every document, remembered for one revision."""
        from gofer.ui.brain_series import unused_archive

        return unused_archive(self, brain_ids)

    def unused_archive_documents(
        self, brain_ids: list[str], documents: Iterable[dict[str, Any]]
    ) -> set[str]:
        """Files in Rem's conversation archive that no report, citation or collection uses."""
        from gofer.ui.brain_series import unused_archive_documents

        return unused_archive_documents(self, brain_ids, documents)

    def _needs_embedding(self, brain: dict[str, Any]) -> bool:
        """Once per run: a brain with related meaning on but no stored vectors re-embeds.

        Brains embedded before windowed float32 storage have none until they rescan.
        """
        if brain["id"] in self._embedding_checked or not brain["settings"].get("semantic"):
            return False
        self._embedding_checked.add(brain["id"])
        with self.connect() as db:
            stored = db.execute(
                "SELECT 1 FROM embeddings WHERE brain=? LIMIT 1", (brain["id"],)
            ).fetchone()
        return stored is None and brain["index"].get("documents", 0) > 0

    def private_brains_inside(self, brain: dict[str, Any]) -> set[Path]:
        """Folders of other brains inside [brain] that keep Allow cloud processing off.

        Their files belong to that private brain, so the outer brain's index leaves them
        out: a cloud-allowed brain around a private one would otherwise index and serve
        the private brain's notes as its own.
        """
        from gofer.ui.brain_privacy import private_folders_inside

        return private_folders_inside(Path(brain["root"]), self.brains())

    def needs_scan(self, brain_id: str) -> bool:
        brain = self.brain(brain_id)
        private_inside = self.private_brains_inside(brain)
        if brain["index"].get("state") == "ready" and brain["index"].get("origins") != (
            ORIGIN_LABELS
        ):
            # Relabels conversation attachments indexed before they were imported.
            return True
        root = Path(brain["root"])
        # The stored fingerprints only change with the library revision, so an idle
        # check walks the folder without decoding every document again.
        revision = self.revision()
        cached = self._scan_fingerprints.get(brain_id)
        if cached and cached[0] == revision:
            _, previous, stale = cached
        else:
            documents = self.entities("documents", brain_id)
            # HTML read by an older reader: one re-extraction after the upgrade.
            stale = any(html_reader_stale(doc) for doc in documents)
            previous = {
                doc["path"]: doc.get("fingerprint") for doc in documents if not doc.get("missing")
            }
            self._scan_fingerprints[brain_id] = (revision, previous, stale)
        if stale:
            return True
        seen = set()
        for parent, dirs, files in os.walk(root, followlinks=False):
            dirs[:] = [
                name
                for name in dirs
                if not name.startswith(".")
                and not (Path(parent) / name).is_symlink()
                and Path(parent) / name not in private_inside
            ]
            for name in files:
                target = Path(parent) / name
                if target.suffix.lower() not in EXTENSIONS or target.is_symlink():
                    continue
                relative = target.relative_to(root).as_posix()
                seen.add(relative)
                info = target.stat()
                if previous.get(relative) != f"{info.st_mtime_ns}:{info.st_size}":
                    return True
        return seen != set(previous)

    def _monitor(self) -> None:
        # One bad pass must not end the thread: scheduled jobs and refreshes would stop
        # for the rest of the session.
        # A re-index another process is publishing costs one pass, not an error.
        failure = RepeatingFailure(log, "Second Brain background check", transient=database_busy)
        while not self.stop.wait(15):
            try:
                self._monitor_pass()
                failure.succeeded()
            except Exception as exc:
                failure.failed(exc)

    def _monitor_pass(self) -> None:
        # Before the refresh checks, so the scan below labels the saved file a report.
        try:
            self.apply_pending_reports()
        except sqlite3.Error as exc:
            log.debug("Kept queued Second Brain reports (%s)", type(exc).__name__)
        busy: sqlite3.OperationalError | None = None
        for brain in self.brains():
            if self.stop.is_set():
                return
            if brain["id"] not in self._restricted:
                # Brains opened before the owner-only rule existed become private once
                # per session, like Raticode's data folder.
                self._restricted.add(brain["id"])
                try:
                    if Path(brain["root"]).is_dir():
                        restrict_brain(Path(brain["root"]))
                except OSError:
                    pass
            try:
                if (
                    Path(brain["root"]).is_dir()
                    and brain["id"] not in self._scan_pending
                    and (self.needs_scan(brain["id"]) or self._needs_embedding(brain))
                ):
                    self.start_task(
                        "index",
                        {"brainId": brain["id"]},
                        label=f"Refreshing {brain['name']}",
                        busy_timeout=REFRESH_BUSY_TIMEOUT,
                    )
            except sqlite3.OperationalError as exc:
                # Usually a Rem thread's process indexing the note it just saved, which is
                # often the file this refresh was for. The rest of the pass still runs.
                if not database_busy(exc):
                    raise
                busy = exc
            except (ValueError, OSError) as exc:
                # A refresh already running or a folder that is gone: checked again later.
                log.debug("Skipped refreshing brain %s (%s)", brain.get("id"), type(exc).__name__)
                continue
        self._scheduled_backups(datetime.now().astimezone())
        for job in self.entities("jobs"):
            if not job.get("enabled") or job["trigger"]["kind"] != "schedule":
                continue
            try:
                from zoneinfo import ZoneInfo

                moment = datetime.now(ZoneInfo(job["trigger"].get("timezone", "UTC")))
                day = job["trigger"].get("day", "Every day")
                eligible = (
                    day == "Every day"
                    or (day == "Weekdays" and moment.weekday() < 5)
                    or (day == "Mondays" and moment.weekday() == 0)
                    or (day == "Fridays" and moment.weekday() == 4)
                )
                key = moment.date().isoformat()
                if (
                    eligible
                    and moment.strftime("%H:%M") >= job["trigger"].get("time", "09:00")
                    and job.get("lastScheduled") != key
                ):
                    self.start_task(
                        "job",
                        {"brainId": job["brainId"], "jobId": job["id"]},
                        label=f"Running {job['name']}",
                    )
                    job["lastScheduled"] = key
                    self.put("jobs", job)
            except (ValueError, OSError) as exc:
                log.debug("Skipped scheduled job %s (%s)", job.get("id"), type(exc).__name__)
                continue
        if busy is not None:
            # Counted by the caller, which warns when every pass finds the library busy.
            raise busy

    def _event_jobs(self, brain_id: str, added: list[str], changed: list[str]) -> None:
        cited = {
            citation["docId"]
            for report in self.entities("reports", brain_id)
            for citation in report["citations"]
        }
        for job in self.entities("jobs", brain_id):
            kind = job["trigger"]["kind"]
            ids = (
                added
                if kind == "added"
                else [item for item in changed if item in cited]
                if kind == "changed"
                else []
            )
            if job.get("enabled") and ids:
                self.start_task(
                    "job",
                    {"brainId": brain_id, "jobId": job["id"], "event": True},
                    label=f"Running {job['name']}",
                )

    def _backup_status(self, brain_id: str, **patch: Any) -> dict[str, Any]:
        from gofer.ui.brain_packages import backup_status

        return backup_status(self, brain_id, **patch)

    def _scheduled_backups(self, moment: datetime) -> None:
        from gofer.ui.brain_packages import scheduled_backups

        return scheduled_backups(self, moment)

    def backup_estimate(self, brain_id: str) -> dict[str, Any]:
        from gofer.ui.brain_packages import backup_estimate

        return backup_estimate(self, brain_id)

    def backup(
        self, params: dict[str, Any], cancel: threading.Event, progress: Callable[[float], None]
    ) -> dict[str, Any]:
        from gofer.ui.brain_packages import backup

        return backup(self, params, cancel, progress)

    def export_package(
        self, params: dict[str, Any], cancel: threading.Event, progress: Callable[[float], None]
    ) -> dict[str, Any]:
        from gofer.ui.brain_packages import export_package

        return export_package(self, params, cancel, progress)

    def import_package(
        self, params: dict[str, Any], cancel: threading.Event, progress: Callable[[float], None]
    ) -> dict[str, Any]:
        from gofer.ui.brain_packages import import_package

        return import_package(self, params, cancel, progress)

    @staticmethod
    def _check_restore_here(registered: dict[str, Any] | None) -> None:
        from gofer.ui.brain_packages import check_restore_here

        return check_restore_here(registered)

    def _restore_here(self, brain_id: str, destination: Path) -> None:
        from gofer.ui.brain_packages import restore_here

        return restore_here(self, brain_id, destination)

    def capture(self, params: dict[str, Any], cancel: threading.Event) -> dict[str, Any]:
        from gofer.ui.brain_reports import capture

        return capture(self, params, cancel)

    def _provider_generate(
        self, prompt: str, provider: dict[str, Any], cancel: threading.Event
    ) -> dict[str, Any]:
        from gofer.ui.brain_reports import provider_generate

        return provider_generate(self, prompt, provider, cancel)

    async def _native_research(
        self,
        prompt: str,
        name: str,
        root: Path,
        settings: ResolvedProviderSettings,
        cancel: threading.Event,
    ) -> AgentResult:
        from gofer.ui.brain_reports import native_research

        return await native_research(self, prompt, name, root, settings, cancel)

    def _research_access(
        self, brain_ids: list[str], provider: dict[str, Any], *, allow_cloud: bool = False
    ) -> None:
        from gofer.ui.brain_reports import research_access

        research_access(self, brain_ids, provider, allow_cloud=allow_cloud)

    def _report_sources(
        self, params: dict[str, Any]
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        from gofer.ui.brain_reports import report_sources

        return report_sources(self, params)

    def report(
        self, params: dict[str, Any], cancel: threading.Event, progress: Callable[[float], None]
    ) -> dict[str, Any]:
        from gofer.ui.brain_reports import report

        return report(self, params, cancel, progress)

    def _job_sources(
        self, job: dict[str, Any], moment: datetime, doc_ids: list[str] | None = None
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        from gofer.ui.brain_reports import job_sources

        return job_sources(self, job, moment, doc_ids)

    def run_job(
        self, params: dict[str, Any], cancel: threading.Event, progress: Callable[[float], None]
    ) -> dict[str, Any]:
        from gofer.ui.brain_reports import run_job

        return run_job(self, params, cancel, progress)

    def compare(self, params: dict[str, Any], cancel: threading.Event) -> dict[str, Any]:
        from gofer.ui.brain_reports import compare

        return compare(self, params, cancel)
