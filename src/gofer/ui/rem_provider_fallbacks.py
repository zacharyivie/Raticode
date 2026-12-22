"""Fallback providers: a Rem moves its work to another provider when its own breaks.

Each Rem may list fallback providers in order (``fallback_providers``, a provider and an
optional model each; empty by default). When a task of that Rem fails because its
provider can't serve it and trying again won't help (an unrecoverable cause, below), Rem
swaps the Rem to the first usable fallback, puts the failed task back in the queue and
runs it there. Every task and self-work pass of that Rem that would use the broken
provider uses the fallback instead, for SWAP_DURATION or until the user presses "Stop
using fallback model". Then its work goes back to its own provider; nothing queued is
lost, since a queued task only reads the provider when its next turn starts.

If the fallback breaks too, the next one in the list is tried. With none configured, or
none left, the Rem's self-work stops starting new work and says why. Only that Rem stops:
another Rem on another provider keeps working. The stop lifts when the provider answers a
call again, when a sign-in check finds it signed in (for an expired sign-in), when the
user turns self-work on or presses Start now, or, for an outage, after a wait that
doubles each time it happens again (STOP_RECHECK, up to STOP_RECHECK_MAX), when self-work
tries one task on it.

Unrecoverable causes (``unrecoverable_cause``):

- ``signed_out``: the sign-in ran out or was refused (provider_fallback's signed-out text);
- ``maintenance``: the provider says it is down for maintenance;
- ``outage``: the service stayed unavailable or overloaded (5xx) after every retry;
- ``not_installed``: the provider's app isn't on this computer.

Usage limits aren't among them: those wait for their reset (rem_usage_limit).

The swap and stop of every Rem live in one setting (``provider_fallbacks``), with a copy in
memory so a turn or a queue check reads no database.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from gofer.core.provider_groups import CLI_PROVIDERS, provider_label
from gofer.rattish.provider_fallback import availability_reason
from gofer.ui import rems
from gofer.utils.duration_text import format_run_time
from gofer.utils.instants import stored_instant
from gofer.utils.logging import get_logger

if TYPE_CHECKING:
    import sqlite3

    from gofer.ui.rem_home_store import RemHomeStore

log = get_logger(__name__)

# Each Rem's own ordered list, under its scoped key (``fallback_providers@<id>``).
LIST_SETTING = "fallback_providers"
# Every Rem's swap and stop, by Rem id.
STATE_SETTING = "provider_fallbacks"
# How long a swap lasts before the Rem's work goes back to its own provider.
SWAP_DURATION = timedelta(hours=4)
# The most fallback providers one Rem lists.
MAX_FALLBACKS = 5
# How long self-work stays stopped after an outage before it tries one task again; it
# doubles each time the provider breaks again, up to STOP_RECHECK_MAX.
STOP_RECHECK = timedelta(minutes=30)
STOP_RECHECK_MAX = timedelta(hours=4)
STOP_BUTTON = "Stop using fallback model"

CAUSE_TEXT = {
    "signed_out": "its sign-in ran out",
    "maintenance": "it is down for maintenance",
    "outage": "it is down or overloaded",
    "not_installed": "its app isn't installed on this computer",
}
# Provider texts that say the service is down for maintenance, which retrying soon won't fix.
_MAINTENANCE = re.compile(
    r"(?:under|down for|undergoing|scheduled|planned) maintenance|maintenance (?:mode|window)|"
    r"(?:service|api) is (?:currently )?(?:down|offline)",
    re.IGNORECASE,
)
# A server error that, after every retry, means the provider itself is down.
_SERVER_ERROR = re.compile(r"\b500\b|internal server error|server error", re.IGNORECASE)

# Answers whether a provider's sign-in is held as signed out right now (rem_sign_ins).
HeldCheck = Callable[[str], bool]


def entry_name(entry: Mapping[str, Any]) -> str:
    """``Codex`` or ``Codex (gpt-5.5)`` for a fallback entry or a swap."""
    model = str(entry.get("model") or "")
    name = provider_label(str(entry.get("provider") or ""))
    return f"{name} ({model})" if model and model != "cli-default" else name


def unrecoverable_cause(
    texts: Iterable[str], *, retries_used_up: bool, not_installed: bool = False
) -> str | None:
    """Which unrecoverable provider problem a failed turn's provider texts show, or None.

    ``texts`` are the provider's own error texts, never the task's. An outage counts only
    once ``retries_used_up``: until then it is a temporary failure Rem retries.
    """
    if not_installed:
        return "not_installed"
    said = [text for text in texts if text]
    reasons = [availability_reason(text) for text in said]
    if "signed_out" in reasons:
        return "signed_out"
    if any(_MAINTENANCE.search(text) for text in said):
        return "maintenance"
    if retries_used_up and (
        "overloaded" in reasons or any(_SERVER_ERROR.search(text) for text in said)
    ):
        return "outage"
    return None


def clean_list(value: Any) -> list[dict[str, str]]:
    """A Rem's fallback list as the user sent it, checked, or ValueError in plain words."""
    from gofer.ui.rem_provider_accounts import check_rem_selection

    if not isinstance(value, list):
        raise ValueError("Fallback providers are a list.")
    if len(value) > MAX_FALLBACKS:
        raise ValueError(f"A Rem lists at most {MAX_FALLBACKS} fallback providers.")
    cleaned: list[dict[str, str]] = []
    for item in value:
        if not isinstance(item, Mapping):
            raise ValueError("Each fallback is a provider and an optional model.")
        provider = item.get("provider")
        model = item.get("model") or ""
        check_rem_selection({"provider": provider, "model": model}, blank_provider="codex")
        provider, model = str(provider), str(model).strip()
        if model == "cli-default":
            model = ""
        if not rems.model_fits(provider, model):
            raise ValueError(f"{model} doesn't run on {provider_label(provider)}.")
        entry = {"provider": provider, "model": model}
        if entry in cleaned:
            raise ValueError(f"{entry_name(entry)} is listed twice.")
        cleaned.append(entry)
    return cleaned


def read_list(db: sqlite3.Connection, store: Any, rem_id: str) -> list[dict[str, str]]:
    """A Rem's fallback providers, in order; an entry saved wrong is left out."""
    shared = store.unscoped() if isinstance(store, rems.ScopedStore) else store
    saved = shared.setting(db, rems.scoped(LIST_SETTING, rem_id)).get("items") or []
    listed = []
    for item in saved:
        if isinstance(item, Mapping) and item.get("provider"):
            model = str(item.get("model") or "")
            listed.append({"provider": str(item["provider"]), "model": model})
    return listed


def write_list(db: sqlite3.Connection, store: Any, rem_id: str, value: Any) -> None:
    """Save a Rem's fallback providers after checking them (ValueError otherwise)."""
    cleaned = clean_list(value)
    key = rems.scoped(LIST_SETTING, rem_id)
    saved = store.setting(db, key)
    store.set_setting(db, key, {"items": cleaned, "revision": int(saved.get("revision") or 0) + 1})


def forget(db: sqlite3.Connection, store: Any, rem_id: str) -> None:
    """Drop a removed Rem's swap and stop; call ``Fallbacks.reload`` after the write."""
    state = store.setting(db, STATE_SETTING)
    if state.pop(rem_id, None) is not None:
        store.set_setting(db, STATE_SETTING, state)


def time_left(until: datetime, clock: datetime) -> str:
    """``3 h 20 min`` or ``12 min`` until ``until``, rounded up to whole minutes; at least 1 min."""
    minutes = max(1, int((until - clock).total_seconds() // 60) + 1)
    return format_run_time(minutes * 60)


def stop_lead(stop: Mapping[str, Any]) -> str:
    """Why self-work stopped for its provider, in one sentence without times."""
    name = provider_label(str(stop.get("provider") or ""))
    why = CAUSE_TEXT.get(str(stop.get("cause")), "it can't serve requests")
    tried = [str(item) for item in stop.get("tried") or [] if item]
    if tried:
        return (
            f"Stopped starting new work: {name} failed because {why}, and its fallback "
            f"providers ({', '.join(tried)}) failed too."
        )
    return (
        f"Stopped starting new work: {name} failed because {why}, and no fallback provider is set."
    )


def stop_line(stop: Mapping[str, Any], clock: datetime) -> str:
    """Self-work's status while it is stopped for its provider."""
    name = provider_label(str(stop.get("provider") or ""))
    lead = stop_lead(stop)
    if stop.get("cause") == "signed_out":
        after = f" It starts again once you sign in to {name} again."
    else:
        retry = stored_instant(stop.get("retry_at"))
        after = (
            f" It tries again in {time_left(retry, clock)}, or as soon as {name} answers."
            if retry and retry > clock
            else ""
        )
    return f"{lead}{after} Turn self-work off and on, or press Start now, to try again now."


class Fallbacks:
    """Every Rem's swap and self-work stop, saved in the ``provider_fallbacks`` setting."""

    def __init__(self, store: RemHomeStore, held: HeldCheck) -> None:
        self.store = store
        self.held = held
        self.clock: Callable[[], datetime] = lambda: datetime.now(UTC)
        self._lock = threading.Lock()
        self.state: dict[str, dict[str, Any]] = {}
        self.reload()

    def reload(self) -> None:
        """Read the saved swaps and stops again, after a write made outside this object."""
        with self.store.read() as db:
            saved = self.store.setting(db, STATE_SETTING)
        self.state = {str(k): dict(v) for k, v in saved.items() if isinstance(v, dict)}

    # Reading -------------------------------------------------------------------------

    def readiness(self) -> dict[str, bool]:
        """Share known sign-in and discovery results without starting a CLI from Settings."""
        from gofer.core.provider_capabilities import provider_capability_service
        from gofer.core.provider_preferences import provider_preference

        service = provider_capability_service()
        ready: dict[str, bool] = {}
        for provider in CLI_PROVIDERS:
            if self.held(provider):
                ready[provider] = False
            elif (capability := service.cached(provider)) is not None:
                ready[provider] = (
                    capability.available
                    and capability.discovery_status == "ready"
                    and provider_preference(provider).get("enabled") is not False
                )
        return ready

    def active(self, rem_id: str | None) -> dict[str, Any] | None:
        """The Rem's swap while it lasts, else None."""
        swap = (self.state.get(rem_id or rems.DEFAULT_ID) or {}).get("active")
        if not isinstance(swap, dict):
            return None
        until = stored_instant(swap.get("until"))
        return swap if until is not None and until > self.clock() else None

    def provider_for(self, rem_id: str | None, provider: str) -> str:
        """The provider a Rem's turn on ``provider`` runs on now."""
        swap = self.active(rem_id)
        return str(swap["provider"]) if swap and swap.get("from_provider") == provider else provider

    def applied(self, rem_id: str | None, config: dict[str, Any]) -> dict[str, Any]:
        """``config`` on the Rem's fallback when one stands in for its provider.

        A task's own account choice belongs to the provider it was made for, so it goes.
        """
        swap = self.active(rem_id)
        if not swap or config.get("provider", "codex") != swap.get("from_provider"):
            return config
        from gofer.ui.rem_home_models import with_app_defaults

        changed = {k: v for k, v in config.items() if k != "task_account"}
        changed.update(
            provider=swap["provider"], model=swap.get("model") or "cli-default", effort=""
        )
        return with_app_defaults(changed)

    def listed(self, rem_id: str | None) -> bool:
        """Whether the Rem has any fallback provider set."""
        with self.store.read() as db:
            return bool(read_list(db, self.store, rem_id or rems.DEFAULT_ID))

    def stopped(self, rem_id: str | None, provider: str) -> dict[str, Any] | None:
        """The Rem's self-work stop for ``provider`` while it holds, else None."""
        stop = (self.state.get(rem_id or rems.DEFAULT_ID) or {}).get("stopped")
        if not isinstance(stop, dict) or stop.get("provider") != provider:
            return None
        if stop.get("cause") == "signed_out":
            return stop if self.held(provider) else None
        retry = stored_instant(stop.get("retry_at"))
        return stop if retry is None or retry > self.clock() else None

    def shown(self) -> list[dict[str, Any]]:
        """Each Rem's swap and self-work stop, for the chat's banner and its settings.

        Times are sent as they are (a swap's ``until``, a stop's ``retry_at``), so a poll's
        answer doesn't change each minute; the apps count down to them. A stop also says
        whether the Rem lists any fallback provider, so the banner can offer to set some.
        """
        listed = []
        for rem_id, entry in sorted(self.state.items()):
            swap = self.active(rem_id)
            stop = entry.get("stopped")
            if swap:
                listed.append(
                    {
                        "rem_id": rem_id,
                        "kind": "fallback",
                        "provider": swap["provider"],
                        "model": swap.get("model") or "",
                        "label": entry_name(swap),
                        "from_provider": swap.get("from_provider") or "",
                        "from_label": provider_label(str(swap.get("from_provider") or "")),
                        "cause": swap.get("cause") or "",
                        "reason": CAUSE_TEXT.get(str(swap.get("cause")), ""),
                        "until": swap["until"],
                    }
                )
            elif isinstance(stop, dict) and self.stopped(rem_id, str(stop.get("provider"))):
                listed.append(
                    {
                        "rem_id": rem_id,
                        "kind": "stopped",
                        "provider": stop.get("provider") or "",
                        "label": provider_label(str(stop.get("provider") or "")),
                        "cause": stop.get("cause") or "",
                        "text": stop_lead(stop),
                        # A signed-out stop waits for a sign-in instead, whatever this says.
                        "retry_at": stop.get("retry_at"),
                        "has_fallbacks": self.listed(rem_id),
                    }
                )
        return listed

    # Changing ------------------------------------------------------------------------

    def _write(self, db: sqlite3.Connection, state: dict[str, Any]) -> None:
        self.store.set_setting(db, STATE_SETTING, state)
        self.state = {str(k): dict(v) for k, v in state.items() if isinstance(v, dict)}

    def failed(
        self,
        rem_id: str | None,
        provider: str,
        model: str,
        cause: str,
        primary: str,
        *,
        task: str = "",
    ) -> dict[str, Any] | None:
        """A turn of the Rem on ``provider`` failed for ``cause``: swap, or stop self-work.

        ``primary`` is the provider the Rem's work uses without a swap. Only a failure on
        it, or on the fallback standing in for it, counts; a task that names another
        provider of its own changes nothing. Returns the swap the failed work should run
        on, or None when there is no fallback left (self-work for that Rem is stopped then)
        or nothing applied.

        One outage is one lapse: while the stop it ended in holds, a failure of the Rem's
        own provider swaps nothing and says nothing, so a task retrying on it settles as
        it would without fallbacks instead of cycling through them again.

        The current swap and stop are read under the lock that writes them, so failures
        arriving together swap once and count once against the stop's wait.
        """
        with self._lock:
            return self._failed(rem_id, provider, model, cause, primary, task)

    def _failed(
        self, rem_id: str | None, provider: str, model: str, cause: str, primary: str, task: str
    ) -> dict[str, Any] | None:
        """``failed`` with its lock held."""
        identity = rem_id or rems.DEFAULT_ID
        clock = self.clock()
        current = self.active(identity)
        on_fallback = current is not None and current["provider"] == provider
        if provider != primary and not on_fallback:
            return None
        if current is not None and on_fallback:
            # The fallback's own entry, not the model its turn resolved to: a blank model
            # runs as "cli-default" or the app's default, and must still match its entry.
            model = str(current.get("model") or "")
        elif current is not None:
            # A turn on the Rem's provider that began before the swap: the swap stands in
            # already, so the work moves to it without a second swap or message.
            return current
        elif self.stopped(identity, primary):
            return None
        model = "" if model == "cli-default" else model
        with self.store.connect() as db:
            state = self.store.setting(db, STATE_SETTING)
            entry = dict(state.get(identity) or {})
            if not on_fallback:
                # A new lapse of the Rem's own provider starts a fresh list.
                entry["tried"] = []
            tried = [dict(item) for item in entry.get("tried") or [] if isinstance(item, dict)]
            tried.append({"provider": provider, "model": model, "cause": cause})
            listed = read_list(db, self.store, identity)
            chosen = next(
                (item for item in listed if self._usable(item, tried, primary, current)), None
            )
            if chosen is not None:
                swap = {
                    "provider": chosen["provider"],
                    "model": chosen["model"],
                    "from_provider": primary,
                    "cause": cause,
                    "since": clock.isoformat(),
                    "until": (clock + SWAP_DURATION).isoformat(),
                }
                entry.update(active=swap, tried=tried)
                entry.pop("stopped", None)
                state[identity] = entry
                self._write(db, state)
                self._say(db, identity, self._swap_text(identity, swap, provider, task))
                log.info(
                    "Rem %s swaps from %s to fallback %s (%s)",
                    identity,
                    provider,
                    chosen["provider"],
                    cause,
                )
                return swap
            saved = entry.get("stopped")
            old: dict[str, Any] = saved if isinstance(saved, dict) else {}
            strikes = int(old.get("strikes") or 0) + 1 if old.get("provider") == primary else 1
            # Doubling past STOP_RECHECK_MAX changes nothing, and a large power overflows.
            wait = min(STOP_RECHECK * (2 ** min(strikes - 1, 8)), STOP_RECHECK_MAX)
            stop = {
                "provider": primary,
                # What broke the Rem's own provider, the first entry of this lapse.
                "cause": str(tried[0].get("cause") or cause),
                "since": clock.isoformat(),
                "retry_at": (clock + wait).isoformat(),
                "strikes": strikes,
                "tried": [entry_name(item) for item in tried[1:]],
            }
            entry.pop("active", None)
            entry.update(stopped=stop, tried=[])
            state[identity] = entry
            self._write(db, state)
            if not old or old.get("provider") != primary or on_fallback:
                self._say(db, identity, stop_line(stop, clock))
        log.info("Rem %s's self-work stops: %s failed (%s)", identity, primary, cause)
        return None

    def _usable(
        self,
        item: Mapping[str, Any],
        tried: list[dict[str, Any]],
        primary: str,
        current: Mapping[str, Any] | None,
    ) -> bool:
        """Whether a fallback may stand in now: not tried in this lapse, nor signed out.

        A provider whose sign-in ran out or whose app is missing is out with every model;
        after an outage or maintenance only the same provider and model is. The fallback
        standing in now is never picked again.
        """
        provider = str(item["provider"])
        if provider == primary and not item.get("model"):
            return False
        if current is not None and (provider, str(item.get("model") or "")) == (
            str(current.get("provider")),
            str(current.get("model") or ""),
        ):
            return False
        if self.held(provider):
            return False
        for failed in tried:
            if failed["provider"] != provider:
                continue
            whole = failed["cause"] in {"signed_out", "not_installed"}
            if whole or str(failed.get("model") or "") == str(item.get("model") or ""):
                return False
        return True

    def _swap_text(self, rem_id: str, swap: Mapping[str, Any], broke: str, task: str) -> str:
        what = f" I'm trying “{task}” again on it." if task else ""
        why = CAUSE_TEXT.get(str(swap["cause"]), "it broke")
        return (
            f"{provider_label(broke)} failed because {why}, "
            f"so I'm using fallback {entry_name(swap)} for the next "
            f"{int(SWAP_DURATION.total_seconds() // 3600)} hours.{what} Press “{STOP_BUTTON}” "
            f"above the chat or in my settings to go back to "
            f"{provider_label(str(swap['from_provider']))} sooner."
        )

    def _say(self, db: sqlite3.Connection, rem_id: str, text: str) -> None:
        self.store.message(
            db, text, identity=f"provider-fallback-{uuid4().hex}", **rems.tag(rem_id)
        )

    def stop_using(self, rem_id: str | None) -> bool:
        """The user's "Stop using fallback model": the Rem's work goes back to its provider.

        Queued tasks run on the Rem's own provider from their next turn; a turn running on
        the fallback finishes there. Returns whether a swap was ending.
        """
        return self._end(rem_id or rems.DEFAULT_ID, by_user=True)

    def _end(self, identity: str, *, by_user: bool) -> bool:
        with self._lock, self.store.connect() as db:
            state = self.store.setting(db, STATE_SETTING)
            entry = dict(state.get(identity) or {})
            swap = entry.pop("active", None)
            if not isinstance(swap, dict):
                return False
            entry["tried"] = []
            state[identity] = entry
            self._write(db, state)
            back = provider_label(str(swap.get("from_provider") or ""))
            self._say(
                db,
                identity,
                f"Stopped using fallback {entry_name(swap)}; my work is back on {back}."
                if by_user
                else f"My {int(SWAP_DURATION.total_seconds() // 3600)} hours on fallback "
                f"{entry_name(swap)} are up, so my work is back on {back}.",
            )
        log.info("Rem %s is back on its own provider (%s)", identity, "user" if by_user else "time")
        return True

    def tick(self) -> None:
        """End every swap whose time is up, saying so once."""
        clock = self.clock()
        for identity, entry in list(self.state.items()):
            swap = entry.get("active")
            if isinstance(swap, dict):
                until = stored_instant(swap.get("until"))
                if until is None or until <= clock:
                    self._end(identity, by_user=False)

    def recovered(self, provider: str) -> None:
        """A call to ``provider`` answered: every Rem stopped for it may start work again."""
        if not any(
            isinstance(e.get("stopped"), dict) and e["stopped"].get("provider") == provider
            for e in self.state.values()
        ):
            return
        self._clear_stops(lambda identity, stop: stop.get("provider") == provider)

    def resume(self, rem_id: str | None, db: sqlite3.Connection | None = None) -> None:
        """The user turned the Rem's self-work on or asked it to start now.

        Pass ``db`` from inside a write that is open already.
        """
        identity = rem_id or rems.DEFAULT_ID
        if isinstance((self.state.get(identity) or {}).get("stopped"), dict):
            self._clear_stops(lambda who, stop: who == identity, db)

    def _clear_stops(
        self,
        matches: Callable[[str, dict[str, Any]], bool],
        db: sqlite3.Connection | None = None,
    ) -> None:
        with self._lock:
            if db is not None:
                self._clear_in(db, matches)
                return
            with self.store.connect() as own:
                self._clear_in(own, matches)

    def _clear_in(
        self, db: sqlite3.Connection, matches: Callable[[str, dict[str, Any]], bool]
    ) -> None:
        state = self.store.setting(db, STATE_SETTING)
        changed = False
        for identity, entry in state.items():
            stop = entry.get("stopped") if isinstance(entry, dict) else None
            if isinstance(stop, dict) and matches(str(identity), stop):
                entry.pop("stopped")
                changed = True
        if changed:
            self._write(db, state)
