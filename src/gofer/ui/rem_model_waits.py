"""A run whose provider app doesn't offer its model waits for the model instead of stopping.

Which models a provider app offers changes under Raticode. A restart can find an older copy of
the app that doesn't know the newest model, and an update or another start puts it right again.
On 25 Dec 2026 a restart picked Claude Code 2.1.319 for a Rem on claude-opus-5-6. Five runs were
blocked, self-work used up its three tries on one of them in six seconds, and nothing started
again although the app was updated 27 minutes later.

So the run goes back to the queue, holding no worker, and tries again: after 5 minutes at first,
later once an hour. A try only asks the app for its models (``provider_capabilities``, read
again at most every 5 minutes), so it spends no tokens. After ``MAX_WAITS``, about three days,
the run is blocked with the reason. Rem posts one chat message a day per provider and model
that says which copy of the app was asked and what to do.

A model that never runs on the provider, such as a Claude model on Codex, blocks at once.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import uuid4

from gofer.core.provider_groups import provider_label
from gofer.core.usage_limits import clock_text
from gofer.ui import rems
from gofer.utils.instants import stored_instant

if TYPE_CHECKING:
    from gofer.ui.rem_home_store import RemHomeStore

SETTING = "model_wait_notices"
# The waits before each next try; the last one repeats.
WAITS = tuple(timedelta(minutes=m) for m in (5, 5, 15, 30, 60))
# How many times one run waits before it is blocked: about three days.
MAX_WAITS = 76
NOTICE_AGAIN = timedelta(days=1)
# provider_capabilities._model_not_offered, before it names the copy that was asked.
_NOT_OFFERED = re.compile(r"Model '([^']+)' is not available in ")


def missing_model(exc: BaseException) -> str:
    """The model a turn couldn't start with because the provider app doesn't offer it, or ""."""
    if isinstance(exc, (TimeoutError, InterruptedError)):
        return ""
    found = _NOT_OFFERED.match(str(exc))
    return found[1] if found else ""


def next_try(waits: int, provider: str, model: str, clock: datetime) -> datetime | None:
    """When a run that waited ``waits`` times tries again, or None when it should block."""
    if waits >= MAX_WAITS or not rems.model_fits(provider, model):
        return None
    return clock + WAITS[min(waits, len(WAITS) - 1)]


def wait_label(provider: str, model: str, until: datetime, clock: datetime) -> str:
    """What a run waiting for its model shows."""
    return (
        f"Waiting for {provider_label(provider)} to offer {model}; "
        f"trying again at {clock_text(until, clock)}"
    )


def notify(store: RemHomeStore, provider: str, model: str, reason: str) -> None:
    """Post Rem's chat message about a missing model, at most once per NOTICE_AGAIN."""
    clock = datetime.now(UTC)
    key = f"{provider}:{model}"
    with store.connect() as db:
        sent = {
            k: at
            for k, at in store.setting(db, SETTING).items()
            if (when := stored_instant(at)) is not None and clock - when < NOTICE_AGAIN
        }
        if key in sent:
            return
        store.set_setting(db, SETTING, {**sent, key: clock.isoformat()})
        store.message(
            db,
            f"{reason.rstrip('.')}. Tasks that use it wait instead of failing, and start by "
            f"themselves once {provider_label(provider)} offers it.",
            identity=f"model-wait-{provider}-{uuid4().hex}",
        )
