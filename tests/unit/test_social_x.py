"""The X adapter on its own: what it refuses, how each login signs its requests, and how
an expired OAuth 2.0 token is renewed or sends the account to Reconnect.

Every request goes to ``FakeHttp``, so no test reaches X, and every login is made up.
"""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import Coroutine
from pathlib import Path
from typing import Any, TypeVar
from urllib.parse import parse_qs

import pytest

from gofer.core.http import HttpRequest, HttpResponse
from gofer.social.providers import x as x_provider
from gofer.social.providers.base import Media, PublishError, PublishRequest
from gofer.social.providers.x import XAdapter

T = TypeVar("T")
ME_URL = "https://api.x.com/2/users/me"
TWEETS_URL = "https://api.x.com/2/tweets"
SIGNED_OUT = "X signed this account out. Reconnect it."
API_KEYS = {
    "api_key": "fake-ck",
    "api_secret": "fake-cs",
    "access_token": "123-fake-at",
    "access_token_secret": "fake-ats",
}
OAUTH2 = {"access_token": "old-at", "refresh_token": "old-rt", "client_id": "fake-client"}


class FakeHttp:
    """Records requests; answers from a queue of responses."""

    def __init__(self) -> None:
        self.requests: list[HttpRequest] = []
        self.replies: list[HttpResponse] = []

    def reply(self, status: int, body: Any = None) -> None:
        self.replies.append(HttpResponse(status, {}, json.dumps(body or {}).encode()))

    async def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        if not self.replies:
            raise AssertionError(f"Unexpected request to {request.url}")
        return self.replies.pop(0)


class Saved:
    """Collects what the adapter asks to save, like the account store would."""

    def __init__(self) -> None:
        self.calls: list[dict[str, str]] = []

    def __call__(self, secrets: dict[str, str]) -> None:
        self.calls.append(secrets)


def run(coroutine: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coroutine)


def raises(coroutine: Coroutine[Any, Any, Any]) -> PublishError:
    with pytest.raises(PublishError) as caught:
        run(coroutine)
    return caught.value


def form(request: HttpRequest) -> dict[str, list[str]]:
    return parse_qs((request.body or b"").decode())


# --- validate ----------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["", "   \n\t"])
def test_validate_refuses_blank_text(text: str) -> None:
    assert XAdapter().validate(PublishRequest(text=text)) == ["X needs text."]


def test_validate_refuses_any_media(tmp_path: Path) -> None:
    image = tmp_path / "photo.png"
    image.write_bytes(b"fake-bytes")
    request = PublishRequest(
        text="Hi", media=(Media(path=image, mime="image/png", name="photo.png", size=10),)
    )
    assert XAdapter().validate(request) == ["Images on X aren't supported yet. Remove the media."]


def test_validate_counts_each_link_as_23_characters() -> None:
    fits = PublishRequest(text="x" * 256, link="https://example.com/" + "a" * 200)
    assert XAdapter().validate(fits) == []
    over = PublishRequest(text="x" * 257, link="https://example.com/")
    assert XAdapter().validate(over) == ["X allows 280 characters (each link counts as 23)."]


# --- verify ------------------------------------------------------------------------------


def test_verify_with_api_keys_signs_with_oauth1(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(x_provider, "_nonce", lambda: "n0nce")
    monkeypatch.setattr(x_provider, "_timestamp", lambda: 1_800_000_000)
    http, saved = FakeHttp(), Saved()
    http.reply(200, {"data": {"id": "1", "username": "raticode"}})

    assert run(XAdapter().verify(dict(API_KEYS), http, saved)) == {"name": "@raticode"}

    [sent] = http.requests
    assert (sent.method, sent.url, sent.body) == ("GET", ME_URL, None)
    assert sent.headers == {
        "Authorization": x_provider.oauth1_header(
            "GET",
            ME_URL,
            consumer_key="fake-ck",
            consumer_secret="fake-cs",
            token="123-fake-at",
            token_secret="fake-ats",
            nonce="n0nce",
            timestamp=1_800_000_000,
        )
    }
    assert sent.headers["Authorization"].startswith('OAuth oauth_consumer_key="fake-ck"')
    assert saved.calls == []


def test_verify_with_oauth2_sends_a_bearer_token() -> None:
    http, saved = FakeHttp(), Saved()
    http.reply(200, {"data": {"username": "raticode"}})

    assert run(XAdapter().verify(dict(OAUTH2), http, saved)) == {"name": "@raticode"}

    [sent] = http.requests
    assert sent.url == ME_URL
    assert sent.headers["Authorization"] == "Bearer old-at"
    assert saved.calls == []


def test_verify_names_the_account_x_when_the_reply_has_no_username() -> None:
    http = FakeHttp()
    http.reply(200, {"data": {}})
    assert run(XAdapter().verify(dict(OAUTH2), http, Saved())) == {"name": "X"}


@pytest.mark.parametrize(
    "body",
    [{}, {"data": None}, {"data": []}, {"data": {"username": None}}, {"data": {"username": ""}}],
)
def test_verify_never_names_the_account_at_none(body: dict[str, Any]) -> None:
    http = FakeHttp()
    http.reply(200, body)
    assert run(XAdapter().verify(dict(OAUTH2), http, Saved())) == {"name": "X"}


def test_verify_classifies_an_error_reply() -> None:
    http = FakeHttp()
    http.reply(503, {"title": "Service Unavailable"})
    error = raises(XAdapter().verify(dict(API_KEYS), http, Saved()))
    assert (error.kind, error.status) == ("transient", 503)


# --- OAuth 2.0 renewal ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "body"),
    [(400, {"error": "invalid_grant"}), (200, {"token_type": "bearer"})],
    ids=["refused", "no-access-token"],
)
def test_401_then_refused_refresh_signs_out_and_saves_nothing(
    status: int, body: dict[str, Any]
) -> None:
    http, saved = FakeHttp(), Saved()
    http.reply(401, {"title": "Unauthorized"})
    http.reply(status, body)
    secrets = dict(OAUTH2)

    error = raises(XAdapter().publish(PublishRequest(text="Hi"), secrets, http, saved))

    assert (error.kind, error.message) == ("auth", SIGNED_OUT)
    assert [r.url for r in http.requests] == [TWEETS_URL, x_provider.TOKEN_URL]
    assert saved.calls == []
    assert secrets == OAUTH2


def test_public_client_refresh_sends_no_basic_auth_and_retries_with_the_new_token() -> None:
    http, saved = FakeHttp(), Saved()
    http.reply(401, {"title": "Unauthorized"})
    http.reply(200, {"access_token": "new-at", "refresh_token": "new-rt"})
    http.reply(201, {"data": {"id": "77"}})

    result = run(XAdapter().publish(PublishRequest(text="Hi"), dict(OAUTH2), http, saved))

    assert result.url == "https://x.com/i/web/status/77"
    token_request = http.requests[1]
    assert "Authorization" not in token_request.headers
    assert form(token_request) == {
        "grant_type": ["refresh_token"],
        "refresh_token": ["old-rt"],
        "client_id": ["fake-client"],
    }
    assert http.requests[2].headers["Authorization"] == "Bearer new-at"
    assert saved.calls == [{**OAUTH2, "access_token": "new-at", "refresh_token": "new-rt"}]


def test_confidential_client_refresh_sends_basic_client_id_and_secret() -> None:
    http, saved = FakeHttp(), Saved()
    http.reply(401, {"title": "Unauthorized"})
    http.reply(200, {"access_token": "new-at", "refresh_token": "new-rt"})
    http.reply(200, {"data": {"username": "raticode"}})
    secrets = {**OAUTH2, "client_secret": "fake-secret"}

    assert run(XAdapter().verify(secrets, http, saved)) == {"name": "@raticode"}

    token_request = http.requests[1]
    assert token_request.url == x_provider.TOKEN_URL
    assert token_request.method == "POST"
    expected = base64.b64encode(b"fake-client:fake-secret").decode()
    assert token_request.headers["Authorization"] == f"Basic {expected}"
    assert token_request.headers["Content-Type"] == "application/x-www-form-urlencoded"


def test_refresh_without_a_new_refresh_token_keeps_the_old_one() -> None:
    http, saved = FakeHttp(), Saved()
    http.reply(401, {"title": "Unauthorized"})
    http.reply(200, {"access_token": "new-at"})
    http.reply(201, {"data": {"id": "78"}})

    run(XAdapter().publish(PublishRequest(text="Hi"), dict(OAUTH2), http, saved))

    assert saved.calls == [{**OAUTH2, "access_token": "new-at"}]
    assert saved.calls[0]["refresh_token"] == "old-rt"


def test_401_without_client_id_signs_out_without_calling_the_token_endpoint() -> None:
    http, saved = FakeHttp(), Saved()
    http.reply(401, {"title": "Unauthorized"})
    secrets = {"access_token": "old-at", "refresh_token": "old-rt"}

    error = raises(XAdapter().publish(PublishRequest(text="Hi"), secrets, http, saved))

    assert (error.kind, error.message) == ("auth", SIGNED_OUT)
    assert [r.url for r in http.requests] == [TWEETS_URL]
    assert saved.calls == []


def test_401_without_refresh_token_goes_straight_to_reconnect() -> None:
    http, saved = FakeHttp(), Saved()
    http.reply(401, {"title": "Unauthorized"})

    error = raises(
        XAdapter().publish(PublishRequest(text="Hi"), {"access_token": "t"}, http, saved)
    )

    assert (error.kind, error.status) == ("auth", 401)
    assert len(http.requests) == 1
    assert saved.calls == []


def test_no_access_token_raises_before_sending() -> None:
    http = FakeHttp()
    error = raises(XAdapter().verify({"refresh_token": "r", "client_id": "c"}, http, Saved()))
    assert (error.kind, error.message) == ("auth", "This X account has no access token saved.")
    assert http.requests == []


def test_oauth2_403_stays_permanent_without_the_api_key_hint() -> None:
    http = FakeHttp()
    http.reply(403, {"title": "Forbidden", "detail": "Not permitted."})
    error = raises(XAdapter().publish(PublishRequest(text="Hi"), dict(OAUTH2), http, Saved()))
    assert error.kind == "permanent"
    assert "Read and write" not in error.message
