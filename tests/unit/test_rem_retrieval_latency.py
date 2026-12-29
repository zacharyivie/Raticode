"""What a Rem reply's retrieval no longer reads, and that it still finds the same things.

On a real store (22 Dec 2026: 2,480 runs, 10,000 chat messages, a 116,000-passage Second
Brain) recall scanned an index of every chat message once per run whenever a worker's
thread changed, read 1.2 GB of run configs the first time, and parsed every chat message
twice per reply. A Second Brain search made three full ranking passes in turn. These
count work or check that it overlaps, never time it.
"""

from __future__ import annotations

import json
import random
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from gofer.ui import rem_home_recall
from gofer.ui import rem_recall_store as recall_store
from gofer.ui.brain_library import BrainLibrary
from gofer.ui.rem_home_recall import (
    SELF_WORK_REPORT,
    Recall,
    RemRecall,
    ThreadRead,
    search_words,
)
from gofer.ui.rem_home_store import RemHomeStore
from tests.helpers.brain_library import library as library  # noqa: F401 - fixture
from tests.helpers.brain_library import wait_idle
from tests.unit.test_rem_home_recall import linked_run

BRAIN = {"enabled": True, "root": "/brain", "brainIds": ["one"]}


def linked_chat(store: RemHomeStore, runs: int, messages: int) -> list[dict[str, Any]]:
    """``runs`` task threads, each linked from a chat message, among ``messages`` others."""
    made = [linked_run(store, {"brain": BRAIN, "workspace_snapshot": "x"}) for _ in range(runs)]
    with store.connect() as db:
        for run in made:
            work = {"task_id": run["task_id"], "run_id": run["id"]}
            store.message(db, "Working on it", work=work)
        for number in range(messages):
            store.message(db, f"Unrelated chat {number}")
    return made


@contextmanager
def counted_steps(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[int]]:
    """The SQLite virtual machine steps, in tens, that every store read takes."""
    count = [0]
    connect = RemHomeStore.connect

    def step() -> int:
        count[0] += 1
        return 0

    @contextmanager
    def counted(self: RemHomeStore, *, write: bool = True) -> Iterator[sqlite3.Connection]:
        with connect(self, write=write) as db:
            db.set_progress_handler(step, 10)
            try:
                yield db
            finally:
                db.set_progress_handler(None, 10)

    with monkeypatch.context() as patch:
        patch.setattr(RemHomeStore, "connect", counted)
        yield count


def test_linked_threads_cost_the_same_however_long_the_chat_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs = 20
    steps = []
    for messages in (50, 1500):
        store = RemHomeStore(tmp_path / str(messages))
        made = linked_chat(store, runs, messages)
        reader = RemRecall(store, {"brain": BRAIN})
        with counted_steps(monkeypatch) as count:
            found = reader._linked()
        assert [run["id"] for _, run in found] == [run["id"] for run in reversed(made)]
        steps.append(count[0])
    # One seek per run. A scan of the chat per run took over ten times the steps here.
    assert steps[1] < steps[0] * 2, steps


def brains(store: RemHomeStore) -> dict[str, Any]:
    with store.read() as db:
        return {row[0]: row[1] for row in db.execute("SELECT id, brain FROM run_brains")}


def test_a_first_recall_never_parses_a_runs_whole_config(tmp_path: Path) -> None:
    store = RemHomeStore(tmp_path)
    made = linked_chat(store, 4, 3)
    with store.connect() as db:
        # Swapped under the trigger: a read of any whole config now fails.
        db.execute("DROP TRIGGER IF EXISTS run_brains_update")
        db.execute("UPDATE run_internals SET config='not json'")
    reader = RemRecall(store, {"brain": BRAIN})
    assert {run["id"] for _, run in reader._linked()} == {run["id"] for run in made}
    # Neither does checking which messages and thread Rem may read.
    found = reader.gather(Recall(), "Investigate transcripts, working on it")
    assert {run["id"] for run in made} <= {
        (message.get("work") or {}).get("run_id") for message in found["history"]
    }
    assert found["threads"] and not any(thread.get("unavailable") for thread in found["threads"])
    # The settings still decide what may be read.
    elsewhere = RemRecall(store, {"brain": {**BRAIN, "root": "/other"}})
    assert elsewhere._linked() == []
    hidden = elsewhere.gather(Recall(), "Investigate transcripts, working on it")
    assert not any(message.get("work") for message in hidden["history"])
    asked = ThreadRead(thread_id=made[0]["thread_id"])
    assert elsewhere.read_thread(asked, "transcripts")["unavailable"] is True


def test_run_brains_follows_every_config_write(tmp_path: Path) -> None:
    store = RemHomeStore(tmp_path)
    run = linked_chat(store, 1, 0)[0]
    assert json.loads(brains(store)[run["id"]]) == BRAIN
    with store.connect() as db:
        saved = store.get(db, "runs", run["id"])
        saved["config"] = {**saved["config"], "brain": {**BRAIN, "brainIds": ["two"]}}
        store.put(db, "runs", saved)
    assert json.loads(brains(store)[run["id"]])["brainIds"] == ["two"]
    assert RemRecall(store, {"brain": BRAIN})._linked() == []
    with store.connect() as db:
        saved["config"] = {"workspace_snapshot": "x"}
        store.put(db, "runs", saved)
    assert brains(store) == {run["id"]: None}
    assert len(RemRecall(store, {})._linked()) == 1
    with store.connect() as db:
        db.execute("UPDATE run_internals SET config='not json'")
    # No row, so the run's own config is read, and fails as it always did.
    assert brains(store) == {}
    with store.connect() as db:
        db.execute("DELETE FROM run_internals")
    assert brains(store) == {}


def test_an_older_stores_runs_are_filled_in_batches_and_read_the_same_meanwhile(
    tmp_path: Path,
) -> None:
    store = RemHomeStore(tmp_path)
    made = linked_chat(store, 7, 2)
    with store.connect() as db:
        for name in ("insert", "update", "delete"):
            db.execute(f"DROP TRIGGER run_brains_{name}")
        db.execute("DROP TABLE run_brains")
        db.execute("DROP TABLE run_brains_fill")
    store = RemHomeStore(tmp_path)
    other = {"brain": {**BRAIN, "brainIds": []}}

    def readable() -> tuple[set[str], set[str]]:
        # A copy at another path, so no earlier read of this store is reused.
        copy = tmp_path / f"copy-{random.random()}"
        copy.mkdir()
        with store.read() as db, sqlite3.connect(copy / store.path.name) as target:
            db.backup(target)
        target.close()
        there = RemHomeStore(copy)
        return tuple(  # type: ignore[return-value]
            {run["id"] for _, run in RemRecall(there, config)._linked()}
            for config in ({"brain": BRAIN}, other)
        )

    expected = ({run["id"] for run in made}, set[str]())
    assert brains(store) == {}
    with store.read() as db:
        assert not recall_store.filled(db)
    assert readable() == expected
    assert recall_store.fill_brains(store, 3)[0] is False
    assert len(brains(store)) == 3
    assert readable() == expected
    # A run saved and one removed before the fill gets to them.
    with store.connect() as db:
        saved = store.get(db, "runs", made[5]["id"])
        saved["config"] = {**saved["config"], "brain": {**BRAIN, "root": "/newer"}}
        store.put(db, "runs", saved)
        db.execute("DELETE FROM run_internals WHERE id=?", (made[6]["id"],))
    while not recall_store.fill_brains(store, 3)[0]:
        pass
    with store.read() as db:
        assert recall_store.filled(db)
    kept = brains(store)
    assert set(kept) == {run["id"] for run in made[:6]}
    assert json.loads(kept[made[5]["id"]])["root"] == "/newer"
    # A finished fill has nothing left to do.
    assert recall_store.fill_brains(store, 3)[0] is True


WORDS = ["zephyr", "report", "worker", "branch", "café", "Straße", "ÜBERSICHT", "emoji🙂x"]


def old_best(db: sqlite3.Connection, weights: dict[str, float], reports_last: bool) -> list[Any]:
    """The best 8 messages the way recall's SQL scored them."""
    score = " + ".join("(instr(lower(json_extract(body, '$.body')), ?) > 0) * ?" for _ in weights)
    report = f"(coalesce(json_extract(body, '$.kind'), '') = '{SELF_WORK_REPORT}')"
    return [
        (row[0], row[1])
        for row in db.execute(
            f"SELECT seq, ({score}) AS score, {report} AS report FROM messages WHERE score > 0 "
            "ORDER BY " + ("report, " if reports_last else "") + "score DESC, seq DESC LIMIT 8",
            [value for pair in weights.items() for value in pair],
        )
    ]


def test_chat_text_finds_and_scores_messages_as_the_sql_did(tmp_path: Path) -> None:
    store = RemHomeStore(tmp_path)
    chance = random.Random(3)
    with store.connect() as db:
        for number in range(400):
            words = " ".join(chance.choices([*WORDS, "the", "a\nb", ""], k=4))
            extra = {"kind": SELF_WORK_REPORT} if number % 9 == 0 else {}
            store.message(db, words.upper() if number % 5 == 0 else words, **extra)
        # Bodies that aren't text, a missing one and a gap in the numbering.
        for number, body in enumerate(('{"body":12345}', "{}", '{"body":null}')):
            db.execute("INSERT INTO messages(id, body) VALUES(?, ?)", (f"odd{number}", body))
        db.execute("DELETE FROM messages WHERE seq IN (7, 8, 200)")
    reader = RemRecall(store, {})
    with store.read() as db:
        chat = rem_home_recall.ChatText(db, None)
        texts = [
            row[0] or ""
            for row in db.execute(
                "SELECT lower(json_extract(body, '$.body')) FROM messages ORDER BY seq"
            )
        ]
        for search in (
            *WORDS,
            " ".join(WORDS),
            "report zephyr 12345 b",
            "missingword",
            "worker the",
        ):
            for word in search_words(search):
                assert chat.holding(word) == [i for i, text in enumerate(texts) if word in text]
            weights = reader.rare_words(db, search)
            for reports_last in (True, False):
                found = [
                    (chat.seqs[at], score)
                    for at, score in chat.best(weights, reports_last=reports_last)
                ]
                assert found == (old_best(db, weights, reports_last) if weights else []), search


def test_an_empty_chat_has_no_text_to_find(tmp_path: Path) -> None:
    with RemHomeStore(tmp_path).read() as db:
        chat = rem_home_recall.ChatText(db, None)
    assert chat.holding("report") == []
    assert chat.best({"report": 1.0}, reports_last=True) == []


def test_one_reply_reads_the_chats_text_once_and_again_after_a_new_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = RemHomeStore(tmp_path)
    linked_chat(store, 2, 30)
    read: list[int] = []
    init = rem_home_recall.ChatText.__init__

    def counted(self: rem_home_recall.ChatText, *args: Any) -> None:
        init(self, *args)
        read.append(len(self.seqs))

    monkeypatch.setattr(rem_home_recall.ChatText, "__init__", counted)
    reader = RemRecall(store, {"brain": BRAIN})
    reader.gather(Recall(queries=["unrelated chat", "working"]), "chat 7")
    with store.read() as db:
        size = db.execute("SELECT count(*) FROM messages").fetchone()[0]
    assert read == [size]
    with store.connect() as db:
        store.message(db, "A zephyr arrived", identity="new")
    found = reader.gather(Recall(queries=["zephyr"]), "zephyr")
    assert read == [size, size + 1]
    assert "new" in [message["id"] for message in found["history"]]


def notes_brain(library: BrainLibrary, tmp_path: Path) -> str:
    root = tmp_path / "notes"
    root.mkdir()
    chance = random.Random(5)
    for number in range(40):
        text = "\n\n".join(" ".join(chance.choices(WORDS, k=12)) for _ in range(3))
        (root / f"{chance.choice(WORDS[:4])}-{number}.md").write_text(
            f"# {chance.choice(WORDS)} {number}\n\n{text}\n", encoding="utf-8"
        )
    brain = library.open({"root": str(root)})
    wait_idle(library)
    return str(brain["id"])


def test_a_second_brain_search_ranks_side_by_side_with_the_same_hits_as_in_turn(
    library: BrainLibrary,  # noqa: F811 - fixture
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    brain = notes_brain(library, tmp_path)
    searches = [
        {"brainId": brain, "query": query, "mode": "exact", "plain": True}
        for query in ("zephyr", "report worker branch", "café zephyr missingword")
    ]
    with library.read_snapshot():
        in_turn = [library.search(search) for search in searches]
    assert all(result["hits"] for result in in_turn)

    # Each ranking waits until all three have started, so running them in turn fails.
    together = threading.Barrier(3, timeout=20)
    connect = sqlite3.connect

    class Waits(sqlite3.Connection):
        def execute(self, sql: str, *args: Any) -> sqlite3.Cursor:
            if "MATCH" in sql:
                together.wait()
            return super().execute(sql, *args)

    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: connect(*a, **{"factory": Waits, **k}))
    assert [library.search(search) for search in searches] == in_turn


def test_a_second_brain_search_that_fails_says_so(
    library: BrainLibrary,  # noqa: F811 - fixture
    tmp_path: Path,
) -> None:
    brain = notes_brain(library, tmp_path)
    with library.connect() as db:
        db.execute("DROP TABLE passages")
    with pytest.raises(sqlite3.OperationalError, match="passages"):
        library.search({"brainId": brain, "query": "zephyr", "mode": "exact"})
