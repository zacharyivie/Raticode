"""A run whose provider app doesn't offer its model waits for it instead of stopping.

Regression for 25 Dec 2026: a restart found an older Claude Code that didn't know the Rem's
model. Five runs were blocked, self-work spent its three tries on one of them in six seconds,
and its last research round, blocked the same way, read as "found nothing new", which ended
self-work. The app was updated 27 minutes later and nothing started again for two days. Fake
providers and isolated data only.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from gofer.core import provider_capabilities as capabilities
from gofer.ui import rem_model_waits as model_waits
from gofer.ui.rem_home import RemHome
from tests.unit.test_rem_home import home, recipe, wait_run  # noqa: F401
from tests.unit.test_rem_kanban import board as board
from tests.unit.test_rem_kanban import tick, wait_for
from tests.unit.test_rem_self_work_windows import Clock
from tests.unit.test_self_work_fill import quiet
from tests.unit.test_self_work_research_rounds import (
    ANGLES,
    detail,
    ideas,
    notes,
    research_runs,
    window,
)

MODEL = "claude-opus-5-6"


def not_offered(
    model: str = MODEL, provider: str = "claude_code", name: str = "Claude Code"
) -> str:
    """The words provider_capabilities refuses the model with, wherever this test runs."""
    capability = capabilities.ProviderCapability(
        id=provider,  # type: ignore[arg-type]
        display_name=name,
        available=True,
        discovery_status="ready",
    )
    return capabilities._model_not_offered(capability, model)


def model_notices(home: RemHome) -> list[str]:  # noqa: F811
    return [
        m["body"]
        for m in home.store.conversation()["messages"]
        if str(m.get("id", "")).startswith("model-wait-")
    ]


@pytest.fixture
def at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """Waits that end at once, so a test doesn't sit through them."""
    monkeypatch.setattr(model_waits, "WAITS", (timedelta(0),))


@pytest.mark.parametrize("phase", ["work", "review"])
def test_a_run_whose_model_is_missing_waits_and_goes_on_once_it_is_offered(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
    at_once: None,
    phase: str,
):
    home.configure({"provider": "claude_code", "model": MODEL})
    original = home.source
    refused: list[str] = []
    workers: list[dict[str, Any]] = []

    async def source(**kwargs: Any) -> Any:
        reviewing = "independent read-only reviewer" in kwargs["agent_instructions"]
        if reviewing == (phase == "review") and len(refused) < 2:
            refused.append(phase)
            # As the chat reports it: no kind, since the app never started.
            yield {"type": "error", "error": not_offered()}
            return
        if not reviewing:
            workers.append(kwargs)
        async for event in original(**kwargs):
            yield event

    home.source = source
    task = home.create_task({"request_id": "create", **recipe(tmp_path)})["task"]
    run = wait_run(home, task["id"], {"blocked", "succeeded"})
    assert run["state"] == "succeeded", run
    assert run["model_waits"] == 2 and run.get("transient_retries", 0) == 0
    # A missing model in the review keeps the worker's finished turn.
    assert len(workers) == 1
    [notice] = model_notices(home)
    assert notice.startswith(f"Model '{MODEL}' is not available in Claude Code")
    assert "start by themselves once Claude Code offers it" in notice


def test_a_model_that_stays_missing_or_never_fits_blocks_with_the_reason(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
    at_once: None,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(model_waits, "MAX_WAITS", 2)

    async def source(**kwargs: Any) -> Any:
        yield {"type": "error", "error": not_offered()}

    home.configure({"provider": "claude_code", "model": MODEL})
    home.source = source
    task = home.create_task({"request_id": "create", **recipe(tmp_path)})["task"]
    run = wait_run(home, task["id"], {"blocked", "succeeded"})
    assert run["state"] == "blocked" and run["model_waits"] == 2
    assert run["summary_short"].startswith(f"Model '{MODEL}' is not available in Claude Code")
    clock = datetime.now(UTC)
    # A Claude model never runs on Codex, so there is nothing to wait for.
    assert model_waits.next_try(0, "codex", MODEL, clock) is None
    assert model_waits.next_try(0, "claude_code", MODEL, clock) == clock


def test_the_waits_grow_to_an_hour_and_last_about_three_days():
    clock = datetime(2026, 12, 25, 19, 28, tzinfo=UTC)
    began = clock
    waits = 0
    while (until := model_waits.next_try(waits, "claude_code", MODEL, clock)) is not None:
        clock, waits = until, waits + 1
    assert waits == model_waits.MAX_WAITS
    assert timedelta(days=2, hours=23) < clock - began < timedelta(days=3, hours=1)
    label = model_waits.wait_label("claude_code", MODEL, clock, clock)
    assert label.startswith("Waiting for Claude Code to offer claude-opus-5-6; trying again at ")


def test_another_failure_is_not_a_missing_model():
    assert model_waits.missing_model(ValueError(not_offered())) == MODEL
    assert not model_waits.missing_model(
        ValueError("The review said Model 'x' is not available in")
    )
    assert not model_waits.missing_model(TimeoutError(not_offered()))


def test_research_that_could_not_finish_runs_again_instead_of_ending_self_work(board: Any):
    home, fake, _ = board  # noqa: F811
    clock = Clock(home)
    for number, title in enumerate(ANGLES):
        fake.answers[title] = ideas(f"Idea {number} a")
    window(home, clock)
    clock.to(minutes=1)
    tick(home)
    wait_for(lambda: quiet(home), 8)
    # The second round's research all blocks, as when its model is gone.
    fake.failing = set(ANGLES)
    clock.to(minutes=62)
    tick(home)
    wait_for(lambda: quiet(home), 8)
    assert len(research_runs(fake)) == 8
    tick(home)
    assert detail(home).startswith(
        "Out of work for now. The last round of research couldn't finish"
    )
    # An hour after that round began it runs again, and its ideas arrive.
    fake.failing = set()
    for number, title in enumerate(ANGLES):
        fake.answers[title] = ideas(f"Idea {number} b")
    clock.to(minutes=124)
    tick(home)
    wait_for(lambda: quiet(home), 8)
    assert len(research_runs(fake)) == 12
    assert any("the last round couldn't finish" in n for n in notes(home))
    titles = {t["title"] for t in home.kanban.board()["tickets"]}
    assert "Idea 0 b" in titles


def test_research_that_never_finishes_ends_after_a_few_rounds(board: Any):
    home, fake, _ = board  # noqa: F811
    clock = Clock(home)
    fake.failing = set(ANGLES)
    window(home, clock)
    for hour in range(7):
        clock.to(minutes=1 + 62 * hour)
        tick(home)
        wait_for(lambda: quiet(home), 8)
    # The first round and three more.
    assert len(research_runs(fake)) == 16
    assert detail(home).startswith("Out of work. Research couldn't finish 4 rounds in a row")
    assert "can't be completed without sign-in" in detail(home)
