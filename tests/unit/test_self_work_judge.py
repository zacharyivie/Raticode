"""The stop-condition judge lives in rem_self_work_judge, its model call in rem_self_work_answers.

``answers.checked_answer`` asks Rem's tool-free model once, sends one repair request when the
answer can't be used, and gives up quietly after a stop or an outage. It takes the home and the
stop event, not SelfWork, so it is tested here with a fake home. The behaviour of the judge as a
whole is covered in test_self_work_stop.py and test_self_work_period_end_lock.py.
"""

from __future__ import annotations

import ast
import inspect
import threading
from typing import Any

from gofer.ui import rem_self_work_answers as answers
from gofer.ui import rem_self_work_judge as judge
from gofer.ui import rem_self_work_stop as stops
from gofer.ui.rem_self_work import SelfWork


class Home:
    """Rem's home as checked_answer sees it: ``_generate`` replies in turn, failures counted."""

    def __init__(self, *replies: Any) -> None:
        self.replies = list(replies)
        self.calls: list[dict[str, Any]] = []
        self.failed = 0

    def _generate(self, prompt: str, config: Any, stop: threading.Event, **how: Any) -> Any:
        self.calls.append({"prompt": prompt, "stop": stop, **how})
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def _rem_call_failed(self) -> None:
        self.failed += 1


def ask(home: Home, stop: threading.Event | None = None) -> stops.Judgment | None:
    return answers.checked_answer(
        home,  # type: ignore[arg-type]
        stop or threading.Event(),
        "Is it done?",
        {},
        system=stops.JUDGE_RULES,
        call="self_work_stop",
        read=answers.judgment,
        what="check its stop condition",
    )


def test_a_usable_answer_is_read_without_a_repair():
    home = Home({"met": True, "evidence": "REM-1 is done."})
    result = ask(home)
    assert result is not None and result.met and result.evidence == "REM-1 is done."
    assert len(home.calls) == 1
    assert home.calls[0]["system"] == stops.JUDGE_RULES
    assert home.calls[0]["call"] == "self_work_stop"


def test_an_unusable_answer_gets_one_repair_with_the_validation_details():
    home = Home({"met": "no"}, {"met": False, "evidence": "REM-1 is open."})
    result = ask(home)
    assert result is not None and result.met is False
    assert len(home.calls) == 2 and home.calls[1]["attempt"] == "repair"
    assert answers.REPAIR_NOTE.strip() in home.calls[1]["prompt"]
    assert "Input should be true or false" in home.calls[1]["prompt"]
    assert home.failed == 0


def test_a_failed_repair_is_marked_failed_and_an_outage_returns_none():
    home = Home({"met": "no"}, ["still not an object"])
    assert ask(home) is None and home.failed == 1
    assert ask(Home(RuntimeError("provider down"))) is None


def test_a_stop_during_the_first_call_sends_no_repair():
    stop = threading.Event()
    home = Home({"met": "no"})
    home._generate = _stopping(home._generate, stop)  # type: ignore[method-assign]
    assert ask(home, stop) is None
    assert len(home.calls) == 1 and home.calls[0]["stop"] is stop


def _stopping(generate: Any, stop: threading.Event) -> Any:
    def call(*args: Any, **kwargs: Any) -> Any:
        stop.set()
        return generate(*args, **kwargs)

    return call


def test_selfwork_keeps_only_thin_delegates_for_the_judge():
    for gone in ("_judge_stop", "_run_judge", "set_enabled"):
        assert not hasattr(SelfWork, gone), gone
    for name in ("judge_stop", "run_judge", "finish_judge"):
        assert inspect.signature(getattr(judge, name)).parameters["work"]
    # SelfWork is imported only for type checking, so the module can't import it at load.
    tree = ast.parse(inspect.getsource(judge))
    runtime = [
        node
        for node in tree.body
        if isinstance(node, ast.ImportFrom) and node.module == "gofer.ui.rem_self_work"
    ]
    assert runtime == []
