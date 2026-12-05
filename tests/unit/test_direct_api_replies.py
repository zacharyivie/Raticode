"""Direct API replies in the shapes OpenAI and Anthropic really send.

Each test drives a provider's execute() through a fake HTTP client, so the reply goes
through status handling, JSON decoding, error wording and answer extraction together.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from gofer.core.agent import AgentResult
from gofer.core.http import HttpRequest, HttpResponse
from gofer.core.provider_profiles import ResolvedProviderSettings
from gofer.subscriptions.direct_api import (
    AnthropicApiSubscription,
    DirectApiSubscription,
    OpenAiApiSubscription,
)


class FakeHttpClient:
    def __init__(self, status: int, body: bytes) -> None:
        self.response = HttpResponse(status=status, headers={}, body=body)
        self.requests: list[HttpRequest] = []

    async def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        return self.response


async def _run(
    provider: type[DirectApiSubscription],
    status: int,
    body: dict[str, Any] | list[Any] | bytes,
    *,
    provider_options: dict[str, Any] | None = None,
) -> tuple[AgentResult, FakeHttpClient]:
    raw = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
    client = FakeHttpClient(status, raw)
    settings = ResolvedProviderSettings(
        profile_name="api",
        subscription=provider.subscription_name,
        provider_options=provider_options or {},
    )
    result = await provider(client).execute(
        prompt="What is the capital of France?",
        working_dir=Path.cwd(),
        tools=[],
        mcp_servers=[],
        env={"GOFER_DIRECT_API_KEY": "test-key"},
        provider_settings=settings,
    )
    return result, client


# --- OpenAI -------------------------------------------------------------------------


async def test_openai_responses_body_reads_the_message_after_a_reasoning_item() -> None:
    # The REST /responses reply has no top-level output_text; that field exists only
    # in OpenAI's SDKs. The answer sits in a message item's output_text part.
    body = {
        "id": "resp_0a1b2c",
        "object": "response",
        "created_at": 1764720000,
        "status": "completed",
        "model": "gpt-5-mini-2025-08-07",
        "output": [
            {"id": "rs_0a1b2c", "type": "reasoning", "summary": []},
            {
                "id": "msg_0a1b2c",
                "type": "message",
                "status": "completed",
                "role": "assistant",
                "content": [
                    {
                        "type": "output_text",
                        "annotations": [],
                        "logprobs": [],
                        "text": "Paris.",
                    }
                ],
            },
        ],
        "usage": {
            "input_tokens": 14,
            "input_tokens_details": {"cached_tokens": 0},
            "output_tokens": 72,
            "output_tokens_details": {"reasoning_tokens": 64},
            "total_tokens": 86,
        },
    }
    assert "output_text" not in body

    result, client = await _run(OpenAiApiSubscription, 200, body)

    assert client.requests[0].url == "https://api.openai.com/v1/responses"
    assert result.success is True
    assert result.output == "Paris."
    assert result.message == "Paris."
    assert result.usage_metadata["model"] == "gpt-5-mini-2025-08-07"
    assert result.usage_metadata["input_tokens"] == 14
    assert result.usage_metadata["output_tokens"] == 72
    assert result.usage_metadata["total_tokens"] == 86


async def test_openai_responses_body_joins_message_parts_and_skips_non_items() -> None:
    body = {
        "object": "response",
        "status": "completed",
        "output": [
            "not an item",
            {"type": "reasoning", "summary": []},
            {
                "type": "message",
                "role": "assistant",
                "content": [
                    {"type": "output_text", "annotations": [], "text": "First line."},
                    {"type": "refusal"},
                    {"type": "output_text", "annotations": [], "text": "Second line."},
                ],
            },
        ],
    }

    result, _ = await _run(OpenAiApiSubscription, 200, body)

    assert result.success is True
    assert result.output == "First line.\nSecond line."


async def test_openai_reasoning_only_body_is_an_empty_answer() -> None:
    # A reply cut off by max_output_tokens before the model wrote its answer.
    body = {
        "object": "response",
        "status": "incomplete",
        "incomplete_details": {"reason": "max_output_tokens"},
        "model": "gpt-5-mini-2025-08-07",
        "output": [{"id": "rs_0a1b2c", "type": "reasoning", "summary": []}],
        "usage": {
            "input_tokens": 14,
            "output_tokens": 16,
            "output_tokens_details": {"reasoning_tokens": 16},
            "total_tokens": 30,
        },
    }

    result, _ = await _run(OpenAiApiSubscription, 200, body)

    assert result.success is True
    assert result.output == ""
    assert result.usage_metadata["output_tokens"] == 16


async def test_openai_chat_completions_body() -> None:
    body = {
        "id": "chatcmpl-0a1b2c",
        "object": "chat.completion",
        "created": 1764720000,
        "model": "gpt-4.1-mini-2025-04-14",
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": "Paris.",
                    "refusal": None,
                    "annotations": [],
                },
                "logprobs": None,
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 14, "completion_tokens": 2, "total_tokens": 16},
    }

    result, client = await _run(OpenAiApiSubscription, 200, body, provider_options={"api": "chat"})

    assert client.requests[0].url == "https://api.openai.com/v1/chat/completions"
    assert result.success is True
    assert result.output == "Paris."
    assert result.usage_metadata["model"] == "gpt-4.1-mini-2025-04-14"
    assert result.usage_metadata["input_tokens"] == 14
    assert result.usage_metadata["output_tokens"] == 2


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            {
                "object": "chat.completion",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call_0a1b2c",
                                    "type": "function",
                                    "function": {"name": "lookup", "arguments": "{}"},
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
            },
            id="chat-tool-call-with-null-content",
        ),
        pytest.param({"choices": [{"index": 0, "message": None}]}, id="chat-null-message"),
        pytest.param({"choices": ["not a choice"]}, id="chat-choice-not-an-object"),
        pytest.param({"object": "response", "status": "completed"}, id="no-output"),
    ],
)
async def test_openai_bodies_without_answer_text_are_an_empty_answer(
    body: dict[str, Any],
) -> None:
    result, _ = await _run(OpenAiApiSubscription, 200, body)

    assert result.success is True
    assert result.output == ""


# --- Anthropic ----------------------------------------------------------------------


async def test_anthropic_content_blocks_join_text_and_skip_thinking() -> None:
    body = {
        "id": "msg_0a1b2c",
        "type": "message",
        "role": "assistant",
        "model": "claude-sonnet-5-5",
        "content": [
            {"type": "thinking", "thinking": "The user asks...", "signature": "sig"},
            {"type": "text", "text": "Paris."},
            {"type": "text", "text": "It has been the capital since 987."},
        ],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {
            "input_tokens": 14,
            "output_tokens": 30,
            "cache_creation_input_tokens": 0,
            "cache_read_input_tokens": 0,
        },
    }

    result, client = await _run(AnthropicApiSubscription, 200, body)

    assert client.requests[0].url == "https://api.anthropic.com/v1/messages"
    assert result.success is True
    assert result.output == "Paris.\nIt has been the capital since 987."
    assert result.usage_metadata["model"] == "claude-sonnet-5-5"
    assert result.usage_metadata["input_tokens"] == 14
    assert result.usage_metadata["output_tokens"] == 30


async def test_anthropic_body_without_content_list_is_an_empty_answer() -> None:
    result, _ = await _run(AnthropicApiSubscription, 200, {"type": "message", "content": None})

    assert result.success is True
    assert result.output == ""


# --- Errors -------------------------------------------------------------------------


def _anthropic_error(error_type: str, message: str) -> dict[str, Any]:
    return {"type": "error", "error": {"type": error_type, "message": message}}


def _openai_error(code: str | None, error_type: str, message: str) -> dict[str, Any]:
    return {"error": {"message": message, "type": error_type, "param": None, "code": code}}


async def test_anthropic_prompt_too_long_is_a_context_length_error() -> None:
    message = "prompt is too long: 210000 tokens > 200000 maximum"

    result, _ = await _run(
        AnthropicApiSubscription, 400, _anthropic_error("invalid_request_error", message)
    )

    assert result.success is False
    assert result.exit_code == 1
    assert result.output == f"Provider context length limit exceeded: {message}"


ERROR_CASES = [
    pytest.param(
        AnthropicApiSubscription,
        401,
        _anthropic_error("authentication_error", "invalid x-api-key"),
        "Authentication failed for direct provider: invalid x-api-key",
        id="401",
    ),
    pytest.param(
        AnthropicApiSubscription,
        403,
        _anthropic_error("permission_error", "Your API key does not have permission"),
        "Authentication failed for direct provider: Your API key does not have permission",
        id="403",
    ),
    pytest.param(
        AnthropicApiSubscription,
        400,
        {"error": {"type": "oauth_permission_denied", "message": "Denied"}},
        "Authentication failed for direct provider: Denied",
        id="auth-by-code",
    ),
    pytest.param(
        OpenAiApiSubscription,
        429,
        _openai_error("rate_limit_exceeded", "requests", "Rate limit reached for gpt-5-mini"),
        "Provider rate limit exceeded: Rate limit reached for gpt-5-mini",
        id="429",
    ),
    pytest.param(
        AnthropicApiSubscription,
        400,
        {"error": {"type": "rate_limit_error", "message": "slow down"}},
        "Provider rate limit exceeded: slow down",
        id="rate-by-code",
    ),
    pytest.param(
        OpenAiApiSubscription,
        404,
        _openai_error(
            "model_not_found",
            "invalid_request_error",
            "The model `gpt-9` does not exist or you do not have access to it.",
        ),
        "Provider model is unavailable or missing: "
        "The model `gpt-9` does not exist or you do not have access to it.",
        id="404",
    ),
    pytest.param(
        OpenAiApiSubscription,
        400,
        _openai_error("model_not_found", "invalid_request_error", "No such model"),
        "Provider model is unavailable or missing: No such model",
        id="model-not-found-by-code",
    ),
    pytest.param(
        OpenAiApiSubscription,
        400,
        _openai_error(
            "context_length_exceeded",
            "invalid_request_error",
            "Your input exceeds the context window of this model.",
        ),
        "Provider context length limit exceeded: "
        "Your input exceeds the context window of this model.",
        id="400-context-by-code",
    ),
    pytest.param(
        OpenAiApiSubscription,
        400,
        _openai_error(
            None,
            "invalid_request_error",
            "This model's maximum context length is 128000 tokens. However, your "
            "messages resulted in 130000 tokens.",
        ),
        "Provider context length limit exceeded: This model's maximum context length is "
        "128000 tokens. However, your messages resulted in 130000 tokens.",
        id="400-context-by-message",
    ),
    pytest.param(
        AnthropicApiSubscription,
        400,
        _anthropic_error("invalid_request_error", "max_tokens: Field required"),
        "Provider request failed (400): max_tokens: Field required",
        id="400-field-error-naming-max-tokens",
    ),
    pytest.param(
        AnthropicApiSubscription,
        529,
        _anthropic_error("overloaded_error", "Overloaded"),
        "Provider service is temporarily unavailable: Overloaded",
        id="5xx",
    ),
    pytest.param(
        OpenAiApiSubscription,
        500,
        {"message": "upstream failure"},
        "Provider service is temporarily unavailable: upstream failure",
        id="5xx-top-level-message",
    ),
    pytest.param(
        AnthropicApiSubscription,
        413,
        _anthropic_error("request_too_large", "Request exceeds the maximum allowed size"),
        "Provider request failed (413): Request exceeds the maximum allowed size",
        id="other",
    ),
    pytest.param(
        OpenAiApiSubscription,
        418,
        {},
        "Provider request failed (418): Provider API error",
        id="other-without-message",
    ),
]


@pytest.mark.parametrize(("provider", "status", "body", "expected"), ERROR_CASES)
async def test_error_replies_get_one_message_per_kind(
    provider: type[DirectApiSubscription],
    status: int,
    body: dict[str, Any],
    expected: str,
) -> None:
    result, _ = await _run(provider, status, body)

    assert result.success is False
    assert result.exit_code == 1
    assert result.output == expected
    assert result.message == expected


# --- Bodies that aren't a JSON object -----------------------------------------------


@pytest.mark.parametrize("provider", [OpenAiApiSubscription, AnthropicApiSubscription])
@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        pytest.param(
            200, b"<html>Bad gateway</html>", "Provider returned a non-JSON response", id="html"
        ),
        pytest.param(
            502, b"<html>Bad gateway</html>", "Provider returned a non-JSON response", id="html-502"
        ),
        pytest.param(200, b"\xff\xfe\x00", "Provider returned a non-JSON response", id="not-utf8"),
        pytest.param(200, b"", "Provider returned a non-JSON response", id="empty"),
        pytest.param(
            200,
            b'[{"type":"text","text":"Paris."}]',
            "Provider returned an unexpected response shape",
            id="list",
        ),
        pytest.param(
            400, b'"error"', "Provider returned an unexpected response shape", id="string"
        ),
    ],
)
async def test_bodies_that_are_not_a_json_object_fail_cleanly(
    provider: type[DirectApiSubscription], status: int, body: bytes, expected: str
) -> None:
    result, _ = await _run(provider, status, body)

    assert result.success is False
    assert result.exit_code == 1
    assert result.output == expected
