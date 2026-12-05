"""Read ``git worktree list --porcelain -z`` output.

Each caller runs git itself, with its own timeout, error handling and repository trust
flags, and hands the output here. With ``-z`` git ends every field with a NUL and every
record with one more, so a folder name holding a newline (or a line that looks like
``branch refs/heads/main``) stays inside its path.
"""

from __future__ import annotations

from dataclasses import dataclass

HEADS = "refs/heads/"


@dataclass(frozen=True)
class Worktree:
    """One checkout git lists.

    ``branch`` is the checked-out ref with ``refs/heads/`` removed; ``ref`` keeps the
    full ref so a ref outside ``refs/heads/`` is never taken for a branch.
    """

    path: str
    head: str | None = None
    branch: str | None = None
    ref: str | None = None
    detached: bool = False
    locked: bool = False
    prunable: bool = False
    bare: bool = False


def parse_worktree_list(text: str | None) -> list[Worktree]:
    """The records in ``git worktree list --porcelain -z`` output, main checkout first."""
    records: list[Worktree] = []
    fields: dict[str, str] = {}

    def finish() -> None:
        if fields.get("worktree"):
            ref = fields.get("branch")
            records.append(
                Worktree(
                    path=fields["worktree"],
                    head=fields.get("HEAD"),
                    branch=ref.removeprefix(HEADS) if ref else None,
                    ref=ref,
                    detached="detached" in fields,
                    locked="locked" in fields,
                    prunable="prunable" in fields,
                    bare="bare" in fields,
                )
            )
        fields.clear()

    for field in (text or "").split("\0"):
        if not field:
            finish()
            continue
        key, _, value = field.partition(" ")
        if key == "worktree":
            finish()
        fields.setdefault(key, value)
    finish()
    return records


def checkout_of(records: list[Worktree], branch: str) -> str | None:
    """The folder where local branch ``branch`` is checked out; None when it isn't."""
    ref = HEADS + branch
    return next((record.path for record in records if record.ref == ref), None)


def main_checkout(records: list[Worktree]) -> str | None:
    """The repository's main checkout (or its bare folder); git always lists it first."""
    return records[0].path if records else None


def branch_folders(records: list[Worktree]) -> dict[str, str]:
    """Each checked-out local branch and the folder it is checked out in."""
    return {
        record.ref.removeprefix(HEADS): record.path
        for record in records
        if record.ref and record.ref.startswith(HEADS)
    }
