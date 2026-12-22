"""Bounded, permission-checked reads of Rem's durable chat and linked workers."""

from __future__ import annotations

import json
import math
import re
import threading
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

from gofer.ui import rem_recall_store as recall_store
from gofer.ui.rem_home_lookups import MAX_LOOKUPS, Lookup
from gofer.ui.rem_home_store import RemHomeStore, run_field_sql, with_author, with_internals
from gofer.ui.rem_run_fields import RunFields
from gofer.ui.rem_thread_listing import LINKED_LISTED


class ThreadRead(BaseModel):
    model_config = ConfigDict(extra="forbid")
    thread_id: str = Field(min_length=1, max_length=128)
    before_message_id: str | None = Field(default=None, max_length=128)


class Recall(BaseModel):
    model_config = ConfigDict(extra="forbid")
    queries: list[Annotated[str, Field(min_length=1, max_length=1000)]] = Field(
        default_factory=list, max_length=3
    )
    threads: list[ThreadRead] = Field(default_factory=list, max_length=5)
    message_ids: list[Annotated[str, Field(min_length=1, max_length=128)]] = Field(
        default_factory=list, max_length=60
    )
    before_message_id: str | None = Field(default=None, max_length=128)
    # Backend-run, read-only lookups (rem_home_lookups); never stored with delegated work.
    lookups: list[Lookup] = Field(default_factory=list, max_length=MAX_LOOKUPS)

    def reads_chat(self) -> bool:
        """Whether this request reads chat or threads, not only lookups."""
        return (
            bool(self.queries or self.threads or self.message_ids or self.before_message_id)
            or not self.lookups
        )


STOP_WORDS = frozenset(
    "a an and are as at be been build can daily do earlier for from have here i in is it "
    "me my of on or please report script should task that the this to tool tools want was "
    "we what when with would you your".split()
)


# Self-work reports list dozens of task titles, so a keyword search matches them for
# almost any query. Unless the search is about self-work, or the report is read by its
# ID or by paging, they rank after other matches, at most this many come back, and
# each shows only its start (lead line and summary).
SELF_WORK_REPORT = "self_work_report"
REPORT_CUT_CHARS = 600
REPORTS_CUT_LISTED = 2
SELF_WORK_WORDS = re.compile(r"self[\s_-]?work", re.IGNORECASE)


def about_self_work(*searches: str) -> bool:
    return any(SELF_WORK_WORDS.search(search) for search in searches)


def remembered_ids(history: list[dict[str, Any]]) -> list[str]:
    """The message IDs a delegated worker's background rereads in full.

    A cut self-work report is left out: rereading it by ID would return all of it, and
    the recorded searches find it again, cut the same way.
    """
    return [m["id"] for m in history if not m.get("self_work_report_cut")][:60]


# Rem's prompts show its automated chat notices (task updates, "started" cards,
# self-work reports and other notices it posts itself) by their first NOTICE_CHARS
# characters, and each message's task card as only the fields in BRIEF_WORK: the task's
# title, tickets, run and thread are in its tasks list or one task lookup away. The
# user's messages and Rem's replies stay whole. On 1 Dec 2026 notices and work cards
# were 84% and 60% of the chat history part.
NOTICE_CHARS = 240
BRIEF_WORK = ("task_id", "state", "needs_user")


def automated(message: Mapping[str, Any]) -> bool:
    """A notice Rem posted on its own, not one of its replies or the user's message."""
    return message.get("role") == "rem" and not str(message.get("id") or "").startswith("reply-")


def brief_notice(item: dict[str, Any]) -> dict[str, Any]:
    """[item] with an automated notice's text cut to its start, marked truncated."""
    body = str(item.get("body") or "")
    if not automated(item) or len(body) <= NOTICE_CHARS:
        return item
    return {**item, "body": body[:NOTICE_CHARS], "truncated": True}


def brief_work(message: dict[str, Any]) -> dict[str, Any]:
    """[message] with its task card cut to the task's ID, state and needs_user."""
    work = message.get("work")
    if not isinstance(work, dict):
        return message
    return {**message, "work": {k: work[k] for k in BRIEF_WORK if k in work}}


def history_entry(message: dict[str, Any], query: str = "") -> dict[str, Any]:
    """One chat message as the history part of Rem's prompt shows it."""
    return brief_work(brief_notice(excerpt(message, query)))


def brief_recalled(recalled: dict[str, Any]) -> dict[str, Any]:
    """A gather result as Rem's prompt shows it: each message's task card cut short.

    Cards are cut here, after the read, because ranking linked threads reads their runs.
    """
    history = recalled.get("history")
    if not isinstance(history, list):
        return recalled
    return {**recalled, "history": [brief_work(m) for m in history]}


def shown_lengths(messages: list[dict[str, Any]]) -> dict[str, int]:
    """Each shown message's ID and how much of its text a prompt part already holds."""
    return {str(m["id"]): len(str(m.get("body") or "")) for m in messages if m.get("id")}


def thread_key(thread: dict[str, Any]) -> tuple[str, tuple[str, ...]]:
    """A thread excerpt's identity: the thread and the page of messages it shows."""
    return (
        str(thread.get("thread_id")),
        tuple(str(m.get("id")) for m in thread.get("messages") or []),
    )


def send_once(
    recalled: dict[str, Any],
    shown: dict[str, int],
    shown_threads: set[tuple[str, tuple[str, ...]]],
) -> dict[str, Any]:
    """A copy of a gather result without what another part of the prompt already shows.

    A message is left out when ``shown`` holds its ID with at least as much text, so a
    copy the history part cut short still comes through whole. A thread is left out when
    the same page of it was already shown. What is kept is added to ``shown`` and
    ``shown_threads``, so a later read in the same prompt leaves it out too. Callers keep
    the unfiltered result for the reads a delegated worker replays.
    """
    history = []
    for message in recalled.get("history") or []:
        size = len(str(message.get("body") or ""))
        if shown.get(str(message.get("id")), -1) >= size:
            continue
        history.append(message)
        shown[str(message.get("id"))] = size
    threads = []
    for thread in recalled.get("threads") or []:
        key = thread_key(thread)
        if key in shown_threads:
            continue
        threads.append(thread)
        shown_threads.add(key)
    return {**recalled, "history": history, "threads": threads}


def merge_recalled(
    entries: list[dict[str, Any]],
    leave_out: frozenset[str] = frozenset(),
    positions: Mapping[str, int] | None = None,
) -> list[dict[str, Any]]:
    """Replayed reads with each message ID and thread ID once across all of them.

    A chat message stays where it first appears, with its longest excerpt from any read;
    IDs in ``leave_out`` are shown elsewhere and dropped. A thread stays where it first
    appears too, holding every page any read showed of it once, in thread order
    (``positions`` maps a thread message's ID to its place). Reads left empty go.
    """
    positions = positions or {}
    longest: dict[str, dict[str, Any]] = {}
    pages: dict[str, list[dict[str, Any]]] = {}
    for entry in entries:
        for message in entry.get("history") or []:
            identity = str(message.get("id"))
            body = len(str(message.get("body") or ""))
            if identity not in longest or body > len(str(longest[identity].get("body") or "")):
                longest[identity] = message
        for thread in entry.get("threads") or []:
            pages.setdefault(str(thread.get("thread_id")), []).append(thread)
    sent_messages, sent_threads = set(leave_out), set()
    merged = []
    for entry in entries:
        history = []
        for message in entry.get("history") or []:
            identity = str(message.get("id"))
            if identity not in sent_messages:
                sent_messages.add(identity)
                history.append(longest[identity])
        threads = []
        for thread in entry.get("threads") or []:
            identity = str(thread.get("thread_id"))
            if identity not in sent_threads:
                sent_threads.add(identity)
                threads.append(merged_thread(pages[identity], positions))
        result = {**entry, "history": history, "threads": threads}
        if history or threads or set(result) - {"history", "threads"}:
            merged.append(result)
    return merged


def merged_thread(pages: list[dict[str, Any]], positions: Mapping[str, int]) -> dict[str, Any]:
    """One excerpt of a thread from every page read of it, each message once."""
    shown = [page for page in pages if not page.get("unavailable")]
    if len(shown) < 2:
        return shown[0] if shown else pages[0]
    messages: dict[str, dict[str, Any]] = {}
    for page in shown:
        for message in page.get("messages") or []:
            identity = str(message.get("id"))
            body = len(str(message.get("body") or ""))
            if identity not in messages or body > len(str(messages[identity].get("body") or "")):
                messages[identity] = message
    first_seen = {identity: n for n, identity in enumerate(messages)}
    ordered = sorted(
        messages,
        key=lambda i: (positions.get(i, len(positions) + first_seen[i]), first_seen[i]),
    )
    earliest = ordered[0] if ordered else None
    # More to read before the merged excerpt only if the page holding its start said so.
    more_before = next(
        (
            page.get("more_before")
            for page in shown
            if earliest and any(str(m.get("id")) == earliest for m in page.get("messages") or [])
        ),
        None,
    )
    return {**shown[0], "messages": [messages[i] for i in ordered], "more_before": more_before}


SEARCH_WORDS = 12
# How many of a search's words are counted across the chat to find its rarest ones.
WORDS_WEIGHED = 48

# Rem's own prompts read linked worker threads on their own only when one bears on the
# message (``RemRecall.gather`` with ``focused``): the thread of the message replied to,
# or one whose title or task prompt holds a distinctive word of the message. A word is
# distinctive when at most DISTINCT_SHARE of the chat's messages, and at least
# DISTINCT_FLOOR of them, hold it, and it singles out threads: no more than
# FOCUSED_THREADS titles or prompts, and under half of them, hold it. At most
# FOCUSED_THREADS are read, each its last FOCUSED_THREAD_CHARS characters without Rem's
# own prompts to the worker, which the task already holds. Before, any rare word read
# three threads at 12,000 characters each on almost every reply (1 Dec 2026). The index
# of linked threads still lists the best 15, and a read by thread ID returns the thread
# as before.
DISTINCT_SHARE = 0.01
DISTINCT_FLOOR = 3
FOCUSED_THREADS = 2
FOCUSED_THREAD_CHARS = 6000
THREAD_CHARS = 12000


def search_words(query: str) -> list[str]:
    """A search's words in order, each once, without stop words or short words."""
    return list(
        dict.fromkeys(
            w for w in re.findall(r"\w+", query.casefold()) if len(w) > 2 and w not in STOP_WORDS
        )
    )


def terms(query: str) -> list[str]:
    return search_words(query)[:SEARCH_WORDS]


def rarest(found: list[str], total: int, seen: Mapping[str, int]) -> dict[str, float]:
    """The words in the fewest of ``total`` chat messages, rarest first, with weights.

    ``seen`` holds how many messages contain each word. At most ``SEARCH_WORDS`` are
    kept; equally rare words keep their order in ``found``. A word's weight is
    log(1 + messages / messages containing it), divided by the rarest kept word's, so
    the rarest weighs 1 and one in every message weighs least.
    """
    kept = sorted(found, key=lambda w: seen[w])[:SEARCH_WORDS]
    rarity = {w: math.log(1 + max(total, 1) / max(seen[w], 1)) for w in kept}
    top = max(rarity.values(), default=1.0)
    return {w: rarity[w] / top for w in kept}


def excerpt(message: dict[str, Any], query: str = "") -> dict[str, Any]:
    """Keep source IDs and report links, and mark shortened source text explicitly."""
    result: dict[str, Any] = {
        k: message[k]
        for k in ("id", "role", "sender", "kind", "created_at", "work", "refers_to")
        if k in message
    }
    body = str(message.get("body") or "")
    start = 0
    if len(body) > 6000:
        offsets = [body.casefold().find(w) for w in terms(query)]
        start = max(0, min((i for i in offsets if i >= 0), default=0) - 1000)
    result["body"] = body[start : start + 6000]
    if start or len(body) > 6000:
        result["truncated"] = True
    if message.get("attachments"):
        result["attachments"] = [
            {k: a[k] for k in ("name", "type", "size", "path") if k in a}
            for a in message["attachments"]
        ]
    return result


def bounded_messages(messages: list[dict[str, Any]], budget: int) -> list[dict[str, Any]]:
    """Fit the newest source excerpts while preserving their chronological order."""
    result = []
    for message in reversed(messages):
        if budget <= 0:
            break
        item = dict(message)
        if len(item["body"]) > budget:
            item.update(body=item["body"][:budget], truncated=True)
        budget -= len(item["body"])
        result.append(item)
    return list(reversed(result))


# The run fields linked-thread listings and permission checks read: one JSON array, then
# the Second Brain settings the run had (from run_internals once its config moved there).
LINKED_RUN = (
    "json_extract(body, '$.id', '$.task_id', '$.state', '$.recipe.project_dir', "
    "'$.recipe.prompt'), " + run_field_sql("$.config.brain")
)


def linked_run(fields: list[Any], brain_text: str | None) -> dict[str, Any]:
    """A run holding only the fields ``LINKED_RUN`` read, shaped like the stored run."""
    identity, task_id, state, project_dir, prompt = fields
    brain = json.loads(brain_text) if brain_text is not None else None
    recipe: dict[str, Any] = {"project_dir": project_dir}
    if prompt is not None:
        recipe["prompt"] = prompt
    run = {"id": identity, "task_id": task_id, "state": state, "recipe": recipe}
    if brain is not None:
        run["config"] = {"brain": brain}
    return run


# Every run's ``LINKED_RUN`` fields, read again only for runs written since: workers write
# runs all the time, and each such write made recall parse every linked run again.
LINKED_RUNS = RunFields(
    LINKED_RUN, lambda _identity, columns: linked_run(json.loads(columns[0]), columns[1])
)


# Each Rem database's linked threads with their run IDs, and the version they were read
# at. A reply makes a new RemRecall, so the cache lives here; reading them parsed every
# linked thread and joined threads, runs, tasks and messages on every reply.
_linked_cache: dict[Path, tuple[tuple[int, ...], list[tuple[dict[str, Any], str]]]] = {}
_linked_lock = threading.Lock()


class RemRecall:
    def __init__(self, store: RemHomeStore, config: dict[str, Any]) -> None:
        self.store, self.config = store, config
        # How many chat messages hold each word, counted once for this reader's reads.
        self._messages: int | None = None
        self._seen: dict[str, int] = {}

    def distinctive(self, words: Mapping[str, float]) -> set[str]:
        """Which of ``rare_words``' words few enough chat messages hold to name a thread."""
        limit = max(DISTINCT_FLOOR, int((self._messages or 0) * DISTINCT_SHARE))
        # Three-letter words match inside too many longer ones ("api" in "rapid").
        return {w for w in words if len(w) > 3 and self._seen.get(w, 0) <= limit}

    def rare_words(self, db: Any, query: str) -> dict[str, float]:
        """A search's rarest words in the chat, rarest first, each with its weight.

        A word found in many chat messages, such as "how" or "rem", says little about
        what a search wants, so recall searches with the words in the fewest messages
        (see ``rarest``). A word is counted the way recall matches it, as a substring of
        a message body, among the search's first ``WORDS_WEIGHED`` words.
        """
        found = search_words(query)[:WORDS_WEIGHED]
        missing = [w for w in found if w not in self._seen]
        if missing:
            texts = [
                row[0] or ""
                for row in db.execute("SELECT lower(json_extract(body, '$.body')) FROM messages")
            ]
            self._messages = len(texts)
            self._seen.update((w, sum(w in text for text in texts)) for w in missing)
        return rarest(found, self._messages or 0, self._seen)

    def permitted(self, run: dict[str, Any]) -> bool:
        project = run["recipe"].get("project_dir")
        if project and project not in {p["root"] for p in self.config.get("projects", [])}:
            return False
        previous = run.get("config", {}).get("brain") or {}
        current = self.config.get("brain") or {}
        if previous.get("enabled") and (
            not current.get("enabled")
            or previous.get("root") != current.get("root")
            or not set(previous.get("brainIds", [])).issubset(current.get("brainIds", []))
        ):
            return False
        return True

    def readable(self, db: Any, message: dict[str, Any]) -> bool:
        """Whether Rem may read a chat message: its linked task is neither deleted nor closed.

        A request the user edited and sent again after cancelling Rem's reply, and that
        reply's note, are left out like in the chat (``replaced_by``).
        """
        if message.get("replaced_by"):
            return False
        linked = message.get("work") or {}
        if not linked.get("run_id"):
            return True
        try:
            run = self.store.get(db, "runs", linked["run_id"])
            task = self.store.get(db, "tasks", run["task_id"])
        except KeyError:
            # A finished one-time task removed after 30 days: the
            # message is still conversation history.
            return True
        return self.permitted(run) and not task.get("deleted_at")

    def referenced(self, identity: str, query: str) -> dict[str, Any]:
        """The message the user replied to, read in full wherever it is in the chat.

        It is marked ``unavailable`` once the chat no longer has it or Rem may no longer read it.
        """
        with self.store.read() as db:
            row = db.execute("SELECT body FROM messages WHERE id=?", (identity,)).fetchone()
            message = json.loads(row[0]) if row else None
            if not message or not self.readable(db, message):
                return {"id": identity, "unavailable": True}
        return excerpt(message, query)

    def history(
        self, request: Recall, query: str, *, brief_notices: bool = False
    ) -> list[dict[str, Any]]:
        """Search the entire conversation, including neighbors of older matching messages.

        Self-work reports are kept short unless the search is about self-work or the
        report is read by ID or by paging (see ``SELF_WORK_REPORT``). With
        ``brief_notices``, Rem's other automated notices found by a search show only
        their start too (``brief_notice``); read by ID or by paging they stay whole.
        """
        searches = request.queries or [query]
        full_reports = about_self_work(*searches, query)
        # Read by ID or by paging: always whole.
        explicit: set[int] = set()
        with self.store.read() as db:
            selected = {
                r[0]: 0 for r in db.execute("SELECT seq FROM messages ORDER BY seq DESC LIMIT 6")
            }
            report = f"(coalesce(json_extract(body, '$.kind'), '') = '{SELF_WORK_REPORT}')"
            for search in searches:
                # Each found word adds its weight, so one rare word outscores common ones.
                weights = self.rare_words(db, search[:1000])
                if not weights:
                    continue
                score = " + ".join(
                    "(instr(lower(json_extract(body, '$.body')), ?) > 0) * ?" for _ in weights
                )
                rows = db.execute(
                    f"SELECT seq, ({score}) AS score, {report} AS report FROM messages "
                    "WHERE score > 0 ORDER BY "
                    + ("" if full_reports else "report, ")
                    + "score DESC, seq DESC LIMIT 8",
                    [value for pair in weights.items() for value in pair],
                ).fetchall()
                for row in rows:
                    if row["report"] and not full_reports:
                        # Found by words a report lists: no neighbors, read after the rest.
                        selected.setdefault(row["seq"], 0)
                        continue
                    for seq in range(max(1, row["seq"] - 1), row["seq"] + 3):
                        priority = row["score"] * 100 + (10 if seq == row["seq"] else 0)
                        selected[seq] = max(selected.get(seq, 0), priority)
            if request.before_message_id:
                anchor = db.execute(
                    "SELECT seq FROM messages WHERE id=?", (request.before_message_id,)
                ).fetchone()
                if anchor:
                    paged = [
                        r[0]
                        for r in db.execute(
                            "SELECT seq FROM messages WHERE seq<? ORDER BY seq DESC LIMIT 30",
                            (anchor[0],),
                        )
                    ]
                    selected.update((seq, 10000) for seq in paged)
                    explicit.update(paged)
            if request.message_ids:
                named = [
                    r[0]
                    for r in db.execute(
                        "SELECT seq FROM messages WHERE id IN ("
                        + ",".join("?" for _ in request.message_ids)
                        + ")",
                        request.message_ids,
                    )
                ]
                selected.update((seq, 5000) for seq in named)
                explicit.update(named)
            if not selected:
                return []
            rows = db.execute(
                "SELECT seq,body FROM messages WHERE seq IN ("
                + ",".join("?" for _ in selected)
                + ") ORDER BY seq",
                sorted(selected),
            ).fetchall()
            messages = []
            budget = 24000
            cut_reports = 0
            for row in sorted(rows, key=lambda r: (selected[r["seq"]], r["seq"]), reverse=True):
                message = json.loads(row["body"])
                if not self.readable(db, message):
                    continue
                item = excerpt(message, " ".join(request.queries) or query)
                if (
                    message.get("kind") == SELF_WORK_REPORT
                    and not full_reports
                    and row["seq"] not in explicit
                ):
                    if cut_reports >= REPORTS_CUT_LISTED:
                        continue
                    cut_reports += 1
                    body = str(message.get("body") or "")
                    if len(body) > REPORT_CUT_CHARS:
                        item.update(
                            body=body[:REPORT_CUT_CHARS],
                            truncated=True,
                            self_work_report_cut=True,
                        )
                elif (
                    brief_notices
                    and message.get("kind") != SELF_WORK_REPORT
                    and row["seq"] not in explicit
                ):
                    item = brief_notice(item)
                if len(item["body"]) > budget:
                    item.update(body=item["body"][:budget], truncated=True)
                budget -= len(item["body"])
                messages.append((row["seq"], item))
                if budget <= 0:
                    break
            return [item for _, item in sorted(messages)]

    def _linked(self) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        """Every task thread linked from the chat that Rem may read, newest first.

        Each run comes back with only the fields recall reads (see ``LINKED_RUN``):
        whole run bodies average hundreds of kilobytes, and decoding all of them took
        seconds and stalled the backend's other threads while it ran. Which threads are
        linked, and their bodies, are kept until a write changes them (``linked_count``),
        and callers never change them. Each read joins them to ``LINKED_RUNS``, which
        reads again only the runs saved since, so a run's state stays current while a
        worker's progress saves leave the threads cached.
        """
        # The file's identity changes when a backup is restored in its place.
        stat = self.store.path.stat()
        with self.store.read() as db:
            count = recall_store.linked_count(db)
            version = None if count is None else (stat.st_dev, stat.st_ino, count)
            with _linked_lock:
                cached = _linked_cache.get(self.store.path)
            if version is not None and cached is not None and cached[0] == version:
                rows = cached[1]
            else:
                rows = [
                    (json.loads(body), identity)
                    for body, identity in db.execute(
                        "SELECT t.body, r.id FROM threads t JOIN runs r "
                        "ON r.id=json_extract(t.body, '$.managedRunId') "
                        "JOIN tasks task ON task.id=r.task "
                        "WHERE json_extract(task.body, '$.deleted_at') IS NULL AND EXISTS "
                        "(SELECT 1 FROM messages m "
                        "WHERE json_extract(m.body, '$.work.run_id')=r.id) "
                        "ORDER BY t.rowid DESC"
                    )
                ]
                if version is not None:
                    with _linked_lock:
                        _linked_cache[self.store.path] = (version, rows)
            # The same snapshot: every run the rows name is among these.
            runs = LINKED_RUNS.read(db, self.store.path)
        return [
            (thread, runs[identity])
            for thread, identity in rows
            if identity in runs and self.permitted(runs[identity])
        ]

    def linked_threads(self) -> list[dict[str, Any]]:
        """Every readable linked task thread in brief, for the threads lookup."""
        return [
            {
                "thread_id": thread["id"],
                "run_id": run["id"],
                "task_id": run["task_id"],
                "title": thread["title"],
                "project_dir": run["recipe"].get("project_dir"),
                "state": run["state"],
                "archived": bool(thread.get("archived")),
                "updated_at": thread.get("updatedAt"),
            }
            for thread, run in self._linked()
        ]

    def index(self, query: str, history: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Every readable linked task thread, best match for ``query`` first.

        A thread scores the weight of each of the query's rarest chat words (see
        ``rare_words``) its title or prompt holds, twice the weight of the rarest one its
        messages hold, and 4 when a recalled chat message links it.
        """
        return [entry for entry, _ in self._ranked(query, history)]

    def _ranked(
        self, query: str, history: list[dict[str, Any]], named: frozenset[str] = frozenset()
    ) -> list[tuple[dict[str, Any], bool]]:
        """``index``'s entries, each with whether it bears on ``query`` (see FOCUSED_THREADS).

        A thread bears on it when a message in ``named`` (the IDs the read asked for, such
        as the message replied to) links it, or its title or prompt holds a distinctive
        word of ``query`` that at most FOCUSED_THREADS threads' titles or prompts hold, and
        under half of them.
        """
        linked = {m.get("work", {}).get("run_id") for m in history if m.get("work")}
        asked = {
            m.get("work", {}).get("run_id")
            for m in history
            if m.get("work") and str(m.get("id")) in named
        }
        entries: list[tuple[float, dict[str, Any], set[str]]] = []
        pairs = self._linked()
        # A read snapshot: this reads every linked thread's messages, seconds of work on a
        # long chat, and a write transaction here would make every other write wait.
        with self.store.read() as db:
            weights = self.rare_words(db, query)
            distinct = self.distinctive(weights)
            # Every thread's words from plain text and its trigram index (rem_recall_store).
            # Until an older store's text is filled in, or for a thread with a message
            # that isn't strict JSON, one query per thread parses its messages instead.
            ready = bool(weights) and recall_store.complete(db)
            found_by_thread = recall_store.words_found(db, list(weights)) if ready else {}
            if weights and not recall_store.filled(db):
                recall_store.start_backfill(self.store)
            found_query = (
                "SELECT "
                + ", ".join("coalesce(max(instr(text, ?) > 0), 0)" for _ in weights)
                + " FROM (SELECT lower(json_extract(body, '$.body')) AS text "
                "FROM thread_messages WHERE thread=? AND "
                "coalesce(json_extract(body, '$.kind'), '') != 'thought')"
            )
            nothing = (0,) * len(weights)
            for thread, run in pairs:
                text = (thread["title"] + " " + run["recipe"]["prompt"]).casefold()
                score = sum(weight for w, weight in weights.items() if w in text)
                hits = {w for w in distinct if w in text}
                score += 4 if run["id"] in linked else 0
                if weights:
                    found = found_by_thread.get(thread["id"], nothing) if ready else None
                    if found is None:
                        found = db.execute(found_query, [*weights, thread["id"]]).fetchone()
                    score += 2 * max(
                        (
                            weight
                            for weight, hit in zip(weights.values(), found, strict=True)
                            if hit
                        ),
                        default=0,
                    )
                entries.append(
                    (
                        score,
                        {
                            "thread_id": thread["id"],
                            "run_id": run["id"],
                            "task_id": run["task_id"],
                            "title": thread["title"],
                            "role": thread["managedRole"],
                            "project_dir": run["recipe"].get("project_dir"),
                            "state": run["state"],
                            "archived": bool(thread.get("archived")),
                            "goal": run["recipe"]["prompt"][:300],
                            "relevant": score > 0,
                        },
                        hits | ({""} if run["id"] in asked else set()),
                    )
                )
        # How many threads each distinctive word names; "" marks a thread asked for.
        # A word in half the threads or more singles none of them out.
        named_by = Counter(w for _, _, hits in entries for w in hits)
        named_by[""] = 0
        most = min(FOCUSED_THREADS, max(1, len(entries) // 2))
        # Stable: equal scores stay newest first.
        entries.sort(key=lambda entry: entry[0], reverse=True)
        return [(entry, any(named_by[w] <= most for w in hits)) for _, entry, hits in entries]

    def read_thread(
        self, request: ThreadRead, query: str, *, focused: bool = False
    ) -> dict[str, Any]:
        """A linked thread's newest messages, or ``unavailable``.

        ``focused`` is a read Rem didn't ask for: the last FOCUSED_THREAD_CHARS characters,
        without Rem's own prompts to the worker.
        """
        # Check against *all* linked runs, rather than trusting a model-provided ID.
        with self.store.read() as db:
            row = db.execute(
                "SELECT t.body, r.body FROM threads t JOIN runs r "
                "ON r.id=json_extract(t.body, '$.managedRunId') JOIN tasks task ON task.id=r.task "
                "WHERE t.id=? AND json_extract(task.body, '$.deleted_at') IS NULL AND EXISTS "
                "(SELECT 1 FROM messages m WHERE json_extract(m.body, '$.work.run_id')=r.id)",
                (request.thread_id,),
            ).fetchone()
            # The check reads the run's config, kept beside its body.
            run = with_internals(db, json.loads(row[1]), ("config",)) if row else {}
            if not row or not self.permitted(run):
                return {"thread_id": request.thread_id, "unavailable": True}
            thread = json.loads(row[0])
            anchor = None
            if request.before_message_id:
                anchor = db.execute(
                    "SELECT seq FROM thread_messages WHERE thread=? AND id=?",
                    (request.thread_id, request.before_message_id),
                ).fetchone()
                if not anchor:
                    return {"thread_id": request.thread_id, "unavailable": True}
            rows = db.execute(
                "SELECT seq,body FROM thread_messages WHERE thread=? "
                "AND seq<? AND coalesce(json_extract(body, '$.kind'), '') != 'thought' "
                "ORDER BY seq DESC LIMIT 21",
                (request.thread_id, anchor[0] if anchor else 2**63 - 1),
            ).fetchall()
        shown = [with_author(json.loads(r["body"])) for r in reversed(rows[:20])]
        if focused:
            shown = [m for m in shown if not (m.get("role") == "user" and m.get("sender") == "rem")]
        messages = bounded_messages(
            [excerpt(m, query) for m in shown],
            FOCUSED_THREAD_CHARS if focused else THREAD_CHARS,
        )
        return {
            "thread_id": request.thread_id,
            "title": thread["title"],
            "project_dir": run["recipe"].get("project_dir"),
            "state": run["state"],
            "archived": bool(thread.get("archived")),
            "messages": messages,
            "more_before": messages[0]["id"]
            if messages and (len(rows) > 20 or len(messages) < len(rows))
            else None,
            "artifacts": [
                {k: a[k] for k in ("path", "sha256") if k in a} for a in run.get("artifacts", [])
            ],
        }

    def gather(
        self,
        request: Recall,
        query: str,
        *,
        include_index: bool = True,
        brief_notices: bool = False,
        focused: bool = False,
    ) -> dict[str, Any]:
        """What [request] reads: chat history, linked threads and, by default, their index.

        ``brief_notices`` and ``focused`` are for Rem's own prompts (``RemRecall.history``,
        FOCUSED_THREADS); a worker's background replays the same reads in full. Threads
        the request names are read whole either way.
        """
        history = self.history(request, query, brief_notices=brief_notices)
        search = " ".join([*request.queries, query])
        ranked = (
            self._ranked(search, history, frozenset(request.message_ids)) if include_index else []
        )
        index = [entry for entry, _ in ranked]
        if request.threads:
            threads = [self.read_thread(read, search) for read in request.threads]
        elif focused:
            chosen = [entry for entry, bears in ranked if bears][:FOCUSED_THREADS]
            threads = [
                self.read_thread(ThreadRead(thread_id=t["thread_id"]), search, focused=True)
                for t in chosen
            ]
        else:
            chosen = [t for t in index if t["relevant"]][:3]
            threads = [
                self.read_thread(ThreadRead(thread_id=t["thread_id"]), search) for t in chosen
            ]
        result: dict[str, Any] = {"history": history, "threads": threads}
        if include_index:
            # The best few go in the prompt; a threads lookup finds the others.
            result["linked_threads"] = index[:LINKED_LISTED]
            result["linked_threads_total"] = len(index)
        return result
