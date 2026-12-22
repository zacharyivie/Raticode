"""Provider sign-ins that ran out: Rem's runs wait for the user to sign in again.

A worker turn whose provider says its sign-in expired, such as Claude Code's "this login
reached its time limit … Run `claude auth login`", can't pass until the user signs in.
Blocking the run made Auto mode use up its restarts on it in seconds (11 Dec), so the
run goes back to the queue instead and RemHome marks the provider signed out here.

While the mark holds, no queued run on that provider starts and self-work starts no new
work on it. Rem posts one chat notice per lapse, pointing to the provider's Sign in
button. The mark clears on the next call to that provider that answers on the sign-in
the mark is for, and its hold lifts when a call on another sign-in answers or when a
sign-in check finds the provider signed in again: the account's or the default sign-in's
own status command (``claude auth status`` for Claude Code), run every CHECK_SECONDS
while a mark is set. The providers refresh can't tell an expired login from a working
one (provider_capabilities only reads "not logged in"), so it isn't used.

A check that can't tell (no status command for that sign-in) lets the hold lapse after
HOLD, so the next queued run tries the provider once more. A failure then holds again
in the same lapse, without a second notice.

A sign-in that still works but ends within provider_accounts.SIGN_IN_ENDING_SOON gets one
notice too, before it ends: the providers refresh (the default sign-in) and each account's
status check note its end date, and the next tick posts one notice per sign-in and end
date, kept in the ``sign_in_end_notices`` setting. Signing in again gives a new end date.

A check that finds the provider signed in lifts the hold but keeps the lapse (for
LAPSE_MEMORY), since only a call that answers proves the sign-in works. A turn that still
fails to sign in after such a check is in the same lapse, so Rem posts no second notice,
and ``mark`` reports it: RemHome stops a run after MAX_DISPUTED_WAITS of those, so a check
and a provider that disagree can't keep a run failing and retrying forever.

A call that answers on another sign-in (another account, or Rem's own replies, whose
account the answer doesn't name) works the same way: it lifts the hold and keeps the
lapse. Marks are per provider but sign-ins are per account, so before 12 Dec any answer
cleared the mark, and a task on an expired account retried forever while Rem's chat kept
answering on the default sign-in, posting a new notice each time. A failure on a
different account than the lapse's starts a lapse of its own, with its own notice.
"""

from __future__ import annotations

import sqlite3
import subprocess
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from gofer.core import provider_accounts as accounts
from gofer.core.provider_groups import provider_label
from gofer.rattish.provider_fallback import availability_reason
from gofer.ui import turn_failures
from gofer.ui.rem_home_models import run_provider
from gofer.utils.instants import stored_instant
from gofer.utils.logging import get_logger

if TYPE_CHECKING:
    from gofer.ui.rem_home_store import RemHomeStore

log = get_logger(__name__)

SETTING = "provider_sign_ins"
# The end date each sign-in's ending-soon notice was posted for, by "provider:account".
ENDING_SETTING = "sign_in_end_notices"
# How long a mark holds new starts when no check has said the provider is still signed out.
HOLD = timedelta(minutes=30)
# How often RemHome checks the sign-in of a provider marked signed out.
CHECK_SECONDS = 120.0
# How long a lapse a sign-in check cleared stays the same lapse, for its notice.
LAPSE_MEMORY = timedelta(hours=6)
# How many times one run goes back to waiting after a check said the provider was signed
# in but its turn still failed to sign in; one more stops the run.
MAX_DISPUTED_WAITS = 3

# Answers True (signed in), False (signed out) or None (can't tell) for a provider and an
# account name ("" for the default sign-in).
SignInCheck = Callable[[str, str, Path], bool | None]


def wait_label(provider: str) -> str:
    """What a run waiting for the sign-in shows."""
    return f"Waiting for you to sign in to {provider_label(provider)} again"


def hold_line(provider: str) -> str:
    """Self-work's status line while it holds new work for the sign-in."""
    name = provider_label(provider)
    return (
        f"Holding new work: {name} needs you to sign in again. Use Sign in in "
        f"Settings > Providers > {name}; work starts again once the sign-in works."
    )


def _sign_in_button(name: str, account: str) -> str:
    """Where the user signs in again: the account's row or the provider's own button."""
    row = f" on the “{account}” row" if account else ""
    return f"the Sign in button{row} in Settings > Providers > {name}"


def notice_text(provider: str, account: str) -> str:
    """Rem's one chat notice for a lapse."""
    name = provider_label(provider)
    which = f"the “{account}” {name} account's sign-in" if account else f"{name}'s sign-in"
    where = _sign_in_button(name, account)
    return (
        f"{which[0].upper()}{which[1:]} ran out, so tasks that use {name} wait instead of "
        f"failing, and self-work starts nothing new on it. Sign in again with {where}. "
        "The waiting tasks start once the sign-in works."
    )


def end_date(expires_at: str) -> str:
    """A sign-in's end in this computer's time, such as "Sun, Dec 13 at 2:05 PM"."""
    ends = stored_instant(expires_at)
    if ends is None:
        return expires_at
    local = ends.astimezone()
    clock = local.strftime("%I:%M %p").lstrip("0")
    return f"{local:%a}, {local:%b} {local.day} at {clock}"


def ending_text(provider: str, account: str, expires_at: str) -> str:
    """Rem's one chat notice for a sign-in that ends soon."""
    name = provider_label(provider)
    which = f"The “{account}” {name} account's sign-in" if account else f"{name}'s sign-in"
    where = _sign_in_button(name, account)
    return (
        f"{which} ends {end_date(expires_at)}. Sign in again before then with {where}, "
        f"so tasks and self-work that use it don't stop when it ends."
    )


def disputed_text(provider: str) -> str:
    """Why a run stopped once its sign-in check and its provider kept disagreeing."""
    name = provider_label(provider)
    return (
        f"{name}'s sign-in check says it is signed in, {turn_failures.SIGN_IN_DISPUTED} "
        f"after {MAX_DISPUTED_WAITS} waits. Sign in again in Settings > Providers > {name}, "
        "then ask me to continue."
    )


def failed_provider(run: dict[str, Any]) -> str:
    """The provider whose sign-in a run's last turn failed on."""
    turns = run.get("turns") or []
    return str((turns[-1] if turns else {}).get("provider") or run_provider(run))


def failure_signed_out(texts: list[str]) -> bool:
    """Whether a provider failure's texts say its sign-in expired or was refused."""
    return any(availability_reason(text) == "signed_out" for text in texts)


def _ended(expires_at: Any, clock: datetime) -> bool:
    """Whether a sign-in end date has passed; an unreadable one counts as ended."""
    ends = stored_instant(str(expires_at))
    return ends is None or ends <= clock


def _forgotten(mark: dict[str, Any], clock: datetime) -> bool:
    """Whether a mark whose hold lifted is past LAPSE_MEMORY, so its lapse is over."""
    lifted = mark.get("cleared_by_check")
    if not lifted:
        return False
    try:
        return clock - datetime.fromisoformat(str(lifted)) >= LAPSE_MEMORY
    except ValueError:
        return True


def signed_in_now(provider: str, account: str, data_dir: Path) -> bool | None:
    """Ask the provider's CLI whether the sign-in works again; None when it can't tell."""
    adapter = accounts.account_adapter(provider)
    if adapter is None:
        return None
    try:
        if account:
            profile = accounts.get_account(account, data_dir, provider)
            status = accounts.account_status(profile, data_dir=data_dir, refresh=True)
        else:
            status = accounts.default_status(adapter)
    except (accounts.AccountError, OSError, ValueError, TypeError, subprocess.SubprocessError):
        return None
    state = status.get("state")
    if state == accounts.SIGNED_IN:
        return True
    return False if state == accounts.NEEDS_SIGN_IN else None


class SignIns:
    """RemHome's per-provider signed-out marks, kept in the ``provider_sign_ins`` setting.

    A copy stays in memory, so the queue's checks and each answered call read no database.
    """

    def __init__(self, store: RemHomeStore, data_dir: Path) -> None:
        self.store = store
        self.data_dir = data_dir
        self.check: SignInCheck = signed_in_now
        self.next_check = 0.0
        self._checking: threading.Thread | None = None
        self._lock = threading.Lock()
        with store.read() as db:
            saved = store.setting(db, SETTING)
        self.marks: dict[str, dict[str, Any]] = {
            str(k): dict(v) for k, v in saved.items() if isinstance(v, dict)
        }

    def held(self, provider: str) -> bool:
        """Whether new starts on the provider wait for its sign-in now."""
        mark = self.marks.get(provider)
        if mark is None or mark.get("cleared_by_check"):
            return False
        try:
            until = datetime.fromisoformat(str(mark.get("hold_until")))
        except ValueError:
            return True
        return until > datetime.now(UTC)

    def lapse(self, provider: str) -> str:
        """When the provider's current lapse began, or "" when it has no mark."""
        return str((self.marks.get(provider) or {}).get("since") or "")

    def mark(self, provider: str, account: str) -> bool:
        """Mark the provider signed out; the first mark of a lapse posts Rem's notice.

        Returns whether a sign-in check had found the provider signed in since the last
        mark, so this failure contradicts it.
        """
        clock = datetime.now(UTC)
        with self._lock, self.store.connect() as db:
            marks = self.store.setting(db, SETTING)
            mark = marks.get(provider)
            disputed = False
            if isinstance(mark, dict) and mark.get("cleared_by_check"):
                try:
                    cleared = datetime.fromisoformat(str(mark["cleared_by_check"]))
                except ValueError:
                    cleared = clock - LAPSE_MEMORY
                # Only the sign-in the lapse is for: another account failing is its own.
                same = str(mark.get("account") or "") == account
                disputed = same and clock - cleared < LAPSE_MEMORY
                mark = mark if disputed else None
            fresh = not isinstance(mark, dict)
            if fresh:
                mark = {"since": clock.isoformat(), "account": account}
                self.store.message(
                    db,
                    notice_text(provider, account),
                    identity=f"sign-in-{provider}-{uuid4().hex}",
                )
            assert isinstance(mark, dict)
            mark.pop("cleared_by_check", None)
            mark["hold_until"] = (clock + HOLD).isoformat()
            marks[provider] = mark
            self.store.set_setting(db, SETTING, marks)
            self.marks = {str(k): dict(v) for k, v in marks.items() if isinstance(v, dict)}
        if fresh:
            log.info("%s's sign-in ran out; Rem holds its work until it works again", provider)
        return disputed

    def post_ending_notices(self) -> None:
        """Post one notice per sign-in a status check found ending soon, once per end date."""
        ends = accounts.take_sign_in_ends()
        if not ends:
            return
        clock = datetime.now(UTC)
        with self._lock, self.store.connect() as db:
            sent = self.store.setting(db, ENDING_SETTING)
            for (provider, account), expires in sorted(ends.items()):
                key = f"{provider}:{account}"
                if sent.get(key) == expires:
                    continue
                sent[key] = expires
                self.store.message(
                    db,
                    ending_text(provider, account, expires),
                    identity=f"sign-in-ends-{provider}-{uuid4().hex}",
                )
                log.info("A %s sign-in ends %s; Rem posted a notice", provider, expires)
            # An end date that passed can't be noted again, so its entry can go.
            self.store.set_setting(
                db, ENDING_SETTING, {k: v for k, v in sent.items() if not _ended(v, clock)}
            )

    def answered(self, provider: str, account: str | None = None) -> None:
        """A call to the provider answered on ``account`` ("" the default sign-in, None not known).

        Only an answer on the sign-in the mark is for proves that sign-in works, so only it
        clears the mark. Any other answer lifts the hold and keeps the lapse, as a sign-in
        check that finds the provider signed in does (see the module notes).
        """
        mark = self.marks.get(provider)
        if mark is None:
            return
        clock = datetime.now(UTC)
        proves = account is not None and account == str(mark.get("account") or "")
        if not proves and mark.get("cleared_by_check") and not _forgotten(mark, clock):
            return
        with self._lock, self.store.connect() as db:
            marks = self.store.setting(db, SETTING)
            saved = marks.get(provider)
            if not isinstance(saved, dict):
                marks.pop(provider, None)
                self.marks.pop(provider, None)
                return
            cleared = proves or _forgotten(saved, clock)
            if cleared:
                marks.pop(provider)
            elif not saved.get("cleared_by_check"):
                saved["cleared_by_check"] = clock.isoformat()
            self.store.set_setting(db, SETTING, marks)
            self.marks = {str(k): dict(v) for k, v in marks.items() if isinstance(v, dict)}
        if cleared:
            log.info("%s is signed in again; Rem starts its waiting work", provider)
        else:
            log.info("Another %s sign-in answered; Rem tries the waiting work once more", provider)

    def _checked(self, provider: str, signed_in: bool) -> None:
        """A check's answer: signed in lifts the hold and keeps the lapse, out holds on."""
        clock = datetime.now(UTC)
        with self._lock, self.store.connect() as db:
            marks = self.store.setting(db, SETTING)
            mark = marks.get(provider)
            if not isinstance(mark, dict) or mark.get("cleared_by_check"):
                return
            if signed_in:
                mark["cleared_by_check"] = clock.isoformat()
            else:
                mark["hold_until"] = (clock + HOLD).isoformat()
            self.store.set_setting(db, SETTING, marks)
            self.marks = {str(k): dict(v) for k, v in marks.items() if isinstance(v, dict)}
        if signed_in:
            log.info("%s's sign-in check says it is signed in; Rem tries its work again", provider)

    def _held_marks(self) -> dict[str, dict[str, Any]]:
        return {k: v for k, v in self.marks.items() if not v.get("cleared_by_check")}

    def check_all(self) -> None:
        """Check the sign-in of every provider held for one, once."""
        for provider, mark in self._held_marks().items():
            found = self.check(provider, str(mark.get("account") or ""), self.data_dir)
            if found is not None:
                self._checked(provider, found)

    def tick(self, monotonic: float) -> None:
        """Post sign-in end notices; start a sign-in check when due and a provider is held."""
        try:
            self.post_ending_notices()
        except (sqlite3.Error, OSError) as exc:
            log.warning("Couldn't post a sign-in end notice (%s)", type(exc).__name__)
        if not self._held_marks() or monotonic < self.next_check:
            return
        if self._checking is not None and self._checking.is_alive():
            return
        self.next_check = monotonic + CHECK_SECONDS

        def run() -> None:
            try:
                self.check_all()
            except Exception as exc:  # noqa: BLE001 - a failed check leaves the marks as they are.
                log.warning("Couldn't check a provider's sign-in (%s)", type(exc).__name__)

        self._checking = threading.Thread(target=run, name="rem-sign-in-check", daemon=True)
        self._checking.start()
