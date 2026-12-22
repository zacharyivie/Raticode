"""Shared usage dashboard with independent, bounded provider refreshes."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from gofer.core.provider_capabilities import CLI_PROVIDERS
from gofer.core.provider_profiles import load_provider_profiles
from gofer.core.provider_usage import provider_usage_placeholder
from gofer.core.turn_context import safe_standing_parts
from gofer.core.usage_allowance_history import record_allowance_readings, with_weekly_burndown
from gofer.core.usage_credentials import usage_credential_revision
from gofer.core.usage_history import resolve_range, usage_history
from gofer.core.usage_ledger import now_iso, profile_usage_identity, usage_db
from gofer.utils.paths import get_data_dir

REFRESH_INTERVAL_SECONDS = 60
STALE_SECONDS = 900
# Allowances are kept current without opening Settings → Usage.
BACKGROUND_REFRESH_SECONDS = 600
BACKGROUND_START_DELAY_SECONDS = 15
# Provider activity changes its allowance; refresh once a burst of turns settles.
ACTIVITY_DELAY_SECONDS = 30
ACTIVITY_REFRESH_SECONDS = 120
# Claude Code turns report the account's windows for free. While those readings are
# this recent, polling would only add load to Claude's rate-limited usage endpoint.
CLAUDE_ACTIVITY_FRESH_SECONDS = 300
_refresh_lock = threading.Lock()
_refreshing: set[str] = set()
_background_lock = threading.Lock()
_background: dict[str, tuple[threading.Event, set[str]]] = {}
logger = logging.getLogger(__name__)


def _key(data_dir: Path | None) -> str:
    return str((data_dir or get_data_dir()).resolve())


def _accounts(data_dir: Path | None) -> list[dict[str, Any]]:
    accounts: list[dict[str, Any]] = [
        {"id": provider, "provider": provider, "profile": None} for provider in CLI_PROVIDERS
    ]
    accounts.extend(
        {"id": provider, "provider": provider, "profile": None}
        for provider in ("openai_api", "anthropic_api")
    )
    for name, profile in load_provider_profiles(data_dir).items():
        # Configuration changes invalidate snapshots without exposing secret values.
        accounts.append(
            {
                "id": profile_usage_identity(name, data_dir),
                "provider": profile.subscription,
                "profile": name,
            }
        )
    for account in accounts:
        account["credential_revision"] = usage_credential_revision(
            account["provider"], account["profile"], data_dir=data_dir
        )
    return accounts


def _age(timestamp: str | None) -> float:
    try:
        return (datetime.now(UTC) - datetime.fromisoformat(str(timestamp))).total_seconds()
    except (ValueError, TypeError):
        return float("inf")


def _measured_activity(
    limits: list[Any], identity: dict[str, Any]
) -> dict[str, tuple[str, dict[str, Any]]]:
    """Newest measured Claude window per id, from any model's recent turns."""
    measured: dict[str, tuple[str, dict[str, Any]]] = {}
    if identity["provider"] != "claude_code" or identity["credential_revision"]:
        # A saved reporting token can name a different account from Claude Code's.
        return measured
    for limit in limits:
        if limit["provider"] != "claude_code" or limit["profile"] != (
            identity["id"] if identity["profile"] else ""
        ):
            continue
        for window in json.loads(limit["windows"]):
            if isinstance(window.get("used"), int | float) and window.get("id") not in measured:
                measured[window["id"]] = (limit["observed_at"], window)
    return measured


def _with_activity(
    row: dict[str, Any], measured: dict[str, tuple[str, dict[str, Any]]]
) -> dict[str, Any]:
    """Overlay windows from turns that are newer than the last polled reading."""
    newer = {
        key: (observed, window)
        for key, (observed, window) in measured.items()
        if not row.get("windows") or _age(observed) < _age(row.get("observed_at"))
    }
    if not newer:
        return row
    windows = {window["id"]: window for window in row.get("windows", [])}
    for key, (_, window) in newer.items():
        windows[key] = {**windows.get(key, {}), **window}
    polled = bool(row.get("windows"))
    return {
        **row,
        "windows": list(windows.values()),
        "observed_at": min((observed for observed, _ in newer.values()), key=_age),
        "status": "available",
        "source": row.get("source") if polled else "Claude Code activity",
        "reason": "Updated from Claude Code activity in Raticode."
        if polled
        else "From Claude Code activity in Raticode. Refresh for model-specific limits.",
    }


# Settings › Usage's two tabs, which the desktop reads apart so each shows as soon as it's
# ready: "allowance" (each account's allowance, the same for every period) and "tokens"
# (the period's token use, cost, verified work and standing parts).
USAGE_SECTIONS = ("allowance", "tokens")


def usage_sections(value: str | None) -> tuple[str, ...]:
    """The sections a comma-separated ``sections`` query names; all of them when empty."""
    if not value:
        return USAGE_SECTIONS
    named = tuple(part.strip() for part in value.split(",") if part.strip())
    unknown = [part for part in named if part not in USAGE_SECTIONS]
    if unknown or not named:
        raise ValueError(f"Unknown usage section. Use {' or '.join(USAGE_SECTIONS)}.")
    return tuple(section for section in USAGE_SECTIONS if section in named)


def usage_overview(
    data_dir: Path | None = None,
    *,
    days: int | None = None,
    period: str | None = None,
    start: str | None = None,
    end: str | None = None,
    tz: str | None = None,
    sections: tuple[str, ...] = USAGE_SECTIONS,
) -> dict[str, Any]:
    """Allowances per provider account and Raticode's own token use for one period.

    ``period`` is 24h, 7d, 30d, 3mo, 6mo, 1y, 5y, all or custom (with ``start`` and
    ``end`` dates); ``days`` is the older form. Raises UsageRangeError, a ValueError.
    ``sections`` (USAGE_SECTIONS) leaves out the parts a caller doesn't show.
    """
    window = resolve_range(period=period, days=days, start=start, end=end, tz=tz)
    overview: dict[str, Any] = {"scope": "device", "days": window.days, "observed_at": now_iso()}
    if "allowance" in sections:
        # Each account's weekly window as a chart of its own readings, with its pace.
        overview["accounts"] = with_weekly_burndown(allowance_accounts(data_dir), data_dir)
    if "tokens" in sections:
        overview.update(usage_history(data_dir, window))
        overview["api_cost"] = _api_cost(data_dir, window)
        # How often Rem's tickets passed review on their own in this period.
        overview["verified_work"] = _verified_work(data_dir, window)
        # The parts of Rem's prompts that repeat every turn and sent the most text.
        overview["standing_parts"] = safe_standing_parts(data_dir)
    return overview


def _verified_work(data_dir: Path | None, window: Any) -> dict[str, Any] | None:
    """Usage › Verified work; None when Rem's records can't be read, so the rest still shows."""
    from gofer.ui.rem_verified_work import verified_work

    try:
        return verified_work(data_dir, window)
    except Exception as exc:
        logger.warning("Could not work out verified work (%s)", type(exc).__name__)
        return None


def allowance_accounts(data_dir: Path | None = None) -> list[dict[str, Any]]:
    """Each provider account's current allowance row, as Settings > Usage shows it.

    Combines the last polled reading with newer windows that turns reported. A row
    whose reading is old or past a reset time is ``stale``.
    """
    with usage_db(data_dir) as db:
        snapshots = {
            row["id"]: json.loads(row["payload"])
            for row in db.execute("SELECT id, payload FROM usage_snapshots")
        }
        limits = db.execute("SELECT * FROM usage_rate_limits ORDER BY observed_at DESC").fetchall()
    accounts = []
    for identity in _accounts(data_dir):
        row = snapshots.get(
            identity["id"],
            provider_usage_placeholder(identity["provider"], identity["profile"]),
        )
        if row.get("credential_revision", "") != identity["credential_revision"]:
            row = provider_usage_placeholder(identity["provider"], identity["profile"])
        row = _with_activity(row, _measured_activity(limits, identity))
        captured = [
            limit
            for limit in limits
            if limit["provider"] == identity["provider"]
            and limit["profile"] == (identity["id"] if identity["profile"] else "")
        ]
        # A complete polled snapshot takes precedence over partial activity events.
        # Manual reporting credentials can name a different account from inference.
        activity_source = row.get("source") in {
            "Claude rate-limit events",
            "Response rate-limit headers",
        }
        if (
            captured
            and (not row.get("windows") or activity_source)
            and not identity["credential_revision"]
        ):
            windows = [window for limit in captured for window in json.loads(limit["windows"])]
            expired = any(_age(w.get("resets_at")) >= 0 for w in windows if w.get("resets_at"))
            expired = expired or any(
                _age(limit["observed_at"]) > STALE_SECONDS for limit in captured
            )
            event_source = identity["provider"] == "claude_code"
            row = {
                **row,
                "windows": windows,
                "observed_at": captured[0]["observed_at"],
                "source": "Claude rate-limit events"
                if event_source
                else "Response rate-limit headers",
                "status": "stale" if expired else "available",
                "reason": (
                    "Partial limit events from Claude activity. Other account limits may apply."
                    if event_source
                    else "Limits from the last API response. Refreshed by API activity."
                ),
            }
        reset_passed = any(
            _age(window.get("resets_at")) >= 0
            for window in row.get("windows", [])
            if window.get("resets_at")
        )
        if row.get("status") == "available" and (
            _age(row.get("observed_at")) > STALE_SECONDS or reset_passed
        ):
            row = {**row, "status": "stale", "reason": "Refresh to update this reading."}
        accounts.append({**row, **identity})
    return accounts


def _api_cost(data_dir: Path | None, window: Any) -> dict[str, Any]:
    """The period's estimated cost at API list prices."""
    from gofer.core.usage_cost import estimate_api_cost, period_cost_groups

    root = data_dir or get_data_dir()
    key = (str(root), window.key, window.zone_name, window.start_date, window.end_date)
    return estimate_api_cost(period_cost_groups(root, key, window.start, window.end))


async def refresh_usage(
    data_dir: Path | None = None,
    *,
    days: int | None = None,
    query: dict[str, Any] | None = None,
    providers: set[str] | None = None,
    min_age: float = REFRESH_INTERVAL_SECONDS,
    explicit: bool = False,
) -> dict[str, Any]:
    from gofer.core.provider_usage import CLI_REFRESH_TIMEOUT_SECONDS, refresh_provider_usage

    # HTTP handlers have separate event loops; a threading guard coalesces them.
    key = _key(data_dir)
    period = {"days": days, **(query or {})}
    # A bad period is refused before any provider is asked.
    resolve_range(**{k: v for k, v in period.items() if k != "sections"})
    with _refresh_lock:
        busy = key in _refreshing
        if not busy:
            _refreshing.add(key)
    if busy:
        return {**usage_overview(data_dir, **period), "refreshing": True}
    try:
        # The rows as shown now, without their charts, to fall back on when a read fails.
        previous = {row["id"]: row for row in allowance_accounts(data_dir)}
        with usage_db(data_dir) as db:
            checked = {
                row["id"]: (row["checked_at"], json.loads(row["payload"]))
                for row in db.execute("SELECT id, checked_at, payload FROM usage_snapshots")
            }
            limits = db.execute(
                "SELECT * FROM usage_rate_limits ORDER BY observed_at DESC"
            ).fetchall()

        async def refresh(identity: dict[str, Any]) -> None:
            stamp, snapshot = checked.get(identity["id"], (None, {}))
            if providers is not None and identity["provider"] not in providers:
                return
            if (
                snapshot.get("credential_revision", "") == identity["credential_revision"]
                and _age(stamp) < min_age
            ):
                return
            # Honor provider back-off. A user can retry other failures, never a 429.
            if _age(snapshot.get("retry_at")) < 0 and (
                not explicit or snapshot.get("rate_limited")
            ):
                return
            activity = _measured_activity(limits, identity)
            if activity and min(_age(observed) for observed, _ in activity.values()) < (
                CLAUDE_ACTIVITY_FRESH_SECONDS
            ):
                return
            try:
                row = await asyncio.wait_for(
                    refresh_provider_usage(
                        identity["provider"],
                        identity["profile"],
                        data_dir=data_dir,
                    ),
                    timeout=CLI_REFRESH_TIMEOUT_SECONDS + 5,
                )
            except Exception as exc:
                # Provider stderr and HTTP bodies can contain credentials: type only.
                logger.info(
                    "Usage refresh for %s failed (%s)", identity["provider"], type(exc).__name__
                )
                row = {
                    "status": "error",
                    "reason": "Could not refresh usage. Try again shortly.",
                    "windows": [],
                    "observed_at": None,
                }
            if (
                usage_credential_revision(
                    identity["provider"], identity["profile"], data_dir=data_dir
                )
                != identity["credential_revision"]
            ):
                return
            retry: dict[str, Any] = {}
            if isinstance(seconds := row.pop("retry_after_seconds", None), int):
                retry = {
                    "retry_at": (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat(),
                    "rate_limited": row.pop("rate_limited", False) is True,
                }
            old = previous.get(identity["id"], {})
            if (
                row.get("status") != "available"
                and old.get("windows")
                and old.get("credential_revision", "") == identity["credential_revision"]
            ):
                row = {
                    **old,
                    "status": "stale",
                    "reason": row.get("reason"),
                    "refresh_status": row.get("status"),
                }
            # A retry time belongs only to the attempt that produced it.
            row = {k: v for k, v in row.items() if k not in {"retry_at", "rate_limited"}}
            row = {**row, **retry, **identity}
            with usage_db(data_dir, write=True) as db:
                db.execute(
                    "INSERT OR REPLACE INTO usage_snapshots VALUES (?, ?, ?)",
                    (identity["id"], json.dumps(row), now_iso()),
                )
                if row.get("status") == "available":
                    # The history keeps this reading when it differs from the last one.
                    record_allowance_readings(
                        db,
                        identity["provider"],
                        identity["id"] if identity["profile"] else "",
                        row.get("windows") or [],
                        row.get("observed_at"),
                    )

        identities = _accounts(data_dir)
        await asyncio.gather(*(refresh(identity) for identity in identities))
        # If settings were saved while a provider was in flight, fetch that new
        # account before completing this refresh. Never keep the old allowance.
        revisions = {row["id"]: row["credential_revision"] for row in identities}
        changed = [
            row
            for row in _accounts(data_dir)
            if revisions.get(row["id"]) != row["credential_revision"]
        ]
        await asyncio.gather(*(refresh(identity) for identity in changed))
        try:
            from gofer.core.usage_alerts import check_limit_alerts

            # New readings, polled or from recent turns, may have crossed an alert level.
            await check_limit_alerts(data_dir)
        except Exception as exc:
            # An alert must never fail the refresh; the reading is already saved.
            logger.warning("Usage limit alerts failed (%s)", type(exc).__name__)
        return usage_overview(data_dir, **period)
    finally:
        with _refresh_lock:
            _refreshing.discard(key)


def notify_usage_activity(provider: str, data_dir: Path | None = None) -> None:
    """Ask the background refresher, when running, to re-read this provider soon."""
    with _background_lock:
        registered = _background.get(_key(data_dir))
        if registered is not None:
            registered[1].add(provider)
            registered[0].set()


def start_background_refresh(data_dir: Path | None = None) -> Callable[[], None]:
    """Refresh allowances periodically and after provider activity; returns a stopper."""
    key = _key(data_dir)
    wake, stop = threading.Event(), threading.Event()
    active: set[str] = set()
    with _background_lock:
        _background[key] = (wake, active)

    def run(**options: Any) -> None:
        try:
            asyncio.run(refresh_usage(data_dir, **options))
        except Exception as exc:
            # Provider failures are already per-account rows; never log secrets.
            logger.warning("Background usage refresh failed (%s)", type(exc).__name__)

    def loop() -> None:
        if stop.wait(BACKGROUND_START_DELAY_SECONDS):
            return
        run()
        while not stop.is_set():
            if not wake.wait(BACKGROUND_REFRESH_SECONDS):
                run()
                continue
            if stop.wait(ACTIVITY_DELAY_SECONDS):
                return
            with _background_lock:
                wake.clear()
                providers = set(active)
                active.clear()
            run(providers=providers, min_age=ACTIVITY_REFRESH_SECONDS)

    thread = threading.Thread(target=loop, name="raticode-usage-refresh", daemon=True)
    thread.start()

    def stopper() -> None:
        stop.set()
        wake.set()
        with _background_lock:
            if _background.get(key, (None,))[0] is wake:
                del _background[key]

    return stopper


def window_used_percent(window: dict[str, Any]) -> float | None:
    """How full one stored rate-limit window is, 0 to 100, or None when it can't be told."""
    if window.get("unlimited") is True:
        return None
    if window.get("status") == "rejected":
        return 100.0

    def number(key: str) -> float | None:
        value = window.get(key)
        if isinstance(value, int | float) and not isinstance(value, bool) and value >= 0:
            return float(value)
        return None

    used, limit, remaining = number("used"), number("limit"), number("remaining_percent")
    if window.get("unit") == "percent" and used is not None:
        return min(100.0, used)
    if remaining is not None:
        return max(0.0, 100.0 - min(100.0, remaining))
    if used is not None and limit:
        return min(100.0, 100.0 * used / limit)
    return None


def latest_window_reading(
    provider: str,
    window_id: str,
    data_dir: Path | None = None,
    *,
    profile: str = "",
    kind: str | None = None,
) -> dict[str, Any] | None:
    """The newest stored reading of one window of the provider's own account, or None.

    ``profile`` is a profile's usage identity (``profile_usage_identity``) to read
    that account instead of the provider's default sign-in.

    Looks at the last polled reading (Settings > Usage) and the windows recent turns
    reported, and returns the one observed last as ``percent``, ``resets_at`` and
    ``observed_at``, with the window's ``id``, ``label`` and ``starts_at`` ("" when the
    provider didn't say when its period began). Readings without a percent or whose reset
    time has passed are skipped.

    ``kind`` (``5-hour`` or ``weekly``, usage_alerts.window_kind) matches windows by
    their length instead of ``window_id``, for providers whose window IDs say nothing
    about it (Codex's primary and secondary). The fullest one observed last wins.
    """
    from gofer.core.usage_alerts import window_kind

    readings: list[tuple[str, dict[str, Any]]] = []
    with usage_db(data_dir) as db:
        row = db.execute(
            "SELECT payload FROM usage_snapshots WHERE id=?", (profile or provider,)
        ).fetchone()
        if row is not None:
            payload = json.loads(row["payload"])
            readings.extend(
                (str(payload.get("observed_at") or ""), window)
                for window in payload.get("windows") or []
            )
        for limit in db.execute(
            "SELECT observed_at, windows FROM usage_rate_limits WHERE provider=? AND profile=?",
            (provider, profile),
        ):
            readings.extend((str(limit["observed_at"]), w) for w in json.loads(limit["windows"]))
    best: dict[str, Any] | None = None
    for observed, window in readings:
        if not isinstance(window, dict):
            continue
        if (window_kind(window) != kind) if kind else (window.get("id") != window_id):
            continue
        if _age(observed) == float("inf") or _age(observed) < -60:
            continue
        if window.get("resets_at") and _age(window.get("resets_at")) >= 0:
            continue
        percent = window_used_percent(window)
        if percent is None:
            continue
        stamp = datetime.fromisoformat(observed).astimezone(UTC)
        if (
            best is None
            or stamp > best["observed"]
            or (stamp == best["observed"] and percent > best["percent"])
        ):
            best = {"observed": stamp, "percent": percent, "window": window}
    if best is None:
        return None
    found = best["window"]
    return {
        "percent": float(best["percent"]),
        "resets_at": str(found.get("resets_at") or ""),
        "observed_at": best["observed"].isoformat(),
        "id": str(found.get("id") or ""),
        "label": str(found.get("label") or ""),
        "starts_at": str(found.get("starts_at") or ""),
    }


def stored_windows(
    provider: str, data_dir: Path | None = None, *, profile: str = ""
) -> list[dict[str, Any]]:
    """The provider's rate-limit windows Raticode last stored, with how full each is.

    Reads only what is saved: the last polled reading and the windows recent turns reported.
    A window whose reset time has passed is left out. Each item has ``label`` and ``percent``.
    ``profile`` is an account's usage identity (``profile_usage_identity``) to read that
    account instead of the provider's default sign-in.
    """
    windows: list[dict[str, Any]] = []
    with usage_db(data_dir) as db:
        snapshot = db.execute(
            "SELECT payload FROM usage_snapshots WHERE id=?", (profile or provider,)
        )
        row = snapshot.fetchone()
        if row is not None:
            windows.extend(json.loads(row["payload"]).get("windows") or [])
        for limit in db.execute(
            "SELECT windows FROM usage_rate_limits WHERE provider=? AND profile=?",
            (provider, profile),
        ):
            windows.extend(json.loads(limit["windows"]))
    found: dict[str, dict[str, Any]] = {}
    for window in windows:
        if not isinstance(window, dict):
            continue
        if window.get("resets_at") and _age(window.get("resets_at")) >= 0:
            continue
        percent = window_used_percent(window)
        if percent is None:
            continue
        label = str(window.get("label") or window.get("id") or "limit")
        key = str(window.get("id") or label)
        if key not in found or percent > found[key]["percent"]:
            found[key] = {"id": key, "label": label, "percent": percent}
    return sorted(found.values(), key=lambda w: -w["percent"])
