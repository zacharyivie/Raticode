"""The publisher's due and problem events as notices on the desktop and the phone.

Each one goes to the computer's alert store (``core.phone_alerts``) with source
``social``: the desktop shows it as a background notice and the paired phone as a
Workflow message, and both open Posts on it. A post leaves one notice per account and
state, so an error the publisher meets on every pass notifies once.

A notice names the platform, the account and Raticode's own message for that account's
copy of the post. It never carries the post's text or any login: a message that shares a
run of ``QUOTE_RUN`` characters with any copy's text is left out, as a platform error may
quote the start of a post.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from gofer.core.phone_alerts import PhoneAlertStore
from gofer.social.accounts import SocialAccountError
from gofer.social.models import PLATFORMS, PROBLEM_VARIANT_STATES
from gofer.social.providers.base import redact
from gofer.social.publisher import POST_ERROR_PREFIX, RETRIED_VARIANT_STATES
from gofer.social.service import SocialService

log = logging.getLogger(__name__)
# The word each Problems state shows as in Posts, as a notice's title.
PROBLEM_TITLES = {
    "missed": "Post missed",
    "failed": "Post failed",
    "outcome_unknown": "Post result unknown",
    "held": "Post held at a cap",
    "needs_reconnect": "Post needs a reconnect",
}
# A post held because its account is turned off, not because of a cap.
ACCOUNT_OFF_TITLE = "Post held: account off"
# A variant the next pass sends again after Raticode's own error says so in its message.
ERROR_TITLE = "Post hit an error"
COPY_TITLE = "Post copy not deleted"
MESSAGE_LIMIT = 300
# A message sharing this many characters in a row with a post's text quotes the post.
QUOTE_RUN = 20


def _label(platform: object) -> str:
    spec = PLATFORMS.get(str(platform))
    return spec.label if spec is not None else "Social"


def _quotes(shown: str, text: str) -> bool:
    """Whether ``shown`` holds a ``QUOTE_RUN``-long run of ``text``, or all of a shorter one."""
    text = text.strip()
    if not text:
        return False
    if len(text) <= QUOTE_RUN:
        return text in shown
    runs = {shown[i : i + QUOTE_RUN] for i in range(len(shown) - QUOTE_RUN + 1)}
    return any(text[i : i + QUOTE_RUN] in runs for i in range(len(text) - QUOTE_RUN + 1))


def _shown(message: object, texts: Iterable[str]) -> str:
    """``message`` as a notice may show it: redacted, short, and never any of the post's text."""
    shown = redact(str(message or "").strip())[:MESSAGE_LIMIT]
    if any(_quotes(shown, text) for text in texts):
        return ""
    return shown


class PostNotices:
    """The publisher's ``notify``: one alert per post, account and state."""

    def __init__(self, service: SocialService, data_dir: Path) -> None:
        self.service = service
        self.store = PhoneAlertStore(Path(data_dir))

    def __call__(self, kind: str, detail: Mapping[str, Any]) -> None:
        post_id = str(detail.get("post") or "")
        if not post_id:
            return
        try:
            post = self.service.get(post_id)
            if kind == "due":
                self._due(post, str(detail.get("variant") or ""))
            elif kind == "problem":
                self._problems(post, str(detail.get("variant") or ""))
        except Exception:  # noqa: BLE001 - a notice must never stop the publisher
            log.exception("Couldn't leave the %s notice for social post %s", kind, post_id)

    def _account(self, variant: Mapping[str, Any]) -> Mapping[str, Any]:
        try:
            return self.service.accounts.get(str(variant.get("account_id") or ""))
        except SocialAccountError:
            return {}

    def _account_name(self, variant: Mapping[str, Any]) -> str:
        return str(self._account(variant).get("name") or "")

    def _add(self, post_id: str, part: str, state: str, title: str, body: str) -> None:
        self.store.add_social(key=f"{post_id}/{part}/{state}", title=title, body=body)

    def _due(self, post: Mapping[str, Any], variant_id: str) -> None:
        for variant in post.get("variants") or []:
            if variant.get("id") != variant_id or variant.get("state") != "due":
                continue
            title = f"{_label(variant.get('platform'))} post due: Publish"
            self._add(post["id"], variant_id, "due", title, self._account_name(variant))

    def _problems(self, post: Mapping[str, Any], variant_id: str) -> None:
        """Alerts for one variant's problem, or with no variant for the whole post's.

        Without a variant the publisher met its own error with the post, or stopped
        deleting a copy a platform holds: every variant showing that error and every
        stopped copy get one alert each.
        """
        texts = [str(v.get("text") or "") for v in post.get("variants") or []]
        for variant in post.get("variants") or []:
            if variant_id and variant.get("id") != variant_id:
                continue
            state = str(variant.get("state") or "")
            message = str(variant.get("message") or "")
            if state in PROBLEM_VARIANT_STATES:
                title = PROBLEM_TITLES[state]
                if state == "held" and self._account(variant).get("enabled") is False:
                    title = ACCOUNT_OFF_TITLE
            elif state in RETRIED_VARIANT_STATES and message.startswith(POST_ERROR_PREFIX):
                title, state = ERROR_TITLE, "error"
            else:
                continue
            body = _shown(message, texts)
            self._add(post["id"], str(variant.get("id") or ""), state, title, body)
        if variant_id:
            return
        for item in post.get("platform_copies") or []:
            if not item.get("waiting"):
                continue  # still being tried again; only a stopped copy needs the user
            error = _shown(item.get("error"), texts)
            label = _label(item.get("platform"))
            body = f"An earlier copy on {label} wasn't deleted." + (f" {error}" if error else "")
            self._add(post["id"], str(item.get("id") or ""), "copy_not_deleted", COPY_TITLE, body)
