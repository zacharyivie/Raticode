"""A paired desktop that could take a waiting start, offered for the user to pick.

When a Rem task waits because this computer has no room, the placement snapshot
(gofer.core.placement_reader) may hold a paired desktop that has a free worker and
passes every check for that start (gofer.core.placement_eligibility). ``suggest`` finds
the first such desktop in the user's order and says so: "<computer> has room: Run
there". Nothing starts there on its own. Work goes there only when the user picks it,
and only a research or conversation task, the types a pinned task can hand over
(gofer.ui.rem_remote_tasks). The pick pins the run to that desktop with
``chosen_by: user``, and counts as the user's own start.

Everything here only reads the snapshot; it grants nothing and starts nothing.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from gofer.core.placement_eligibility import Start, check

if TYPE_CHECKING:
    from gofer.core.placement_reader import Snapshot

RUN_THERE = "Run there"


@dataclass(frozen=True)
class Suggestion:
    """One paired desktop offered for a waiting start."""

    computer_id: str
    computer_name: str
    project_name: str | None = None

    @property
    def text(self) -> str:
        return f"{self.computer_name} has room: {RUN_THERE}"

    def public(self) -> dict[str, Any]:
        """What a waiting run keeps and clients show."""
        return {
            "computer_id": self.computer_id,
            "computer_name": self.computer_name,
            "project": self.project_name or "",
            "text": self.text,
            # Every suggestion can be picked; nothing has to be granted first.
            "pick": True,
            "grant": "",
        }


def suggest(snapshot: Snapshot, start: Start) -> Suggestion | None:
    """The first paired desktop, in the user's order, with room for ``start``.

    None when no paired desktop has a free worker and passes the checks, or when the
    start isn't a type a pin can hand over to another computer.
    """
    if not start.read_only:
        return None
    for computer in snapshot.computers:
        reading = snapshot.desktops.get(computer.id)
        if reading is None or replace(computer, unusable=None).room() <= 0:
            continue
        answer = check(reading, replace(start, pinned=True), snapshot.fingerprint)
        if answer.usable:
            return Suggestion(computer.id, computer.name, answer.project_name)
    return None
