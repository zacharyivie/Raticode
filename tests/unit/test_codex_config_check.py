"""Codex 0.177 refuses -c settings it doesn't know; Raticode's Codex turns still start."""

from __future__ import annotations

import asyncio
import os
import stat
import time
from pathlib import Path

import pytest

from gofer.core import codex_config_check
from gofer.core.codex_config_check import (
    checked,
    may_leave_out,
    unknown_setting,
)
from gofer.core.prompt_envelope import AgentResources, resource_cli_args

# Codex 0.177.1's own refusal, word for word.
REFUSAL = (
    "Error: unknown configuration field `{key}` for -c/--config. "
    "Use a dedicated flag or set the key in config.toml."
)


def fake_codex(tmp_path: Path, unknown: list[str], *, before: str = "") -> tuple[Path, Path]:
    """A codex that refuses ``unknown`` keys like 0.177 does and logs each start."""
    log = tmp_path / "starts.log"
    script = tmp_path / "codex"
    cases = "\n".join(
        f"    {key}=*) echo '{REFUSAL.format(key=key)}' >&2; exit 1 ;;" for key in unknown
    )
    script.write_text(
        "#!/bin/sh\n"
        f'echo "$*" >> "{log}"\n'
        f"{before}\n"
        'while [ "$1" = "-c" ]; do\n'
        '  case "$2" in\n'
        f"{cases}\n"
        "  esac\n"
        "  shift 2\n"
        "done\n"
        "exit 0\n",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script, log


def starts(log: Path) -> int:
    return len(log.read_text(encoding="utf-8").splitlines()) if log.exists() else 0


@pytest.fixture(autouse=True)
def _asks(monkeypatch: pytest.MonkeyPatch) -> None:
    # tests/conftest.py turns asking off for every other test.
    monkeypatch.setattr(codex_config_check, "PROBES_ENABLED", True)
    codex_config_check.forget()


def test_the_view_image_switch_uses_the_key_codex_0_177_knows() -> None:
    args = resource_cli_args("codex", AgentResources())
    assert "features.view_image=true" in args
    assert not any(value.startswith("tools.") for value in args)


def test_codex_0_177s_refusal_names_the_setting() -> None:
    text = REFUSAL.format(key="tools.view_image")
    assert unknown_setting(text) == "tools.view_image"
    assert unknown_setting("Error loading config.toml: invalid transport") is None


def test_only_settings_that_turn_something_on_may_be_left_out() -> None:
    assert may_leave_out("tools.view_image=true")
    assert may_leave_out('model_reasoning_summary="concise"')
    assert not may_leave_out("tools.view_image=false")
    assert not may_leave_out('web_search="disabled"')
    assert not may_leave_out("features.shell_tool=false")


async def test_a_setting_codex_refuses_is_left_out_and_the_rest_kept(tmp_path: Path) -> None:
    codex, _ = fake_codex(tmp_path, ["tools.view_image", "tools.old_extra"])
    command = [
        str(codex),
        "exec",
        "-c",
        "features.shell_tool=false",
        "-c",
        "tools.view_image=true",
        "-c",
        "tools.old_extra=true",
        "-c",
        "mcp_servers.docs.enabled=false",
        "--json",
    ]
    assert await checked(command) == [
        str(codex),
        "exec",
        "-c",
        "features.shell_tool=false",
        "-c",
        "mcp_servers.docs.enabled=false",
        "--json",
    ]


async def test_a_setting_that_keeps_something_off_stays_for_codex_to_refuse(
    tmp_path: Path,
) -> None:
    codex, _ = fake_codex(tmp_path, ["tools.view_image"])
    command = [str(codex), "exec", "-c", "tools.view_image=false", "--json"]
    assert await checked(command) == command


async def test_a_masked_codex_command_loses_the_setting_inside_the_mask(tmp_path: Path) -> None:
    codex, _ = fake_codex(tmp_path, ["tools.view_image"])
    # A credential-masked command (credential_mask): bubblewrap, its options, then Codex.
    # Its own "-c"-free options are read past; only the Codex part is asked and changed.
    mask = ["bwrap", "--die-with-parent", "--unshare-pid", "--dev-bind", "/", "/", "--"]
    command = [*mask, str(codex), "exec", "-c", "tools.view_image=true", "--json"]
    assert await checked(command) == [*mask, str(codex), "exec", "--json"]


async def test_each_codex_is_asked_once_per_setting(tmp_path: Path) -> None:
    codex, log = fake_codex(tmp_path, ["tools.view_image"])
    command = [str(codex), "exec", "-c", "tools.view_image=true", "-c", 'web_search="live"']
    for _ in range(3):
        assert await checked(command) == [str(codex), "exec", "-c", 'web_search="live"']
    assert starts(log) == 2  # the refusal, then the remaining setting
    assert all(line.endswith("features list") for line in log.read_text().splitlines())
    # A changed file is a different Codex, asked again.
    os.utime(codex, ns=(1, 1))
    await checked(command)
    assert starts(log) == 4


async def test_nothing_is_asked_while_asking_is_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(codex_config_check, "PROBES_ENABLED", False)
    codex, log = fake_codex(tmp_path, ["tools.view_image"])
    command = [str(codex), "exec", "-c", "tools.view_image=true"]
    assert await checked(command) == command
    assert starts(log) == 0


async def test_a_failed_ask_teaches_nothing_and_is_tried_again_later(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # This codex fails without naming a setting, then is fixed in place.
    broken = tmp_path / "broken"
    broken.write_text("x", encoding="utf-8")
    codex, log = fake_codex(
        tmp_path,
        ["tools.view_image"],
        before=f"[ -e '{broken}' ] && {{ echo 'something else broke' >&2; exit 2; }}",
    )
    command = [str(codex), "exec", "-c", "tools.view_image=true"]
    assert await checked(command) == command
    assert await checked(command) == command
    assert starts(log) == 1  # not asked again straight away
    broken.unlink()
    monkeypatch.setattr(codex_config_check, "RETRY_AFTER", 0.0)
    # Nothing counted as known, so the key is asked about again and left out.
    assert await checked(command) == [str(codex), "exec"]
    assert starts(log) == 2


async def test_a_timed_out_ask_teaches_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(codex_config_check, "_PROBE_TIMEOUT", 0.2)
    monkeypatch.setattr(codex_config_check, "RETRY_AFTER", 0.0)
    flag = tmp_path / "slow"
    flag.write_text("x", encoding="utf-8")
    codex, _ = fake_codex(tmp_path, ["tools.view_image"], before=f"[ -e '{flag}' ] && sleep 5")
    command = [str(codex), "exec", "-c", "tools.view_image=true"]
    assert await checked(command) == command
    flag.unlink()
    assert await checked(command) == [str(codex), "exec"]


async def test_asking_never_holds_up_the_event_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(codex_config_check, "_PROBE_TIMEOUT", 5.0)
    codex, _ = fake_codex(tmp_path, ["tools.view_image"], before="sleep 0.6")
    ticks: list[float] = []

    async def tick() -> None:
        while True:
            ticks.append(time.monotonic())
            await asyncio.sleep(0.05)

    ticker = asyncio.create_task(tick())
    try:
        await checked([str(codex), "exec", "-c", "tools.view_image=true"])
    finally:
        ticker.cancel()
    gaps = [later - earlier for earlier, later in zip(ticks, ticks[1:], strict=False)]
    assert len(ticks) > 10
    assert max(gaps) < 0.4


async def test_a_codex_that_cant_be_found_keeps_the_command(tmp_path: Path) -> None:
    command = [str(tmp_path / "missing-codex"), "exec", "-c", "tools.view_image=true"]
    assert await checked(command) == command
