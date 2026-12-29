"""Offline provider turns through the benchmark, with a simulated desktop."""

import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from benchmarks import computer_use_live as benchmark


def test_voice_steps_time_each_instruction_from_taking_it_to_its_first_input() -> None:
    from benchmarks import computer_voice_steps as steps

    def call(action: str, start: float) -> dict[str, Any]:
        return {"action": action, "start_ms": start}

    calls = [
        call("next", 0),
        call("observe", 1500),
        call("act", 4000),
        call("act", 5000),
        call("next", 6000),
        call("act", 8000),
        call("next", 9000),
    ]
    asked = steps.order(3)
    assert sorted(asked) == sorted(steps.COLORS)
    assert all(color in text for color, text in zip(asked, steps.instructions(3), strict=True))
    trial = steps.score(calls, asked, 3)
    assert trial["steps"] == [{"ms": 4000, "looks": 1}, {"ms": 2000, "looks": 0}]
    assert trial["passed"] is True
    assert steps.score(calls, asked[::-1], 3)["passed"] is False
    summary = steps.summarize([{**trial, "provider": "fake", "model": "m", "seconds": 9.0}])
    assert summary["take_to_input_ms"] == {"p50": 3000, "max": 4000}
    assert (summary["instructions"], summary["looks"], summary["passed"]) == (2, 1, 1)


def test_seeded_reaction_trials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Drive the target's real callbacks and the benchmark's turn loop without Tk or a CLI."""
    from benchmarks import computer_reaction as reaction

    clock = SimpleNamespace(seconds=100.0)

    def advance(seconds: float) -> None:
        clock.seconds += seconds

    timer = SimpleNamespace(monotonic=lambda: clock.seconds, sleep=advance)
    monkeypatch.setattr(benchmark, "time", timer)
    monkeypatch.setattr(reaction, "time", timer)
    monkeypatch.setattr(benchmark, "TURN_SECONDS", 3)
    canvas = Mock()
    positions = []

    class ScriptedHost:
        info = {"url": "offline", "adminToken": "private-token"}

        def send(self, command):
            if "target" in command:
                _, script, result, seed = command["target"]
                assert Path(script) == Path(reaction.__file__)
                canvas.reset_mock()
                reaction.prepare(canvas, Path(result), int(seed))
                assert canvas.bind.call_args.args[0] == "<Button-1>"
                self.click = canvas.bind.call_args.args[1]
                # Waiting on a blank window before the turn must never reveal the shape.
                clock.seconds += 5
                canvas.after.call_args.args[1]()
                canvas.create_rectangle.assert_not_called()
            if "timings" in command:
                return {"calls": [{"action": "act", "duration_ms": 42}]}
            if "shot" in command:
                clock.seconds += 4
            return {"done": True}

        def admin(self, payload):
            return {}

        def close(self):
            pass

    host = ScriptedHost()

    async def provider(name, model, messages, *args, **kwargs):
        assert "blue square" in messages[0]["body"]
        start = clock.seconds
        canvas.after.call_args.args[1]()
        delay, reveal = canvas.after.call_args.args
        assert delay == 1000
        clock.seconds += 0.5
        host.click(SimpleNamespace(x=355, y=101))
        clock.seconds = start + 1
        # Include a slow redraw. Only time after the redraw belongs in reaction_ms.
        canvas.update_idletasks.side_effect = lambda: advance(0.125)
        reveal()
        canvas.update_idletasks.side_effect = None
        x, y, right, bottom = canvas.create_rectangle.call_args.args
        positions.append((x, y))
        assert 0 <= x < right <= 640 and 0 <= y < bottom <= 420
        clock.seconds += 0.0625
        host.click(SimpleNamespace(x=right, y=y))
        trial = (len(positions) - 1) % 4 + 1
        if model == "m" and trial == 4:
            # A click during timeout cleanup is too late.
            clock.seconds = start + 3.25
            host.click(SimpleNamespace(x=x, y=y))
            raise TimeoutError
        if model == "n" and trial == 1:
            # A timely hit survives in the record even if the reply times out.
            host.click(SimpleNamespace(x=x, y=y))
            clock.seconds = start + 3
            raise TimeoutError
        if model == "m" and trial <= 2:
            clock.seconds = start + 1.125 + trial * 0.125
            host.click(SimpleNamespace(x=x, y=y))
            clock.seconds += 0.125
            host.click(SimpleNamespace(x=x + 1, y=y + 1))
            host.click(SimpleNamespace(x=0, y=0))
        clock.seconds = start + 2.5
        yield {"type": "final", "message": {"body": "done"}}

    monkeypatch.setattr(benchmark, "Host", lambda out: host)
    monkeypatch.setattr(benchmark.chat, "stream_workflow_chat", provider)
    monkeypatch.setattr(benchmark.chat, "ensure_local_gofer_cli", None)
    for key in (benchmark.FEATURE_ENV, benchmark.ADMIN_TOKEN_ENV, benchmark.SERVICE_URL_ENV):
        monkeypatch.setenv(key, "offline")
    monkeypatch.setattr(
        benchmark.sys,
        "argv",
        [
            "benchmark",
            "--reaction",
            "--trials",
            "4",
            "--seed",
            "7",
            str(tmp_path),
            "fake:m",
            "fake:n",
        ],
    )
    benchmark.main()

    assert positions == [(355, 101), (256, 213), (498, 215), (57, 243)] * 2
    summary, failed = json.loads((tmp_path / "summary.json").read_text())
    assert failed["no_hit"] == 3 and failed["timeouts"] == 1 and failed["successes"] == 0
    assert failed["trials"][0]["reaction_ms"] == 62.5
    assert failed["reaction_ms"] == {"p50": None, "p95": None}
    folder = tmp_path / "fake-m"
    assert summary == json.loads((folder / "summary.json").read_text())
    assert summary["successes"] == 2 and summary["timeouts"] == 1 and summary["no_hit"] == 1
    assert summary["reaction_ms"] == {"p50": 187.5, "p95": 243.75}
    assert summary["early_clicks"] == summary["misses"] == 4
    trials = summary["trials"]
    assert reaction.summarize(trials[:1])["reaction_ms"] == {"p50": 125, "p95": 125}
    assert [trial["seed"] for trial in trials] == [7, 8, 9, 10]
    assert [trial["reaction_ms"] for trial in trials] == [125, 250, None, None]
    assert [trial["correct_click_ms"] for trial in trials] == [1250, 1375, None, None]
    assert [trial["passed"] for trial in trials] == [True, True, False, False]
    assert [trial["timed_out"] for trial in trials] == [False, False, False, True]
    assert trials[0]["seconds"] == 2.5
    for index, trial in enumerate(trials, 1):
        assert trial == json.loads((folder / f"trial-{index}" / "summary.json").read_text())
        x, y = positions[index - 1]
        assert trial["target"] == {"x": x, "y": y, "size": 80}
        assert trial["reveal_ms"] == 1125
        assert trial["early_clicks"] == trial["misses"] == 1
        assert trial["computer_calls"] == [{"action": "act", "duration_ms": 42}]


def _run_models(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, fail_first_shot: bool = False):
    node = shutil.which("node")
    if (
        not node
        or int(subprocess.check_output([node, "-p", "process.versions.node.split('.')[0]"])) < 22
    ):
        pytest.skip("The simulated desktop needs Node 22 or newer")
    fixture = benchmark.HOST.parent / "fixtures" / "computer-calls.cjs"
    clock = SimpleNamespace(seconds=0.0)

    class FakeHost:
        def __init__(self) -> None:
            self.info = {"url": "offline", "adminToken": "private-token"}
            self.calls: list[dict[str, Any]] = []

        def send(self, command):
            if "target" in command:
                self.result = Path(command["target"][-2])
                self.code = command["target"][-1]
                self.calls = []
            if "timings" in command:
                return {"calls": self.calls}
            if fail_first_shot and command.get("shot") == str(
                tmp_path / "fake-first" / "screen.png"
            ):
                raise RuntimeError("Capture unavailable")
            return {"done": True}

        def admin(self, payload):
            return {}

        def close(self):
            pass

    host = FakeHost()

    async def provider(name, model, *args, **kwargs):
        clock.seconds += 1.2
        if model == "first":
            host.calls = json.loads(subprocess.check_output([node, str(fixture)], timeout=15))
            host.result.write_text(json.dumps({"typed": host.code}))
            # No Computer traces. The desktop still saw every call.
            yield {"type": "final", "message": {"body": host.code}}
        else:
            yield {"type": "error", "error": "No tools available"}

    monkeypatch.setattr(benchmark, "Host", lambda out: host)
    args = ["benchmark", str(tmp_path), "fake:first", "fake:second"]
    monkeypatch.setattr(benchmark.sys, "argv", args)
    timer = SimpleNamespace(monotonic=lambda: clock.seconds, sleep=lambda seconds: None)
    monkeypatch.setattr(benchmark, "time", timer)
    monkeypatch.setattr(benchmark.chat, "stream_workflow_chat", provider)
    monkeypatch.setattr(benchmark.chat, "ensure_local_gofer_cli", None)
    for key in (benchmark.FEATURE_ENV, benchmark.ADMIN_TOKEN_ENV, benchmark.SERVICE_URL_ENV):
        monkeypatch.setenv(key, "offline")
    benchmark.main()

    first, second = json.loads((tmp_path / "summary.json").read_text())
    assert [first["model"], second["model"]] == ["first", "second"]
    for summary in (first, second):
        path = tmp_path / f"fake-{summary['model']}" / "summary.json"
        assert json.loads(path.read_text()) == summary
        assert summary["provider"] == "fake"
        assert summary["seconds"] == 1.2
    return first, second


def test_final_screenshot_error_preserves_measurements_and_next_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    first, second = _run_models(tmp_path, monkeypatch, fail_first_shot=True)
    assert first["errors"] == ["Final screenshot failed: Capture unavailable"]
    assert first["passed"]
    assert [call["duration_ms"] for call in first["computer_calls"]] == [5, 5, 130, 0]
    assert first["computer_calls"][2]["approval_ms"] == 125
    assert second["errors"] == ["No tools available"]
    assert not second["passed"] and second["computer_calls"] == []


def test_computer_calls_in_provider_summaries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    first, second = _run_models(tmp_path, monkeypatch)
    assert first["errors"] == []
    assert first["passed"] and first["computer_tool_calls"] == 0
    assert not second["passed"] and second["computer_calls"] == []
    assert second["errors"] == ["No tools available"]
    calls = first["computer_calls"]
    assert [call["action"] for call in calls] == ["observe", "observe", "act", "unknown"]
    assert [call["start_ms"] for call in calls] == [0, 15, 27, 161]
    assert [call["gap_ms"] for call in calls] == [None, 10, 7, 4]
    assert [call["duration_ms"] for call in calls] == [5, 5, 130, 0]
    assert [call["approval_ms"] for call in calls] == [0, 0, 125, 0]
    assert [call["desktop_ms"] for call in calls] == [5, 5, 5, 0]
    assert [call["image_bytes"] for call in calls] == [13, 0, 0, 0]
    assert [call["image_unchanged"] for call in calls] == [False, True, False, False]
    assert [call["outcome"] for call in calls] == ["ok", "ok", "ok", "error"]
    assert calls[2]["approvals"] == [{"kind": "app", "duration_ms": 125}]
    assert "private" not in json.dumps(calls)
    assert "cHJpdmF0ZS1pbWFnZQ==" not in json.dumps(calls)
