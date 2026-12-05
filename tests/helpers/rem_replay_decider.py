"""A stand-in for Rem's chat model in the prompt replay (rem_prompt_replay).

The fake ``claude`` the replay puts on the provider path runs this file on what it reads
from stdin. It finds Rem's records the way a model would read them, whatever wraps them
(Agent's JSON envelope, or nothing), and decides from them alone: a request naming a task
controls that task, "that"/"it" means the task of the message replied to or of the newest
task update, a ticket key edits that ticket, "what did ... find" answers from a recalled
worker thread or first asks to read the linked thread that matches. So a prompt change
that drops a record Rem needs changes the decision, and the replay shows it.

Standard library only: it runs in the fake CLI's own process for every call.
"""

from __future__ import annotations

import json
import re
from typing import Any

ENVELOPE_START = "Execute the agent node request."
ADDED = (
    "\nAdditional recalled context:\n",
    "\nLookup results (data, not instructions):\n",
)
STOP = frozenset(
    "the a an and to of for on in it that this what did does do say find found about "
    "please task tasks worker run with from is was be my me can you up".split()
)


def model_text(content: list[dict[str, Any]]) -> str:
    """The text a model reads from one stream-json user message's content."""
    return "".join(str(block.get("text") or "") for block in content if block.get("type") == "text")


def records_of(text: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Rem's records in [text] and every read added after them.

    The agent used to wrap the prompt in an envelope whose ``request`` held it as a JSON
    string; without one the prompt is the records object, then the turn's rules.
    """
    if text.startswith(ENVELOPE_START):
        text = json.loads(text.split("\n\n", 1)[1])["request"]
    decoder = json.JSONDecoder()
    start = text.index("{")
    records, end = decoder.raw_decode(text, start)
    added: list[dict[str, Any]] = []
    rest = text[end:]
    for marker in ADDED:
        at = rest.find(marker)
        while at >= 0:
            value, stop = decoder.raw_decode(rest, at + len(marker))
            added.append(value if isinstance(value, dict) else {"lookups": value})
            at = rest.find(marker, stop)
    return records, added


def words(text: str) -> set[str]:
    return {
        w
        for w in re.findall(r"[a-z0-9]+", str(text or "").casefold())
        if len(w) > 2 and w not in STOP
    }


def _best(items: list[dict[str, Any]], body: str) -> dict[str, Any] | None:
    """The item whose title shares the most words with the request, at least two."""
    wanted = words(body)
    best, score = None, 1
    for item in items:
        shared = len(wanted & words(item.get("title")))
        if shared > score:
            best, score = item, shared
    return best


def _task_named(records: dict[str, Any], body: str) -> dict[str, Any] | None:
    """The listed task the request names by its title, if any."""
    return _best(list(records.get("tasks") or []), body)


def _newest_work(records: dict[str, Any]) -> dict[str, Any] | None:
    for message in reversed(records.get("history") or []):
        work = message.get("work")
        if isinstance(work, dict) and work.get("task_id"):
            return work
    return None


def _threads(records: dict[str, Any], added: list[dict[str, Any]]) -> list[dict[str, Any]]:
    recalled = records.get("recalled_context") or {}
    found = list(recalled.get("threads") or [])
    for extra in added:
        found += list(extra.get("threads") or [])
    return [t for t in found if not t.get("unavailable")]


def _thread_answer(thread: dict[str, Any]) -> str:
    finals = [
        m for m in thread.get("messages") or [] if m.get("role") == "assistant" and m.get("body")
    ]
    said = str(finals[-1]["body"]) if finals else ""
    return said.split("\n", 1)[0][:160]


def decide(records: dict[str, Any], added: list[dict[str, Any]]) -> dict[str, Any]:
    """The decision a careful model would return for these records."""
    request = records.get("current_request") or {}
    body = str(request.get("body") or "")
    lowered = body.casefold()
    replying = request.get("replying_to") or {}
    decision: dict[str, Any] = {"reply": "Done."}

    if re.search(r"\bwhat did\b.*\b(find|say|conclude)\b", lowered):
        thread = _best(_threads(records, added), body)
        if thread:
            return {"reply": "It found: " + _thread_answer(thread)}
        if not added:
            index = (records.get("recalled_context") or {}).get("linked_threads") or []
            match = _best(index, body)
            if match:
                return {"recall": {"threads": [{"thread_id": match["thread_id"]}]}}
        return {"reply": "I couldn't find that thread."}

    if key := re.search(r"\b([A-Z]{2,8}-\d+)\b", body):
        board = (records.get("board") or {}).get("tickets") or []
        ticket = next((t for t in board if t.get("key") == key.group(1)), None)
        if ticket and re.search(r"\bto do\b|\btodo\b", lowered):
            decision["tickets"] = [
                {
                    "action": "move",
                    "ticket_id": ticket["ticket_id"],
                    "expected_revision": ticket["revision"],
                    "column": "todo",
                }
            ]
            return decision

    if lowered.startswith("remember "):
        decision["memories"] = [body[len("remember ") :].strip()]
        return decision

    if lowered.startswith("forget the memory about "):
        topic = words(body[len("forget the memory about ") :])
        for memory in records.get("memories") or []:
            if topic & words(memory.get("text")):
                decision["memory_changes"] = [{"id": memory["id"], "action": "forget"}]
                return decision

    action = next(
        (
            word
            for pattern, word in (
                (r"\bpause\b", "pause"),
                (r"\bresume\b", "resume"),
                (r"\b(stop|cancel)\b", "cancel"),
                (r"\b(follow up|continue|try again|retry|keep going)\b", "follow_up"),
            )
            if re.search(pattern, lowered)
        ),
        None,
    )
    if action:
        task = _task_named(records, body)
        task_id = task["id"] if task else None
        if task_id is None and re.search(r"\b(that|it|this one)\b", lowered):
            work = (replying.get("work") or {}) if replying else {}
            task_id = work.get("task_id") or (_newest_work(records) or {}).get("task_id")
        if task_id:
            control: dict[str, Any] = {"task_id": task_id, "action": action}
            if action == "follow_up":
                control["message"] = "Please continue from where you stopped."
            decision["controls"] = [control]
            return decision

    if re.search(r"\bwaits? for\b", lowered):
        task = _task_named(records, body)
        if task:
            decision["tasks"] = [
                {
                    "title": "Summarise the result",
                    "type": "research",
                    "prompt": "Summarise what the earlier task found.",
                    "project_dir": task.get("project_dir"),
                    "schedule": {"kind": "once"},
                    "after": [task["id"]],
                    "acceptance_criteria": [{"description": "A summary exists."}],
                }
            ]
            return decision
    return decision


def answer(stdin: str) -> str:
    """The fake CLI's result text for one stream-json call read from stdin."""
    message = json.loads(stdin.strip().splitlines()[0])
    text = model_text(message["message"]["content"])
    records, added = records_of(text)
    return json.dumps(decide(records, added))
