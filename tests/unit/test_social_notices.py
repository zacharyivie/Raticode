"""Posts' due and problem events reach the computer's alert store, once each.

The publisher is the one the trigger scheduler's owner starts (``_start_social_publisher``);
its background thread is held back so each pass runs at a time the test picks.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from gofer.core.phone_alerts import PhoneAlertStore
from gofer.rattish.trigger_service import TriggerEngine
from gofer.social.accounts import SocialAccountError
from gofer.social.notices import PostNotices
from gofer.social.publisher import POST_ERROR_PREFIX, Publisher
from gofer.social.service import SocialService
from tests.helpers.stand_ins import MemorySecrets

START = datetime(2026, 11, 20, 15, 0, tzinfo=UTC)
TEXT = "Raticode 0.6 is out, with a secret launch detail nobody should see on a lock screen"


def _at(minutes: float) -> str:
    return (START + timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


@pytest.fixture
def engine_publisher(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Publisher:
    # Passes run when the test calls tick, never from the publisher's own thread.
    monkeypatch.setattr(Publisher, "start", lambda self: None)
    engine = TriggerEngine(tmp_path / "data", enable_webhooks=False, enable_watchers=False)
    engine._start_social_publisher()
    publisher = engine._social_publisher
    assert isinstance(publisher, Publisher)
    assert isinstance(publisher.notify, PostNotices)
    return publisher


def _linkedin_post(data_dir: Path) -> dict[str, Any]:
    """An approved LinkedIn post due an hour after START, set up with made-up logins."""
    service = SocialService(data_dir, secrets=MemorySecrets(), clock=lambda: START)
    account = service.accounts.connect(
        {"platform": "linkedin", "name": "Zed's profile", "secrets": {"access_token": "li-tok"}}
    )
    service.accounts.update(account["id"], {"options": {"author_urn": "urn:li:person:abc"}})
    post = service.propose(
        "rem",
        {
            "title": "Release",
            "scheduled_at": _at(60),
            "variants": [{"account_id": account["id"], "text": TEXT}],
        },
    )
    return service.approve("user", post["id"], post["content_hash"])


def _social(data_dir: Path) -> list[dict[str, Any]]:
    return [a for a in PhoneAlertStore(data_dir).after(0)["alerts"] if a["source"] == "social"]


def test_a_due_linkedin_post_leaves_one_alert_that_names_only_its_account(
    engine_publisher: Publisher,
) -> None:
    data_dir = engine_publisher.service.root.parent
    post = _linkedin_post(data_dir)
    engine_publisher.tick(START + timedelta(minutes=61))
    engine_publisher.tick(START + timedelta(minutes=62))
    assert engine_publisher.service.get(post["id"])["state"] == "due"
    (alert,) = _social(data_dir)
    assert alert["title"] == "LinkedIn post due: Publish"
    assert alert["body"] == "Zed's profile"
    assert alert["workflow_id"] == "" and alert["run_id"] == ""
    assert alert["reason"] == "workflow" and alert["workflow_name"] == "Posts"
    assert TEXT not in str(alert) and "li-tok" not in str(alert)


def test_a_missed_post_alerts_once_with_its_lane_word_and_message(
    engine_publisher: Publisher,
) -> None:
    data_dir = engine_publisher.service.root.parent
    _linkedin_post(data_dir)
    engine_publisher.tick(START + timedelta(minutes=61))
    for minute in (60 + 121, 60 + 122, 60 + 200):
        engine_publisher.tick(START + timedelta(minutes=minute))
    titles = [(a["title"], a["body"]) for a in _social(data_dir)]
    assert titles == [
        ("LinkedIn post due: Publish", "Zed's profile"),
        ("Post missed", "Nobody tapped Publish before the late window ended."),
    ]


def test_a_repeating_problem_adds_no_more_alerts(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    post = _linkedin_post(data_dir)
    service = SocialService(data_dir, secrets=MemorySecrets(), clock=lambda: START)
    notices = PostNotices(service, data_dir)

    def fail(p: dict[str, Any]) -> None:
        p["variants"][0].update(state="failed", message=f"Refused: {TEXT} access_token=abc123")

    service.update_post(post["id"], fail, "publisher", "failed", {})
    for _ in range(3):
        notices("problem", {"post": post["id"]})
    notices("problem", {"post": "no-such-post"})  # logged, never raised
    (alert,) = _social(data_dir)
    assert alert["title"] == "Post failed"
    # A message that quotes the post's text is left out; a login never shows.
    assert alert["body"] == ""
    assert TEXT not in str(alert) and "abc123" not in str(alert)


def test_a_post_held_because_its_account_is_off_notifies_once(
    engine_publisher: Publisher,
) -> None:
    data_dir = engine_publisher.service.root.parent
    service = SocialService(data_dir, secrets=MemorySecrets(), clock=lambda: START)
    account = service.accounts.connect(
        {
            "platform": "discord",
            "name": "Team channel",
            "secrets": {"webhook_url": "https://discord.com/api/webhooks/1/fake-token"},
        }
    )
    post = service.propose(
        "rem",
        {
            "title": "Release",
            "scheduled_at": _at(60),
            "variants": [{"account_id": account["id"], "text": TEXT}],
        },
    )
    service.approve("user", post["id"], post["content_hash"])
    service.accounts.mark(account["id"], enabled=False)
    for minute in (61, 62):
        engine_publisher.tick(START + timedelta(minutes=minute))
    assert [(a["title"], a["body"]) for a in _social(data_dir)] == [
        ("Post held: account off", "Team channel is off.")
    ]


def test_a_problem_names_only_its_own_account(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    post = _linkedin_post(data_dir)
    service = SocialService(data_dir, secrets=MemorySecrets(), clock=lambda: START)
    variant_id = post["variants"][0]["id"]

    def skip(p: dict[str, Any]) -> None:
        p["variants"][0].update(state="missed", message="Publishing was paused at this time.")

    service.update_post(post["id"], skip, "publisher", "missed", {})
    # Another account's problem on the same post doesn't sweep this skipped one in.
    PostNotices(service, data_dir)("problem", {"post": post["id"], "variant": "other"})
    assert _social(data_dir) == []
    PostNotices(service, data_dir)("problem", {"post": post["id"], "variant": variant_id})
    assert [a["title"] for a in _social(data_dir)] == ["Post missed"]


def _notices_for(data_dir: Path, change: Any) -> tuple[SocialService, PostNotices, dict[str, Any]]:
    """The LinkedIn post after ``change(post)``, and notices that read it."""
    post = _linkedin_post(data_dir)
    service = SocialService(data_dir, secrets=MemorySecrets(), clock=lambda: START)
    service.update_post(post["id"], change, "publisher", "test", {})
    return service, PostNotices(service, data_dir), service.get(post["id"])


def _runs(text: str) -> list[str]:
    return [text[i : i + 20] for i in range(len(text) - 19)]


@pytest.mark.parametrize("quoted", [40, 50, 60])
def test_a_platform_error_quoting_the_start_of_the_post_shows_none_of_it(
    tmp_path: Path, quoted: int
) -> None:
    data_dir = tmp_path / "data"
    message = f'LinkedIn refused a duplicate: "{TEXT[:quoted]}…" was posted already.'

    def fail(p: dict[str, Any]) -> None:
        p["variants"][0].update(state="failed", message=message)

    _, notices, post = _notices_for(data_dir, fail)
    notices("problem", {"post": post["id"]})
    (alert,) = _social(data_dir)
    assert alert["title"] == "Post failed"
    assert not any(run in alert["body"] for run in _runs(TEXT))


def test_a_stopped_platform_copy_alerts_once_and_one_still_being_tried_none(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"

    def copies(p: dict[str, Any]) -> None:
        base = {"account_id": p["variants"][0]["account_id"], "platform": "linkedin"}
        p["_cancel_native"] = [
            {**base, "id": "copy-stopped", "remote_id": "1", "waiting": True,
             "error": "LinkedIn refused the delete (403)."},
            {**base, "id": "copy-retried", "remote_id": "2", "waiting": False,
             "error": "LinkedIn timed out."},
            {**base, "id": "copy-quoting", "remote_id": "3", "waiting": True,
             "error": f"LinkedIn can't find '{TEXT[10:50]}'."},
        ]  # fmt: skip

    _, notices, post = _notices_for(data_dir, copies)
    for _ in range(2):
        notices("problem", {"post": post["id"]})
    assert [(a["title"], a["body"]) for a in _social(data_dir)] == [
        ("Post copy not deleted", "An earlier copy on LinkedIn wasn't deleted. "
         "LinkedIn refused the delete (403)."),
        ("Post copy not deleted", "An earlier copy on LinkedIn wasn't deleted."),
    ]  # fmt: skip


def test_raticodes_own_error_on_a_post_it_retries_alerts_as_an_error(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    message = f"{POST_ERROR_PREFIX}KeyError) and will try again."

    def error(p: dict[str, Any]) -> None:
        p["variants"][0].update(state="scheduled", message=message)

    _, notices, post = _notices_for(data_dir, error)
    notices("problem", {"post": post["id"]})
    notices("problem", {"post": post["id"]})
    assert [(a["title"], a["body"]) for a in _social(data_dir)] == [("Post hit an error", message)]


def test_an_event_without_a_post_stores_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    service = SocialService(data_dir, secrets=MemorySecrets(), clock=lambda: START)
    looked_up: list[str] = []

    def get(post_id: str, **_: Any) -> dict[str, Any]:
        looked_up.append(post_id)
        return {"id": post_id, "variants": []}

    monkeypatch.setattr(service, "get", get)
    notices = PostNotices(service, data_dir)
    notices("problem", {})
    notices("due", {"post": "", "variant": "v"})
    notices("problem", {"post": None})
    assert looked_up == [] and _social(data_dir) == []


def test_an_account_that_cant_be_found_still_leaves_its_alerts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"

    def due(p: dict[str, Any]) -> None:
        p["variants"][0].update(state="due")

    service, notices, post = _notices_for(data_dir, due)

    def gone(account_id: str) -> dict[str, Any]:
        raise SocialAccountError("No such social account.")

    monkeypatch.setattr(service.accounts, "get", gone)
    notices("due", {"post": post["id"], "variant": post["variants"][0]["id"]})

    def held(p: dict[str, Any]) -> None:
        p["variants"][0].update(state="held", message="Held at the daily cap.")

    service.update_post(post["id"], held, "publisher", "test", {})
    notices("problem", {"post": post["id"]})
    assert [(a["title"], a["body"]) for a in _social(data_dir)] == [
        ("LinkedIn post due: Publish", ""),
        ("Post held at a cap", "Held at the daily cap."),
    ]
