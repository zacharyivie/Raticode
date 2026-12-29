"""Voice tidying: the default follows the default provider, and nothing heard is ever lost."""

from __future__ import annotations

import json
import re
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from gofer.core import provider_preferences as preferences
from gofer.core.agent import AgentResult
from gofer.ui import rem_home_provider
from gofer.ui import voice_tidy as tidying
from gofer.ui.rem_home_store import RemHomeStore


@pytest.fixture(autouse=True)
def isolated_preferences(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(preferences, "get_data_dir", lambda: tmp_path)


def catalog(
    provider: str, models: list[str], version: str = "1.0.0", efforts: bool = True, **extra: Any
) -> dict[str, Any]:
    return {
        "id": provider,
        "displayName": {"claude_code": "Claude Code", "codex": "Codex"}.get(provider, provider),
        "available": True,
        "enabled": True,
        "version": version,
        "deniedModels": [],
        "models": [
            {"id": m, "efforts": [{"id": e} for e in ("low", "medium", "high") if efforts]}
            for m in models
        ],
        **extra,
    }


CATALOGS = {
    "claude_code": catalog("claude_code", ["claude-opus-5-5", "fable"], "2.1.293 (Claude Code)"),
    "codex": catalog("codex", ["gpt-6.1-sol", "gpt-6-astra", "gpt-6-luna"]),
    "opencode": catalog(
        "opencode",
        ["opencode/big-pickle", "opencode/qwen3.8-max", "opencode/qwen3.8-flash"],
        efforts=False,
    ),
    "cursor": catalog("cursor", ["auto", "claude-haiku-5-5-thinking", "claude-haiku-5-5"]),
}


def resolve(preference: dict[str, Any], default: str) -> dict[str, Any]:
    return tidying.selection(
        {**preferences.voice_tidy_preference(), **preference}, default, CATALOGS.get
    )


@pytest.mark.parametrize(
    "default,model,effort",
    [
        ("claude_code", "claude-haiku-5-5", "low"),
        ("codex", "gpt-6-luna", "low"),
        ("opencode", "opencode/qwen3.8-flash", ""),
        ("cursor", "claude-haiku-5-5", "low"),
    ],
)
def test_the_first_choice_is_the_default_providers_fast_model(default, model, effort):
    chosen = resolve({"enabled": True}, default)
    assert (chosen["provider"], chosen["model"], chosen["effort"]) == (default, model, effort)
    assert chosen["followsDefault"] is True and chosen["available"] is True


def test_changing_the_default_provider_moves_an_untouched_choice_with_it():
    assert resolve({}, "codex")["model"] == "gpt-6-luna"
    assert resolve({}, "claude_code")["model"] == "claude-haiku-5-5"
    # A provider the user picked stays, with that provider's fast model.
    picked = resolve({"provider": "codex"}, "claude_code")
    assert (picked["provider"], picked["model"], picked["followsDefault"]) == (
        "codex",
        "gpt-6-luna",
        False,
    )
    # And a model the user picked stays, with the effort they picked.
    exact = resolve({"provider": "codex", "model": "gpt-6-astra", "effort": "medium"}, "x")
    assert (exact["model"], exact["effort"]) == ("gpt-6-astra", "medium")


def test_haiku_needs_the_claude_code_version_that_supports_it():
    old = dict(CATALOGS["claude_code"], version="2.1.289 (Claude Code)")
    chosen = tidying.selection(
        {"enabled": True}, "claude_code", lambda p: old if p == "claude_code" else None
    )
    assert chosen["available"] is False and chosen["model"] == "claude-haiku-5-5"
    assert "2.1.293" in chosen["reason"] and "claude update" in chosen["reason"]
    # Never falls back to the haiku alias, which means Haiku 4.5 on older versions.
    assert chosen["model"] != "haiku"


def test_unlisted_blocked_or_missing_models_are_unavailable_with_a_reason():
    no_qwen = catalog("opencode", ["opencode/big-pickle"])
    chosen = tidying.selection({}, "opencode", lambda p: no_qwen)
    assert chosen["model"] == "" and "has no Qwen 3.8 model. Choose a model" in chosen["reason"]
    blocked = catalog("codex", ["gpt-6-luna"], deniedModels=["gpt-6-luna"])
    assert "blocked" in tidying.selection({}, "codex", lambda p: blocked)["reason"]
    gone = tidying.selection({"provider": "codex", "model": "gpt-9"}, "", CATALOGS.get)
    assert gone["available"] is False and "model list" in gone["reason"]
    missing = tidying.selection({}, "grok", lambda p: None)
    assert missing["available"] is False


def test_saved_preferences_are_validated():
    preferences.save_voice_tidy_preference({"enabled": True})
    assert preferences.voice_tidy_preference()["enabled"] is True
    preferences.save_voice_tidy_preference({"provider": "codex", "model": "gpt-6-astra"})
    # Choosing another provider starts again from that provider's fast model.
    preferences.save_voice_tidy_preference({"provider": "claude_code"})
    assert preferences.voice_tidy_preference()["model"] == ""
    for bad in ({"enabled": "yes"}, {"provider": "nobody"}, {"other": 1}, {}):
        with pytest.raises(ValueError):
            preferences.save_voice_tidy_preference(bad)
    preferences.save_provider_preference("codex", {"deniedModels": ["gpt-6-luna"]})
    with pytest.raises(ValueError, match="Allow this model"):
        preferences.save_voice_tidy_preference({"provider": "codex", "model": "gpt-6-luna"})
    assert preferences.voice_tidy_preference()["enabled"] is True


HEARD = "okay um so can you check if quad code has a voice thing like the one from report 2"


@pytest.mark.parametrize(
    "answer,expected",
    [
        (
            "Okay, so can you check if Claude Code has a voice thing like the one from report 2?",
            "Okay, so can you check if Claude Code has a voice thing like the one from report 2?",
        ),
        (
            "```\nOkay, so can you check if `Claude Code` has a voice thing like the one from "
            "report 2?\n```",
            "Okay, so can you check if Claude Code has a voice thing like the one from report 2?",
        ),
    ],
)
def test_tidied_text_is_cleaned_of_added_formatting(answer, expected):
    assert tidying.check(HEARD, answer) == (expected, "")


@pytest.mark.parametrize(
    "answer,reason",
    [
        ("", "empty"),
        (
            "Okay, so can you check if Claude Code has a voice thing like the one from report 3?",
            "number",
        ),
        ("Sure! Claude Code has no voice mode, but here is what I found " * 3, "changed too much"),
        (
            "Okay, so can you check if Claude Code has a voice thing like report 2?\n"
            "Uncertain: quad code",
            "notes",
        ),
    ],
)
def test_answers_that_go_beyond_tidying_are_refused(answer, reason):
    text, problem = tidying.check(HEARD, answer)
    assert text is None and reason in problem


@pytest.mark.parametrize(
    "heard,answer",
    [
        ("do not delete the staging branch", "Delete the staging branch."),
        ("never push to main", "Push to main."),
        ("merge it now", "Don't merge it now."),
        ("please don't send that yet", "Please send that yet."),
        ("there are no bugs in the build", "There are bugs in the build."),
        ("i shan't do it today", "I shall do it today."),
    ],
)
def test_a_tidy_that_turns_a_request_around_is_refused(heard, answer):
    text, problem = tidying.check(heard, answer)
    assert text is None and "never" in problem


@pytest.mark.parametrize(
    "heard,answer",
    [
        ("um dont dont merge it yet", "Don't merge it yet."),
        ("i don't i don't want that one", "I don't want that one."),
        ("we can not ship it", "We cannot ship it."),
        ("send the report to tom no to ann today", "Send the report to Ann today."),
        (
            "tell ann the build is ready and ask her never mind just tell her it is ready to ship",
            "Tell Ann the build is ready. Just tell her it is ready to ship.",
        ),
        ("no do not run it", "No, don't run it."),
    ],
)
def test_a_tidy_may_drop_repeats_and_corrections_that_say_no(heard, answer):
    assert tidying.check(heard, answer)[0] == answer


ON = {
    "enabled": True,
    "available": True,
    "context": True,
    "provider": "claude_code",
    "model": "claude-haiku-5-5",
    "effort": "low",
    "label": "Claude Haiku 5.5",
}


def test_swearing_stays_as_said_and_masked_words_survive_cleanup():
    # Spoken swearing comes back written out; a tidy that censors it is refused, so the
    # words as heard are used instead.
    heard = "what the fuck is this shitty build doing"
    assert tidying.check(heard, "What the fuck is this shitty build doing?") == (
        "What the fuck is this shitty build doing?",
        "",
    )
    text, problem = tidying.check(heard, "What the f*** is this s***ty build doing?")
    assert text is None and "hid words" in problem
    # The recognizer masked them: restoring is allowed, and so is keeping a mask the model
    # can't resolve. Bold cleanup leaves the asterisks of masked words alone.
    masked = "what the f*** is this s*** doing"
    assert tidying.check(masked, "What the fuck is this s*** doing?") == (
        "What the fuck is this s*** doing?",
        "",
    )
    assert tidying.check(masked, "What the f*** is this s*** doing?") == (
        "What the f*** is this s*** doing?",
        "",
    )
    assert tidying.check("check the build", "Check the **build**.") == ("Check the build.", "")


def test_the_instructions_keep_swearing_and_only_restore_unambiguous_masks():
    rules = tidying.INSTRUCTIONS.lower()
    assert "never censor" in rules
    assert "exactly one word" in rules and "asterisks included" in rules


def test_tidy_sends_the_instructions_and_context_and_returns_the_tidied_words(tmp_path):
    seen: dict[str, Any] = {}

    def run(prompt, config, cancel, data_dir, **options):
        seen.update(prompt=prompt, config=config, **options)
        return "Okay, so can you check if Claude Code has a voice thing like the one from report 2?"

    result = tidying.tidy(HEARD, ON, tmp_path, context="Names: Claude Code", run=run)
    assert result["tidied"] is True and result["text"].startswith("Okay, so")
    assert result["model"] == "Claude Haiku 5.5"
    assert seen["config"] == {
        "provider": "claude_code",
        "model": "claude-haiku-5-5",
        "effort": "low",
    }
    assert seen["system_prompt"] == tidying.INSTRUCTIONS
    assert "<message>\n" + HEARD in seen["prompt"] and "Names: Claude Code" in seen["prompt"]
    assert seen["timeout"] == tidying.TIME_LIMIT
    # Without the context option the chat stays on the desktop.
    tidying.tidy(HEARD, {**ON, "context": False}, tmp_path, context="Names: secret", run=run)
    assert "secret" not in seen["prompt"]


def test_a_continuation_sends_the_text_before_it_but_tidies_only_the_new_words(tmp_path):
    seen: dict[str, Any] = {}

    def run(prompt, config, cancel, data_dir, **options):
        seen["prompt"] = prompt
        return "and invite the whole team."

    before = "x" * 500 + " Book a room for Friday."
    result = tidying.tidy("and invite the whole team", ON, tmp_path, before=before, run=run)
    assert result == {**result, "text": "and invite the whole team.", "tidied": True}
    written = seen["prompt"].split("<written>\n", 1)[1].split("\n</written>", 1)[0]
    # Only the end of the text before goes, enough to read on from.
    assert written.endswith("Book a room for Friday.")
    assert len(written) == tidying.BEFORE_CHARS
    assert seen["prompt"].index("</written>") < seen["prompt"].index("<message>")
    assert "<message>\nand invite the whole team\n</message>" in seen["prompt"]
    # Without it, the prompt is as before.
    tidying.tidy("and invite the whole team", ON, tmp_path, run=run)
    assert "<written>" not in seen["prompt"]


def test_a_continuation_asks_for_full_capitals_and_punctuation():
    # Desktop rounds while talking all continue the message. Asking for "no capital letter when
    # it carries on a sentence" made Claude Haiku 5.5 leave whole rounds lowercase and
    # unpunctuated, even after a full stop; the composer now joins rounds itself.
    asked = tidying.prompt("i also want to know whether the tests ran", "", "Check the logs.")
    lowered = asked.lower()
    assert "capital" in lowered and "punctuation" in lowered
    assert "no capital" not in lowered and "small letter" not in lowered
    assert "tidy the message fully" in lowered
    assert "add punctuation, capitals and sentence breaks" in tidying.INSTRUCTIONS.lower()


def test_each_tidy_is_logged_with_its_outcome_but_never_its_words(tmp_path, caplog):
    import logging

    caplog.set_level(logging.INFO, logger="gofer.ui.voice_tidy")
    heard = "tell zebra the plan"

    tidying.tidy(heard, ON, tmp_path, before="Okay.", run=lambda *_a, **_o: "Tell Zebra the plan.")
    tidying.tidy(heard, ON, tmp_path, run=lambda *_a, **_o: "Zebra " * 40)

    def fails(*_args, **_options):
        raise ValueError("provider said: tell zebra the plan")

    tidying.tidy(heard, ON, tmp_path, run=fails)
    lines = [record.getMessage() for record in caplog.records]
    assert len(lines) == 3
    assert lines[0].startswith("Voice tidy: tidied 4 words with Claude Haiku 5.5 in ")
    assert lines[0].endswith(", continuing the message")
    assert "(The tidied text added words.)" in lines[1]
    assert "(Tidying failed with a provider error.)" in lines[2]
    assert not any("zebra" in line.lower() or "plan" in line for line in lines)


def test_a_dictation_too_long_to_tidy_comes_back_whole(tmp_path):
    heard = " ".join(f"word{index}" for index in range(900))
    assert len(heard) > tidying.MAX_CHARS

    def run(*_args, **_options):
        raise AssertionError("not sent")

    result = tidying.tidy(heard, ON, tmp_path, run=run)
    assert result["tidied"] is False and result["text"] == heard
    assert "too long" in result["reason"]


@pytest.mark.parametrize(
    "chosen,failure,reason",
    [
        ({**ON, "enabled": False}, None, "Tidying is off."),
        ({**ON, "available": False, "reason": "Run claude update."}, None, "Run claude update."),
        (ON, ValueError("Not logged in. Please run /login"), "isn't signed in"),
        (ON, ValueError("Rate limit reached"), "usage limit"),
        (ON, InterruptedError("Rem stopped"), "stopped"),
        (ON, ValueError("boom"), "Tidying failed: boom"),
    ],
)
def test_every_failure_returns_the_heard_words_with_a_reason(tmp_path, chosen, failure, reason):
    def run(*_args, **_options):
        raise failure

    result = tidying.tidy(HEARD, chosen, tmp_path, run=run)
    assert result["text"] == HEARD and result["tidied"] is False
    assert reason in result["reason"]


def test_a_slow_provider_is_reported_as_slow(tmp_path):
    ticks = iter([0.0, tidying.TIME_LIMIT, tidying.TIME_LIMIT])

    def run(*_args, **_options):
        raise ValueError("process exited")

    result = tidying.tidy(HEARD, ON, tmp_path, run=run, clock=lambda: next(ticks))
    assert result["reason"] == "Tidying took too long." and result["text"] == HEARD


def test_chat_context_keeps_names_and_recent_messages_but_not_secrets():
    from tests.unit.test_device_desktop_control import Rem

    rem = Rem("/tmp/project")
    rem.store.config = {"projects": [{"root": "/tmp/project", "name": "Raticode Mobile"}]}
    rem.store.messages.append(
        {
            "id": "m3",
            "role": "user",
            "body": "token = ghp_AbCdEf1234567890abcdefGHIJKL1234",
            "created_at": "t3",
        }
    )
    text = tidying.chat_context(rem)
    assert "Raticode Mobile" in text and "Build check" in text
    assert "User: Check builds" in text and "ghp_" not in text
    assert tidying.chat_context(None) == ""


def test_the_names_come_from_the_newest_tasks_without_reading_their_runs(tmp_path, monkeypatch):
    """Every round waited about 1.8 s for the views of 2,375 tasks, to use 12 titles."""
    store = RemHomeStore(tmp_path)
    tasks: list[dict[str, Any]] = [
        {"title": f"Task {n:02}", "created_at": f"2026-12-01T00:{n:02}:00Z"} for n in range(20)
    ]
    tasks[3]["updated_at"] = "2026-12-02T00:00:00Z"  # an old task changed last
    tasks[4]["updated_at"] = ""  # never changed: its creation counts
    tasks[19]["deleted_at"] = "2026-12-03T00:00:00Z"
    tasks[17]["created_at"] = tasks[16]["created_at"]  # a tie keeps the table's order
    tasks[15]["title"] = None
    with store.connect() as db:
        for number, task in enumerate(tasks):
            identity = f"task-{number}"
            body = json.dumps({"id": identity, "goal": "x", **task})
            db.execute("INSERT INTO tasks VALUES(?, ?)", (identity, body))
    by_views = sorted(
        store.tasks(summary=True),
        key=lambda t: str(t.get("updated_at") or t.get("created_at") or ""),
        reverse=True,
    )
    expected = [t["title"] for t in by_views[:12] if t["title"]]
    assert expected[:4] == ["Task 03", "Task 18", "Task 16", "Task 17"] and len(expected) == 11

    def no_views(*_args: Any, **_options: Any) -> None:
        raise AssertionError("built task views for their titles")

    monkeypatch.setattr(store, "tasks", no_views)
    monkeypatch.setattr(store, "task_view", no_views)
    context = tidying.chat_context(SimpleNamespace(store=store))
    assert context == "Names: " + "; ".join(expected)


# Claude Code writes its whole answer, then takes a while to exit.
SLOW_TO_EXIT = """
import json, pathlib, sys, time
folder = pathlib.Path(FOLDER)
sys.stdin.buffer.read()
print(json.dumps(RESULT), flush=True)
deadline = time.monotonic() + 5
while not (folder / "let-go").exists() and time.monotonic() < deadline:
    time.sleep(0.01)
(folder / "exited").write_text("")
"""


@pytest.fixture
def slow_to_exit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Path]:
    from gofer.subscriptions import claude_code

    def install(**result: Any) -> Path:
        record = {"type": "result", "subtype": "success", "is_error": False, **result}
        executable = tmp_path / "claude"
        executable.write_text(
            f"#!{sys.executable}\nFOLDER = {str(tmp_path)!r}\nRESULT = {record!r}\n{SLOW_TO_EXIT}"
        )
        executable.chmod(0o700)
        monkeypatch.setattr(claude_code, "resolve_provider_executable", lambda p: str(executable))
        monkeypatch.setattr(rem_home_provider, "no_saved_session", lambda name: [])
        return tmp_path

    return install


def test_the_tidied_words_come_back_before_claude_code_has_exited(slow_to_exit, monkeypatch):
    from gofer.core import usage_ledger

    recorded: list[dict[str, Any]] = []
    done = threading.Event()

    def record(**call: Any) -> None:
        recorded.append(call)
        done.set()

    monkeypatch.setattr(usage_ledger, "record_invocation", record)
    folder = slow_to_exit(
        result="Tell Zebra the plan.", usage={"input_tokens": 40, "output_tokens": 6}
    )
    result = tidying.tidy("tell zebra the plan", ON, folder / "data")
    assert (result["text"], result["tidied"]) == ("Tell Zebra the plan.", True)
    assert not (folder / "exited").exists() and not recorded
    # The call still ends in the background, and its usage is counted once.
    (folder / "let-go").touch()
    assert done.wait(10)
    assert (folder / "exited").exists() and len(recorded) == 1
    assert recorded[0]["status"] == "completed"
    assert recorded[0]["metadata"]["output_tokens"] == 6


def test_a_failed_turn_is_not_taken_for_an_early_answer(slow_to_exit):
    folder = slow_to_exit(is_error=True, result="Not logged in. Please run /login")
    (folder / "let-go").touch()
    result = tidying.tidy("tell zebra the plan", ON, folder / "data")
    assert (result["text"], result["tidied"]) == ("tell zebra the plan", False)
    assert "isn't signed in" in result["reason"]


def test_the_log_counts_the_time_before_the_model_was_asked(tmp_path, monkeypatch, caplog):
    import logging
    import time

    caplog.set_level(logging.INFO, logger="gofer.ui.voice_tidy")
    monkeypatch.setattr(tidying, "current", lambda default, rem: ON)

    def slow_context(_rem: Any) -> str:
        time.sleep(0.02)
        return "Names: Zebra"

    monkeypatch.setattr(tidying, "chat_context", slow_context)
    seen: list[str] = []

    def answer(prompt: str, *_args: Any, **_options: Any) -> str:
        seen.append(prompt)
        return "Tell Zebra the plan."

    monkeypatch.setattr(rem_home_provider, "generate_text", answer)
    result = tidying.tidy_for_chat("tell zebra the plan", None, tmp_path, before="Okay.")
    assert result["tidied"] is True and "Names: Zebra" in seen[0] and "Okay." in seen[0]
    [line] = [record.getMessage() for record in caplog.records]
    prepared = re.search(r" ms after (\d+) ms preparing, continuing the message$", line)
    assert prepared and int(prepared[1]) >= 20


def test_generate_text_gives_claude_code_the_instructions_as_its_system_prompt(
    tmp_path, monkeypatch
):
    observed: list[dict[str, Any]] = []

    class Agent:
        def __init__(self, config, subscription):
            pass

        async def run(self, **kwargs):
            args = kwargs["provider_settings"].extra_args
            if "--system-prompt-file" in args:
                # A private rules file, named by its text and reused by later calls.
                kwargs["system_file"] = Path(args[args.index("--system-prompt-file") + 1])
                kwargs["system_text"] = kwargs["system_file"].read_text(encoding="utf-8")
            observed.append(kwargs)
            return AgentResult(
                agent_id="Rem",
                success=True,
                output="",
                message="Tidied.",
                exit_code=0,
                duration_seconds=0,
            )

    monkeypatch.setattr(rem_home_provider, "Agent", Agent)
    monkeypatch.setattr(rem_home_provider, "no_saved_session", lambda name: [])
    cancel = threading.Event()
    text = rem_home_provider.generate_text(
        "the message",
        {"provider": "claude_code", "model": "claude-haiku-5-5"},
        cancel,
        tmp_path,
        system_prompt="Tidy only.",
        timeout=15,
    )
    assert text == "Tidied."
    args = observed[0]["provider_settings"].extra_args
    assert observed[0]["system_text"] == "Tidy only."
    assert "--system-prompt" not in args and not any("Tidy only." in a for a in args)
    assert observed[0]["system_file"].parent == tmp_path / "rem-work" / "conversation-rules"
    assert observed[0]["system_file"].stat().st_mode & 0o777 == 0o600
    assert observed[0]["prompt_override"] == "the message" and observed[0]["timeout"] == 15
    rem_home_provider.generate_text(
        "the message", {"provider": "codex"}, cancel, tmp_path, system_prompt="Tidy only."
    )
    assert observed[1]["prompt_override"] == "Tidy only.\n\nthe message"
    assert "--system-prompt" not in observed[1]["provider_settings"].extra_args
    assert "--system-prompt-file" not in observed[1]["provider_settings"].extra_args
