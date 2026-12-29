"""RT Computer Use from a paired phone: the phone as a remote, never as the hands.

``computer.status`` tells the phone whether Rem is using this computer: which thread,
the status line the on-screen bar shows, whether the user's mouse paused it, and the
approvals and questions waiting there. ``computer.control`` answers one of them (Allow,
Deny or a question's choice), resumes Rem after the user took over the mouse, or stops
Rem, which ends that turn's access as Stop on the bar does.

Both call the desktop window's own RT Computer Use service with the admin token the
window gave this backend (``computer_tools.desktop_computer_service``), the same
``status``, ``answer``, ``resume`` and ``stop`` the bar's buttons use. The phone can't
click, type, see screenshots or widen what the gate allows: Rem acts only through its
turn's capability, behind the desktop's gate. A phone with Use Raticode from this phone on
has the user's trust, so its tap is the user's answer; like every phone request it
passes the phone guard first.

To start or steer, the phone turns on Computer in the thread's tools and sends the
thread a message, as it does for any other tool; ``thread_id`` names the thread using
the computer so the phone can open it. Nothing here exists while RT Computer Use is off
in Feature Preview.

A phone on a desktop that answers live records (``phone_live``) also gets live voice:
its microphone feeds the window's live voice session (``phone``), the instruction queue,
the bar's reply and voice state (the paired phone is trusted like the desktop, so they
are no longer kept to this desktop), Clear queue, and a masked still of the screen
(``preview``). ``watch`` waits for the next change instead of the phone polling.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any

from gofer.devices.desktop_control import Refused
from gofer.ui.computer_tools import computer_use_enabled, desktop_computer_service
from gofer.ui.desktop_grants import DesktopService, post, thread_owner

CONTROLS = frozenset({"answer", "resume", "stop"})
# Live voice controls, only on the live channel (``phone_live``).
VOICE_CONTROLS = frozenset({"voice_start", "voice_stop", "clear_queue", "wake_start", "wake_stop"})
# Controls that name the session they were tapped for: a late one can't end a newer session.
SESSION_CONTROLS = frozenset({"resume", "stop", "clear_queue"})
# What each live voice control asks the window's live voice to do.
_VOICE_EVENTS: dict[str, dict[str, Any]] = {
    "voice_start": {"event": "start"},
    "voice_stop": {"event": "stop"},
    "wake_start": {"event": "wake", "on": True},
    "wake_stop": {"event": "wake", "on": False},
}
OFF = "Turn on RT Computer Use in Settings > Developer > Feature Preview on your computer."
UNREACHABLE = "Raticode's window on your computer didn't answer. Open it and try again."
_APPROVAL_ID = re.compile(r"a\d{1,9}")
_KINDS = frozenset({"app", "action", "question"})
_TURNS_KEPT = 32
_SESSION = re.compile(r"[A-Za-z0-9:_.-]{1,128}")
_VOICE = frozenset({"starting", "listening", "waiting-for-silence"})
# What a spoken answer can't do: allow a warning, or make the first permission choice at all.
_CLICKS = frozenset({"allow", "any"})
_QUEUE_STATES = frozenset({"waiting", "running"})


def _cut(text: str, limit: int) -> str:
    """[text] cut to [limit] as the phone counts it, where an emoji is two characters.

    A phone refuses a whole state record with a longer text, and the approvals in it.
    """
    return text.encode("utf-16-le", "replace")[: 2 * limit].decode("utf-16-le", "ignore")


def _text(value: Any, limit: int) -> str:
    return _cut(" ".join(str(value or "").split()), limit)


class ComputerTurns:
    """Which thread each RT Computer Use grant holder is, so the phone can open it.

    The desktop names a holder by ``thread_owner`` (a hash of the thread ID); the
    backend records the thread when it grants a turn (``remember``).
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._threads: dict[str, tuple[str, float]] = {}

    def remember(self, workflow: Mapping[str, Any] | None) -> None:
        thread = (workflow or {}).get("chatThreadId") or (workflow or {}).get("id")
        if not isinstance(thread, str) or not thread:
            return
        owner = thread_owner(dict(workflow or {}))
        with self._lock:
            self._threads[owner] = (thread[:128], time.monotonic())
            for stale in sorted(self._threads, key=lambda key: self._threads[key][1])[
                :-_TURNS_KEPT
            ]:
                del self._threads[stale]

    def thread(self, owner: str) -> str:
        """The holder's thread; without a holder name, the thread granted last."""
        with self._lock:
            if owner:
                found = self._threads.get(owner)
                return found[0] if found else ""
            latest = max(self._threads.values(), key=lambda item: item[1], default=None)
            return latest[0] if latest else ""


TURNS = ComputerTurns()


def remember_computer_turn(workflow: Mapping[str, Any] | None) -> None:
    """Note the thread of a turn granted RT Computer Use (see ``ComputerTurns``)."""
    TURNS.remember(workflow)


class PhoneComputer:
    def __init__(
        self,
        service: Callable[[], DesktopService | None] = desktop_computer_service,
        turns: ComputerTurns = TURNS,
    ) -> None:
        self._service = service
        self._turns = turns

    def available(self) -> bool:
        return computer_use_enabled() and self._service() is not None

    def _admin(self, payload: dict[str, Any], *, timeout: float = 5) -> dict[str, Any]:
        if not computer_use_enabled():
            raise Refused("unavailable", OFF)
        service = self._service()
        if service is None:
            raise Refused("unavailable", OFF)
        try:
            return post(
                f"{service.url}/admin",
                service.admin_token,
                payload,
                timeout=timeout,
                name=service.name,
                unavailable=UNREACHABLE,
            )
        except ValueError as exc:
            raise Refused("unavailable", str(exc) or UNREACHABLE) from None

    def status(self) -> dict[str, Any]:
        """What the on-screen bar shows, without screenshots, coordinates or typed text.

        A phone that reads this, instead of the live channel, never feeds live voice.
        """
        return self.state(self.status_view(), phone_source=False)

    def status_view(self) -> dict[str, Any]:
        """The window's own status answer, for ``state``."""
        return self._admin({"action": "status"})

    def watch_view(self, after: int, timeout_ms: int) -> tuple[int, dict[str, Any]]:
        """Waits up to [timeout_ms] for a change after version [after]: (version, view)."""
        view = self._admin(
            {"action": "watch", "after": after, "timeoutMs": timeout_ms},
            timeout=timeout_ms / 1000 + 5,
        )
        version = view.get("version")
        return (version if isinstance(version, int) and version >= 0 else 0), view

    def state(self, view: Mapping[str, Any], *, phone_source: bool = True) -> dict[str, Any]:
        """The phone's view of the window's status answer [view].

        [phone_source]: the phone asking is the one whose microphone the window names as
        live voice's source; another phone sees the desktop's microphone instead.
        """
        supported = view.get("support") != "unsupported"
        result: dict[str, Any] = {
            "supported": supported,
            "reason": "" if supported else _text(view.get("reason"), 300),
            "active": bool(view.get("active")),
        }
        if "canStart" in view:
            # A window that answers live voice controls.
            result.update(
                {
                    "can_start": supported and bool(view.get("canStart")),
                    "wake_word": _text(view.get("wakeWord"), 40),
                    "phone_wake": bool(view.get("phoneWake")) and phone_source,
                    "preview": supported and bool(view.get("preview")),
                }
            )
        number = view.get("replyNumber")
        number = number if isinstance(number, int) and number >= 0 else 0
        if not result["active"]:
            ending = view.get("ending")
            if isinstance(ending, Mapping) and ending.get("text"):
                # Why live voice from the phone ended, such as words Rem didn't get.
                result["reply"] = _text(ending.get("text"), 600)
                result["reply_number"] = number
                result["failed"] = ending.get("failed") is True
            return result
        approvals = []
        for item in view.get("approvals") or []:
            if not isinstance(item, Mapping):
                continue
            identifier = str(item.get("id") or "")
            kind = str(item.get("kind") or "")
            if not _APPROVAL_ID.fullmatch(identifier) or kind not in _KINDS:
                continue
            choices = [
                _text(choice, 40)
                for choice in (item.get("choices") or [])[:4]
                if isinstance(choice, str) and choice.strip()
            ]
            # Rem's note on a question it directs ("Rem needs you: …") shows after the
            # question, as it does on the bar, within the protocol's 300 characters.
            note = _text(item.get("note"), 160)
            text = (
                f"{_text(item.get('text'), 297 - len(note))} · {note}"
                if note
                else _text(item.get("text"), 300)
            )
            approval: dict[str, Any] = {
                "id": identifier,
                "kind": kind,
                "app": _text(item.get("app"), 60),
                "text": text,
                "choices": choices if kind == "question" else [],
            }
            if item.get("click") in _CLICKS:
                approval["click"] = item["click"]
            approvals.append(approval)
        steps = view.get("steps")
        result.update(
            {
                "label": _text(view.get("label"), 60) or "Rem",
                # What live voice just heard follows it, as on the desktop's bar.
                "status": _text(
                    " ".join(filter(None, (view.get("status"), view.get("heard")))), 200
                ),
                "paused": bool(view.get("paused")),
                "steps": steps if isinstance(steps, int) and steps >= 0 else 0,
                "approvals": approvals[:8],
                "thread_id": self._turns.thread(_text(view.get("owner"), 64)),
            }
        )
        if "canStart" not in view:
            return result
        session = str(view.get("session") or "")
        source = str(view.get("voiceSource") or "")
        if source == "phone" and not phone_source:
            source = "desktop"
        queue = [
            {"text": _text(item.get("text"), 300), "running": item.get("state") == "running"}
            for item in (view.get("queue") or [])[:32]
            if isinstance(item, Mapping) and item.get("state") in _QUEUE_STATES
        ]
        voice = str(view.get("voice") or "")
        result.update(
            {
                "session": session if _SESSION.fullmatch(session) else "",
                "voice": voice if voice in _VOICE else "",
                "voice_status": _text(view.get("voiceStatus"), 60),
                "voice_source": source if source in ("desktop", "phone") else "",
                "queue": queue,
                "reply": _cut(str(view.get("reply") or ""), 2000).strip(),
                "reply_number": number,
                "failed": bool(view.get("failed")),
            }
        )
        return result

    def phone(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Hands a phone's live voice event to the window: start, stop, wake or audio."""
        return self._admin({"action": "phone", **payload}, timeout=3)

    def preview(self, max_side: int, quality: int) -> dict[str, Any]:
        """A masked still of the screen from the window, or an empty ``jpeg``."""
        return self._admin({"action": "preview", "maxSide": max_side, "quality": quality})

    def act(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """Answer, resume or stop, then the new status. A stale answer is a conflict."""
        self.control(params)
        return self.status()

    def control(
        self,
        params: Mapping[str, Any],
        *,
        voice: bool = False,
        allowed: Callable[[], bool] = lambda: True,
    ) -> None:
        """Carries out one control; [voice] allows the live voice controls too.

        [allowed] is asked once more right before the window is told, after the lookups
        that can wait on it: ``Refused("unauthorized")`` when the phone may no longer act.

        A control that names a ``session`` other than the window's current one is for a
        session that already ended: ``Refused("ended")``, and nothing happens, so a Stop
        sent late can't end a newer session.
        """
        control = str(params.get("control") or "")
        if control not in CONTROLS and not (voice and control in VOICE_CONTROLS):
            raise Refused("invalid", "Choose Allow, Deny, an answer, Resume or Stop.")
        session = str(params.get("session") or "")
        if session and control in SESSION_CONTROLS:
            current = str(self.status_view().get("session") or "")
            if current != session:
                raise Refused("ended", "That RT Computer Use session already ended.")
        if not allowed():
            raise Refused("unauthorized", "This phone can't use RT Computer Use now.")
        if control == "answer":
            identifier = str(params.get("approval_id") or "")
            value = str(params.get("value") or "")
            if not _APPROVAL_ID.fullmatch(identifier) or not 0 < len(value) <= 40:
                raise Refused("invalid", "Choose Allow, Deny or one of the answers.")
            reply = self._admin({"action": "answer", "id": identifier, "value": value})
            if not reply.get("answered"):
                raise Refused(
                    "conflict", "That question was already answered, or Rem stopped waiting."
                )
        elif control == "resume":
            if not self._admin({"action": "resume"}).get("resumed"):
                raise Refused("conflict", "Rem isn't paused.")
        elif control == "stop":
            # Stopping when Rem already stopped is what the user wanted: not an error.
            self._admin({"action": "stop"})
        elif control == "clear_queue":
            self._admin({"action": "clear"})
        else:
            event = _VOICE_EVENTS[control]
            if control == "voice_start" and params.get("wake") is True:
                # The phone heard the wake word itself: its sound starts with that phrase.
                event = {**event, "wake": True}
            reply = self.phone(event)
            if not reply.get("ok"):
                raise Refused(
                    "unavailable",
                    _text(reply.get("detail"), 300) or "Live voice can't start right now.",
                )
