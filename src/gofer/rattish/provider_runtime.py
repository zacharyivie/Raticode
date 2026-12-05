"""Provider runtime adapters shared by Rattish preflight and execution."""

from __future__ import annotations

from collections.abc import Mapping

from gofer.core.provider_profiles import ProfileSubscription
from gofer.subscriptions.base import Subscription
from gofer.subscriptions.registry import provider_subscriptions


def runtime_subscription_id(provider_id: str) -> ProfileSubscription:
    """Map portable kebab-case provider IDs to existing runtime subscription IDs."""
    subscriptions: dict[str, ProfileSubscription] = {
        "anthropic-api": "anthropic_api",
        "claude-code": "claude_code",
        "codex": "codex",
        "cursor": "cursor",
        "copilot": "copilot",
        "opencode": "opencode",
        "antigravity": "antigravity",
        "grok": "grok",
        "openai-api": "openai_api",
    }
    try:
        return subscriptions[provider_id]
    except KeyError as exc:
        raise ValueError(f"Provider {provider_id!r} has no installed runtime mapping.") from exc


def default_provider_subscriptions() -> Mapping[str, Subscription]:
    """Build a new runtime for each provider this Raticode installation supports."""
    return provider_subscriptions()
