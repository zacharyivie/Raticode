"""Rem's reply text reaches the chat while the model is still writing the rest of its answer.

2026-12-09: two replies showed "I'm star" and "Each worker takes the f" for about 40 s,
until the whole decision arrived. Claude Code's text deltas came many at a time; the
chat saved the first and dropped the rest of each burst, and once the reply string had
closed nothing changed it again while the model wrote four task prompts after it.
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path
from typing import Any

import pytest

from gofer.devices.desktop_control import _draft_delta
from gofer.ui import rem_home_provider as provider_module
from gofer.ui.rem_home import RemHome
from tests.unit.test_rem_home import home as home

REPLY = "I'm starting three workers to fix the audit's findings."

# Claude Code with --include-partial-messages: the reply's deltas arrive in one burst,
# then the fields after it, then the turn's result.
FAKE_CLAUDE = r"""
import json, sys
sys.stdin.buffer.read()
pieces = ['{"reply": "I\'m star', "ting three workers", " to fix the audit's findings.",
          '", "details": "', "A long table " * 40, '"}']
def delta(text):
    return {"type": "stream_event", "event": {"type": "content_block_delta", "index": 0,
            "delta": {"type": "text_delta", "text": text}}}
sys.stdout.write("".join(json.dumps(delta(p)) + "\n" for p in pieces))
sys.stdout.write(json.dumps({"type": "result", "subtype": "success", "is_error": False,
                             "result": "".join(pieces)}) + "\n")
"""


@pytest.fixture
def fake_claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from gofer.subscriptions import claude_code

    executable = tmp_path / "claude"
    executable.write_text(f"#!{sys.executable}\n{FAKE_CLAUDE}")
    executable.chmod(0o700)
    monkeypatch.setattr(claude_code, "resolve_provider_executable", lambda p: str(executable))
    monkeypatch.setattr(provider_module, "no_saved_session", lambda name: [])


def test_a_burst_of_reply_text_reaches_both_apps_before_the_answer_ends(
    home: RemHome, tmp_path: Path, fake_claude: None
):
    shown: list[dict[str, Any]] = []

    def generate(prompt: Any, config: dict[str, Any], cancel: threading.Event) -> dict[str, Any]:
        decision = provider_module.generate_decision(
            prompt,
            {"provider": "claude_code", "model": "sonnet"},
            cancel,
            tmp_path / "data",
            home._drafting.sink,
            envelope=False,
        )
        # What both apps read while the model writes the fields after the reply.
        shown.append(dict(home.store.conversation()["conversation"]))
        return decision

    home.generate = generate
    home.submit_message({"request_id": "fix", "body": "Implement the audit's fixes"})
    home._reply()
    [conversation] = shown
    # The desktop's chat shows the draft; the phone reads it through rem.draft.
    assert conversation["draft_reply"] == REPLY
    assert _draft_delta(conversation, 0, same_attempt=True)["text"] == REPLY
    assert home.store.conversation()["messages"][-1]["body"] == REPLY


def test_text_held_back_goes_with_the_next_delta_after_the_interval():
    from gofer.ui.rem_home_provider import DRAFT_INTERVAL, ReplyDraft

    now = [100.0]
    seen: list[str] = []
    draft = ReplyDraft(seen.append, clock=lambda: now[0])
    draft('{"reply": "I\'m star')
    draft("ting")
    draft(" three")
    # The first text goes at once; the rest of the burst waits.
    assert seen == ["I'm star"]
    now[0] += DRAFT_INTERVAL + 0.01
    draft(" workers")
    assert seen == ["I'm star", "I'm starting three workers"]
    now[0] += 0.01
    draft(" now")
    assert seen[-1] == "I'm starting three workers"
    # The closing quote sends what was held back without waiting.
    draft('.", "tasks": [{"prompt": "')
    assert seen[-1] == "I'm starting three workers now."
    # Fields written after the reply never change it.
    now[0] += 5
    draft('Fix the \\"reply\\" field"}]}')
    assert seen == ["I'm star", "I'm starting three workers", "I'm starting three workers now."]


def test_a_reply_that_is_still_empty_sends_nothing():
    from gofer.ui.rem_home_provider import ReplyDraft

    seen: list[str] = []
    draft = ReplyDraft(seen.append)
    draft('{"recall": {"queries": ["x"]}}')
    draft('{"reply": "')
    assert seen == []
    draft('"}')
    assert seen == []
