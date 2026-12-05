"""Replayed chat prompts: smaller, and Rem decides the same (tests/helpers/rem_prompt_replay).

A recorded-style chat made from made-up text goes through the real chat prompt builder,
provider path and agent to a fake Claude Code, which decides from what it read. Every
sample must get the decision it should, and the first call's prompt must stay under the
size the 1 Dec 2026 prompt diet brought it to.
"""

from __future__ import annotations

import json
import os
import random
from pathlib import Path

import pytest

from gofer.ui.rem_home import RemHome
from tests.helpers.rem_prompt_replay import (
    add_samples,
    estimate_tokens,
    install_fake_claude,
    matches,
    replay,
    seed_recorded_chat,
    summary,
    workspace,
)
from tests.unit.test_rem_home import home as home

# The most the replayed chat's median first call may be, in estimated tokens.
MEDIAN_PAYLOAD_TOKENS = 45_000


def test_the_token_estimate_matches_the_measured_rates():
    record = json.dumps(
        {"id": "4b1f8a52-9a1e-4c33-8f7e-0d2a6c9b1e77", "title": "Check the build", "state": "ok"}
    )
    escaped = json.dumps(record)
    # One token per added backslash, as measured on real calls, and the two new quotes.
    assert estimate_tokens(escaped) - estimate_tokens(record) == escaped.count("\\") + 2
    assert estimate_tokens('"T12"') == 4
    assert estimate_tokens('"4b1f8a52-9a1e-4c33-8f7e-0d2a6c9b1e77"') >= 20
    prose = "The worker finished the release notes and the tests passed on every runner."
    assert 3.5 <= len(prose) / estimate_tokens(prose) <= 5


def test_replayed_chat_prompts_shrink_and_rem_decides_the_same(
    home: RemHome, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    log = install_fake_claude(tmp_path, monkeypatch.setattr)
    project = str(tmp_path / "shop")
    seeded = seed_recorded_chat(home, project)
    home.context = workspace(random.Random(3), project)
    home.generate = home._ask_provider
    samples = add_samples(home, seeded)
    results = replay(home, [identity for identity, _ in samples], log)
    expected_decisions = [
        "decision" in result and matches(expected, result["decision"])
        for (_, expected), result in zip(samples, results, strict=True)
    ]
    if os.environ.get("REM_REPLAY_OUT"):
        # Sizes, call counts and whether each sample decided as expected, for comparing
        # prompt builders (see tests/helpers/rem_prompt_replay.py).
        Path(os.environ["REM_REPLAY_OUT"]).write_text(
            json.dumps(
                {
                    "summary": summary(results),
                    "expected_decisions": expected_decisions,
                    "samples": results,
                },
                indent=2,
            )
        )
    for (identity, expected), result in zip(samples, results, strict=True):
        assert "error" not in result, (identity, result)
        # Rem's records reach the model as built, not quoted again inside an envelope.
        assert result["enveloped"] is False, identity
        assert matches(expected, result["decision"]), (identity, result["decision"], expected)
    stats = summary(results)
    assert stats["errors"] == 0
    # No reply needed an extra read round to find what the prompt used to show.
    assert stats["calls"] == len(samples)
    # Before the diet this chat's first calls had a median of about 84,000 estimated
    # tokens; after it, about 39,000.
    assert stats["median_payload_tokens"] <= MEDIAN_PAYLOAD_TOKENS, stats
