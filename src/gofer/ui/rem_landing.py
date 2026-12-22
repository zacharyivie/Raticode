"""Where finished work lands, and whether Raticode lands it at all.

Under a project's worktree skill, Raticode makes a develop or maintain task's worktree
from the project's landing branch and, once the review accepts the work, lands it there
itself (``rem_home_landing``). Two things decide that:

- **The landing branch.** A project's own is its ``branch.integration`` decision
  (``rem_decisions``). The setting's ``branch`` is the default for a project without one,
  used only when the project's repository has that branch.
- **Automatic landing.** On by default. Turned off for every project, or for one
  (``projects``), finished work stays on its task's branch and worktree for the user.

A task can name its own branch (``land_on``, which lands that task's work even with
landing off) or ask to stay on its branch (``keep_on_branch``). The user changes the
setting in Settings > Rem, with the CLI, or by asking Rem in chat; a project's branch
change is written to its landing branch decision, so the two never disagree.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from gofer.ui import rem_decisions as decision_book
from gofer.ui.rem_home_landing import RELEASE_BRANCHES
from gofer.utils.list_text import and_list

SETTING = "landing"
BRANCH_TOPIC = "branch.integration"
# A plain local branch name, as a landing branch decision may hold.
BRANCH_NAME = re.compile(r"^(?![-./])(?!.*\.\.)[A-Za-z0-9._/-]{1,200}$")
# How many of a project's branches Settings suggests, and a refusal names.
BRANCHES_SHOWN = 200
BRANCHES_NAMED = 3


# What a finished task's update in chat is told about ``landing`` (``outcome``).
UPDATE_RULE = (
    "landing, when present, is what Raticode did with the work's branch after the review, "
    "and it outranks worker_result, written before it. landed_on: the work is on that "
    "branch, so say so and never ask the user to review, merge or land it. kept_on_branch: "
    "it waits on that branch, not landed, because of why. Without landing, don't say "
    "where the work landed unless the review says so."
)
# How Rem's chat learns how landing works and what it can change (``for_prompt``).
CHAT_RULES = (
    "landing shows how finished develop and maintain work lands in projects with a "
    "worktree skill: Raticode makes each task's worktree from the project's landing branch "
    "and, once the review accepts the work, rebases it onto that branch, reruns the "
    "project's check and fast-forwards the branch itself, pushing nothing. With automatic "
    "off the work stays on its own branch and worktree for the user. So never tell the "
    "user to review, merge or land work Raticode lands, and don't tell workers in task "
    "prompts to land it. When the user names a branch for one task ('land this on "
    "release'), set that task's land_on to it; when they want one task's work left on "
    "its branch, set keep_on_branch:true; both only on a develop or maintain task with a "
    "project_dir. When this message asks to change the landing "
    "settings, return landing_changes:[{project:root, or null for every project's "
    "default,automatic?:true|false (null with a project goes back to the default),"
    "branch?:name,said:the user's exact words asking for it, naming the branch}]; "
    "main, master, stage and test can't be set from chat. A project's branch is its "
    "branch.integration decision and changes with it. Raticode applies them and adds the "
    "before and after to your reply, so don't say yourself that anything changed. Never "
    "return one the user didn't ask for in this message."
)


class LandingRefused(ValueError):
    """A landing change Raticode won't make, with the reason the user sees."""


class LandingChange(BaseModel):
    """A change to the landing settings the user asked Rem for in chat.

    ``project`` is a project root, or None for the default of every project. ``said``
    quotes the user's own words asking for it; Raticode checks they are in the message.
    """

    model_config = ConfigDict(extra="forbid")
    project: str | None = Field(default=None, max_length=4096)
    automatic: bool | None = None
    branch: str | None = Field(default=None, max_length=200)
    said: str = Field(min_length=1, max_length=300)

    @field_validator("branch")
    @classmethod
    def plain_branch(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not BRANCH_NAME.match(value):
            raise ValueError("Name a local branch, such as dev or release")
        return value


def quote_names_branch(said: str, branch: str) -> bool:
    """Whether the user's quoted words name ``branch`` as a whole word (or words).

    Compared as plain lowercase words, like the quote check itself, so ``feature/x``
    matches "feature x" but ``dev`` never matches inside "devices".
    """
    named = decision_book.plain_words(branch)
    return bool(named) and f" {named} " in f" {decision_book.plain_words(said)} "


def read(db: sqlite3.Connection, store: Any) -> dict[str, Any]:
    """The setting with its defaults: landing on, no default branch, no project overrides."""
    return normalize(store.setting(db, SETTING))


def normalize(raw: dict[str, Any]) -> dict[str, Any]:
    """A stored setting with its defaults filled in and anything malformed left out."""
    branch = str(raw.get("branch") or "").strip()
    projects = {
        str(key): {"automatic": bool(value["automatic"])}
        for key, value in (raw.get("projects") or {}).items()
        if isinstance(value, dict) and isinstance(value.get("automatic"), bool)
    }
    return {
        "automatic": raw.get("automatic") is not False,
        "branch": branch if BRANCH_NAME.match(branch) else "",
        "projects": projects,
    }


def automatic_for(settings: dict[str, Any], project: str | None) -> tuple[bool, str]:
    """Whether the project's finished work lands on its own, and whose choice that is."""
    key = decision_book.project_key(project)
    own = settings["projects"].get(key or "")
    if own is not None:
        return bool(own["automatic"]), "project"
    return bool(settings["automatic"]), "default"


def decided_branch(book: dict[str, Any], project: str | None) -> dict[str, Any] | None:
    """The project's landing branch decision in force, when it names a plain branch."""
    item = decision_book.in_force(book, decision_book.project_key(project), BRANCH_TOPIC)
    answer = str((item or {}).get("answer") or "").strip()
    return item if item is not None and BRANCH_NAME.match(answer) else None


def landing_branch(
    decided: dict[str, Any] | None, default: str, tips: dict[str, str] | None
) -> tuple[str, str, str]:
    """Where a project's finished work lands: (branch, source, default_missing).

    ``decided`` is the project's landing branch decision (``decided_branch``), ``default``
    the setting's default branch and ``tips`` the project's local branch tips
    (``branch_tips``, None when it isn't a repository). The decision wins. Without one the
    default counts only when the repository has it; otherwise the branch is "" and
    ``default_missing`` names the default, so nothing is said to land there.
    """
    if decided is not None:
        return str(decided["answer"]).strip(), "decision", ""
    if not default:
        return "", "", ""
    if tips is not None and default in tips:
        return default, "default", ""
    return "", "", default


TipsOf = Callable[[str], dict[str, str] | None]


def project_view(
    settings: dict[str, Any], book: dict[str, Any], project: str, tips_of: TipsOf
) -> dict[str, Any]:
    """One project's landing branch and automatic landing, and where each comes from.

    ``tips_of`` reads the project's local branch tips (``branch_tips``) once. ``branches``
    are their names, which Settings suggests for the project's branch field, and
    ``branch_missing`` is true when the decided branch is no longer one of them.
    """
    key = decision_book.project_key(project) or project
    decided = decided_branch(book, key)
    automatic, automatic_from = automatic_for(settings, key)
    tips = tips_of(key)
    branch, branch_from, missing = landing_branch(decided, settings["branch"], tips)
    return {
        "project": key,
        "name": Path(key).name,
        "branch": branch,
        "branch_from": branch_from,
        "default_missing": missing,
        "branch_missing": branch_from == "decision" and branch not in (tips or {}),
        "branches": sorted(tips or {})[:BRANCHES_SHOWN],
        "decision_id": decided["id"] if decided else None,
        "automatic": automatic,
        "automatic_from": automatic_from,
    }


def view(
    settings: dict[str, Any], book: dict[str, Any], projects: Iterable[str], tips_of: TipsOf
) -> dict[str, Any]:
    """The settings as Settings > Rem and the CLI show them, for these projects."""
    keys = dict.fromkeys(key for key in (decision_book.project_key(p) for p in projects) if key)
    keys.update(dict.fromkeys(settings["projects"]))
    return {
        "automatic": settings["automatic"],
        "branch": settings["branch"],
        "projects": [project_view(settings, book, key, tips_of) for key in keys],
    }


def for_prompt(
    settings: dict[str, Any], book: dict[str, Any], roots: Iterable[str], tips_of: TipsOf
) -> dict[str, Any]:
    """What Rem's chat sees: the defaults and each open project's branch and switch.

    A project whose repository lacks the default branch gets branch null, so Rem never
    says its work lands there.
    """
    return {
        "automatic": settings["automatic"],
        "default_branch": settings["branch"] or None,
        "projects": [
            {
                "root": item["project"],
                "branch": item["branch"] or None,
                "automatic": item["automatic"],
            }
            for item in view(settings, book, roots, tips_of)["projects"]
        ],
    }


def _shown(automatic: bool) -> str:
    return "on" if automatic else "off"


def _project_folder(named: str, *, gone_ok: bool) -> None:
    """Refuse a project that isn't an absolute path to a folder that exists.

    With ``gone_ok`` the folder may be gone, so a stale override can still be cleared.
    """
    path = Path(named)
    if not path.is_absolute():
        raise LandingRefused(f"Name the project by its full folder path, not {named}")
    if gone_ok:
        return
    try:
        found = path.is_dir()
    except OSError:
        found = False
    if not found:
        raise LandingRefused(f"There is no project folder at {named}")


def tips_read_now(projects: Iterable[str | None], tips_of: TipsOf) -> TipsOf:
    """Each named project's branch tips, read now; ``change`` then looks them up.

    Callers read them before opening the store's write transaction, so no git command runs
    while Rem's store is locked. Only absolute paths are read: ``change`` refuses the rest.
    """
    read: dict[str, dict[str, str] | None] = {}
    for named in projects:
        named = str(named or "").strip()
        key = decision_book.project_key(named) if named and Path(named).is_absolute() else None
        if key and key not in read:
            read[key] = tips_of(key)
    return lambda project: read.get(project)


def _branch_in_repository(project: str, branch: str, tips_of: TipsOf) -> None:
    """Refuse a landing branch the project's repository doesn't have, naming its branches."""
    tips = tips_of(project)
    name = Path(project).name
    if tips is None:
        raise LandingRefused(f"{name} isn't a git repository, so it has no branch {branch}.")
    if branch in tips:
        return
    have = sorted(tips)
    if not have:
        raise LandingRefused(f"{branch} isn't a branch in {name}. It has no branches yet.")
    named = have[:BRANCHES_NAMED]
    raise LandingRefused(
        f"{branch} isn't a branch in {name}. Its branches include {and_list(named)}."
    )


def change(
    db: sqlite3.Connection,
    store: Any,
    payload: dict[str, Any],
    *,
    via: str,
    tips_of: TipsOf,
) -> str:
    """Apply the user's change in the caller's transaction; returns what changed, in words.

    Without ``project``: ``automatic`` (bool) and ``branch`` (a branch name, or "" for
    none) set every project's default. With ``project``: ``automatic`` (bool, or None to
    use the default again) and ``branch``, which the project's landing branch decision
    takes, recorded as the user's (``via`` says where they asked), and which must be a
    local branch of its repository (``tips_of``, from ``tips_read_now`` before the
    transaction). The default branch stays free text,
    since it only applies where a repository has it. ``project`` is an absolute path to a
    folder that exists; only going back to the default (``automatic`` None, no
    ``branch``) also works for a folder that is gone.
    """
    unknown = set(payload) - {"project", "automatic", "branch", "said"}
    if unknown:
        raise LandingRefused(f"Unknown landing setting: {', '.join(sorted(unknown))}")
    settings = read(db, store)
    raw = store.setting(db, SETTING)
    named = str(payload.get("project") or "").strip()
    project = decision_book.project_key(named or None)
    automatic = payload.get("automatic", ...)
    if automatic is not ... and automatic is not None and not isinstance(automatic, bool):
        raise LandingRefused("Automatic landing is true or false")
    branch = payload.get("branch")
    if branch is not None:
        branch = str(branch).strip()
        if (branch or project) and not BRANCH_NAME.match(branch):
            raise LandingRefused("Name a local branch, such as dev or release")
    # Only going back to the default works for a folder that is gone, so its stale
    # override can be cleared; anything else would be kept for a folder that isn't there.
    if project is not None:
        _project_folder(named, gone_ok=automatic is None and branch is None)
        if branch is not None:
            _branch_in_repository(project, branch, tips_of)
    said: list[str] = []
    where = f"{Path(project).name}" if project else "every project"
    if project is None:
        if automatic is None:
            raise LandingRefused("Turn automatic landing on or off")
        if automatic is not ... and automatic != settings["automatic"]:
            raw["automatic"] = automatic
            said.append(
                f"Automatic landing for {where} by default: {_shown(settings['automatic'])} "
                f"→ {_shown(automatic)}"
            )
        if branch is not None and branch != settings["branch"]:
            raw["branch"] = branch
            said.append(
                f"Default landing branch: {settings['branch'] or 'none'} → {branch or 'none'}"
            )
    else:
        if automatic is not ...:
            before, _ = automatic_for(settings, project)
            overrides = dict(raw.get("projects") or {})
            if automatic is None:
                overrides.pop(project, None)
            else:
                overrides[project] = {"automatic": automatic}
            raw["projects"] = overrides
            after, _ = automatic_for(normalize({**raw, "projects": overrides}), project)
            if before != after or automatic is None:
                said.append(
                    f"Automatic landing in {where}: {_shown(before)} → {_shown(after)}"
                    + (" (the default)" if automatic is None else "")
                )
        if branch is not None:
            book = decision_book.read(db, store)
            current = decided_branch(book, project)
            previous = str(current["answer"]).strip() if current else ""
            if branch != previous:
                decision_book.change(
                    db,
                    store,
                    {
                        "action": "add",
                        "topic": BRANCH_TOPIC,
                        "project": project,
                        "question": f"Which branch does finished work in {where} land on?",
                        "answer": branch,
                        "why": "Set in the landing settings.",
                    },
                    actor="user",
                    source=via,
                )
                said.append(f"Landing branch in {where}: {previous or 'none'} → {branch}")
    if not said:
        return "The landing settings already say that; nothing changed."
    store.set_setting(db, SETTING, raw)
    return "Landing settings changed: " + "; ".join(said) + "."


def change_from_chat(
    db: sqlite3.Connection,
    store: Any,
    asked: LandingChange,
    message: str,
    projects: list[dict[str, Any]],
    tips_of: TipsOf,
) -> str:
    """Apply a landing change the user asked for in chat, in the reply's transaction.

    Only with the user's own words, which Raticode finds in their message, and only for
    a project open in the window. ``tips_of`` holds the branches read before the
    transaction (``tips_read_now``). Returns what changed, or why nothing did.
    """
    if not decision_book.said_in(asked.said, message):
        return "I didn't change the landing settings: I couldn't find that request in your message."
    if asked.branch is not None:
        # Any ten words of the message would pass said_in, so the quote must name the
        # branch itself; and a release branch is never set from chat (D-4), only by
        # the user's own click in Settings, the CLI or the Decisions list.
        if not quote_names_branch(asked.said, asked.branch):
            return (
                "I didn't change the landing settings: the words I found in your "
                f"message don't name {asked.branch}."
            )
        if asked.branch in RELEASE_BRANCHES:
            return (
                f"I didn't change the landing settings: {asked.branch} is a release "
                "branch, so only Settings > Rem > Landing, `Raticode rem landing` or "
                "the project's landing branch decision can make it a landing branch."
            )
    project = None
    if asked.project:
        key = decision_book.project_key(asked.project)
        roots = {decision_book.project_key(p.get("root")) for p in projects}
        if key not in roots:
            return (
                "I didn't change the landing settings: "
                f"{asked.project} isn't one of the open projects."
            )
        project = key
    payload: dict[str, Any] = {"project": project}
    if "automatic" in asked.model_fields_set:
        payload["automatic"] = asked.automatic
    if asked.branch is not None:
        payload["branch"] = asked.branch
    try:
        return change(db, store, payload, via="chat", tips_of=tips_of)
    except (LandingRefused, decision_book.DecisionRefused) as exc:
        return f"I didn't change the landing settings: {exc}"


def outcome(run: dict[str, Any]) -> dict[str, Any] | None:
    """What happened to a finished run's branch, for its update in chat, or None.

    ``landed_on`` when Raticode landed it, or a worker under the skill did and Raticode
    checked; ``kept_on_branch`` when landing was off for it and the work stays there.
    """
    landed = run.get("landed")
    if isinstance(landed, dict) and landed.get("landing_branch"):
        return {
            "landed_on": landed["landing_branch"],
            "commit": str(landed.get("tip") or "")[:12],
            "by": "Raticode",
        }
    worktree = run.get("worktree") or {}
    if worktree.get("stays") and worktree.get("branch"):
        return {
            "kept_on_branch": worktree["branch"],
            "worktree": worktree.get("checkout"),
            "would_land_on": worktree.get("lands"),
            "why": str(worktree["stays"])
            if isinstance(worktree["stays"], str)
            else str(run.get("landing_off") or "automatic landing is off"),
        }
    if (
        run.get("state") == "succeeded"
        and run.get("landing_branch")
        and run.get("branch_tips") is not None
        and run.get("work_branches")
    ):
        return {"landed_on": run["landing_branch"], "by": "the worker, checked by Raticode"}
    return None


def sentence(found: dict[str, Any] | None) -> str:
    """The landing outcome as one plain sentence, for updates written without a model."""
    if not found:
        return ""
    if found.get("landed_on"):
        at = f" at {found['commit']}" if found.get("commit") else ""
        return f"Raticode landed it on local {found['landed_on']}{at}."
    return (
        f"It stays on branch {found['kept_on_branch']}"
        + (f" in {found['worktree']}" if found.get("worktree") else "")
        + f"; Raticode didn't land it because {found['why']}."
    )
