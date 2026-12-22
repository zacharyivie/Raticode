"""Run the pickers' saved model choices through the real command and HTTP builders."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from gofer.core import provider_capabilities as catalog
from gofer.core import provider_preferences as preferences
from gofer.core.provider_profiles import (
    ProviderProfile,
    ResolvedProviderSettings,
    resolve_provider_settings,
    save_provider_profiles,
)
from gofer.rattish.artifacts import compile_rattish_source
from gofer.rattish.model_overrides import model_override, override_source
from gofer.subscriptions.claude_code import ClaudeCodeSubscription
from gofer.subscriptions.cli_providers import CliSubscription, cli_command
from gofer.subscriptions.codex import CodexSubscription
from gofer.subscriptions.direct_api import AnthropicApiSubscription, OpenAiApiSubscription
from gofer.ui import brain_privacy, chat, codex_steering, server

TERRA = "gpt-6.1-terra"
FAST = TERRA + "@fast"


@pytest.mark.asyncio
async def test_terra_fast_from_catalog_to_computer_use_and_workflow(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def probe(command: list[str], **kwargs: object) -> tuple[int, str, str]:
        if command[-1] == "--version":
            return 0, "codex-cli 0.177.1", ""
        assert command[-2:] == ["debug", "models"]
        return (
            0,
            json.dumps(
                {
                    "models": [
                        {
                            "slug": TERRA,
                            "visibility": "list",
                            "priority": 1,
                            "service_tiers": [{"id": "priority", "name": "Fast"}],
                            "supported_reasoning_levels": [{"effort": "low"}],
                        },
                        {
                            "slug": "regular",
                            "visibility": "list",
                            "priority": 2,
                            "service_tiers": [],
                        },
                        {
                            "slug": "sol",
                            "visibility": "list",
                            "priority": 3,
                            "additional_speed_tiers": ["fast", "ultrafast"],
                        },
                    ]
                }
            ),
            "",
        )

    monkeypatch.setattr(catalog, "_run_probe", probe)
    capability = await catalog.CodexCapabilityProbe().discover("/fake/codex")
    monkeypatch.setattr(catalog.provider_capability_service(), "cached", lambda _: capability)
    preferences.save_provider_preference("codex", {"defaultModel": FAST, "defaultEffort": "low"})
    payload = capability.to_ui_payload(executable="/fake/codex", resolve_executable=False)
    choices = [item["id"] for item in payload["models"]]
    assert choices == [TERRA, FAST, "regular", "sol", "sol@fast", "sol@ultrafast"]
    assert payload["defaultModel"] == FAST
    assert preferences.app_default_selection("codex", None, None) == (FAST, "low")
    monkeypatch.setattr(server, "provider_capabilities_payload", lambda: {"providers": [payload]})
    phone = server._device_provider_catalog()[0]
    assert phone["models"] == choices and phone["efforts"][FAST] == ["low"]

    catalog._validate_capability_selection(capability, FAST, "low")
    for unsupported in ("regular@fast", TERRA + "@ultrafast"):
        with pytest.raises(catalog.ProviderCapabilityError):
            catalog._validate_capability_selection(capability, unsupported, None)
    command = chat._build_chat_command("codex", FAST, "show me the screen", effort="low")
    result = compile_rattish_source(
        "Rattish: 1\nWorkflow:\n  name: Review\nNode check:\n  type: agent\n  provider: codex\n"
        f"  model: {FAST}\n  effort: low\n  prompt: Review changes.\n",
        tmp_path / "workflow.rattish",
        data_dir=tmp_path,
    )
    step = result.ir["nodes"][0]["resolutions"]["provider"]
    settings = resolve_provider_settings(
        agent_subscription="codex",
        profile_name=None,
        operation_model=step["model"],
        operation_effort=step["effort"],
        data_dir=tmp_path,
    )
    workflow = CodexSubscription()._build_command("step", [], [], provider_settings=settings)
    for argv in (command, workflow):
        assert argv[argv.index("--model") + 1] == TERRA
        assert 'service_tier="fast"' in argv and 'model_reasoning_effort="low"' in argv
        assert FAST not in argv
    assert 'service_tier="fast"' in codex_steering._app_server_command(command)
    assert 'service_tier="ultrafast"' in chat._build_chat_command("codex", "sol@ultrafast", "hello")
    assert not any(
        arg.startswith("service_tier") for arg in chat._build_chat_command("codex", TERRA, "hello")
    )
    preferences.save_provider_preference("codex", {"deniedModels": [TERRA]})
    assert catalog.model_is_blocked("codex", FAST)
    assert FAST not in [item["id"] for item in capability.to_ui_payload()["models"]]
    assert preferences.app_default_selection("codex", None, None) == (None, None)


def test_claude_fast_respects_version_model_and_sandbox_settings() -> None:
    opus = "claude-opus-5-5"
    models = [opus, "claude-sonnet-5-5", "claude-opus-4-8", "claude-fable-5-2"]
    capability = catalog.ProviderCapability(
        id="claude_code",
        display_name="Claude Code",
        available=True,
        discovery_status="ready",
        version="2.1.280 (Claude Code)",
        models=[catalog.ModelCapability(id=m, display_name=m) for m in models],
    )
    assert [m.id for m in capability.model_choices() if m.speed] == [opus + "@fast"]
    capability.version = "2.1.321"
    assert [m.id for m in capability.model_choices() if m.speed] == [
        opus + "@fast",
        "claude-fable-5-2@fast",
    ]
    capability.version = "2.1.204"
    assert not any(m.speed for m in capability.model_choices())
    sandbox = {"sandbox": {"enabled": True}}
    command = ClaudeCodeSubscription()._build_command(
        "hi",
        [],
        [],
        provider_settings=ResolvedProviderSettings(
            subscription="claude_code",
            model=opus + "@fast",
            effort="high",
            extra_args=["--settings", json.dumps(sandbox)],
        ),
    )
    assert command.count("--settings") == 1
    assert json.loads(command[command.index("--settings") + 1]) == {**sandbox, "fastMode": True}
    assert command[command.index("--model") + 1] == opus
    assert command[command.index("--effort") + 1] == "high"
    settings: dict[str, Any] = {}
    argv = chat._build_chat_command("claude_code", opus + "@fast", "hi", claude_settings=settings)
    assert "--settings" not in argv and settings == {"fastMode": True}
    tool_free = chat._build_chat_command("claude_code", opus + "@fast", "hi", tool_free=True)
    assert json.loads(tool_free[tool_free.index("--settings") + 1]) == {"fastMode": True}


def test_cursor_native_fast_also_works_in_model_only_menus() -> None:
    capability = catalog.ProviderCapability(
        id="cursor",
        display_name="Cursor",
        available=True,
        discovery_status="ready",
        models=catalog._cursor_models_from_listing(
            "example-high-fast - Example High Fast\nexample-low - Example Low"
        ),
    )
    choice = next(m for m in capability.model_choices() if m.speed)
    assert choice.id == "example-high-fast"
    argv = cli_command("cursor", "hi", model=choice.id, executable="cursor-agent")
    assert argv[argv.index("--model") + 1] == choice.id
    assert catalog.model_block_applies("cursor", choice.id, ["example"], {})


def test_profile_override_never_inherits_a_different_models_speed(tmp_path: Path) -> None:
    profile = ProviderProfile(name="analysis", subscription="openai_api", model=FAST)
    save_provider_profiles({profile.name: profile}, tmp_path)
    saved = resolve_provider_settings(
        agent_subscription="openai_api",
        profile_name=profile.name,
        data_dir=tmp_path,
    )
    assert saved.model == TERRA and saved.provider_options == {"service_tier": "fast"}
    plain = resolve_provider_settings(
        agent_subscription="openai_api",
        profile_name=profile.name,
        operation_model=TERRA,
        data_dir=tmp_path,
    )
    assert plain.model == TERRA and not plain.provider_options
    custom = ResolvedProviderSettings(
        subscription="openai_api",
        model=FAST,
        api_base_url="https://example.org/v1",
    )
    assert custom.model == FAST and not custom.provider_options


def test_direct_api_speed_applies_only_on_official_hosts() -> None:
    for api, model, key, speed in [
        (OpenAiApiSubscription(), TERRA, "service_tier", "fast"),
        (OpenAiApiSubscription(), "gpt-6.2-sol", "service_tier", "ultrafast"),
        (AnthropicApiSubscription(), "claude-opus-5-5", "speed", "fast"),
        (AnthropicApiSubscription(), "claude-opus-5", "speed", "fast"),
    ]:
        settings = ResolvedProviderSettings(
            subscription=api.subscription_name, model=f"{model}@{speed}"
        )  # type: ignore[arg-type]
        request = api._request("hi", "fake", settings, None)
        body = json.loads(request.body or b"")
        assert body["model"] == settings.model == model
        assert body[key] == speed
        if model == "claude-opus-5":
            assert request.headers["anthropic-beta"] == "fast-mode-2026-02-01"
        else:
            assert "anthropic-beta" not in request.headers
    with pytest.raises(ValueError, match="unavailable"):
        ResolvedProviderSettings(subscription="openai_api", model=TERRA + "@ultrafast")
    local = ResolvedProviderSettings(
        subscription="openai_api", local=True, model=FAST, api_base_url="http://localhost:11434/v1"
    )
    assert local.model == FAST and not local.provider_options


def test_speeds_do_not_push_existing_models_off_the_phone(monkeypatch: pytest.MonkeyPatch) -> None:
    items = [
        catalog.ModelCapability(id=f"model-{index}", display_name="Example", speeds=["fast"])
        for index in range(99)
    ]
    capability = catalog.ProviderCapability(
        id="codex", display_name="Codex", available=True, discovery_status="ready", models=items
    )
    payload = capability.to_ui_payload(executable="/fake/codex", resolve_executable=False)
    monkeypatch.setattr(server, "provider_capabilities_payload", lambda: {"providers": [payload]})
    phone = server._device_provider_catalog()[0]
    assert phone["models"] == [*[item.id for item in items], "model-0@fast"]
    assert set(phone["efforts"]) == set(phone["models"])


def test_cursor_fast_workflow_override_keeps_matching_effort(tmp_path: Path) -> None:
    capability = catalog.ProviderCapability(
        id="cursor",
        display_name="Cursor",
        available=True,
        discovery_status="ready",
        models=catalog._cursor_models_from_listing(
            "cursor-grok-4.5-low - Cursor Grok 4.5 Low\n"
            "cursor-grok-4.5-low-fast - Cursor Grok 4.5 Low Fast"
        ),
    )
    models = capability.to_ui_payload(executable="/fake/cursor-agent", resolve_executable=False)[
        "models"
    ]
    fast = next(m["id"] for m in models if m.get("speed") == "fast")
    assert fast == "cursor-grok-4.5-low-fast"
    path = tmp_path / "workflow.rattish"
    source = (
        "Rattish: 1\nWorkflow:\n  name: Review\nNode check:\n  type: agent\n  provider: cursor\n"
        "  model: cursor-grok-4.5\n  effort: low\n  prompt: Review changes.\n"
    )
    variant = override_source(source, [model_override("check", "cursor", fast)], path.name)
    result = compile_rattish_source(variant, path, data_dir=tmp_path)
    step = result.ir["nodes"][0]["resolutions"]["provider"]
    assert step["effort"] == "low"
    settings = resolve_provider_settings(
        agent_subscription="cursor",
        profile_name=None,
        operation_model=step["model"],
        operation_effort=step["effort"],
        data_dir=tmp_path,
    )
    command = CliSubscription("cursor")._build_command("hi", [], [], provider_settings=settings)
    assert command[command.index("--model") + 1] == fast
    for effort in ("low", "low-fast", "fast"):
        catalog._validate_capability_selection(capability, fast, effort)
        argv = cli_command("cursor", "hi", model=fast, effort=effort, executable="cursor-agent")
        assert argv[argv.index("--model") + 1] == fast
    for conflict in ("high", "medium-fast"):
        with pytest.raises(ValueError, match="conflicts"):
            cli_command("cursor", "hi", model=fast, effort=conflict, executable="cursor-agent")


def test_research_api_defaults_match_the_requests_without_saved_models(tmp_path: Path) -> None:
    save_provider_profiles(
        {
            "openai": ProviderProfile(name="openai", subscription="openai_api"),
            "claude": ProviderProfile(name="claude", subscription="anthropic_api"),
        },
        tmp_path,
    )
    profiles = {row["id"]: row for row in brain_privacy.research_profiles(tmp_path)}
    for api in (OpenAiApiSubscription(), AnthropicApiSubscription()):
        profile = profiles[api.subscription_name]
        settings = resolve_provider_settings(
            agent_subscription=profile["id"],
            profile_name=profile["name"],
            data_dir=tmp_path,
        )
        body = json.loads(api._request("hi", "fake", settings, None).body or b"")
        assert profile["model"] is None
        assert profile["defaultModel"] == body["model"]
        assert "service_tier" not in body and "speed" not in body
