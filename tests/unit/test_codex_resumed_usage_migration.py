"""Resumed Codex calls saved before 39e37781 count only their own turn once the ledger
moves to schema 11.

Those calls hold the totals of their whole Codex thread. A Rem task's thread holds a
worker Codex thread that is resumed for each repair, and review Codex threads, which a
retried review resumes, so each resumed call must be matched to its own Codex thread.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime

import pytest

from gofer.core.usage_history import resolve_range, usage_history
from gofer.core.usage_ledger import USAGE_SCHEMA, usage_db

WORKER = ["identity", "tools", "commit", "memories", "editor", "conversation"]
REVIEWER = ["identity", "tools", "memories", "editor", "conversation"]


def _tokens(input_tokens: int, output_tokens: int, cached: int, **extra: int) -> dict[str, int]:
    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens,
        "cache_read_tokens": cached,
        "cache_write_tokens": 0,
        **extra,
    }


# (id, provider, minute, resumed, parts, tokens as saved by the old code)
CALLS = [
    # Worker's first turn, a fresh Codex thread.
    ("w1", "codex", 0, False, WORKER, _tokens(10_000_000, 20_000, 9_500_000)),
    # First review, a fresh Codex thread.
    ("r1", "codex", 10, False, REVIEWER, _tokens(2_000_000, 5_000, 1_800_000)),
    # Repair: the worker thread resumed, reporting both its turns.
    ("w2", "codex", 20, True, WORKER, _tokens(15_000_000, 30_000, 14_200_000)),
    # Second review, a fresh Codex thread, then retried by resuming it.
    ("r2", "codex", 30, False, REVIEWER, _tokens(3_000_000, 6_000, 2_700_000)),
    ("r2b", "codex", 35, True, REVIEWER, _tokens(4_500_000, 9_000, 4_100_000)),
    # Second repair: the worker thread again, all three turns.
    ("w3", "codex", 40, True, WORKER, _tokens(22_000_000, 45_000, 20_900_000)),
    # Saved by the fixed code: already this turn's own, reasoning named.
    ("w4", "codex", 50, True, WORKER, _tokens(1_000_000, 4_000, 900_000, reasoning_tokens=300)),
    # Claude Code reports each resumed turn on its own.
    ("c1", "claude_code", 55, True, WORKER, _tokens(3_000_000, 10_000, 2_900_000)),
]
OWN = {
    "w1": (10_000_000, 20_000, 9_500_000),
    "r1": (2_000_000, 5_000, 1_800_000),
    "w2": (5_000_000, 10_000, 4_700_000),
    "r2": (3_000_000, 6_000, 2_700_000),
    "r2b": (1_500_000, 3_000, 1_400_000),
    "w3": (7_000_000, 15_000, 6_700_000),
    "w4": (1_000_000, 4_000, 900_000),
    "c1": (3_000_000, 10_000, 2_900_000),
}
DAY = datetime(2026, 12, 13, 15, 0, tzinfo=UTC)


def _old_ledger(root, calls=CALLS, thread="rem-thread-1") -> None:
    """A ledger at schema 10 holding the calls as the code before the fix saved them."""
    with usage_db(root, write=True) as db:
        for call_id, provider, minute, resumed, parts, tokens in calls:
            at = DAY.replace(minute=minute).isoformat()
            db.execute(
                "INSERT INTO usage_invocations (id, provider, model, observed_at, status, "
                "tokens, run_id, thread_id) VALUES (?, ?, 'm', ?, 'completed', ?, 'run-1', ?)",
                (call_id, provider, at, json.dumps(tokens), thread),
            )
            db.execute(
                "INSERT INTO usage_turn_context (id, thread_id, run_id, provider, model, "
                "observed_at, resumed, parts) VALUES (?, ?, 'run-1', ?, 'm', ?, ?, ?)",
                (
                    call_id,
                    thread,
                    provider,
                    at,
                    int(resumed),
                    json.dumps([{"key": key, "chars": 100, "sent": True} for key in parts]),
                ),
            )
    # Undo what opening it with this code already did, as a ledger from before it.
    db = sqlite3.connect(root / "usage.sqlite3")
    db.execute("DROP TABLE IF EXISTS usage_resumed_codex_reported")
    db.execute("PRAGMA user_version=10")
    db.commit()
    db.close()


def _saved(root) -> dict[str, dict[str, int]]:
    with usage_db(root) as db:
        return {
            row["id"]: json.loads(row["tokens"])
            for row in db.execute("SELECT id, tokens FROM usage_invocations")
        }


def test_resumed_codex_calls_count_only_their_own_turn_after_upgrade(tmp_path):
    _old_ledger(tmp_path)

    saved = _saved(tmp_path)

    for call_id, (input_tokens, output_tokens, cached) in OWN.items():
        tokens = saved[call_id]
        assert (
            tokens["input_tokens"],
            tokens["output_tokens"],
            tokens["cache_read_tokens"],
            tokens["total_tokens"],
        ) == (input_tokens, output_tokens, cached, input_tokens + output_tokens), call_id
    assert saved["w4"]["reasoning_tokens"] == 300
    with usage_db(tmp_path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == USAGE_SCHEMA
        kept = {
            row["id"]: json.loads(row["tokens"])
            for row in db.execute("SELECT id, tokens FROM usage_resumed_codex_reported")
        }
    # Only the three resumed calls with old totals changed; what they reported is kept.
    assert set(kept) == {"w2", "r2b", "w3"}
    assert kept["w3"]["input_tokens"] == 22_000_000


def test_the_daily_chart_shows_each_codex_turn_once(tmp_path):
    _old_ledger(tmp_path)

    period = resolve_range(period="custom", start="2026-12-07", end="2026-12-13", tz="UTC")
    buckets = usage_history(tmp_path, period)["series"]["buckets"]
    day = next(bucket for bucket in buckets if bucket["key"] == "2026-12-13")

    codex = sum(sum(OWN[call][:2]) for call in OWN if call != "c1")
    assert day["providers"]["codex"] == codex
    assert day["providers"]["claude_code"] == 3_010_000
    assert day["total_tokens"] == codex + 3_010_000


def test_correction_runs_once_and_leaves_unmatched_calls(tmp_path):
    lone = [
        # Resumed with no earlier call of its thread in the ledger: kept as reported.
        ("x1", "codex", 0, True, WORKER, _tokens(8_000_000, 9_000, 7_000_000)),
        # Fewer tokens than the call before: Codex counted it from zero, kept.
        ("x2", "codex", 10, True, WORKER, _tokens(1_000_000, 2_000, 900_000)),
    ]
    _old_ledger(tmp_path, lone, thread="rem-thread-2")
    assert _saved(tmp_path)["x1"]["input_tokens"] == 8_000_000
    assert _saved(tmp_path)["x2"]["input_tokens"] == 1_000_000

    _old_ledger(tmp_path / "again")
    first = _saved(tmp_path / "again")
    with usage_db(tmp_path / "again") as db:
        updates = db.execute("SELECT value FROM usage_meta WHERE key='updates'").fetchone()[0]
    # Later opens find schema 11 and change nothing.
    assert _saved(tmp_path / "again") == first
    with usage_db(tmp_path / "again") as db:
        assert db.execute("SELECT value FROM usage_meta WHERE key='updates'").fetchone()[0] == (
            updates
        )


@pytest.mark.parametrize("bad", ["not json", json.dumps([1, 2])])
def test_unreadable_parts_still_correct_by_totals(tmp_path, bad):
    _old_ledger(tmp_path, CALLS[:3])
    db = sqlite3.connect(tmp_path / "usage.sqlite3")
    db.execute("UPDATE usage_turn_context SET parts=?", (bad,))
    db.commit()
    db.close()

    # Without parts, w2 continues the largest call it still contains: the worker's.
    assert _saved(tmp_path)["w2"]["input_tokens"] == 5_000_000


def test_a_later_upgrade_leaves_the_corrected_calls_alone(tmp_path):
    """Schema 12 only counts writes to the turn sizes; the correction ran once, at 11."""
    _old_ledger(tmp_path)
    corrected = _saved(tmp_path)
    # A resumed worker call saved at schema 11 without reasoning named. Run again, the
    # correction would take the worker thread's first turn off it.
    at = DAY.replace(minute=59).isoformat()
    tokens = _tokens(23_000_000, 46_000, 22_000_000)
    parts = json.dumps([{"key": key, "chars": 100, "sent": True} for key in WORKER])
    db = sqlite3.connect(tmp_path / "usage.sqlite3")
    db.execute(
        "INSERT INTO usage_invocations (id, provider, model, observed_at, status, tokens, "
        "run_id, thread_id) VALUES ('w5', 'codex', 'm', ?, 'completed', ?, 'run-1', ?)",
        (at, json.dumps(tokens), "rem-thread-1"),
    )
    db.execute(
        "INSERT INTO usage_turn_context (id, thread_id, run_id, provider, model, observed_at, "
        "resumed, parts) VALUES ('w5', 'rem-thread-1', 'run-1', 'codex', 'm', ?, 1, ?)",
        (at, parts),
    )
    for name in ("insert", "update", "delete"):
        db.execute(f"DROP TRIGGER usage_turn_context_{name}_counted")
    db.execute("DELETE FROM usage_meta WHERE key='turn_context_changes'")
    db.execute("PRAGMA user_version=11")
    db.commit()
    db.close()

    saved = _saved(tmp_path)

    assert saved["w5"] == tokens
    assert {key: saved[key] for key in corrected} == corrected

    def changes() -> int:
        with usage_db(tmp_path) as db:
            assert db.execute("PRAGMA user_version").fetchone()[0] == USAGE_SCHEMA
            row = db.execute("SELECT value FROM usage_meta WHERE key='turn_context_changes'")
            return int(row.fetchone()[0])

    before = changes()
    with usage_db(tmp_path, write=True) as db:
        db.execute("UPDATE usage_turn_context SET failed=1 WHERE id='w5'")
    assert changes() == before + 1
