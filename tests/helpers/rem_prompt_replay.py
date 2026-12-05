"""Replay Rem's chat replies through a fake Claude Code to measure their prompts.

Rem keeps prompt sizes, never prompt text, so a change to the chat prompt is checked by
building the prompts again. For each sample message this builds the chat decision prompt
the way ``RemHome._reply`` does (``ReplyPrompt``), sends it through the real provider
path (``generate_decision``, ``Agent``, the Claude Code subscription) to a fake ``claude``
that records exactly what it read on stdin, and answers with the decision
``rem_replay_decider`` makes from those records. Each sample gives the first call's size
in characters and estimated tokens, how many calls the reply took and the decision.

Two uses:

- ``tests/unit/test_rem_prompt_replay.py`` replays a recorded-style chat made here from
  made-up text (``seed_recorded_chat``), so no user data is in the repository.
- ``python -m tests.helpers.rem_prompt_replay --data DIR`` replays the newest user
  messages of a copy of a data folder (a private copy of ``rem-home.sqlite3`` in DIR) and
  prints sizes, call counts and a digest of each decision, never message text. Run it on
  two revisions of ``src`` to compare them.

Token counts are estimates (``estimate_tokens``): no tokenizer ships with Raticode. The
estimate is tuned to the 1 Dec 2026 measurements of real chat calls: escaped JSON at
about 2.0 characters per token, plain JSON about 2.2, prose about 4, one token per added
backslash, a short handle such as ``"T12"`` 4 tokens and a quoted UUID about 23 (28 measured).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import re
import sqlite3
import statistics
import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from gofer.ui.chat_jobs import ChatJobs
from gofer.ui.chat_steering import ChatSteering

HELPERS = Path(__file__).resolve().parent
TOKEN = re.compile(r" ?[A-Za-z]+| ?\d{1,3}|\s+|[^\sA-Za-z\d]")
LETTERS_PER_TOKEN = 6


def estimate_tokens(text: str) -> int:
    """About how many tokens a Claude model reads for [text] (see the module note)."""
    count = 0
    for match in TOKEN.finditer(text):
        piece = match.group(0)
        if piece[-1].isalpha():
            count += max(1, math.ceil(len(piece.strip()) / LETTERS_PER_TOKEN))
        else:
            count += 1
    return count


FAKE_CLAUDE = r"""
import json, pathlib, sys
sys.path.insert(0, HELPERS)
import rem_replay_decider
args = sys.argv[1:]
stdin = sys.stdin.read()
system = ""
if "--system-prompt-file" in args:
    system = pathlib.Path(args[args.index("--system-prompt-file") + 1]).read_text()
with open(LOG, "a", encoding="utf-8") as log:
    log.write(json.dumps({"stdin": stdin, "system": system}) + "\n")
print(json.dumps({"type": "result", "subtype": "success", "is_error": False,
                  "result": rem_replay_decider.answer(stdin)}))
"""


def install_fake_claude(folder: Path, setattr_: Callable[[Any, str, Any], None]) -> Path:
    """Put the fake ``claude`` on Rem's provider path; returns the file its calls go to.

    [setattr_] is ``monkeypatch.setattr`` in a test, or ``setattr`` for a one-off run.
    """
    from gofer.subscriptions import claude_code
    from gofer.ui import rem_home_provider

    log = folder / "claude-calls.jsonl"
    executable = folder / "claude"
    executable.write_text(
        f"#!{sys.executable}\nLOG = {str(log)!r}\nHELPERS = {str(HELPERS)!r}\n{FAKE_CLAUDE}"
    )
    executable.chmod(0o700)
    setattr_(claude_code, "resolve_provider_executable", lambda provider: str(executable))
    setattr_(rem_home_provider, "no_saved_session", lambda name: [])
    return log


def chat_window(home: Any, message_id: str, limit: int) -> dict[str, Any]:
    """The chat as ``RemStore.conversation`` gives it, ending at [message_id]."""
    from gofer.ui.rem_home_store import (
        current_cards,
        duplicate_notices,
        referenced_messages,
        with_references,
    )

    with home.store.read() as db:
        seq = db.execute("SELECT seq FROM messages WHERE id=?", (message_id,)).fetchone()[0]
        rows = db.execute(
            "SELECT body FROM messages WHERE seq<=? ORDER BY seq DESC LIMIT ?", (seq, limit)
        ).fetchall()
        messages = [json.loads(row[0]) for row in reversed(rows)]
        for message in messages:
            message.pop("diagnostic", None)
        hidden = duplicate_notices(messages)
        known = referenced_messages(db, messages)
        current_cards(db, messages)
    return {
        "conversation": {"pending": message_id},
        "messages": with_references([m for m in messages if m["id"] not in hidden], known),
    }


def reply_to(home: Any, message_id: str) -> Any:
    """Rem's decision for the chat message [message_id], as ``RemHome._reply`` asks for it.

    It leaves out what needs the live app: a shared screen, a desktop screenshot and the
    self-work shortcut. Nothing the decision asks for is applied.
    """
    import gofer.ui.rem_home as rem_home_module
    from gofer.ui import rem_decisions as decision_book
    from gofer.ui.rem_reply_prompt import REPLY_HISTORY, ReplyPrompt

    snapshot = chat_window(home, message_id, REPLY_HISTORY + 10)
    with home.store.connect() as db:
        config = home.store.setting(db, "config")
        memories = home.store.setting(db, "memories")
        memory_settings = home.store.setting(db, "memory_settings")
        decided_book = decision_book.read(db, home.store)
    incoming = home.store.find_message(message_id) or {}
    query = incoming.get("body", "")
    current_request: dict[str, Any] = {"id": message_id, "body": query}
    if incoming.get("attachments"):
        current_request["attachments"] = rem_home_module.attachment_context(incoming["attachments"])
    from_phone = incoming.get("source") == "phone"
    if from_phone:
        current_request["from_phone"] = True
    reply = ReplyPrompt(
        home,
        config,
        snapshot,
        incoming,
        query,
        current_request,
        projects=[{"root": p["root"], "name": p.get("name")} for p in config.get("projects", [])],
        memories=memories,
        memory_settings=memory_settings,
        decided_book=decided_book,
        from_phone=from_phone,
        from_workflow=False,
        workflow_acts=False,
        outside_input=[],
        now=rem_home_module.now,
        system=rem_home_module.REPLY_RULES,
        turn_rules=rem_home_module.reply_turn_rules,
    )
    return reply.decide(reply.build(current_request))


def signature(decision: Any) -> dict[str, Any]:
    """What a decision does, field by field, for comparing two prompt builders."""
    return {
        "reply": decision.reply,
        "controls": [[c.task_id, c.action] for c in decision.controls],
        "tasks": [[t.type, t.project_dir, list(t.after)] for t in decision.tasks],
        "tickets": [[t.action, t.ticket_id, t.column] for t in decision.tickets],
        "memories": [m if isinstance(m, str) else m.text for m in decision.memories],
        "memory_changes": [[m.id, m.action] for m in decision.memory_changes],
    }


def measured_calls(log: Path) -> list[dict[str, int]]:
    """Each logged call's size as the model reads it; empties the log."""
    from tests.helpers.rem_replay_decider import ENVELOPE_START, model_text

    calls = []
    for line in log.read_text(encoding="utf-8").splitlines() if log.exists() else []:
        call = json.loads(line)
        message = json.loads(call["stdin"].strip().splitlines()[0])
        text = model_text(message["message"]["content"])
        calls.append(
            {
                "payload_chars": len(text),
                "payload_tokens": estimate_tokens(text),
                "rules_chars": len(call["system"]),
                "rules_tokens": estimate_tokens(call["system"]),
                "enveloped": text.startswith(ENVELOPE_START),
            }
        )
    log.unlink(missing_ok=True)
    return calls


def replay(home: Any, message_ids: list[str], log: Path) -> list[dict[str, Any]]:
    """Each sample's first call size, call count and decision (or the error it raised)."""
    results = []
    for message_id in message_ids:
        log.unlink(missing_ok=True)
        try:
            decided: dict[str, Any] = {"decision": signature(reply_to(home, message_id))}
        except Exception as exc:  # noqa: BLE001 - a sample that fails is a result too
            decided = {"error": type(exc).__name__}
        calls = measured_calls(log)
        results.append(
            {
                "message_id": message_id,
                "calls": len(calls),
                **(calls[0] if calls else {}),
                **decided,
            }
        )
    return results


def summary(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Medians and totals of a replay's first calls."""
    sized = [r for r in results if "payload_tokens" in r]

    def median(key: str) -> float:
        return statistics.median(r[key] for r in sized) if sized else 0

    return {
        "samples": len(results),
        "median_payload_tokens": median("payload_tokens"),
        "median_total_tokens": statistics.median(
            r["payload_tokens"] + r["rules_tokens"] for r in sized
        )
        if sized
        else 0,
        "median_payload_chars": median("payload_chars"),
        "total_payload_tokens": sum(r["payload_tokens"] for r in sized),
        "calls": sum(r["calls"] for r in results),
        "errors": sum(1 for r in results if "error" in r),
    }


# ---------------------------------------------------------------------------------------
# A recorded-style chat made from made-up text, shaped like the 1 Dec 2026 data: about
# 60 messages of history that are mostly "started" notices and task updates with their
# work cards and ticket lists, open tasks with long prompts and worker results, a day of
# finished tasks, worker threads with Rem's prompt and the worker's answers, a full board
# and a desktop with workflows and threads.
# ---------------------------------------------------------------------------------------

WORDS = (
    "check build report review module index cache prompt history ticket board thread "
    "worker review result summary update record decision project release desktop phone "
    "screen sync token budget queue memory search scan audit test suite branch commit "
    "schedule window limit field value status state change patch fix feature setting"
).split()
# Distinctive words, one per task, so a request can name exactly one task.
NAMES = (
    "falcon heron otter badger lynx marten osprey puffin raven stoat tern vole walrus "
    "yak zebu bison condor dingo egret ferret gecko hyena ibis jackal kestrel lemur "
    "macaw newt ocelot panda quokka rhea serval tapir urial vicuna wombat xerus addax "
    "agouti bongo caracal dugong eland fossa gaur hutia impala jerboa kiang"
).split()
OPEN_TASKS = 14
FINISHED_TASKS = 30
OLD_MESSAGES = 40
BOARD_TICKETS = 60


def text(rng: random.Random, size: int) -> str:
    """Made-up sentences of about [size] characters."""
    out: list[str] = []
    length = 0
    while length < size:
        sentence = " ".join(rng.choice(WORDS) for _ in range(rng.randint(6, 14)))
        sentence = sentence.capitalize() + ". "
        out.append(sentence)
        length += len(sentence)
    return "".join(out)[:size].rstrip()


def _ago(minutes: float) -> str:
    return (datetime.now(UTC) - timedelta(minutes=minutes)).isoformat()


def _ticket_refs(rng: random.Random, tickets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"ticket_id": t["ticket_id"], "key": t["key"], "title": t["title"], "role": "worked"}
        for t in rng.sample(tickets, 2)
    ]


@contextmanager
def _writing(home: Any) -> Iterator[sqlite3.Connection]:
    with home.store.connect() as db:
        yield db


def seed_recorded_chat(home: Any, project: str, seed: int = 7) -> dict[str, Any]:
    """Fill [home] with a recorded-style chat; returns the names the samples use."""
    from gofer.ui.rem_home_models import Recipe

    rng = random.Random(seed)
    home.configure(
        {
            "provider": "claude_code",
            "model": "sonnet",
            "projects": [{"root": project, "name": "shop"}],
        }
    )
    board = []
    for number in range(BOARD_TICKETS):
        created = home.kanban.create(
            "user",
            {
                "title": f"{text(rng, 70)} {rng.choice(NAMES)}",
                "description": text(rng, 400),
                "status": "todo" if number % 3 else "backlog",
                "priority": "medium",
                "type": "develop",
            },
            f"seed-ticket-{number}",
        )
        board.append(created["ticket"] if "ticket" in created else created)
    board = [
        {"ticket_id": t["ticket_id"], "key": t["key"], "title": t["title"]}
        for t in home.kanban.board()["tickets"]
    ]
    memories = {
        str(uuid4()): {
            "created_at": _ago(10_000 - i),
            "source_message_id": f"seed-{i}",
            "text": f"The user prefers {rng.choice(NAMES)} {text(rng, 160)}",
        }
        for i in range(12)
    }
    memories[str(uuid4())] = {
        "created_at": _ago(1),
        "source_message_id": "seed-glossary",
        "text": "The user wants the glossary words used in every screen label.",
    }
    with _writing(home) as db:
        home.store.set_setting(db, "memories", memories)
        for i in range(OLD_MESSAGES):
            role = "user" if i % 4 == 0 else "rem"
            home.store.message(
                db,
                text(rng, 220 if role == "user" else 400),
                identity=f"old-{i}" if role == "user" else f"reply-old-{i}",
                role=role,
            )
    names = iter(NAMES)
    tasks: dict[str, dict[str, Any]] = {}
    total = OPEN_TASKS + FINISHED_TASKS
    for number in range(total):
        name = next(names)
        title = f"Audit the {name} {rng.choice(WORDS)} pipeline"
        recipe = Recipe.model_validate(
            {
                "title": title,
                "type": "develop",
                "prompt": f"{title}. " + text(rng, 2400),
                "project_dir": project,
                "schedule": {"kind": "once"},
                "acceptance_criteria": [
                    {"description": text(rng, 120), "authored_by": "rem_recommended"}
                    for _ in range(4)
                ],
            }
        )
        finished = number >= OPEN_TASKS
        with _writing(home) as db:
            task = home.store.add_task(db, recipe)
            run = home.store.add_run(
                db, task, f"manual:seed-{number}", home.store.setting(db, "config")
            )
            # A one-time task that has started has no next start, as the scheduler leaves it.
            task["next_occurrence_at"] = None
            home.store.put(db, "tasks", task)
            state = (
                "succeeded"
                if finished
                else ("executing", "blocked", "paused", "executing")[number % 4]
            )
            run.update(
                state=state,
                started_at=_ago(total * 20 - number * 20 + 5),
                worker_result=text(rng, 1600),
                summary_short=text(rng, 280),
                tickets=_ticket_refs(rng, board),
            )
            if state == "paused":
                run["paused"] = {"by": "user", "step": "work"}
            if finished or state == "blocked":
                run["finished_at"] = _ago(total * 20 - number * 20)
            home.store.put(db, "runs", run)
            if finished or state == "blocked":
                home.store.message(
                    db,
                    f"{title} finished. " + text(rng, rng.choice((240, 420, 900, 1400))),
                    identity=f"finished-{run['id']}-0",
                    kind="task_update",
                    concise=text(rng, 200),
                    result=text(rng, 400),
                    work=home.store.work(run),
                )
            if number % 5 == 0:
                home.store.message(
                    db,
                    text(rng, 180),
                    identity=f"user-{number}",
                    role="user",
                    request_id=f"r{number}",
                )
                home.store.message(db, text(rng, 300), identity=f"reply-user-{number}")
        home.store.append_threads(
            run["thread_id"],
            [
                {
                    "id": str(uuid4()),
                    "role": "user",
                    "sender": "rem",
                    "worker_role": "execute",
                    "createdAt": _ago(5),
                    "body": f"{title}. Background: " + text(rng, 2600),
                },
                {
                    "id": str(uuid4()),
                    "role": "assistant",
                    "kind": "final",
                    "worker_role": "execute",
                    "body": f"The {name} audit found {text(rng, 60)}\n" + text(rng, 3000),
                },
            ],
        )
        tasks[name] = {"id": task["id"], "title": title, "state": state, "run_id": run["id"]}
    with _writing(home) as db:
        home.store.message(
            db,
            "**Self-work report**: " + text(rng, 1500),
            identity="self-work-period-seed",
            kind="self_work_report",
        )
    return {"tasks": tasks, "board": board, "project": project}


def workspace(rng: random.Random, project: str) -> Callable[[str], dict[str, Any]]:
    """A desktop context like ``_rem_home_context`` sends: workflows, threads, the clock."""
    from gofer.ui.rem_thread_listing import desktop_listing

    workflows = [
        {
            "id": f"wf-{i}",
            "name": f"{rng.choice(NAMES)} {rng.choice(WORDS)} workflow",
            "projectRoot": project,
            "status": "ready",
            "latestRun": {
                "id": str(uuid4()),
                "status": "succeeded",
                "startedAt": _ago(60 + i),
                "finishedAt": _ago(50 + i),
                "trigger": "manual",
                "error": None,
            },
            "path": f"{project}/.raticode/workflows/wf-{i}/workflow.rattish",
            "description": text(rng, 200),
        }
        for i in range(15)
    ]
    snapshot = {
        "threads": [
            {
                "id": str(uuid4()),
                "title": text(rng, 50),
                "projectRoot": project,
                "provider": "claude_code",
                "updatedAt": _ago(i * 30),
                "archived": False,
            }
            for i in range(40)
        ]
    }
    listing = workspace_workflows

    def context(query: str) -> dict[str, Any]:
        return {
            "at": datetime.now(UTC).isoformat(),
            "workflows": listing(workflows, {project}),
            "running_threads": [],
            "brains": {"enabled": False, "ids": []},
            "desktop": desktop_listing(snapshot),
            "knowledge": [],
        }

    return context


def workspace_workflows(payloads: list[dict[str, Any]], roots: set[str]) -> list[dict[str, Any]]:
    """The workflows ``_rem_home_context`` lists, through the app's own code where it has it."""
    try:
        from gofer.ui.rem_thread_listing import workflow_listing
    except ImportError:  # revisions before workflow_listing kept it in server.py
        return [
            {key: w.get(key) for key in ("id", "name", "projectRoot", "status", "latestRun")}
            for w in payloads
            if w.get("projectRoot") in roots
        ]
    return list(workflow_listing(payloads, roots))


def add_samples(home: Any, seeded: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """The sample requests, appended to the chat, each with the decision it should get.

    Each expected decision names its targets by the seeded tasks, tickets and memories,
    so it is the same before and after any prompt change that keeps what Rem needs.
    """
    tasks = seeded["tasks"]
    by_state: dict[str, list[dict[str, Any]]] = {}
    for task in tasks.values():
        by_state.setdefault(task["state"], []).append(task)
    running, paused = by_state["executing"][0], by_state["paused"][0]
    blocked, finished = by_state["blocked"][0], by_state["succeeded"][-3]
    newest_update = by_state["succeeded"][-1]
    older_update = by_state["succeeded"][-6]
    linked = by_state["succeeded"][-2]
    unlinked = by_state["succeeded"][2]
    ticket = seeded["board"][4]
    with home.store.read() as db:
        memories = home.store.setting(db, "memories")
    glossary = next(i for i, m in memories.items() if "glossary" in m["text"])

    def word(task: dict[str, Any]) -> str:
        """The task's own name, one of NAMES."""
        return str(task["title"].split()[2])

    def named(task: dict[str, Any]) -> str:
        """The task as a request names it: "falcon check pipeline audit"."""
        return f"{word(task)} {task['title'].split()[3]} pipeline audit"

    samples: list[tuple[dict[str, Any], dict[str, Any]]] = [
        (
            {"body": f"Pause the {named(running)}"},
            {"controls": [[running["id"], "pause"]]},
        ),
        (
            {
                "body": "Follow up on that please",
                "refers_to": f"finished-{older_update['run_id']}-0",
            },
            {"controls": [[older_update["id"], "follow_up"]]},
        ),
        ({"body": "Continue it please"}, {"controls": [[newest_update["id"], "follow_up"]]}),
        (
            {"body": f"Move {ticket['key']} to todo"},
            {"tickets": [["move", ticket["ticket_id"], "todo"]]},
        ),
        (
            {"body": f"What did the {word(linked)} audit find?"},
            {"reply_starts": f"It found: The {word(linked)} audit found"},
        ),
        (
            {"body": f"What did the {word(unlinked)} audit find?"},
            {"reply_starts": f"It found: The {word(unlinked)} audit found"},
        ),
        (
            {"body": "Remember that releases go out on Fridays"},
            {"memories": ["that releases go out on Fridays"]},
        ),
        (
            {"body": "Forget the memory about glossary words"},
            {"memory_changes": [[glossary, "forget"]]},
        ),
        ({"body": "Thanks, that is all for now"}, {"reply": "Done."}),
        (
            {"body": f"Resume the {named(paused)}"},
            {"controls": [[paused["id"], "resume"]]},
        ),
        (
            {"body": f"Retry the {named(blocked)}"},
            {"controls": [[blocked["id"], "follow_up"]]},
        ),
        (
            {"body": f"Start a summary that waits for the {named(finished)}"},
            {"tasks": [["research", seeded["project"], [finished["id"]]]]},
        ),
    ]
    added = []
    with _writing(home) as db:
        for number, (message, expected) in enumerate(samples):
            identity = f"sample-{number}"
            home.store.message(
                db,
                message["body"],
                identity=identity,
                role="user",
                request_id=identity,
                **({"refers_to": message["refers_to"]} if "refers_to" in message else {}),
            )
            added.append((identity, expected))
    return added


def matches(expected: dict[str, Any], decision: dict[str, Any]) -> bool:
    """Whether a replayed decision does what [expected] says, and nothing else."""
    for field in ("controls", "tasks", "tickets", "memories", "memory_changes"):
        if decision[field] != expected.get(field, []):
            return False
    if "reply_starts" in expected:
        return bool(decision["reply"].startswith(expected["reply_starts"]))
    return "reply" not in expected or decision["reply"] == expected["reply"]


# ---------------------------------------------------------------------------------------
# A replay of a copy of a real data folder, printing sizes and decision digests only.
# ---------------------------------------------------------------------------------------


def _digest(decision: dict[str, Any] | None) -> str:
    if decision is None:
        return ""
    return hashlib.sha256(json.dumps(decision, sort_keys=True).encode()).hexdigest()[:12]


def _open_home(data: Path) -> Any:
    from gofer.ui.rem_home import RemHome

    async def source(**kwargs: Any) -> Any:
        if False:  # pragma: no cover - the replay never starts a worker
            yield {}

    return RemHome(
        data,
        source=source,
        jobs=ChatJobs(data),
        steering=ChatSteering(data),
        authorize=lambda config, recipe: None,
        start=False,
        quiet_seconds=0,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("--data", type=Path, required=True, help="copy of a data folder")
    parser.add_argument("--samples", type=int, default=30)
    parser.add_argument("--out", type=Path, help="write the results here as JSON")
    args = parser.parse_args(argv)
    home = _open_home(args.data)
    try:
        with home.store.connect() as db:
            config = home.store.setting(db, "config")
            config.update(provider="claude_code", model="sonnet", chat_provider=None)
            home.store.set_setting(db, "config", config)
            rows = db.execute(
                "SELECT id FROM messages WHERE json_extract(body, '$.role')='user' "
                "AND coalesce(json_extract(body, '$.source'), '') != 'workflow' "
                "ORDER BY seq DESC LIMIT ?",
                (args.samples,),
            ).fetchall()
        ids = [row[0] for row in reversed(rows)]
        snapshot = (config.get("workspace_snapshot") or {}) if isinstance(config, dict) else {}
        from gofer.ui.rem_thread_listing import desktop_listing

        home.context = lambda query: {
            "at": datetime.now(UTC).isoformat(),
            "workflows": [],
            "running_threads": [],
            "brains": {"enabled": False, "ids": []},
            "desktop": desktop_listing(snapshot),
            "knowledge": [],
        }
        log = install_fake_claude(args.data, setattr)
        results = replay(home, ids, log)
    finally:
        home.close()
        home.jobs.close()
        home.steering.close()
    shown = [
        {
            "sample": number,
            **{k: v for k, v in r.items() if k not in {"message_id", "decision"}},
            "decision": _digest(r.get("decision")),
        }
        for number, r in enumerate(results)
    ]
    report = {"summary": summary(results), "samples": shown}
    text_out = json.dumps(report, indent=2)
    if args.out:
        args.out.write_text(text_out)
    print(json.dumps(report["summary"], indent=2))
    return 0


if __name__ == "__main__":
    threading.current_thread().name = "rem-prompt-replay"
    raise SystemExit(main())
