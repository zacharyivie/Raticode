"""Speed choices travel with the model through profiles, threads and the phone.

Only Raticode's pickers and saved selections use the @speed suffix. CLI adapters
translate it at the command boundary. Effort remains a separate choice.
"""

from __future__ import annotations

import json
import re
from typing import Any


def split_speed(model: str) -> tuple[str, str]:
    base, _, speed = model.rpartition("@")
    if base and speed in ("fast", "ultrafast"):
        return base, speed
    return model, ""


def codex_speeds(entry: dict[str, Any]) -> list[str]:
    """Read the current catalog or the older additional_speed_tiers list."""
    tiers = entry.get("service_tiers")
    if not isinstance(tiers, list):
        tiers = entry.get("additional_speed_tiers")
    if not isinstance(tiers, list):
        return []
    ids = [t.get("id") if isinstance(t, dict) else t for t in tiers]
    speeds = []
    if "priority" in ids or "fast" in ids:
        speeds.append("fast")
    if "ultrafast" in ids:
        speeds.append("ultrafast")
    return speeds


# Claude Code's --print --settings support and the first CLI for each model.
_CLAUDE_FAST = {
    "claude-opus-5": (2, 1, 219),
    "claude-opus-5-5": (2, 1, 280),
    "claude-fable-5-2": (2, 1, 321),
}


def claude_fast_available(model: str, version: str | None) -> bool:
    minimum = _CLAUDE_FAST.get(model.removesuffix("[1m]"))
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", version or "")
    return bool(minimum and match and tuple(map(int, match.groups())) >= minimum)


def codex_model_args(model: str) -> list[str]:
    base, speed = split_speed(model)
    args = ["--model", base]
    if speed:
        args += ["-c", f'service_tier="{speed}"']
    return args


def claude_model_args(
    model: str, args: list[str], settings: dict[str, Any] | None = None
) -> list[str]:
    """Merge fastMode with any inline sandbox settings. Never replace a file."""
    base, speed = split_speed(model)
    if not speed:
        return ["--model", model, *args]
    if speed != "fast" or base.removesuffix("[1m]") not in _CLAUDE_FAST:
        raise ValueError(f"Claude Code does not support this speed for {base}")
    result = ["--model", base, *args]
    if settings is not None:
        settings["fastMode"] = True
        return result
    for index, flag in enumerate(result):
        if flag != "--settings" and not flag.startswith("--settings="):
            continue
        position = index + 1 if flag == "--settings" else index
        try:
            settings = json.loads(result[position].removeprefix("--settings="))
            if not isinstance(settings, dict):
                raise ValueError
        except (IndexError, ValueError) as exc:
            raise ValueError("Fast mode needs inline Claude Code settings") from exc
        settings["fastMode"] = True
        prefix = "" if flag == "--settings" else "--settings="
        result[position] = prefix + json.dumps(settings, separators=(",", ":"))
        return result
    return [*result, "--settings", '{"fastMode":true}']


# Official API models only. Local servers and third-party proxies own their IDs.
_OPENAI_FAST = {
    "gpt-6.3-astra",
    "gpt-6.2-astra",
    "gpt-6.2-sol",
    "gpt-6-astra",
    "gpt-6.1-sol",
    "gpt-6.1-terra",
    "gpt-6-sol",
    "gpt-6-luna",
    "gpt-5.6-sol",
    "gpt-5.6-terra",
    "gpt-5.6-luna",
    "gpt-5.5",
    "gpt-5.4",
    "gpt-5.4-mini",
    "gpt-5.2",
    "gpt-5.1",
    "gpt-4.1",
    "gpt-4.1-mini",
    "gpt-4o",
    "gpt-4o-mini",
}
_OPENAI_ULTRAFAST = {"gpt-6.2-astra", "gpt-6.2-sol", "gpt-6-astra", "gpt-6.1-sol"}


def api_speed_models(provider: str) -> dict[str, list[str]]:
    """Supported model IDs by speed, shared by profile pickers and request validation."""
    if provider == "openai_api":
        return {"fast": sorted(_OPENAI_FAST), "ultrafast": sorted(_OPENAI_ULTRAFAST)}
    if provider == "anthropic_api":
        return {"fast": [*_CLAUDE_FAST, "claude-mythos-5-2"]}
    return {}
