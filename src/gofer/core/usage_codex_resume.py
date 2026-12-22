"""Take earlier turns off resumed Codex calls the ledger saved with their thread's totals.

``codex exec resume`` reports a turn's usage counted from zero in a new process against
the thread's running total, so it includes every earlier turn of the Codex thread.
Raticode records only the turn's own share since 39e37781 (usage.resumed_turn_usage).
Calls saved before that keep the thread's totals, so one repair round of a long task
could count the whole task again. This corrects those saved calls once, when the ledger
moves to schema 11 (usage_ledger._prepare_usage_db).

A Raticode thread can hold several Codex threads: a task's worker and each review. A
resumed call continues the earlier call of the same thread whose totals it still
contains (no count is lower) and whose prompt had the same parts, the latest such call.
Without a same-parts call the largest one that fits is taken, which takes the most off.
A resumed call that fits no earlier call keeps what it reported.

Calls that already name reasoning tokens were saved by code that counts each turn
alone, and calls without a recorded prompt can't be told apart, so neither changes. Each
changed call's reported tokens are kept in ``usage_resumed_codex_reported``.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Any

REPORTED_TABLE = """CREATE TABLE IF NOT EXISTS usage_resumed_codex_reported (
    id TEXT PRIMARY KEY, tokens TEXT NOT NULL
)"""
# The token counts a resumed Codex call reported for its whole thread.
_THREAD_FIELDS = (
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "cache_write_1h_tokens",
)


@dataclass
class _Chain:
    """One Codex thread inside a Raticode thread: its prompt's parts and its last totals."""

    parts: frozenset[str]
    totals: dict[str, int]
    last: int


def _counts(tokens: Any) -> dict[str, int] | None:
    if not isinstance(tokens, dict) or "reasoning_tokens" in tokens:
        return None
    counts = {
        key: value
        for key in _THREAD_FIELDS
        if isinstance(value := tokens.get(key), int) and not isinstance(value, bool)
    }
    return counts or None


def _part_keys(parts: str | None) -> frozenset[str]:
    try:
        stored = json.loads(parts or "[]")
    except ValueError:
        return frozenset()
    if not isinstance(stored, list):
        return frozenset()
    return frozenset(
        str(part["key"]) for part in stored if isinstance(part, dict) and part.get("key")
    )


def _base(chains: list[_Chain], counts: dict[str, int], parts: frozenset[str]) -> _Chain | None:
    """The earlier call of the same Codex thread, or None when none can be it."""
    fits = [
        chain
        for chain in chains
        if all(chain.totals.get(key, 0) <= value for key, value in counts.items())
    ]
    same = [chain for chain in fits if parts and chain.parts == parts]
    if same:
        return max(same, key=lambda chain: chain.last)
    if fits:
        return max(
            fits,
            key=lambda chain: (
                chain.totals.get("input_tokens", 0),
                chain.totals.get("total_tokens", 0),
            ),
        )
    return None


def correct_resumed_codex_calls(db: sqlite3.Connection) -> int:
    """Save each resumed Codex call's own tokens in place of its thread's. Returns how many.

    Runs inside the ledger's upgrade transaction.
    """
    db.execute(REPORTED_TABLE)
    rows = db.execute(
        """SELECT u.id, u.thread_id, u.profile, u.tokens, t.resumed, t.parts
        FROM usage_invocations u JOIN usage_turn_context t ON t.id = u.id
        WHERE u.provider = 'codex' AND u.thread_id IS NOT NULL AND u.computer_id IS NULL
        AND u.estimated = 0
        AND u.id NOT IN (SELECT id FROM usage_resumed_codex_reported)
        ORDER BY u.thread_id, u.profile, u.observed_at, u.rowid"""
    ).fetchall()
    chains: dict[tuple[str, str], list[_Chain]] = {}
    changed = 0
    for order, row in enumerate(rows):
        try:
            tokens = json.loads(row["tokens"])
        except ValueError:
            continue
        counts = _counts(tokens)
        if counts is None:
            continue
        parts = _part_keys(row["parts"])
        thread = chains.setdefault((row["thread_id"], row["profile"] or ""), [])
        base = _base(thread, counts, parts) if row["resumed"] else None
        if base is None:
            # A new Codex thread, or a resumed one whose earlier calls aren't here.
            thread.append(_Chain(parts, counts, order))
            continue
        own = dict(tokens)
        for key, value in counts.items():
            own[key] = value - base.totals.get(key, 0)
        db.execute(
            "INSERT INTO usage_resumed_codex_reported (id, tokens) VALUES (?, ?)",
            (row["id"], row["tokens"]),
        )
        db.execute(
            "UPDATE usage_invocations SET tokens = ? WHERE id = ?", (json.dumps(own), row["id"])
        )
        base.parts, base.totals, base.last = parts, counts, order
        changed += 1
    return changed
