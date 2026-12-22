"""Phone approvals, carried out by the desktop's own services.

Nothing here runs unless the user turns on remote control for that phone in
Paired devices. Decisions use the same desktop approval code path as the desktop
UI, so a phone can never widen a desktop policy. Every decision names an action
digest; a changed request needs a fresh phone review.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from gofer.devices.registry import PairingError

REMOTE_KINDS = frozenset({"approval.request", "approval.resolve"})


def _digest(value: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _phone_next(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A gate's next list in the phone's words and limits (event.schema.json)."""

    def names(value: Any) -> list[str]:
        items = value if isinstance(value, list) else []
        return [str(item)[:160] for item in items if str(item)][:32]

    result = []
    for step in steps[:10]:
        answer = step.get("answer")
        if answer not in {"approve", "reject", "option", "timeout"}:
            continue
        entry: dict[str, Any] = {"answer": answer}
        if answer == "option":
            option = str(step.get("option") or "")[:60]
            if not option:
                continue
            entry["option"] = option
        entry["runs"] = names(step.get("runs"))
        entry["may_run"] = names(step.get("mayRun"))
        result.append(entry)
    return result


class RemoteControl:
    def __init__(self, application: Any) -> None:
        self.app = application
        self.db = application.registry.db
        self.db.execute("CREATE TABLE IF NOT EXISTS device_remote_control (peer TEXT PRIMARY KEY)")
        self.data_dir: Path | None = None
        self.decide_workflow: Callable[..., Any] | None = None
        # Phones that said, on their last approvals request, that they show option
        # buttons. Older phones reject unknown fields, so they never see options and
        # aren't sent gates they can't answer.
        self._choice_peers: set[str] = set()
        # Phones that asked for what each answer runs next, for the same reason.
        self._next_peers: set[str] = set()

    # Local authenticated settings API only.
    def enable(self, peer: str, enabled: bool) -> None:
        with self.app.registry.transaction():
            self.app._trusted(peer)
            if self.app.registry._row(peer)["role"] != "controller":
                raise PairingError("phone_required")
            if enabled:
                self.db.execute("INSERT OR IGNORE INTO device_remote_control VALUES (?)", (peer,))
            else:
                self.db.execute("DELETE FROM device_remote_control WHERE peer=?", (peer,))

    def enabled(self) -> list[str]:
        return [r[0] for r in self.db.execute("SELECT peer FROM device_remote_control")]

    def allowed(self, peer: str) -> bool:
        # Using Raticode from the phone includes approvals.
        return (
            self.db.execute("SELECT 1 FROM device_remote_control WHERE peer=?", (peer,)).fetchone()
            is not None
            and peer in self.app.workspace.enabled()
        ) or self.app.desktop.allowed(peer)

    def handle(self, peer: str, event: dict[str, Any]) -> list[dict[str, Any]] | None:
        kind = event["type"]
        if kind not in REMOTE_KINDS:
            return None

        def reject(code: str, detail: str) -> list[dict[str, Any]]:
            return [
                self.app._emit(
                    peer, event, "error", {"code": code, "retryable": False, "detail": detail}
                )
            ]

        if kind == "approval.request":
            # Without the opt-in, snapshots say so and carry no approvals.
            return [self._snapshot(peer, event)]
        if not self.allowed(peer):
            return reject(
                "unauthorized",
                "Turn on Allow workflow approvals for this phone in desktop Paired devices.",
            )
        try:
            self._resolve(peer, event["payload"])
            return [self._snapshot(peer, event)]
        except (ValueError, OSError) as exc:
            # Desktop service messages are written for the user and contain no secrets.
            return reject("conflict", str(exc)[:1000] or "The desktop could not apply this action.")

    def _snapshot(self, peer: str, event: dict[str, Any]) -> dict[str, Any]:
        allowed = self.allowed(peer)
        if event["type"] == "approval.request":
            for flag, peers in (
                ("include_choices", self._choice_peers),
                ("include_next", self._next_peers),
            ):
                if event["payload"].get(flag) is True:
                    peers.add(peer)
                else:
                    peers.discard(peer)
        choices = peer in self._choice_peers
        steps = peer in self._next_peers
        approvals = [
            {k: v for k, v in item.items() if not k.startswith("_")}
            | ({"next": item["_next"]} if steps else {})
            for item in (self.approvals(peer) if allowed else [])
            if choices or not item["_needs_choices"]
        ]
        if not choices:
            for item in approvals:
                item.pop("options", None)
                item.pop("reply", None)
        payload = {"remote_allowed": allowed, "approvals": approvals}
        result: dict[str, Any] = self.app._emit(peer, event, "approval.snapshot", payload)
        return result

    def approvals(self, peer: str) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        if self.data_dir is not None:
            from gofer.core.approvals import ApprovalStore

            for request in ApprovalStore(self.data_dir).list_pending()[:50]:
                if request.decision is not None:
                    continue
                identity: dict[str, Any] = {
                    "source": "workflow",
                    "workflow": request.workflow_id,
                    "run": request.run_id,
                    "node": request.node_id,
                    "message": request.message,
                    "requested_at": request.requested_at,
                }
                # Only set on gates that use them, so plain gates keep their digests.
                answer: dict[str, Any] = {}
                if request.options:
                    answer["options"] = [option[:60] for option in request.options[:8]]
                if request.reply_mode != "none":
                    answer["reply"] = request.reply_mode
                identity.update(answer)
                result.append(
                    {
                        "approval_id": str(
                            uuid5(
                                NAMESPACE_URL,
                                "raticode-workflow-approval:"
                                f"{request.workflow_id}:{request.run_id}:{request.node_id}",
                            )
                        ),
                        "action_digest": _digest(identity),
                        "source": "workflow",
                        "title": f"Workflow {request.workflow_id}"[:160],
                        "summary": (request.message or "Approval requested")[:1000],
                        "requested_at": str(request.requested_at)[:80],
                        "instruction_required": False,
                        **answer,
                        "_target": identity,
                        "_needs_choices": bool(request.options) or request.reply_mode == "required",
                        "_next": _phone_next(request.next_steps),
                    }
                )
        return result[:50]

    def _resolve(self, peer: str, payload: dict[str, Any]) -> None:
        match = next(
            (a for a in self.approvals(peer) if a["approval_id"] == payload["approval_id"]), None
        )
        if match is None:
            raise ValueError("This approval was already answered or is no longer pending.")
        if match["action_digest"] != payload["action_digest"]:
            raise ValueError("This approval changed on desktop. Review it again.")
        target = match["_target"]
        approve = payload["decision"] == "approve"
        instruction = str(payload.get("instruction", "")).strip()
        assert self.decide_workflow is not None
        choice = payload.get("choice")
        if target.get("options") and choice is None:
            raise ValueError(
                "This approval has options. Update Raticode Mobile to answer it, or "
                "answer it on your computer."
            )
        # A gate that asks for a reply takes the typed text as its reply.
        replied = "reply" in target
        self.decide_workflow(
            target["workflow"],
            target["run"],
            target["node"],
            "approved" if approve else "rejected",
            self.data_dir,
            decided_by="phone",
            notes="" if replied else instruction,
            choice=choice,
            reply=instruction if replied else "",
        )
