"""Several Rems: the default Rem plus the ones the user adds.

Each Rem is one more coordinator in the same chat. An added Rem has its own name,
picture, "what it's for" text, enabled projects, objectives, self-work settings and
coding agent accounts; everything else (memories, decisions, the board) is shared.

Storage reuses Rem's settings table. The list lives in the ``rems`` setting. Per-Rem
settings use the default Rem's keys with ``@<id>`` added (``self_work@juno-3f2a``), so
the default Rem (id ``rem``) keeps today's keys and nothing old is rewritten. Tasks,
runs, chat messages and board tickets name their Rem in ``rem_id`` (tickets in
``assignee_rem``); a missing field means the default Rem.

The Rem a thread acts for is a context variable, set by each Rem's reply lane, run
and self-work pass. Messages, tasks and tickets written on that thread take it.
"""

from __future__ import annotations

import csv
import functools
import json
import random
import re
import secrets
import sqlite3
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_ID = "rem"
DEFAULT_NAME = "Rem"
SETTING = "rems"
MAX_REMS = 12
NAME_MAX = 24
INSTRUCTIONS_MAX = 2000
# A name is one word, so "@Name" in the chat always finds it: a letter, then letters,
# digits, dashes or underscores.
NAME = re.compile(r"^[^\W\d_][\w-]{0,23}$")
# Rat names a new Rem gets when the user leaves its name blank (one column, "name").
NAMES_FILE = Path(__file__).with_name("rem_names.csv")
# Built-in pictures: Rem's rat in another colour. The apps draw each one.
PICTURES = ("teal", "amber", "rose", "violet", "lime", "sky", "coral", "slate")
DEFAULT_PICTURE = "rem"
# Version 1 uses the existing palette independently for fur and background.
PICTURE_PARTS_VERSION = 1
PICTURE_CHOICES = {
    "face": ("cheerful", "sleepy", "curious"),
    "ears": ("round", "pointed", "folded"),
    "fur": PICTURES,
    "background": PICTURES,
}
# Settings each Rem keeps for itself. The default Rem's are the plain keys.
SCOPED_KEYS = frozenset(
    {
        "config",
        "conversation",
        "self_work",
        "self_work_state",
        "self_work_projects",
        "self_work_objectives",
        "self_work_schedule",
        "self_work_stop",
        # Today's use of each allowance (rem_self_work_daily): a Rem counts only its own.
        "self_work_daily",
        "objectives",
        # Its ordered fallback providers (rem_provider_fallbacks).
        "fallback_providers",
    }
)
# What an added Rem may set for itself in ``config@<id>``; the rest comes from the
# default Rem's settings (projects, brain, resources, memories).
CONFIG_KEYS = frozenset(
    {
        "chat_provider",
        "chat_model",
        "chat_effort",
        "provider",
        "model",
        "effort",
        "provider_accounts",
    }
)

# A Rem's self-work switches; each takes only true or false.
SELF_WORK_FLAGS = ("enabled", "auto_approve_proposals", "auto_pull_backlog", "retry_blocked")

# Turning on a Rem's "Approve its own backlog tickets" needs confirm_auto_approve: true.
AUTO_APPROVE_CONFIRM = (
    "Confirm first: with this on, the Rem approves the tickets its self-work research "
    "finds, for as long as self-work runs, without asking you."
)

# The default Rem's models and accounts live in Rem's own settings, not on the Rems path.
DEFAULT_CONFIG_REFUSED = (
    "Rem's models and accounts are changed in Settings › Rem. A Rem's own models and "
    "accounts are only for the Rems you add."
)

_current: ContextVar[str] = ContextVar("rem_id", default=DEFAULT_ID)


class RemRefused(ValueError):
    """A change to the Rems list that can't be made, in words for the user."""


def current() -> str:
    """The Rem this thread acts for; the default Rem unless a lane, run or pass set one."""
    return _current.get()


@contextmanager
def acting_as(rem_id: str | None) -> Iterator[str]:
    """Act for ``rem_id`` (the default Rem for None) until the block ends."""
    token = _current.set(rem_id or DEFAULT_ID)
    try:
        yield rem_id or DEFAULT_ID
    finally:
        _current.reset(token)


def scoped(key: str, rem_id: str | None = None) -> str:
    """The settings key ``key`` has for ``rem_id`` (the current Rem when None)."""
    identity = rem_id if rem_id is not None else current()
    if identity == DEFAULT_ID or key not in SCOPED_KEYS:
        return key
    return f"{key}@{identity}"


def of(item: Mapping[str, Any] | None) -> str:
    """The Rem a task, run or message belongs to."""
    value = (item or {}).get("rem_id")
    return str(value) if value else DEFAULT_ID


def tag(rem_id: str | None = None) -> dict[str, str]:
    """``{"rem_id": ...}`` for a record an added Rem writes; empty for the default Rem."""
    identity = rem_id if rem_id is not None else current()
    return {} if identity == DEFAULT_ID else {"rem_id": identity}


def stored(db: sqlite3.Connection, store: Any) -> dict[str, Any]:
    saved = store.setting(db, SETTING)
    items = [item for item in saved.get("items") or [] if isinstance(item, dict)]
    return {"revision": int(saved.get("revision") or 0), "items": items}


def added(db: sqlite3.Connection, store: Any) -> list[dict[str, Any]]:
    """The Rems the user added, oldest first."""
    return list(stored(db, store)["items"])


def ids(db: sqlite3.Connection, store: Any) -> list[str]:
    return [DEFAULT_ID, *(str(item["id"]) for item in added(db, store))]


def default_rem() -> dict[str, Any]:
    return {"id": DEFAULT_ID, "name": DEFAULT_NAME, "picture": DEFAULT_PICTURE, "default": True}


def everyone(db: sqlite3.Connection, store: Any) -> list[dict[str, Any]]:
    """Every Rem, the default first, each with its name and picture."""
    return [default_rem(), *added(db, store)]


def find(db: sqlite3.Connection, store: Any, rem_id: str | None) -> dict[str, Any] | None:
    for item in everyone(db, store):
        if item["id"] == (rem_id or DEFAULT_ID):
            return item
    return None


# A provider, model and effort a Rem picks together, for its work and for its chat. A
# model and effort belong to the provider they were picked for.
SELECTIONS = (("provider", "model", "effort"), ("chat_provider", "chat_model", "chat_effort"))
# Apps that run only their own maker's models. Cursor, Copilot, OpenCode and Antigravity
# run several makers' models, so any model may fit them.
ONE_MAKER = {"claude_code": "anthropic", "codex": "openai", "grok": "xai"}
_MAKERS = (
    ("anthropic", re.compile(r"^(claude|opus|sonnet|haiku)(\b|[-_.\[0-9])")),
    ("openai", re.compile(r"^(gpt|chatgpt|codex|o[1-9])(\b|[-_.0-9])")),
    ("google", re.compile(r"^gemini(\b|[-_.0-9])")),
    ("xai", re.compile(r"^grok(\b|[-_.0-9])")),
)


def model_maker(model: str) -> str | None:
    """Who makes ``model``, from its name; None for a name no maker's pattern matches."""
    name = model.strip().casefold().split("/")[-1]
    return next((maker for maker, pattern in _MAKERS if pattern.match(name)), None)


def model_fits(provider: str, model: str | None) -> bool:
    """False only for a model another maker makes, on an app that runs one maker's models.

    ``claude-opus-5-5`` never fits Codex; an unknown name, or any model on Cursor, fits.
    """
    wanted = (model or "").strip()
    if not wanted or wanted == "cli-default" or provider not in ONE_MAKER:
        return True
    maker = model_maker(wanted)
    return maker is None or maker == ONE_MAKER[provider]


def _fitted(config: dict[str, Any], *, empty: str) -> dict[str, Any]:
    """``config`` with each model that doesn't fit its provider (and its effort) cleared."""
    work = str(config.get("provider") or "codex")
    for provider_key, model_key, effort_key in SELECTIONS:
        provider = str(config.get(provider_key) or work)
        if not model_fits(provider, config.get(model_key)):
            config[model_key] = empty if model_key == "model" else ""
            config[effort_key] = ""
    return config


def config_for(base: Mapping[str, Any], own: Mapping[str, Any] | None) -> dict[str, Any]:
    """The default Rem's config with an added Rem's own models and accounts over it.

    An empty value leaves the default Rem's; accounts merge per provider. A model and
    effort come from the default Rem only with its provider: a Rem that picks another
    provider and leaves the model empty runs that provider's own default model
    (``cli-default``, then Settings › Providers' default), never the default Rem's.
    """
    own = own or {}
    merged = dict(base)
    for key, value in own.items():
        if key not in CONFIG_KEYS or value in (None, "", {}):
            continue
        if key == "provider_accounts" and isinstance(value, Mapping):
            # An empty account is "Same as Rem": it follows Rem's, never the default sign-in.
            picked = {name: account for name, account in value.items() if account}
            merged[key] = {**dict(base.get(key) or {}), **picked}
        else:
            merged[key] = value
    for provider_key, model_key, effort_key in SELECTIONS:
        chosen = own.get(provider_key)
        if chosen and chosen != base.get(provider_key):
            default = "cli-default" if model_key == "model" else ""
            merged[model_key] = own.get(model_key) or default
            merged[effort_key] = own.get(effort_key) or ""
    return _fitted(merged, empty="cli-default")


def repaired_config(base: Mapping[str, Any], own: Mapping[str, Any]) -> dict[str, Any]:
    """An added Rem's own config without a model saved for another maker's provider.

    The provider a saved model runs with is the Rem's own, else the default Rem's; a
    chat without a provider of either follows the work provider.
    """
    fixed = dict(own)
    work = str(own.get("provider") or base.get("provider") or "codex")
    for provider_key, model_key, effort_key in SELECTIONS:
        provider = str(own.get(provider_key) or base.get(provider_key) or work)
        if own.get(model_key) and not model_fits(provider, own.get(model_key)):
            fixed[model_key] = ""
            fixed[effort_key] = ""
    return fixed


# Set once repair_models has run; saves and config_for keep models with their provider
# since, so nothing new needs it.
MODEL_REPAIR = "rems_model_repair"


def repair_models(db: sqlite3.Connection, store: Any) -> list[str]:
    """Clear models that don't fit their provider from added Rems and their unfinished runs.

    Before config_for kept a model with its provider, a Rem set to Codex with no model of
    its own took the default Rem's Claude model, and its runs saved that pair. Runs once
    per data folder (``rems_model_repair``). It runs inside recovery's write, so it reads
    only unfinished runs through the ``run_state`` index and decodes their bodies in
    Python, skipping one that isn't JSON. Returns the settings keys and run ids changed.
    """
    from gofer.ui.rem_home_models import ACTIVE
    from gofer.ui.rem_home_store import PAUSED, with_internals

    if store.setting(db, MODEL_REPAIR).get("done"):
        return []
    changed: list[str] = []
    base = store.setting(db, "config")
    for (key,) in db.execute("SELECT key FROM settings WHERE key LIKE 'config@%'").fetchall():
        own = store.setting(db, key)
        fixed = repaired_config(base, own)
        if fixed != own:
            store.set_setting(db, key, fixed)
            changed.append(str(key))
    unfinished = sorted(ACTIVE | {PAUSED})
    for (body,) in db.execute(
        f"SELECT body FROM runs WHERE state IN ({','.join('?' * len(unfinished))})", unfinished
    ).fetchall():
        try:
            run = json.loads(body)
        except (TypeError, ValueError):
            continue
        if not isinstance(run, dict) or not run.get("rem_id"):
            continue
        # The run's config is kept beside its body (RUN_SIDE_FIELDS).
        run = with_internals(db, run, ("config",))
        config = dict(run.get("config") or {})
        fixed = _fitted(dict(config), empty="cli-default")
        if fixed != config:
            run["config"] = fixed
            store.put(db, "runs", run)
            changed.append(str(run["id"]))
    store.set_setting(db, MODEL_REPAIR, {"done": True})
    return changed


def _clean_name(value: Any) -> str:
    name = str(value or "").strip().lstrip("@")
    if not NAME.fullmatch(name):
        raise RemRefused(
            f"A Rem's name is one word of at most {NAME_MAX} letters, digits, dashes or "
            "underscores, starting with a letter."
        )
    return name


@functools.cache
def name_list() -> tuple[str, ...]:
    """The bundled rat names, in file order, without blanks, repeats or invalid names."""
    with NAMES_FILE.open(encoding="utf-8", newline="") as handle:
        rows = [str(row.get("name") or "").strip() for row in csv.DictReader(handle)]
    seen: set[str] = set()
    names = []
    for name in rows:
        if NAME.fullmatch(name) and name.casefold() not in seen:
            seen.add(name.casefold())
            names.append(name)
    return tuple(names)


def suggested_name(taken: Iterable[str], rng: random.Random | None = None) -> str:
    """A random name from the bundled list that no Rem in ``taken`` uses, nor Rem.

    Compared without case. When every name is used, a numbered one such as ``Remy2``.
    """
    pick = rng or random.SystemRandom()
    used = {str(name).casefold() for name in taken} | {DEFAULT_NAME.casefold()}
    names = name_list()
    free = [name for name in names if name.casefold() not in used]
    if free:
        return pick.choice(free)
    base = pick.choice(names)
    number = 2
    while True:
        # Shortened so the number still fits within NAME_MAX.
        name = f"{base[: NAME_MAX - len(str(number))]}{number}"
        if name.casefold() not in used:
            return name
        number += 1


def _check_unique(items: list[dict[str, Any]], name: str, skip: str | None = None) -> None:
    if name.casefold() == DEFAULT_NAME.casefold():
        raise RemRefused("The default Rem is already named Rem. Pick another name.")
    for item in items:
        if item["id"] != skip and str(item.get("name", "")).casefold() == name.casefold():
            raise RemRefused(f"There is already a Rem named {item['name']}.")


def _unused_suggestion(items: list[dict[str, Any]], shown: Any) -> str:
    """``shown`` when it is a valid name no Rem uses, else a new suggested name."""
    taken = [str(item.get("name", "")) for item in items]
    name = str(shown or "").strip()
    used = {other.casefold() for other in taken} | {DEFAULT_NAME.casefold()}
    if NAME.fullmatch(name) and name.casefold() not in used:
        return name
    return suggested_name(taken)


def _valid_picture_parts(parts: Any) -> bool:
    return (
        isinstance(parts, dict)
        and parts.keys() == {"version", *PICTURE_CHOICES}
        and type(parts["version"]) is int
        and parts["version"] == PICTURE_PARTS_VERSION
        and all(parts[key] in choices for key, choices in PICTURE_CHOICES.items())
    )


def picture_fields(item: Mapping[str, Any]) -> dict[str, Any]:
    """A Rem's picture for the board, history and old messages, including colour-only rows."""
    fields = {"picture": item.get("picture")}
    parts = item.get("picture_parts")
    if _valid_picture_parts(parts):
        fields["picture_parts"] = parts
    return fields


def _set_picture(item: dict[str, Any], payload: Mapping[str, Any], fallback: str) -> None:
    """A plain picture edit recolours fur. Only an explicit restore removes the parts."""
    if "colour_only_picture" in payload:
        if "picture" not in item or type(payload.get("revision")) is not int:
            raise RemRefused("Reload this Rem before restoring its picture.")
        colour = payload["colour_only_picture"]
        if {"picture", "picture_parts"} & payload.keys() or colour not in PICTURES:
            raise RemRefused("Choose one colour-only picture to restore.")
        item.pop("picture_parts", None)
        item["picture"] = colour
        return
    picture = payload.get("picture") or fallback
    if picture not in PICTURES:
        raise RemRefused("Pick one of the pictures shown.")
    if "picture_parts" in payload:
        parts = payload["picture_parts"]
        if not _valid_picture_parts(parts):
            raise RemRefused("Choose a valid face, ears, fur colour and background colour.")
        item["picture_parts"] = dict(parts)
        picture = parts["fur"]
    elif _valid_picture_parts(item.get("picture_parts")):
        item["picture_parts"] = {**item["picture_parts"], "fur": picture}
    item["picture"] = picture


def _clean_instructions(value: Any) -> str:
    text = str(value or "").strip()
    if len(text) > INSTRUCTIONS_MAX:
        raise RemRefused(f"Keep what a Rem is for under {INSTRUCTIONS_MAX} characters.")
    return text


def _clean_config(value: Any) -> dict[str, Any]:
    """A Rem's own models and accounts, checked by Settings › Rem's rules, or RemRefused.

    An empty provider is "Same as Rem", as both apps send it.
    """
    from gofer.ui.rem_provider_accounts import check_rem_selection

    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise RemRefused("config must be an object")
    unknown = set(value) - CONFIG_KEYS
    if unknown:
        raise RemRefused(f"A Rem can't set {', '.join(sorted(map(str, unknown)))} for itself.")
    try:
        check_rem_selection(value, blank_provider="")
    except ValueError as exc:
        raise RemRefused(str(exc)) from None
    accounts = value.get("provider_accounts")
    cleaned = {key: value[key] for key in CONFIG_KEYS if key in value}
    if accounts is not None:
        # "Same as Rem" is no entry, as the phone saves it.
        cleaned["provider_accounts"] = {
            name: account for name, account in accounts.items() if account
        }
    return cleaned


def _check_fallbacks(payload: Mapping[str, Any]) -> None:
    """Refuse a fallback list that can't be saved, before anything is written."""
    if "fallback_providers" not in payload:
        return
    from gofer.ui import rem_provider_fallbacks as fallbacks

    try:
        fallbacks.clean_list(payload["fallback_providers"])
    except ValueError as exc:
        raise RemRefused(str(exc)) from None


def _check_revision(saved: dict[str, Any], payload: Mapping[str, Any]) -> None:
    expected = payload.get("revision")
    if expected is None:
        return
    try:
        number = int(expected) if not isinstance(expected, bool) else None
    except (TypeError, ValueError, OverflowError):
        number = None
    if number is None:
        raise RemRefused("The Rems list's revision is a whole number. Reload and try again.")
    if number != saved["revision"]:
        raise RemRefused("The Rems changed since you opened them. Reload and try again.")


def _save(db: sqlite3.Connection, store: Any, saved: dict[str, Any]) -> None:
    store.set_setting(db, SETTING, {"revision": saved["revision"] + 1, "items": saved["items"]})


def _check_auto_approve(
    db: sqlite3.Connection, store: Any, rem_id: str | None, payload: Mapping[str, Any]
) -> None:
    """Refuse turning on "Approve its own backlog tickets" without confirm_auto_approve.

    The same confirmation Settings › Rem asks for (SelfWork.change_settings); checked
    before anything is written. The switches take only true or false, as in Settings ›
    Rem: a 1 or "yes" would be stored as on without this confirmation.
    """
    for flag in SELF_WORK_FLAGS:
        if flag in payload and type(payload[flag]) is not bool:
            raise RemRefused("Expected on or off.")
    current = store.setting(db, scoped("self_work", rem_id)) if rem_id else {}
    turning_on = payload.get("auto_approve_proposals") is True and not current.get(
        "auto_approve_proposals"
    )
    if turning_on and payload.get("confirm_auto_approve") is not True:
        raise RemRefused(AUTO_APPROVE_CONFIRM)


def _apply_scoped(
    db: sqlite3.Connection, store: Any, rem_id: str, payload: Mapping[str, Any], *, new: bool
) -> None:
    """Write a Rem's own projects, max threads, self-work switch, models and fallbacks."""
    if "fallback_providers" in payload:
        from gofer.ui import rem_provider_fallbacks as fallbacks

        try:
            fallbacks.write_list(db, store, rem_id, payload["fallback_providers"])
        except ValueError as exc:
            raise RemRefused(str(exc)) from None
    if "projects" in payload:
        projects = payload.get("projects")
        if not isinstance(projects, list) or not all(isinstance(p, str) for p in projects):
            raise RemRefused("projects must be a list of project folders")
        key = scoped("self_work_projects", rem_id)
        current_projects = store.setting(db, key)
        store.set_setting(
            db,
            key,
            {
                "projects": list(dict.fromkeys(projects)),
                "revision": int(current_projects.get("revision") or 0) + 1,
            },
        )
    settings_key = scoped("self_work", rem_id)
    settings = store.setting(db, settings_key)
    changed = False
    if "max_threads" in payload:
        try:
            threads = int(payload["max_threads"])
        except (TypeError, ValueError):
            raise RemRefused("Max threads must be a whole number") from None
        if not 1 <= threads <= 16:
            raise RemRefused("Max threads must be 1 to 16")
        settings["max_threads"] = threads
        changed = True
    for flag in SELF_WORK_FLAGS:
        if flag in payload:
            if type(payload[flag]) is not bool:
                raise RemRefused("Expected on or off.")
            settings[flag] = payload[flag]
            changed = True
    if new and "enabled" not in settings:
        # An added Rem starts with self-work off until the user turns it on.
        settings["enabled"] = False
        changed = True
    if changed:
        settings["revision"] = int(settings.get("revision") or 0) + 1
        store.set_setting(db, settings_key, settings)
    if "config" in payload:
        if rem_id == DEFAULT_ID:
            # Never the plain "config" key: that is Rem's whole shared settings.
            raise RemRefused(DEFAULT_CONFIG_REFUSED)
        # A model for another maker's provider is dropped here, so it is never saved.
        own = repaired_config(store.setting(db, "config"), _clean_config(payload.get("config")))
        store.set_setting(db, scoped("config", rem_id), own)


def _unused_id(db: sqlite3.Connection, store: Any, items: list[dict[str, Any]], name: str) -> str:
    """A new Rem's id: the name's slug and a random suffix no Rem has ever had.

    A removed Rem keeps its config and conversation keys and its ``rems_former`` entry,
    so an id that landed on one would inherit its accounts, models and chat.
    """
    slug = re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-")
    taken = {str(item.get("id")) for item in items} | set(store.setting(db, "rems_former"))
    while True:
        identity = f"{slug}-{secrets.token_hex(4)}"
        if identity in taken:
            continue
        suffix = f"@{identity}"
        if db.execute(
            "SELECT 1 FROM settings WHERE substr(key, -?)=? LIMIT 1", (len(suffix), suffix)
        ).fetchone():
            continue
        return identity


def add(
    db: sqlite3.Connection, store: Any, payload: Mapping[str, Any], *, clock: datetime | None = None
) -> dict[str, Any]:
    """Add a Rem. Only the user adds one; a blank name gets an unused rat name."""
    saved = stored(db, store)
    _check_revision(saved, payload)
    _check_auto_approve(db, store, None, payload)
    # Checked before anything is written, so a refused Rem is never half added.
    _clean_config(payload.get("config"))
    _check_fallbacks(payload)
    if len(saved["items"]) >= MAX_REMS:
        raise RemRefused(f"You can add at most {MAX_REMS} Rems.")
    if str(payload.get("name") or "").strip().lstrip("@"):
        # A name the user typed is kept as typed, or refused.
        name = _clean_name(payload.get("name"))
        _check_unique(saved["items"], name)
    else:
        # Left blank: the name the form showed (``suggested_name``) if it is still free,
        # else another unused one from the list.
        name = _unused_suggestion(saved["items"], payload.get("suggested_name"))
    counts = Counter(item.get("picture") for item in saved["items"])
    fallback = min(PICTURES, key=counts.__getitem__)
    identity = _unused_id(db, store, saved["items"], name)
    item = {
        "id": identity,
        "name": name,
        "instructions": _clean_instructions(payload.get("instructions")),
        "created_at": (clock or datetime.now(UTC)).isoformat(),
    }
    _set_picture(item, payload, fallback)
    saved["items"].append(item)
    _save(db, store, saved)
    _apply_scoped(db, store, identity, payload, new=True)
    return item


def edit(
    db: sqlite3.Connection, store: Any, rem_id: str, payload: Mapping[str, Any]
) -> dict[str, Any]:
    """Change a Rem. The default Rem's name can't change; its other settings live elsewhere."""
    _check_auto_approve(db, store, rem_id, payload)
    if rem_id == DEFAULT_ID:
        if "name" in payload and str(payload["name"]).strip() != DEFAULT_NAME:
            raise RemRefused("The default Rem is always named Rem.")
        if {"picture", "picture_parts", "colour_only_picture", "instructions"} & set(payload):
            raise RemRefused("The default Rem keeps its picture and needs no description.")
        if "config" in payload:
            # Its models and accounts are Rem's shared settings, with the open projects,
            # Second Brain and tools; only Settings › Rem changes them.
            raise RemRefused(DEFAULT_CONFIG_REFUSED)
        _apply_scoped(db, store, rem_id, payload, new=False)
        return default_rem()
    saved = stored(db, store)
    _check_revision(saved, payload)
    item = next((entry for entry in saved["items"] if entry["id"] == rem_id), None)
    if item is None:
        raise RemRefused("That Rem was removed.")
    _clean_config(payload.get("config"))
    _check_fallbacks(payload)
    if "name" in payload:
        name = _clean_name(payload["name"])
        _check_unique(saved["items"], name, skip=rem_id)
        item["name"] = name
    if {"picture", "picture_parts", "colour_only_picture"} & payload.keys():
        before = picture_fields(item)
        _set_picture(item, payload, item.get("picture") or PICTURES[0])
        if before != picture_fields(item):
            item["previous_picture"] = before
    if "instructions" in payload:
        item["instructions"] = _clean_instructions(payload["instructions"])
    _save(db, store, saved)
    _apply_scoped(db, store, rem_id, payload, new=False)
    return dict(item)


def remove(db: sqlite3.Connection, store: Any, rem_id: str, payload: Mapping[str, Any]) -> None:
    """Remove an added Rem. Its tickets, tasks and objectives go to the default Rem.

    All in the caller's transaction, so nothing is left owned by a Rem that is gone: its
    tickets lose their assignee, its tasks their ``rem_id`` (their next runs use Rem's
    models and accounts), and its objectives join Rem's list (``take_over``). Running
    work finishes under its own name; old messages keep a copy of its name and picture
    (``former``), so the chat still says who wrote them.
    """
    if rem_id == DEFAULT_ID:
        raise RemRefused("The default Rem can't be removed.")
    saved = stored(db, store)
    _check_revision(saved, payload)
    item = next((entry for entry in saved["items"] if entry["id"] == rem_id), None)
    if item is None:
        raise RemRefused("That Rem was already removed.")
    saved["items"] = [entry for entry in saved["items"] if entry["id"] != rem_id]
    former = store.setting(db, "rems_former")
    former[rem_id] = {"name": item["name"], **picture_fields(item)}
    store.set_setting(db, "rems_former", former)
    _save(db, store, saved)
    for row in db.execute(
        "SELECT id, body FROM kanban_tickets WHERE json_extract(body, '$.assignee_rem')=?",
        (rem_id,),
    ).fetchall():
        ticket = json.loads(row[1])
        ticket.pop("assignee_rem", None)
        db.execute(
            "UPDATE kanban_tickets SET body=? WHERE id=?",
            (json.dumps(ticket, ensure_ascii=False, sort_keys=True), row[0]),
        )
    hand_tasks_back(db, store, rem_id)
    from gofer.ui import rem_objectives

    rem_objectives.take_over(db, store, ScopedStore(store, rem_id), rem_id)
    for key in SCOPED_KEYS - {"config", "conversation"}:
        db.execute("DELETE FROM settings WHERE key=?", (scoped(key, rem_id),))


def hand_tasks_back(db: sqlite3.Connection, store: Any, rem_id: str) -> list[str]:
    """Give every task ``rem_id`` owns to the default Rem, each as a new revision.

    A run already going keeps its own ``rem_id``; the task's next runs are Rem's.
    Returns the task ids changed.
    """
    changed = []
    for (body,) in db.execute(
        "SELECT body FROM tasks WHERE json_extract(body, '$.rem_id')=?", (rem_id,)
    ).fetchall():
        task = json.loads(body)
        task.pop("rem_id", None)
        task["revision"] = int(task.get("revision") or 0) + 1
        store.put(db, "tasks", task)
        db.execute(
            "INSERT OR REPLACE INTO revisions VALUES(?,?,?)",
            (task["id"], task["revision"], json.dumps(task, ensure_ascii=False, sort_keys=True)),
        )
        changed.append(str(task["id"]))
    return changed


def task_owner(db: sqlite3.Connection, store: Any, value: Any) -> dict[str, str]:
    """The ``rem_id`` part of a task the user gives to ``value``, or RemRefused.

    Any Rem may own any task; empty for the default Rem, as a task it makes has.
    """
    if not isinstance(value, str) or value not in ids(db, store):
        raise RemRefused("Pick one of your Rems to own this task.")
    return tag(value)


def owned_tasks(db: sqlite3.Connection) -> dict[str, int]:
    """How many tasks each added Rem owns, deleted ones left out."""
    return {
        str(owner): int(count)
        for owner, count in db.execute(
            "SELECT json_extract(body, '$.rem_id'), COUNT(*) FROM tasks "
            "WHERE json_extract(body, '$.rem_id') IS NOT NULL "
            "AND json_extract(body, '$.deleted_at') IS NULL GROUP BY 1"
        ).fetchall()
    }


def former(db: sqlite3.Connection, store: Any) -> dict[str, Any]:
    """Names and pictures of removed Rems, for their old messages."""
    return dict(store.setting(db, "rems_former"))


# Chat routing -------------------------------------------------------------------

_LONG_SPACE = re.compile(r"\s{2,}")


def _short_space(match: re.Match[str]) -> str:
    run = match.group()
    return "\n " if "\n" in run[:-1] else run[-1]


def mentioned(text: str, rems: list[dict[str, Any]]) -> list[str]:
    """Rems the message addresses: ``@Juno`` anywhere, or opening with "Juno," or "Juno:".

    In the order they appear; several names address several Rems.
    """
    # Every waiting message is checked on each send, typing ping and tick, inside the
    # store's lock, so this must stay linear: "[.!?\n]\s+" over a long run of blank lines
    # backtracked quadratically (40,000 newlines took 13 s). A run of two or more spaces
    # becomes "\n " when a newline in it is followed by more space, else its last character:
    # the same matches in the same order, and no run is longer than two characters.
    text = _LONG_SPACE.sub(_short_space, text)
    found: list[tuple[int, str]] = []
    for item in rems:
        name = re.escape(str(item["name"]))
        at = re.search(rf"(?<![\w@])@{name}(?![\w-])", text, re.IGNORECASE)
        opening = re.match(rf"\s*{name}\s*[,:]", text, re.IGNORECASE)
        # "Pax, how's the build?" after a sentence for another Rem.
        later = re.search(rf"(?:^|[.!?\n]\s+){name}\s*,", text, re.IGNORECASE)
        positions = [m.start() for m in (at, opening, later) if m]
        if positions:
            found.append((min(positions), str(item["id"])))
    return [identity for _, identity in sorted(found)]


def project_names(project: Mapping[str, Any]) -> list[str]:
    root = str(project.get("root") or "")
    names = {Path(root).name} if root else set()
    if project.get("name"):
        names.add(str(project["name"]))
    return [name for name in names if len(name) >= 3]


def named_projects(text: str, projects: Sequence[Mapping[str, Any]]) -> list[str]:
    """Roots of the open projects the message names, by folder or display name."""
    roots: list[str] = []
    for project in projects:
        for name in project_names(project):
            if re.search(rf"(?<![\w/.-]){re.escape(name)}(?![\w-])", text, re.IGNORECASE):
                roots.append(str(project["root"]))
                break
    return roots


def candidates(
    roots: list[str], enabled: Mapping[str, list[str]], rems: list[dict[str, Any]]
) -> list[str]:
    """Added Rems enabled on one of ``roots``, in the Rems list's order."""
    wanted = set(roots)
    return [
        str(item["id"])
        for item in rems
        if item["id"] != DEFAULT_ID and wanted & set(enabled.get(str(item["id"])) or [])
    ]


QUESTION = re.compile(
    r"^\s*(what|what's|whats|how|how's|hows|is|are|was|were|did|does|do|has|have|when|why|"
    r"where|which|who|whose|can you tell|any news|status|anything)\b",
    re.IGNORECASE,
)
WORK = re.compile(
    r"\b(add|build|fix|make|change|create|implement|write|update|remove|delete|refactor|"
    r"start|run|ship|land|deploy|test|investigate|research|audit|review|work on|look into|"
    r"file|open a ticket|set up|migrate|rename|move|clean up)\b",
    re.IGNORECASE,
)


def quick_question(text: str) -> bool:
    """A short question asking about something, not asking for work.

    Used when the routing call can't answer: the default Rem answers such questions
    itself, even about another Rem's project.
    """
    body = text.strip()
    if len(body) > 400:
        return False
    return bool(QUESTION.match(body)) and body.endswith("?") and not WORK.search(body)


ROUTE_RULES = (
    "You route the user's chat messages to one of their Rems. Each Rem is a coordinator "
    "agent that starts and runs work in its enabled projects. The default Rem (id rem) "
    "answers everything no other Rem should: quick questions it can answer from the "
    "records, even about another Rem's project, questions across several projects, "
    "settings, and work in projects no listed Rem has. Route a message to another Rem only "
    "when it asks for work (build, fix, research, file tickets, change something) in that "
    "Rem's projects, or asks that Rem specifically. When several Rems share a project, pick "
    "the one whose description and objectives fit the request best. Reply with JSON only: "
    '{"routes": [{"message": "<message id>", "to": "<rem id>", "why": "<a few words>"}]}, '
    "one entry per message."
)


def route_prompt(
    messages: Sequence[Mapping[str, Any]],
    rems: list[dict[str, Any]],
    enabled: Mapping[str, list[str]],
    objectives: Mapping[str, list[str]],
) -> str:
    listed = []
    for item in rems:
        identity = str(item["id"])
        listed.append(
            {
                "id": identity,
                "name": item["name"],
                "what_it_is_for": item.get("instructions") or "",
                "projects": [Path(root).name for root in enabled.get(identity) or []],
                "open_objectives": list(objectives.get(identity) or [])[:6],
            }
        )
    asked = [
        {"id": str(message["id"]), "text": str(message.get("body") or "")[:2000]}
        for message in messages
    ]
    return json.dumps({"rems": listed, "messages": asked}, ensure_ascii=False)


def read_routes(
    raw: Mapping[str, Any],
    messages: Sequence[Mapping[str, Any]],
    allowed: Mapping[str, set[str]],
) -> dict[str, str]:
    """The routing call's answer, kept only where it picks a Rem that message may go to."""
    picked: dict[str, str] = {}
    known = {str(message["id"]) for message in messages}
    for entry in raw.get("routes") or []:
        if not isinstance(entry, Mapping):
            continue
        identity, target = str(entry.get("message") or ""), str(entry.get("to") or "")
        if identity in known and (target == DEFAULT_ID or target in allowed.get(identity, set())):
            picked[identity] = target
    return picked


class ScopedStore:
    """Rem's store as one Rem sees it: its own settings under the plain keys.

    Self-work, objectives and the board's settings read ``store.setting(db, key)``; given
    this view they read and write ``key@<id>`` for an added Rem, and ``config`` comes back
    with that Rem's own models and accounts over the default Rem's. Everything else is
    the shared store.
    """

    def __init__(self, store: Any, rem_id: str) -> None:
        self._store = store
        self.rem_id = rem_id

    def setting(self, db: sqlite3.Connection, key: str) -> dict[str, Any]:
        if self.rem_id == DEFAULT_ID:
            return dict(self._store.setting(db, key))
        if key == "config":
            return config_for(
                self._store.setting(db, "config"),
                self._store.setting(db, scoped("config", self.rem_id)),
            )
        return dict(self._store.setting(db, scoped(key, self.rem_id)))

    def set_setting(self, db: sqlite3.Connection, key: str, value: dict[str, Any]) -> None:
        if key == "config" and self.rem_id != DEFAULT_ID:
            raise RemRefused("An added Rem's work can't change Rem's shared settings.")
        self._store.set_setting(db, scoped(key, self.rem_id), value)

    def unscoped(self) -> Any:
        """The shared store this view reads through."""
        return self._store

    def message(self, db: sqlite3.Connection, body: str, **extra: Any) -> dict[str, Any]:
        """Post a chat message as this Rem, even from a thread not acting as it.

        Self-work's notes, such as the objectives it set, once came from threads where
        ``acting_as`` wasn't set and showed under the default Rem's name. A task card or
        update still names the Rem whose task it is.
        """
        work = extra.get("work")
        owned = isinstance(work, dict) and work.get("rem_id")
        if extra.get("role", "rem") != "user" and "rem_id" not in extra and not owned:
            extra["rem_id"] = self.rem_id
        return dict(self._store.message(db, body, **extra))

    def __getattr__(self, name: str) -> Any:
        return getattr(self._store, name)


def listing(
    db: sqlite3.Connection, store: Any, data_dir: Path, *, running: Mapping[str, int] | None = None
) -> dict[str, Any]:
    """Settings › Rems: every Rem with its own settings, and what the form offers.

    ``projects`` are the open projects, each with the names of the Rems it is enabled
    for; ``accounts`` the coding agent accounts per provider; ``providers`` the chat and
    work providers to pick from. Each Rem's ``open_tickets``, ``tasks`` and
    ``open_objectives`` are what Remove's confirmation names: the tickets, tasks and
    objectives that go to the default Rem with it. Its ``tickets_go_to`` is the Rem its
    instructions say gets the tickets it files (``handed_to``), or None, shown under its
    What it's for field.
    """
    from gofer.core.provider_accounts import adapters, list_accounts
    from gofer.core.provider_capabilities import PROVIDER_BINARIES
    from gofer.core.provider_groups import provider_label
    from gofer.ui import rem_objectives
    from gofer.ui import rem_provider_fallbacks as fallbacks
    from gofer.ui.rem_home_models import with_app_defaults
    from gofer.ui.rem_kanban import OPEN_STATUSES

    config = store.setting(db, "config")
    saved = stored(db, store)
    shown = []
    owners: dict[str, list[str]] = {}
    statuses = sorted(OPEN_STATUSES)
    open_tickets = {
        str(owner or DEFAULT_ID): int(count)
        for owner, count in db.execute(
            "SELECT json_extract(body, '$.assignee_rem'), COUNT(*) FROM kanban_tickets "
            f"WHERE status IN ({', '.join('?' for _ in statuses)}) GROUP BY 1",
            statuses,
        ).fetchall()
    }
    listed = everyone(db, store)
    tasks = owned_tasks(db)
    for item in listed:
        identity = str(item["id"])
        objectives = rem_objectives.read(db, ScopedStore(store, identity))
        projects = list(
            store.setting(db, scoped("self_work_projects", identity)).get("projects") or []
        )
        settings = store.setting(db, scoped("self_work", identity))
        for root in projects:
            owners.setdefault(root, []).append(str(item["name"]))
        own = store.setting(db, scoped("config", identity)) if identity != DEFAULT_ID else {}
        # Match ScopedStore and worker_config without changing the overrides the editor saves.
        work = config_for(config, own) if identity != DEFAULT_ID else config
        model = with_app_defaults(work).get("model")
        shown.append(
            {
                **item,
                "instructions": item.get("instructions") or "",
                "projects": projects,
                "max_threads": int(settings.get("max_threads") or 2),
                "self_work": {
                    "enabled": bool(settings.get("enabled", identity == DEFAULT_ID)),
                    "auto_pull_backlog": bool(settings.get("auto_pull_backlog")),
                    "auto_approve_proposals": bool(settings.get("auto_approve_proposals")),
                    # "Retry blocked tasks": on unless the user turned it off.
                    "retry_blocked": settings.get("retry_blocked") is not False,
                },
                "config": {key: own[key] for key in sorted(CONFIG_KEYS) if key in own},
                "work_model": "" if model == "cli-default" else str(model or ""),
                # Its ordered fallback providers, empty unless the user set some.
                "fallback_providers": fallbacks.read_list(db, store, identity),
                "running": int((running or {}).get(identity, 0)),
                "open_tickets": open_tickets.get(identity, 0),
                "tasks": tasks.get(identity, 0),
                "open_objectives": len(rem_objectives.open_items(objectives)),
                "tickets_go_to": handed_to(str(item.get("instructions") or ""), listed, identity),
            }
        )
    opened = [
        {"root": str(p["root"]), "name": str(p.get("name") or Path(str(p["root"])).name)}
        for p in config.get("projects") or []
        if isinstance(p, dict) and p.get("root")
    ]
    accounts = []
    for provider, adapter in adapters().items():
        names = sorted(list_accounts(data_dir, provider))
        if names:
            accounts.append({"provider": provider, "label": adapter.label, "accounts": names})
    providers = [{"id": key, "label": provider_label(key)} for key in PROVIDER_BINARIES]
    # What "Same as Rem" runs: the default Rem's work and chat selections.
    defaults = {key: str(config.get(key) or "") for selection in SELECTIONS for key in selection}
    return {
        "revision": saved["revision"],
        "defaults": defaults,
        "rems": shown,
        "projects": [{**p, "rems": owners.get(p["root"], [])} for p in opened],
        "pictures": list(PICTURES),
        # What Add a Rem shows in a blank Name box; sent back as ``suggested_name``.
        "suggested_name": suggested_name(str(item.get("name", "")) for item in saved["items"]),
        "accounts": accounts,
        "providers": providers,
        "former": former(db, store),
        # How long a fallback stands in and how many a Rem lists (rem_provider_fallbacks).
        "fallback_hours": int(fallbacks.SWAP_DURATION.total_seconds() // 3600),
        "fallback_max": fallbacks.MAX_FALLBACKS,
    }


def persona(
    rem_id: str, listed: list[dict[str, Any]], enabled: Mapping[str, list[str]]
) -> dict[str, Any]:
    """Who the replying Rem is and who else there is, for its prompt (``you_are``)."""
    me = next((item for item in listed if item["id"] == rem_id), default_rem())
    names = {identity: [Path(root).name for root in roots] for identity, roots in enabled.items()}
    others = [
        {
            "id": item["id"],
            "name": item["name"],
            "projects": names.get(str(item["id"])) or [],
            "what_it_is_for": item.get("instructions") or "",
        }
        for item in listed
        if item["id"] != rem_id
    ]
    if rem_id == DEFAULT_ID:
        role = (
            "You are Rem, the default Rem. Other Rems were added; Raticode already handed "
            "them the messages meant for them. You handle everything else, including quick "
            "questions about their projects."
        )
    else:
        role = (
            f"You are {me['name']}, one of the user's Rems. Speak as {me['name']}. Start "
            "tasks only in your own projects; for work in another Rem's project, file a "
            "ticket assigned to that Rem instead."
        )
    handed = handed_to(str(me.get("instructions") or ""), listed, rem_id)
    return {
        "id": rem_id,
        "name": me["name"],
        "role": role,
        "what_you_are_for": me.get("instructions") or "",
        "your_projects": names.get(rem_id) or [],
        "other_rems": others,
        **({"your_tickets_go_to": handed} if handed else {}),
        "assigning": (
            "To give a ticket to another Rem, set its assignee_id to that Rem's id from "
            "other_rems: when the user asks for it, when what_you_are_for says your tickets "
            "go to that Rem, or when the work belongs in that Rem's projects. A ticket "
            "without assignee_id goes to your_tickets_go_to when it is set, else to the Rem "
            "whose projects it is filed in, else to you."
        ),
    }


# Settings of added Rems that are the user's choices, kept when the chat is cleared.
KEPT_PREFIXES = (
    "config@",
    "self_work@",
    "self_work_projects@",
    "self_work_objectives@",
    "fallback_providers@",
)


def kept_after_clear(db: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    """The Rems list and each added Rem's own choices, to write back after a clear."""
    kept: dict[str, dict[str, Any]] = {}
    for key, body in db.execute("SELECT key, body FROM settings").fetchall():
        if key == SETTING or str(key).startswith(KEPT_PREFIXES):
            kept[str(key)] = json.loads(body)
    return kept


# A sentence of a Rem's instructions about where its tickets go ("create tickets for Rem").
_TICKET_WORDS = re.compile(
    r"\b(?:tickets?|backlog|assign\w*|issues?|findings?|bugs?|tasks?|work items?)\b",
    re.IGNORECASE,
)
_SENTENCE_END = re.compile(r"(?<=[.!?;])\s+|\n+")


def handed_to(instructions: str, listed: Sequence[Mapping[str, Any]], me: str) -> str | None:
    """The other Rem whose tickets ``me``'s instructions say it files, or None.

    A sentence that talks about tickets and says "for <Rem>" or "to <Rem>" (by name or id,
    with or without @) names it: "Create backlog tickets for Rem", "assign findings to Juno".
    "for Rem's projects" names no assignee. The first Rem named in the first such sentence
    counts.
    """
    others = [item for item in listed if str(item.get("id")) != me]
    for sentence in _SENTENCE_END.split(instructions or ""):
        if not _TICKET_WORDS.search(sentence):
            continue
        found: tuple[int, str] | None = None
        for item in others:
            for word in {str(item.get("name") or ""), str(item.get("id") or "")} - {""}:
                match = re.search(
                    rf"\b(?:for|to)\s+@?{re.escape(word)}\b(?!['’]s\b)", sentence, re.IGNORECASE
                )
                if match and (found is None or match.start() < found[0]):
                    found = (match.start(), str(item["id"]))
        if found:
            return found[1]
    return None


def ticket_owner(db: sqlite3.Connection, store: Any, creator: str, project: str | None) -> str:
    """Who gets a ticket ``creator`` files without naming an assignee.

    The Rem ``creator``'s instructions say its tickets go to; else, for a project that isn't
    one of ``creator``'s own, the first Rem that has it (the default Rem first); else
    ``creator`` itself.
    """
    listed = everyone(db, store)  # The Rems list is shared, whichever view reads it.
    me = next((item for item in listed if str(item["id"]) == creator), None)
    if me is None:
        return DEFAULT_ID
    named = handed_to(str(me.get("instructions") or ""), listed, creator)
    if named:
        return named
    if project:
        if project not in enabled_projects(db, store, creator):
            for item in listed:
                identity = str(item["id"])
                if identity != creator and project in enabled_projects(db, store, identity):
                    return identity
    return creator


def enabled_projects(db: sqlite3.Connection, store: Any, rem_id: str) -> list[str]:
    """The projects ``rem_id`` works in, read from the shared store even through one Rem's
    view (a ScopedStore would add its own ``@id`` to the key)."""
    shared = store.unscoped() if isinstance(store, ScopedStore) else store
    saved = shared.setting(db, scoped("self_work_projects", rem_id))
    return list(saved.get("projects") or [])


def owner_for(db: sqlite3.Connection, store: Any, rem_id: str, project: str | None) -> str:
    """Who owns work ``rem_id`` starts in ``project``: itself when the project is one of
    its own, else the first added Rem that has it, else the default Rem."""
    if rem_id == DEFAULT_ID or not project:
        return rem_id

    def enabled(identity: str) -> list[str]:
        return list(store.setting(db, scoped("self_work_projects", identity)).get("projects") or [])

    if project in enabled(rem_id):
        return rem_id
    for item in added(db, store):
        if project in enabled(str(item["id"])):
            return str(item["id"])
    return DEFAULT_ID
