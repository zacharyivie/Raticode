from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from gofer.core.http import HttpRequest, HttpResponse
from gofer.core.provider_profiles import (
    MASKED_SECRET_VALUE,
    ProviderProfile,
    ResolvedProviderSettings,
    is_sensitive_env_name,
    load_provider_profiles,
    provider_profile_from_ui_payload,
    resolve_provider_settings,
    resolved_provider_env,
    save_provider_profiles,
    validate_provider_settings,
)
from gofer.core.usage_ledger import profile_usage_identity
from gofer.subscriptions.claude_code import ClaudeCodeSubscription
from gofer.subscriptions.codex import CodexSubscription
from gofer.subscriptions.direct_api import AnthropicApiSubscription, OpenAiApiSubscription
from gofer.ui.api import (
    ProviderProfileError,
    delete_provider_profile_payload,
    provider_profiles_payload,
    upsert_provider_profile_payload,
)


@pytest.mark.parametrize("timeout", [0, -1, float("nan"), float("inf"), -float("inf")])
@pytest.mark.parametrize("resolved", [False, True])
def test_provider_timeouts_must_be_finite_and_positive(timeout, resolved) -> None:
    with pytest.raises(ValueError, match="timeout"):
        if resolved:
            ResolvedProviderSettings(subscription="codex", timeout=timeout)
        else:
            ProviderProfile(name="limited", subscription="codex", timeout=timeout)


@pytest.mark.parametrize("timeout", [None, 0.1, 45])
def test_provider_timeouts_allow_defaults_and_positive_values(timeout) -> None:
    assert ProviderProfile(name="limited", subscription="codex", timeout=timeout).timeout == timeout
    assert ResolvedProviderSettings(subscription="codex", timeout=timeout).timeout == timeout


def test_provider_profile_serialization_round_trips(tmp_path: Path) -> None:
    save_provider_profiles(
        {
            "fast": ProviderProfile.model_validate(
                {
                    "name": "fast",
                    "subscription": "codex",
                    "model": "gpt-5-mini",
                    "timeout": 45,
                    "reasoning": "low",
                    "approval_mode": "never",
                    "sandbox_mode": "read-only",
                    "extra_args": ["--flag"],
                    "env": {"A": "B"},
                }
            )
        },
        tmp_path,
    )

    loaded = load_provider_profiles(tmp_path)

    assert loaded["fast"].model == "gpt-5-mini"
    assert loaded["fast"].effort == "low"
    assert loaded["fast"].timeout == 45
    assert loaded["fast"].extra_args == ["--flag"]


@pytest.mark.skipif(os.name == "nt", reason="POSIX file permission semantics")
def test_provider_profile_store_keeps_legacy_credentials_private(tmp_path: Path) -> None:
    path = tmp_path / "provider-profiles.json"
    path.write_text('{"profiles": {}}')
    path.chmod(0o644)
    save_provider_profiles(
        {"legacy": ProviderProfile(name="legacy", subscription="codex", env={"TOKEN": "private"})},
        tmp_path,
    )
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert load_provider_profiles(tmp_path)["legacy"].env["TOKEN"] == "private"


@pytest.mark.parametrize("link_type", ["symlink", "hardlink"])
def test_provider_profile_save_does_not_follow_destination_links(
    tmp_path: Path, link_type: str
) -> None:
    outside = tmp_path / "outside.json"
    outside.write_text("keep this file")
    destination = tmp_path / "provider-profiles.json"
    if link_type == "symlink":
        destination.symlink_to(outside)
    else:
        destination.hardlink_to(outside)
    save_provider_profiles({"fast": ProviderProfile(name="fast", subscription="codex")}, tmp_path)
    assert outside.read_text() == "keep this file"
    assert not (tmp_path / "provider-profiles.json").is_symlink()
    assert "fast" in load_provider_profiles(tmp_path)


def test_provider_profile_save_supports_relocated_data_directory(tmp_path: Path) -> None:
    root = tmp_path / "data"
    root.mkdir()
    link = tmp_path / "relocated"
    link.symlink_to(root, target_is_directory=True)
    save_provider_profiles({"fast": ProviderProfile(name="fast", subscription="codex")}, link)
    assert "fast" in load_provider_profiles(link)
    assert (root / "provider-profiles.json").is_file()


def test_failed_provider_profile_save_preserves_previous_store(tmp_path: Path, monkeypatch) -> None:
    save_provider_profiles({"old": ProviderProfile(name="old", subscription="codex")}, tmp_path)

    def fail_sync(descriptor: int) -> None:
        raise OSError("disk failure")

    monkeypatch.setattr("gofer.utils.atomic_output.os.fsync", fail_sync)
    with pytest.raises(OSError, match="disk failure"):
        save_provider_profiles({"new": ProviderProfile(name="new", subscription="codex")}, tmp_path)
    assert set(load_provider_profiles(tmp_path)) == {"old"}
    assert list(tmp_path.glob("*.tmp")) == []


def test_direct_provider_profile_serialization_round_trips(tmp_path: Path) -> None:
    save_provider_profiles(
        {
            "api": ProviderProfile(
                name="api",
                subscription="openai_api",
                model="gpt-5-mini",
                api_base_url="https://example.test/v1",
                api_key_secret="OPENAI_TEST",
                organization="org-1",
                provider_options={"api": "chat", "temperature": "0"},
            )
        },
        tmp_path,
    )

    loaded = load_provider_profiles(tmp_path)["api"]

    assert loaded.subscription == "openai_api"
    assert loaded.api_base_url == "https://example.test/v1"
    assert loaded.api_key_secret == "OPENAI_TEST"
    assert loaded.provider_options == {"api": "chat", "temperature": "0"}


def test_provider_profile_secret_refs_resolve_to_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GOFER_SECRET_CODEX_TOKEN", "secret-token")
    settings = ResolvedProviderSettings(
        profile_name="secure",
        subscription="codex",
        env={"PLAIN": "1"},
        secret_refs={"CODEX_API_KEY": "CODEX_TOKEN"},
    )

    assert resolved_provider_env(settings) == {
        "PLAIN": "1",
        "CODEX_API_KEY": "secret-token",
    }


@pytest.mark.parametrize("name", ["PRIVATE_KEY", "AWS_ACCESS_KEY_ID", "service-key"])
def test_provider_profile_classifies_service_key_env_names_as_sensitive(
    name: str,
) -> None:
    assert is_sensitive_env_name(name)


def test_ui_provider_profile_payload_masks_sensitive_env(tmp_path: Path) -> None:
    save_provider_profiles(
        {
            "legacy": ProviderProfile(
                name="legacy",
                subscription="codex",
                env={
                    "AWS_ACCESS_KEY_ID": "aws-access",
                    "CODEX_API_KEY": "secret-token",
                    "GOFER_TRACE": "1",
                    "PRIVATE_KEY": "private-key",
                },
            )
        },
        tmp_path,
    )

    payload = provider_profiles_payload(tmp_path)

    profile = payload["profiles"][0]
    assert profile["env"] == {
        "AWS_ACCESS_KEY_ID": MASKED_SECRET_VALUE,
        "CODEX_API_KEY": MASKED_SECRET_VALUE,
        "GOFER_TRACE": "1",
        "PRIVATE_KEY": MASKED_SECRET_VALUE,
    }
    assert profile["masked_env"] == ["AWS_ACCESS_KEY_ID", "CODEX_API_KEY", "PRIVATE_KEY"]
    assert "aws-access" not in str(payload)
    assert "private-key" not in str(payload)
    assert "secret-token" not in str(payload)


def test_ui_provider_profile_masked_round_trip_preserves_legacy_env(
    tmp_path: Path,
) -> None:
    save_provider_profiles(
        {
            "legacy": ProviderProfile(
                name="legacy",
                subscription="codex",
                env={"CODEX_API_KEY": "secret-token", "GOFER_TRACE": "1"},
            )
        },
        tmp_path,
    )

    result = upsert_provider_profile_payload(
        {
            "name": "legacy",
            "subscription": "codex",
            "env": {"CODEX_API_KEY": MASKED_SECRET_VALUE, "GOFER_TRACE": "0"},
        },
        tmp_path,
    )
    stored = load_provider_profiles(tmp_path)["legacy"]

    assert result["profile"]["env"]["CODEX_API_KEY"] == MASKED_SECRET_VALUE
    assert stored.env == {"CODEX_API_KEY": "secret-token", "GOFER_TRACE": "0"}


def test_ui_provider_profile_secret_ref_replaces_legacy_plaintext_env(
    tmp_path: Path,
) -> None:
    save_provider_profiles(
        {
            "legacy": ProviderProfile(
                name="legacy",
                subscription="codex",
                env={"CODEX_API_KEY": "secret-token"},
            )
        },
        tmp_path,
    )

    upsert_provider_profile_payload(
        {
            "name": "legacy",
            "subscription": "codex",
            "env": {"CODEX_API_KEY": MASKED_SECRET_VALUE},
            "secret_refs": {"CODEX_API_KEY": "CODEX_TOKEN"},
        },
        tmp_path,
    )
    stored = load_provider_profiles(tmp_path)["legacy"]

    assert stored.env == {}
    assert stored.secret_refs == {"CODEX_API_KEY": "CODEX_TOKEN"}


def test_ui_provider_profile_rejects_sensitive_plaintext_env(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="must use secret_refs"):
        provider_profile_from_ui_payload(
            {
                "name": "bad",
                "subscription": "codex",
                "env": {"AWS_ACCESS_KEY_ID": "plaintext"},
            }
        )


def test_ui_provider_profile_accepts_explicit_unsafe_env(tmp_path: Path) -> None:
    profile = provider_profile_from_ui_payload(
        {
            "name": "unsafe",
            "subscription": "codex",
            "unsafe_env": {"API_TOKEN": "plaintext"},
        }
    )

    assert profile.env == {"API_TOKEN": "plaintext"}


def test_direct_provider_api_key_secret_resolves_to_runtime_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GOFER_SECRET_OPENAI_TEST", "api-key")
    settings = ResolvedProviderSettings(
        profile_name="api",
        subscription="openai_api",
        api_key_secret="OPENAI_TEST",
    )

    assert resolved_provider_env(settings)["GOFER_DIRECT_API_KEY"] == "api-key"


def test_codex_profile_command_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = ResolvedProviderSettings(
        profile_name="quality",
        subscription="codex",
        model="gpt-5",
        sandbox_mode="read-only",
        extra_args=["--config", "x=y"],
    )

    cmd = CodexSubscription()._build_command(
        "prompt",
        [],
        [],
        [],
        settings,
    )

    assert ["--model", "gpt-5"] == cmd[cmd.index("--model") : cmd.index("--model") + 2]
    assert ["--sandbox", "read-only"] == cmd[cmd.index("--sandbox") : cmd.index("--sandbox") + 2]
    assert "--config" in cmd


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [("approval_mode", "on-request", "do not support approval_mode")],
)
def test_codex_profile_rejects_unsupported_settings_before_launch(
    field: str,
    value: str,
    message: str,
) -> None:
    settings = ResolvedProviderSettings(
        profile_name="quality",
        subscription="codex",
        **{field: value},
    )

    with pytest.raises(ValueError, match=message):
        validate_provider_settings(settings)
    with pytest.raises(ValueError, match=message):
        CodexSubscription()._build_command("prompt", [], [], [], settings)


def test_codex_profile_passes_effort_to_codex(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = ResolvedProviderSettings(
        profile_name="quality",
        subscription="codex",
        model="gpt-5",
        effort="high",
    )

    validate_provider_settings(settings)
    command = CodexSubscription()._build_command("prompt", [], [], [], settings)

    assert ["-c", 'model_reasoning_effort="high"'] == command[
        command.index("-c") : command.index("-c") + 2
    ]


def test_claude_profile_command_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = ResolvedProviderSettings(
        profile_name="review",
        subscription="claude_code",
        model="opus",
        approval_mode="manual",
        tools=["Read"],
        mcp_servers=["docs"],
    )

    cmd = ClaudeCodeSubscription()._build_command(
        "prompt",
        ["Bash"],
        [],
        [],
        settings,
    )

    assert ["--model", "opus"] == cmd[cmd.index("--model") : cmd.index("--model") + 2]
    assert ["--permission-mode", "manual"] == cmd[
        cmd.index("--permission-mode") : cmd.index("--permission-mode") + 2
    ]
    # The profile's MCP server is allowed by name; Claude Code has no --mcp-server.
    assert cmd.count("--allowedTools") == 3
    assert "mcp__docs" in cmd and "--mcp-server" not in cmd


def test_ui_provider_profile_api_round_trip(tmp_path: Path) -> None:
    created = upsert_provider_profile_payload(
        {"name": "fast", "subscription": "codex", "model": "gpt-5-mini"},
        tmp_path,
    )
    listed = provider_profiles_payload(tmp_path)
    deleted = delete_provider_profile_payload("fast", tmp_path)

    assert created["profile"]["name"] == "fast"
    assert listed["profiles"][0]["model"] == "gpt-5-mini"
    assert deleted == {"profile": "fast", "deleted": True}


def test_ui_provider_profile_api_rejects_invalid_payloads(tmp_path: Path) -> None:
    cases = [
        ({}, "Field required"),
        ({"name": "bad name", "subscription": "codex"}, "Profile name must match"),
        ({"name": "bad-sub", "subscription": "missing"}, "Input should be"),
        ({"name": "bad-env", "subscription": "codex", "env": []}, "env must be an object"),
        (
            {"name": "bad-list", "subscription": "codex", "extra_args": "--verbose"},
            "valid list",
        ),
        (
            {"name": "bad-setting", "subscription": "openai_api", "tools": ["Read"]},
            "Direct API provider profiles do not support tools",
        ),
    ]

    for payload, snippet in cases:
        with pytest.raises(ProviderProfileError, match=snippet):
            upsert_provider_profile_payload(payload, tmp_path)

    catalog = provider_profiles_payload(tmp_path)
    assert catalog["profiles"] == []
    assert "gpt-6.1-terra" in catalog["speedModels"]["openai_api"]["fast"]
    assert "gpt-6.1-terra" not in catalog["speedModels"]["openai_api"]["ultrafast"]


def test_ui_provider_profile_api_upsert_replaces_existing_profile(tmp_path: Path) -> None:
    upsert_provider_profile_payload(
        {
            "name": "fast",
            "subscription": "claude_code",
            "model": "old",
            "tools": ["Read", "Write"],
            "env": {"TRACE": "1"},
            "secret_refs": {"ANTHROPIC_API_KEY": "ANTHROPIC_TOKEN"},
        },
        tmp_path,
    )

    result = upsert_provider_profile_payload(
        {
            "name": "fast",
            "subscription": "claude_code",
            "model": "new",
            "tools": ["Read"],
            "secret_refs": {},
        },
        tmp_path,
    )

    stored = load_provider_profiles(tmp_path)["fast"]

    assert result["profile"]["model"] == "new"
    assert stored.model == "new"
    assert stored.tools == ["Read"]
    assert stored.env == {}
    assert stored.secret_refs == {}


def test_ui_provider_profile_api_persists_secret_ref_names_without_plaintext(
    tmp_path: Path,
) -> None:
    upsert_provider_profile_payload(
        {
            "name": "secure",
            "subscription": "codex",
            "env": {"CODEX_API_KEY": MASKED_SECRET_VALUE, "TRACE": "1"},
            "secret_refs": {"CODEX_API_KEY": "CODEX_TOKEN_SECRET"},
        },
        tmp_path,
    )

    payload = provider_profiles_payload(tmp_path)["profiles"][0]
    stored_text = (tmp_path / "provider-profiles.json").read_text(encoding="utf-8")

    assert payload["env"] == {"TRACE": "1"}
    assert payload["secret_refs"] == {"CODEX_API_KEY": "CODEX_TOKEN_SECRET"}
    assert "plaintext-token" not in stored_text
    assert MASKED_SECRET_VALUE not in stored_text
    assert "CODEX_TOKEN_SECRET" in stored_text


def test_ui_provider_profile_api_delete_rejects_invalid_and_missing_names(
    tmp_path: Path,
) -> None:
    with pytest.raises(ProviderProfileError, match="Profile name must match"):
        delete_provider_profile_payload("bad name", tmp_path)

    with pytest.raises(ProviderProfileError, match="not found"):
        delete_provider_profile_payload("missing", tmp_path)


class FakeHttpClient:
    def __init__(self, response: HttpResponse) -> None:
        self.response = response
        self.requests: list[HttpRequest] = []

    async def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        return self.response


@pytest.mark.anyio
async def test_openai_direct_provider_uses_fake_client_and_exact_usage() -> None:
    client = FakeHttpClient(
        HttpResponse(
            status=200,
            headers={},
            body=b'{"output_text":"done","model":"gpt-5-mini","usage":{"input_tokens":7,"output_tokens":3}}',
        )
    )
    settings = ResolvedProviderSettings(
        profile_name="api",
        subscription="openai_api",
        model="gpt-5-mini",
        api_base_url="https://example.test/v1",
    )

    result = await OpenAiApiSubscription(client).execute(
        prompt="hello",
        working_dir=Path.cwd(),
        tools=[],
        mcp_servers=[],
        env={"GOFER_DIRECT_API_KEY": "key"},
        provider_settings=settings,
    )

    assert result.success is True
    assert result.output == "done"
    assert result.usage_metadata["input_tokens"] == 7
    assert result.usage_metadata["output_tokens"] == 3
    assert result.usage_metadata["total_tokens"] == 10
    assert client.requests[0].url == "https://example.test/v1/responses"


@pytest.mark.anyio
async def test_anthropic_direct_provider_normalizes_rate_limit_error() -> None:
    client = FakeHttpClient(
        HttpResponse(
            status=429,
            headers={},
            body=b'{"error":{"type":"rate_limit_error","message":"slow down"}}',
        )
    )
    settings = ResolvedProviderSettings(
        profile_name="api",
        subscription="anthropic_api",
        model="claude-test",
    )

    result = await AnthropicApiSubscription(client).execute(
        prompt="hello",
        working_dir=Path.cwd(),
        tools=[],
        mcp_servers=[],
        env={"GOFER_DIRECT_API_KEY": "key"},
        provider_settings=settings,
    )

    assert result.success is False
    assert "rate limit" in result.output.lower()


@pytest.mark.parametrize("provider", ["grok"])
def test_acp_provider_profile_round_trip_preserves_custom_model(provider, tmp_path):
    profile = ProviderProfile.model_validate(
        {"name": "custom", "subscription": provider, "model": "vendor/custom-model", "timeout": 45}
    )
    save_provider_profiles({"custom": profile}, tmp_path)
    restored = load_provider_profiles(tmp_path)["custom"]
    assert restored.subscription == provider
    assert restored.model == "vendor/custom-model"
    assert restored.timeout == 45
    validate_provider_settings(
        ResolvedProviderSettings(subscription=provider, model=restored.model, timeout=45)
    )


@pytest.mark.parametrize("provider", ["grok"])
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("effort", "high"),
        ("extra_args", ["--unrestricted"]),
        ("tools", ["shell"]),
        ("mcp_servers", ["ambient"]),
        ("provider_options", {"unsafe": True}),
        ("approval_mode", "auto"),
        ("sandbox_mode", "danger-full-access"),
    ],
)
def test_acp_profiles_reject_unsupported_options(provider, field, value):
    settings = ResolvedProviderSettings.model_validate({"subscription": provider, field: value})
    if provider == "grok" and field == "effort":
        validate_provider_settings(settings)
    else:
        with pytest.raises(ValueError, match=field):
            validate_provider_settings(settings)


# The stored form of these profiles, as dev c2db2c1f wrote it. ProviderProfile and
# ResolvedProviderSettings share a base class, and Pydantic lists inherited fields
# first, so this pins "name" first and every other key in its old place.
STORED_PROFILES_C2DB2C1F = """{
  "profiles": {
    "local": {
      "name": "local",
      "subscription": "openai_api",
      "model": "llama3.2",
      "extra_args": [],
      "tools": [],
      "mcp_servers": [],
      "env": {},
      "secret_refs": {},
      "api_base_url": "http://127.0.0.1:11434/v1",
      "provider_options": {},
      "local": true
    },
    "plain": {
      "name": "plain",
      "subscription": "claude_code",
      "model": "opus",
      "timeout": 90.0,
      "effort": "high",
      "approval_mode": "acceptEdits",
      "extra_args": [
        "--verbose"
      ],
      "tools": [
        "Read",
        "Edit"
      ],
      "mcp_servers": [
        "docs"
      ],
      "env": {
        "LOG_LEVEL": "debug"
      },
      "secret_refs": {
        "GITHUB_TOKEN": "GH_TOKEN"
      },
      "provider_options": {
        "max_turns": 4
      }
    },
    "work": {
      "name": "work",
      "subscription": "codex",
      "sandbox_mode": "workspace-write",
      "extra_args": [],
      "tools": [],
      "mcp_servers": [],
      "env": {},
      "secret_refs": {},
      "provider_options": {},
      "account_id": "0123456789abcdef"
    }
  }
}
"""


def _plain_local_and_account_profiles() -> dict[str, ProviderProfile]:
    return {
        "plain": ProviderProfile(
            name="plain",
            subscription="claude_code",
            model="opus",
            timeout=90.0,
            effort="high",
            approval_mode="acceptEdits",
            extra_args=["--verbose"],
            tools=["Read", "Edit"],
            mcp_servers=["docs"],
            env={"LOG_LEVEL": "debug"},
            secret_refs={"GITHUB_TOKEN": "GH_TOKEN"},
            provider_options={"max_turns": 4},
        ),
        "local": ProviderProfile(
            name="local",
            subscription="openai_api",
            model="llama3.2",
            local=True,
            api_base_url="http://127.0.0.1:11434/v1",
        ),
        "work": ProviderProfile(
            name="work",
            subscription="codex",
            sandbox_mode="workspace-write",
            account_id="0123456789abcdef",
        ),
    }


def test_saved_provider_profiles_keep_their_stored_bytes(tmp_path: Path) -> None:
    profiles = _plain_local_and_account_profiles()
    save_provider_profiles(profiles, tmp_path)

    stored = (tmp_path / "provider-profiles.json").read_bytes()
    assert stored == STORED_PROFILES_C2DB2C1F.encode("utf-8")
    assert load_provider_profiles(tmp_path) == profiles
    # The UI payload lists the name first too.
    assert next(iter(provider_profiles_payload(tmp_path)["profiles"][0])) == "name"


def test_resolved_settings_apply_overrides_to_the_profile(tmp_path: Path) -> None:
    save_provider_profiles(_plain_local_and_account_profiles(), tmp_path)

    plain = resolve_provider_settings(
        agent_subscription="claude_code",
        profile_name="plain",
        agent_effort="low",
        operation_timeout=5.0,
        data_dir=tmp_path,
    )
    assert plain.model_dump() == {
        "profile_name": "plain",
        "subscription": "claude_code",
        "model": "opus",
        "timeout": 5.0,
        "effort": "low",
        "approval_mode": "acceptEdits",
        "sandbox_mode": None,
        "extra_args": ["--verbose"],
        "tools": ["Read", "Edit"],
        "mcp_servers": ["docs"],
        "env": {"LOG_LEVEL": "debug"},
        "secret_refs": {"GITHUB_TOKEN": "GH_TOKEN"},
        "api_base_url": None,
        "api_key_env": None,
        "api_key_secret": None,
        "organization": None,
        "provider_options": {"max_turns": 4},
        "local": False,
        "account_id": None,
    }

    local = resolve_provider_settings(
        agent_subscription="openai_api", profile_name="local", data_dir=tmp_path
    )
    assert (local.local, local.api_base_url, local.api_key_env) == (
        True,
        "http://127.0.0.1:11434/v1",
        None,
    )

    work = resolve_provider_settings(
        agent_subscription="codex",
        profile_name=None,
        operation_profile="work",
        operation_model="gpt-5",
        data_dir=tmp_path,
    )
    assert (work.profile_name, work.model, work.account_id) == ("work", "gpt-5", "0123456789abcdef")
    assert work.env["CODEX_HOME"] == str(tmp_path / "codex-accounts" / "0123456789abcdef")

    bare = resolve_provider_settings(
        agent_subscription="anthropic_api", profile_name=None, agent_model="m", data_dir=tmp_path
    )
    assert bare.model_dump(exclude_defaults=True) == {
        "subscription": "anthropic_api",
        "model": "m",
        "api_base_url": "https://api.anthropic.com/v1",
        "api_key_env": "ANTHROPIC_API_KEY",
    }


def test_profile_usage_identity_keeps_the_fingerprint_dev_recorded(tmp_path: Path) -> None:
    """Usage history, allowances and rate-limit windows are keyed by this identity, so a
    profile without an account must hash to what dev c2db2c1f gave it."""
    profile = ProviderProfile(name="plain", subscription="claude_code", model="opus")
    save_provider_profiles({"plain": profile}, tmp_path)

    assert profile_usage_identity("plain", tmp_path) == "profile:plain:dc4af07c9a0c8f8c"
