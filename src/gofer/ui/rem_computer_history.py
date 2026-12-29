"""What RT Computer Use did, kept so Rem can answer questions about it.

RT Computer Use works in a thread of its own, with its own provider and model, so Rem's chat
never saw its steps or its words: on 28 Dec 2026 the user asked how it had made a song and
Rem could only hand over an instruction to go and look. This keeps each of its turns in
``rem-computer-history.sqlite3`` in the data folder, whichever way it was started (live
voice here or from the phone, Rem's typed hand-over, the user's own message in a thread
with Computer on): the instructions, what it said, the steps it took, the windows it
worked in, the commands it ran, its questions and permissions with the answers, what went
wrong, and its reply. ``records_computer_turns`` wraps the chat turn that every one of those
goes through, and writes as the turn goes, so a running turn can be asked about too and one
from last week survives a restart.

Rem's replies get two views of it. ``recent`` is a short list in every prompt with only the
user's own instructions, times, counts and fixed words. ``look_up`` reads one turn in
full or searches them all, when Rem asks for it (the ``computer`` lookup). What RT Computer
Use wrote can quote a page or an app, so those words are untrusted: a reply that read them
is kept from starting work (rem_home's ``_screen_safe``), as with a shared screen.

What is kept is never more than RT Computer Use's own model was given: the desktop leaves
restricted windows and what they show out of its answers. On top of that, no screenshot
is kept, nor the text it typed or the keys it pressed, nor what a command printed, nor an
answer to a question about a password or code; and ``app_log.redact`` hides keys and tokens
in the rest. Deleting a thread or clearing Rem's history deletes what is kept of it.
"""

from __future__ import annotations

import inspect
import json
import os
import re
import sqlite3
import threading
from collections.abc import AsyncGenerator, Callable, Iterator
from contextlib import aclosing, closing, contextmanager
from datetime import UTC, datetime, timedelta
from functools import wraps
from pathlib import Path
from typing import Any, ParamSpec
from uuid import uuid4

from gofer.ui import rem_computer_goals as computer_goals
from gofer.ui.desktop_grants import thread_owner
from gofer.utils.logging import get_logger
from gofer.utils.paths import get_data_dir

log = get_logger(__name__)
P = ParamSpec("P")

FILE = "rem-computer-history.sqlite3"
# Turns kept, newest first, and how long. Each holds at most TURN_CHARS of steps.
KEEP_TURNS = 300
KEEP_FOR = timedelta(days=90)
TURN_CHARS = 80_000
REPLY_CHARS = 8_000
REQUEST_CHARS = 1_000
# How much of one step is kept, by its kind; the rest get EVENT_CHARS.
EVENT_CHARS = 600
KIND_CHARS = {"ran": 4_000, "said": 2_000, "thought": 1_000}
# Dropped first, oldest first, when a turn outgrows TURN_CHARS: the answers, words and
# instructions around them say more about the work than each click.
DROPPED_FIRST = ("saw", "did", "ran", "thought")

# The list in every prompt.
RECENT_LISTED = 5
RECENT_FOR = timedelta(days=14)
LISTED_CHARS = 160
LISTED_INSTRUCTIONS = 3
# One lookup's answer: a turn's reply always comes whole, its steps up to this.
LOOKUP_CHARS = 12_000
FOUND_TURNS = 8
FOUND_REPLY_CHARS = 300
SEARCH_WORDS = 12

# A turn left running by a backend that is gone was cut off.
BOOT = uuid4().hex
RUNNING, DONE, FAILED, STOPPED = "running", "done", "failed", "stopped"
CUT_OFF = "cut off when Raticode closed"

LIVE_VOICE, REM_ASKED, IN_THREAD = "live voice", "handed over by Rem", "the user's own thread"

_TOOL = re.compile(r"computer_(observe|act|point|ask|next|queue|draw)\b")
# An answer to one of these may be the secret itself.
_SECRET_QUESTION = re.compile(
    r"\b(?:pass\s?words?|pass\s?codes?|pass\s?phrases?|pins?|codes?|2fa|otp|secrets?|tokens?"
    r"|credentials?|card\s+numbers?|cvv|cvc|security\s+questions?)\b",
    re.IGNORECASE,
)
ANSWER_KEPT_OUT = "(answered; the answer isn't kept)"
_WORD = re.compile(r"\w+")
_COMMON = frozenset(
    "a an and are as at be been can did do does for from have how i in is it me my of on or "
    "that the this to use used using was we what when where which who why will with you your "
    "rem computer rt".split()
)

# What a turn is told when Rem sends it on with a goal, up to the goal in quotes.
_ON_WITH = tuple(
    template.partition("{goal}")[0]
    for template in (computer_goals.KEEP_GOING, computer_goals.RESUME, computer_goals.CONTINUE)
)
# How live voice's own message to a turn starts (workerMessage in computerVoice.js).
_VOICE = "Live voice:"
# What the user added as they said to go on, in the same messages.
_ADDED = re.compile(r"(?:They add|They added before|The user added): “([^”]*)”")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _kept(text: Any, limit: int) -> str:
    """[text] without secrets, cut to [limit] at the end, and savable."""
    from gofer.devices.app_log import redact

    # Redacted before the cut, so a cut never leaves half a token it would no longer match.
    whole = redact(str(text or "").encode("utf-8", "replace").decode("utf-8")).strip()
    return whole if len(whole) <= limit else whole[: limit - 1].rstrip() + "…"


def _line(text: Any, limit: int = EVENT_CHARS) -> str:
    return _kept(" ".join(str(text or "").split()), limit)


def path(data_dir: Path | None) -> Path:
    return (data_dir or get_data_dir()) / FILE


@contextmanager
def _open(data_dir: Path | None) -> Iterator[sqlite3.Connection]:
    file = path(data_dir)
    new = not file.exists()
    file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if new:
        # Only this account reads it, like the turn logs beside it.
        file.touch(mode=0o600)
    db = sqlite3.connect(file, timeout=5)
    try:
        if new:
            db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
        db.execute("PRAGMA secure_delete=ON")
        db.execute(
            "CREATE TABLE IF NOT EXISTS turns(id INTEGER PRIMARY KEY AUTOINCREMENT, thread TEXT,"
            " owner TEXT, source TEXT, request TEXT, started TEXT, ended TEXT, state TEXT,"
            " reply TEXT, provider TEXT, model TEXT, boot TEXT, steps INTEGER DEFAULT 0,"
            " chars INTEGER DEFAULT 0, dropped INTEGER DEFAULT 0)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT,"
            " turn INTEGER, at TEXT, kind TEXT, text TEXT)"
        )
        db.execute("CREATE INDEX IF NOT EXISTS events_turn ON events(turn, seq)")
        db.execute("CREATE TABLE IF NOT EXISTS marks(name TEXT PRIMARY KEY, at TEXT)")
        with db:
            yield db
    finally:
        db.close()


def _add(db: sqlite3.Connection, turn: int, kind: str, text: str, at: str) -> None:
    """Add one step to [turn], dropping its least telling old ones when it grew too long."""
    row = db.execute("SELECT chars FROM turns WHERE id=?", (turn,)).fetchone()
    if row is None or not text:
        # The user deleted the thread meanwhile: nothing more of it is kept.
        return
    db.execute("INSERT INTO events(turn,at,kind,text) VALUES(?,?,?,?)", (turn, at, kind, text))
    chars, dropped = int(row[0]) + len(text), 0
    for kinds in (DROPPED_FIRST, None):
        if chars <= TURN_CHARS:
            break
        rows = db.execute(
            "SELECT seq, kind, LENGTH(text) FROM events WHERE turn=? ORDER BY seq", (turn,)
        ).fetchall()
        for seq, old, size in rows:
            if chars <= TURN_CHARS:
                break
            if kinds is None or old in kinds:
                db.execute("DELETE FROM events WHERE seq=?", (seq,))
                chars, dropped = chars - int(size), dropped + 1
    db.execute(
        "UPDATE turns SET chars=?, dropped=dropped+?, steps=steps+? WHERE id=?",
        (chars, dropped, 1 if kind == "did" else 0, turn),
    )


def _prune(db: sqlite3.Connection, *, on_read: bool = False) -> None:
    before = (datetime.now(UTC) - KEEP_FOR).isoformat(timespec="seconds")
    # Even if nobody starts another turn, an old one must age out. Most reads
    # have nothing to remove, so don't take a write lock or scan the events.
    if (
        on_read
        and not db.execute("SELECT 1 FROM turns WHERE started < ? LIMIT 1", (before,)).fetchone()
    ):
        return
    db.execute(
        "DELETE FROM turns WHERE started < ? OR id NOT IN"
        " (SELECT id FROM turns ORDER BY started DESC, id DESC LIMIT ?)",
        (before, KEEP_TURNS),
    )
    db.execute("DELETE FROM events WHERE turn NOT IN (SELECT id FROM turns)")


# Reading a turn's events ---------------------------------------------------------------


def _json(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return None


def _input(trace: dict[str, Any]) -> dict[str, Any]:
    """A tool call's arguments, however its provider wraps them; {} until they arrive."""
    found = trace.get("input")
    if isinstance(found, str):
        found = _json(found)
    for _ in range(2):
        if not isinstance(found, dict):
            return {}
        inner = next((found[k] for k in ("arguments", "args", "input") if k in found), None)
        inner = _json(inner) if isinstance(inner, str) else inner
        if not isinstance(inner, dict):
            return found
        found = inner
    return found if isinstance(found, dict) else {}


def _tool(trace: dict[str, Any]) -> str:
    """The Computer action a trace calls ("act", "next"…), or ""."""
    names: list[Any] = [trace.get("title"), trace.get("name")]
    given = trace.get("input")
    given = _json(given) if isinstance(given, str) else given
    if isinstance(given, dict):
        names += [given.get(key) for key in ("name", "tool", "toolName", "tool_name")]
    for name in names:
        if isinstance(name, str) and (match := _TOOL.search(name.lower())):
            return match.group(1)
    return ""


def _texts(output: Any) -> str:
    """A tool result's text, whether plain or an MCP result's list of content parts."""
    if isinstance(output, str):
        parsed = _json(output) if output[:1] in "[{" else None
        parts = _texts(parsed) if isinstance(parsed, list | dict) else ""
        return parts or output
    if isinstance(output, list):
        return "\n".join(filter(None, (_texts(item) for item in output)))
    if isinstance(output, dict):
        if isinstance(output.get("text"), str):
            return str(output["text"])
        return _texts(output["content"]) if "content" in output else ""
    return ""


def _records(output: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """A Computer reply's own fields and the rows after them (computer_tools.describe).

    The first JSON line is written by the desktop; every later one describes the screen.
    """
    rows = [
        row
        for line in _texts(output).splitlines()
        if line[:1] == "{" and isinstance(row := _json(line), dict)
    ]
    return (rows[0], rows[1:]) if rows else ({}, [])


def request_words(text: str) -> str:
    """The user's words in what started a turn: a goal's follow-up quotes the goal and what
    they added to it."""
    if text.startswith(_VOICE):
        # What live voice sends a turn with; its instructions come from the queue.
        said = text.removeprefix(_VOICE).strip()
        return "" if said.startswith("continue with the instruction queue") else said
    for lead in _ON_WITH:
        if text.startswith(lead):
            goal, _, rest = text[len(lead) :].lstrip("“").partition("”")
            return ". ".join([goal, *_ADDED.findall(rest)])
    return text


class Recorder:
    """Writes one turn as it goes. Nothing is written before it uses the computer.

    A thread can have Computer on and never touch the screen, so a turn is kept only
    from its first Computer call, unless it is RT Computer Use's own ([always]). A
    failure to write is logged once and never reaches the turn.
    """

    def __init__(
        self,
        data_dir: Path | None,
        *,
        thread: str,
        owner: str,
        source: str,
        request: str,
        provider: str = "",
        model: str = "",
        always: bool = False,
        at: str = "",
    ) -> None:
        self.data_dir, self.thread, self.owner, self.source = data_dir, thread, owner, source
        self.request = _line(request_words(request), REQUEST_CHARS)
        self.provider, self.model, self.at = provider, model, at
        self.turn: int | None = None
        self.started = at or _now()
        self._waiting: list[tuple[str, str, str]] = []
        self._calls: dict[str, dict[str, Any]] = {}
        self._words = ""
        self._window = ""
        self._told: dict[str, str] = {}
        self._broken = False
        self._reply = ""
        self._state = ""
        self._lock = threading.Lock()
        if always:
            self._begin()

    def _write(self, change: Callable[[sqlite3.Connection], None]) -> None:
        if self._broken:
            return
        try:
            with _open(self.data_dir) as db:
                change(db)
        except (sqlite3.Error, OSError) as exc:
            self._broken = True
            log.warning("Couldn't keep what RT Computer Use did: %s", type(exc).__name__)

    def _begin(self) -> None:
        if self.turn is not None:
            return

        def change(db: sqlite3.Connection) -> None:
            made = db.execute(
                "INSERT INTO turns(thread,owner,source,request,started,state,provider,model,boot)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    self.thread,
                    self.owner,
                    self.source,
                    self.request,
                    self.started,
                    RUNNING,
                    self.provider,
                    self.model,
                    BOOT,
                ),
            )
            self.turn = made.lastrowid
            for kind, text, at in self._waiting:
                _add(db, int(self.turn or 0), kind, text, at)
            _prune(db)

        self._write(change)
        self._waiting = []

    def add(self, kind: str, text: Any) -> None:
        kept = _kept(text, KIND_CHARS[kind]) if kind in KIND_CHARS else _line(text)
        if not kept:
            return
        at = self.at or _now()
        with self._lock:
            turn = self.turn
            if turn is None:
                self._waiting = [*self._waiting, (kind, kept, at)][-200:]
                return
            self._write(lambda db: _add(db, turn, kind, kept, at))

    def once(self, kind: str, text: Any) -> None:
        """A step the desktop and the turn's own events both report: kept the first time."""
        words = _line(text)
        if words and self._told.get(kind) != words:
            self._told[kind] = words
            self.add(kind, words)

    def _say(self) -> None:
        words, self._words = self._words, ""
        self.add("said", words)

    def feed(self, event: dict[str, Any]) -> None:
        """Read one of the turn's events. Never raises."""
        try:
            self._feed(event)
        except Exception as exc:  # noqa: BLE001 - the turn goes on whatever a trace holds
            log.warning("Couldn't read a step of RT Computer Use: %s", type(exc).__name__)

    def _feed(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        if kind == "final":
            message = event.get("message")
            reply = str(message.get("body") or "") if isinstance(message, dict) else ""
            if self._words.strip() and self._words.strip() not in reply:
                self._say()
            # Streamed as it was written: the same words are the reply.
            self._words, self._reply, self._state = "", reply, DONE
            return
        if kind == "error":
            self._say()
            self._state = FAILED
            self.add("error", event.get("error"))
            return
        if kind != "thought":
            return
        trace = event.get("trace")
        if not isinstance(trace, dict):
            if event.get("deltaStreamId") and isinstance(event.get("text"), str):
                self._words += event["text"]
            return
        self._say()
        if trace.get("kind") == "tool" or trace.get("id") in self._calls:
            self._call(trace)
        elif trace.get("body"):
            self.add("thought" if trace.get("kind") == "summary" else "said", trace["body"])

    def _call(self, trace: dict[str, Any]) -> None:
        """A tool call's start, update or result: they share an ID, and only one has it all."""
        identity = str(trace.get("id") or uuid4().hex)
        known = self._calls.setdefault(identity, {"tool": "", "told": False})
        known["tool"] = known["tool"] or _tool(trace)
        given = _input(trace)
        if known["tool"] and self.turn is None:
            with self._lock:
                self._begin()
        ended = trace.get("phase") == "result"
        if (given or trace.get("command")) and not known["told"]:
            known["told"] = True
            if known["tool"]:
                self._did(known["tool"], given)
            else:
                self._ran(trace, given)
        if not ended:
            return
        failed = str(trace.get("status") or "").lower() in {"failed", "error"}
        if known["tool"]:
            self._saw(trace, known["tool"], failed)
        elif failed:
            self.add("error", "The last command or tool failed.")
        self._calls.pop(identity, None)

    def _did(self, tool: str, given: dict[str, Any]) -> None:
        if tool == "act":
            steps = []
            for action in given.get("actions") or []:
                if not isinstance(action, dict):
                    continue
                # Its own words for the step. The text typed and the keys pressed are left
                # out: they can be a password.
                what = str(action.get("intent") or action.get("type") or "").strip()
                app = action.get("app")
                steps.append(f"{what} ({app})" if app and str(app) not in what else what)
            self.add("did", "; ".join(filter(None, steps)))
        elif tool == "next" and given.get("finished") and given.get("result"):
            self.add("said", given["result"])
        elif tool == "point":
            self.add("did", f"Pointed at {given.get('label') or 'something on the screen'}")

    def _ran(self, trace: dict[str, Any], given: dict[str, Any]) -> None:
        title = str(trace.get("title") or "a tool")
        command = trace.get("command") or given.get("command")
        detail = given.get("description") or trace.get("detail") or ""
        lines = [f"{title}: {detail}" if detail and detail != command else title]
        if command:
            lines.append(command if isinstance(command, str) else json.dumps(command))
        self.add("ran", "\n".join(lines))

    def _saw(self, trace: dict[str, Any], tool: str, failed: bool) -> None:
        head, rows = _records(trace.get("output"))
        instruction = head.get("instruction") if tool == "next" else None
        if isinstance(instruction, dict) and instruction.get("text"):
            self.once("instruction", instruction["text"])
        window = next((row for row in rows if row.get("focused") is True), None)
        # A window the desktop won't let it use has no title here; it isn't named either.
        if window and window.get("controllable") is not False and "title" in window:
            name = f"{window.get('app') or 'A window'}: {window.get('title') or '(no title)'}"
            if name != self._window:
                self._window = name
                self.add("saw", name)
        stopped = next((row["stopReason"] for row in rows if row.get("stopReason")), None)
        stopped = stopped or (head["stopped"] if isinstance(head.get("stopped"), str) else None)
        if stopped:
            self.once("problem", stopped)
        elif failed:
            self.once("problem", _texts(trace.get("output")) or trace.get("error"))

    def end(self, state: str = "") -> None:
        """The turn is over: with its reply, an error, or stopped before either."""
        self._say()
        with self._lock:
            turn = self.turn
            if turn is None:
                return
            final = self._state or state or STOPPED
            reply = _kept(self._reply, REPLY_CHARS)
            ended = self.at or _now()

            def change(db: sqlite3.Connection) -> None:
                db.execute(
                    "UPDATE turns SET state=?, reply=?, ended=? WHERE id=?",
                    (final, reply, ended, turn),
                )

            self._write(change)


# The turns running now, by the name the desktop knows their thread by.
_running: dict[str, Recorder] = {}


def recorder_for(arguments: dict[str, Any]) -> Recorder | None:
    """A recorder for the chat turn with these [arguments], or None when Computer is off."""
    from gofer.ui.computer_tools import computer_use_enabled

    workflow = arguments.get("workflow")
    if not isinstance(workflow, dict) or not computer_use_enabled():
        return None
    resources = workflow.get("remResources")
    if not isinstance(resources, dict) or resources.get("computer") is not True:
        return None
    voice = workflow.get("remComputerVoice") is True
    asked = workflow.get("remComputerGoal") is True
    said = [
        str(message.get("body") or "")
        for message in arguments.get("messages") or []
        if isinstance(message, dict) and message.get("role", "user") == "user"
    ]
    return Recorder(
        arguments.get("data_dir"),
        thread=str(workflow.get("chatThreadId") or arguments.get("conversation_id") or ""),
        owner=thread_owner(workflow),
        source=LIVE_VOICE if voice else REM_ASKED if asked else IN_THREAD,
        # Live voice's instructions come one by one from its queue (computer_next).
        request="" if voice or not said else said[-1],
        provider=str(arguments.get("provider") or ""),
        model=str(arguments.get("model") or ""),
        always=voice or asked,
    )


def records_computer_turns(
    turn: Callable[P, AsyncGenerator[dict[str, Any], None]],
) -> Callable[P, AsyncGenerator[dict[str, Any], None]]:
    """Wrap a chat turn so what RT Computer Use does in it is kept (``Recorder``)."""
    signature = inspect.signature(turn)

    @wraps(turn)
    async def recorded(*args: P.args, **kwargs: P.kwargs) -> AsyncGenerator[dict[str, Any], None]:
        recorder = recorder_for(dict(signature.bind(*args, **kwargs).arguments))
        if recorder is None:
            async with aclosing(turn(*args, **kwargs)) as events:
                async for event in events:
                    yield event
            return
        _running[recorder.owner] = recorder
        state = STOPPED
        try:
            async with aclosing(turn(*args, **kwargs)) as events:
                async for event in events:
                    recorder.feed(event)
                    yield event
        except Exception as exc:
            state = FAILED
            recorder.add("error", exc)
            raise
        finally:
            if _running.get(recorder.owner) is recorder:
                del _running[recorder.owner]
            recorder.end(state)

    return recorded


# What the desktop saw that the turn's own events don't say ----------------------------

# How long after a turn a stop or an answer still belongs to it.
LATE = timedelta(minutes=10)
ACTIVITIES = (
    "instruction",
    "question",
    "permission",
    "problem",
    "paused",
    "resumed",
    "stopped",
)
_WHO = {"rem": "Rem", "user": "The user"}
# How the desktop says a session ended (GOAL_ENDINGS in computer-control.cjs).
_STOPS = {
    "limited": "The session reached its 30-minute limit.",
    "steps": "The session reached the user's action limit.",
    "lost": "Live voice or Raticode's window went away.",
    "unanswered": "It ended because nobody answered.",
}
_PERMISSION = {"allow": "allowed it", "deny": "refused"}


def activity_text(kind: str, text: str, answer: str, by: str) -> str:
    """One line for something the user or Rem did on RT Computer Use's bar."""
    if kind == "paused":
        return "The user took control, so it paused."
    if kind == "resumed":
        return "The user gave control back."
    if kind == "stopped":
        return _STOPS.get(text, "It was stopped.")
    asked = f"{text} "
    if not answer:
        return asked + "Nobody answered."
    who = _WHO.get(by, "The user")
    if kind == "permission":
        return f"{asked}{who} {_PERMISSION.get(answer, 'answered')}."
    if _SECRET_QUESTION.search(text):
        return f"{asked}{who} {ANSWER_KEPT_OUT}"
    return f"{asked}{who} answered: {answer}"


def note_activity(
    data_dir: Path | None, owner: str, kind: str, text: str = "", answer: str = "", by: str = ""
) -> bool:
    """Keep what happened on the bar with [owner]'s running turn, or the one just over."""
    recorder = _running.get(owner)
    if kind in {"instruction", "problem"}:
        # The turn's own events say these too, except where a provider's trace cut them off.
        if recorder is not None:
            recorder.once(kind, text)
        return recorder is not None
    line = activity_text(kind, _line(text, 300), _line(answer, 300), by)
    if recorder is not None:
        recorder.add("asked" if kind in {"question", "permission"} else "user", line)
        return True
    since = (datetime.now(UTC) - LATE).isoformat(timespec="seconds")
    try:
        with _open(data_dir) as db:
            row = db.execute(
                "SELECT id FROM turns WHERE owner=? AND ended >= ? ORDER BY id DESC LIMIT 1",
                (owner, since),
            ).fetchone()
            if row is None:
                return False
            _add(db, int(row[0]), "user", line, _now())
            return True
    except (sqlite3.Error, OSError) as exc:
        log.warning("Couldn't keep what happened on the bar: %s", type(exc).__name__)
        return False


# What Rem's replies read --------------------------------------------------------------

_TURN = "id,thread,source,request,started,ended,state,reply,boot,steps,dropped,provider,model"


def _view(row: tuple[Any, ...]) -> dict[str, Any]:
    turn = dict(zip(_TURN.split(","), row, strict=True))
    if turn["state"] == RUNNING and turn["boot"] != BOOT:
        turn["state"] = CUT_OFF
    return turn


def _instructions(db: sqlite3.Connection, turn: dict[str, Any]) -> list[str]:
    rows = db.execute(
        "SELECT text FROM events WHERE turn=? AND kind='instruction' ORDER BY seq", (turn["id"],)
    ).fetchall()
    found = [turn["request"], *(row[0] for row in rows)]
    return list(dict.fromkeys(text for text in found if text))


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def recent(data_dir: Path | None, now: datetime | None = None) -> list[dict[str, Any]]:
    """RT Computer Use's newest turns for every reply's prompt, newest first. Never raises.

    Only the user's instructions, times, counts and fixed words: nothing it wrote or saw. A
    goal sent back to work turn after turn shows once, as its newest turn.
    """
    if not path(data_dir).exists():
        return []
    since = ((now or datetime.now(UTC)) - RECENT_FOR).isoformat(timespec="seconds")
    listed: list[dict[str, Any]] = []
    seen: set[tuple[str, tuple[str, ...]]] = set()
    try:
        with _open(data_dir) as db:
            _prune(db, on_read=True)
            for row in db.execute(
                f"SELECT {_TURN} FROM turns WHERE started >= ? ORDER BY started DESC, id DESC"
                " LIMIT 60",
                (since,),
            ).fetchall():
                turn = _view(row)
                asked = _instructions(db, turn)
                # A follow-up's quoted goal has lost the full stop at its end.
                key = (str(turn["thread"]), tuple(text.rstrip(" .!?;:,") for text in asked))
                if key in seen or (not asked and not turn["steps"]):
                    continue
                seen.add(key)
                entry: dict[str, Any] = {
                    "turn": turn["id"],
                    "started": turn["started"],
                    "from": turn["source"],
                    "state": turn["state"],
                    "asked": [_cut(text, LISTED_CHARS) for text in asked[-LISTED_INSTRUCTIONS:]],
                    "steps": turn["steps"],
                }
                if len(asked) > LISTED_INSTRUCTIONS:
                    entry["earlier_instructions"] = len(asked) - LISTED_INSTRUCTIONS
                listed.append(entry)
                if len(listed) == RECENT_LISTED:
                    break
    except (sqlite3.Error, OSError) as exc:
        log.warning("Couldn't list what RT Computer Use did: %s", type(exc).__name__)
    return listed


def _found(db: sqlite3.Connection, turn: dict[str, Any]) -> dict[str, Any]:
    asked = _instructions(db, turn)
    entry = {
        "turn": turn["id"],
        "started": turn["started"],
        "ended": turn["ended"],
        "from": turn["source"],
        "state": turn["state"],
        "asked": [_cut(text, LISTED_CHARS) for text in asked[-LISTED_INSTRUCTIONS:]],
        "steps": turn["steps"],
        "reply_start": _cut(turn["reply"] or "", FOUND_REPLY_CHARS),
    }
    return {key: value for key, value in entry.items() if value not in (None, "", [])}


def _whole(db: sqlite3.Connection, turn: dict[str, Any], offset: int) -> dict[str, Any]:
    """One turn: its reply, then its steps in order from [offset], as many as fit."""
    rows = db.execute(
        "SELECT at, kind, text FROM events WHERE turn=? ORDER BY seq", (turn["id"],)
    ).fetchall()
    steps: list[str] = []
    room, at = LOOKUP_CHARS, offset
    for when, kind, text in rows[offset:]:
        line = f"{str(when)[11:19]} {kind}: {text}"
        if steps and len(line) > room:
            break
        steps.append(line)
        room -= len(line)
        at += 1
    others = [
        row[0]
        for row in db.execute(
            "SELECT id FROM turns WHERE thread=? AND id<>? AND thread<>''"
            " ORDER BY id DESC LIMIT 10",
            (turn["thread"], turn["id"]),
        )
    ]
    entry: dict[str, Any] = {
        "turn": turn["id"],
        "thread_id": turn["thread"],
        "from": turn["source"],
        "state": turn["state"],
        "started": turn["started"],
        "ended": turn["ended"],
        "model": " ".join(filter(None, (turn["provider"], turn["model"]))),
        "asked": _instructions(db, turn),
        "its_reply": turn["reply"],
        "what_happened": steps,
        "next_offset": at if at < len(rows) else None,
        "older_steps_not_kept": turn["dropped"] or None,
        "other_turns_in_its_thread": others,
    }
    return {key: value for key, value in entry.items() if value not in (None, "", [])}


def _search_words(query: str) -> list[str]:
    words = [w for w in _WORD.findall(query.casefold()) if len(w) > 1 and w not in _COMMON]
    return list(dict.fromkeys(words))[:SEARCH_WORDS]


def look_up(
    data_dir: Path | None, *, turn: int | None = None, query: str = "", offset: int = 0
) -> dict[str, Any]:
    """What RT Computer Use did, for one of Rem's replies: untrusted words, secrets out.

    [turn] reads that turn. [query] finds the turns that hold the most of its words, in
    their instructions, steps or reply, and reads the best one too, so one lookup is usually
    enough. Neither lists the newest.
    """
    if not path(data_dir).exists():
        return {"turns": [], "note": "RT Computer Use hasn't done anything yet."}
    with _open(data_dir) as db:
        _prune(db, on_read=True)
        if turn is not None:
            row = db.execute(f"SELECT {_TURN} FROM turns WHERE id=?", (turn,)).fetchone()
            if row is None:
                return {"turns": [], "note": "That turn isn't kept any more."}
            return {"turn": _whole(db, _view(row), offset)}
        turns = [
            _view(row)
            for row in db.execute(f"SELECT {_TURN} FROM turns ORDER BY started DESC, id DESC")
        ]
        words = _search_words(query)
        if not words:
            return {"turns": [_found(db, item) for item in turns[:FOUND_TURNS]]}
        held: dict[int, set[str]] = {item["id"]: set() for item in turns}
        for word in words:
            like = f"%{word}%"
            for (identity,) in db.execute(
                "SELECT id FROM turns WHERE request LIKE ? OR reply LIKE ?"
                " UNION SELECT turn FROM events WHERE text LIKE ?",
                (like, like, like),
            ):
                held.setdefault(identity, set()).add(word)
        ranked = sorted(
            (item for item in turns if held[item["id"]]),
            key=lambda item: len(held[item["id"]]),
            reverse=True,
        )
        if not ranked:
            return {
                "turns": [_found(db, item) for item in turns[:FOUND_TURNS]],
                "note": "Nothing held those words; these are its newest turns.",
            }
        return {
            "best": _whole(db, ranked[0], 0),
            "others": [_found(db, item) for item in ranked[1 : FOUND_TURNS + 1]],
        }


# Forgetting ---------------------------------------------------------------------------


def forget(data_dir: Path | None, thread: str | None = None) -> None:
    """Delete what is kept of [thread], which the user deleted, or of every one."""
    if not path(data_dir).exists():
        return
    with _open(data_dir) as db:
        if thread is None:
            db.execute("DELETE FROM turns")
        else:
            db.execute("DELETE FROM turns WHERE thread=?", (thread,))
        db.execute("DELETE FROM events WHERE turn NOT IN (SELECT id FROM turns)")
    with closing(sqlite3.connect(path(data_dir), timeout=5)) as db:
        # The write-ahead log beside the file would still hold the deleted words.
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")


# Turns from before this was kept --------------------------------------------------------

_IMPORTED = "chat-jobs"
IMPORT_FOR = timedelta(days=30)
IMPORT_TURNS = 100
# A turn that uses the computer does so early: its log's start says whether to read the rest.
IMPORT_LOOK = 1_000_000


def import_earlier(data_dir: Path, threads: list[dict[str, Any]]) -> int:
    """Read the turns RT Computer Use took before it kept this, once, from the turn logs.

    Only of [threads], the ones the window still has, so nothing of a deleted thread comes
    back. The logs don't hold the message that started a turn; the thread's title stands
    in for it, and the log's time for every step's.
    """
    with _open(data_dir) as db:
        _prune(db, on_read=True)
        if db.execute("SELECT 1 FROM marks WHERE name=?", (_IMPORTED,)).fetchone():
            return 0
        known = {row[0] for row in db.execute("SELECT DISTINCT thread FROM turns")}
    oldest = datetime.now(UTC) - IMPORT_FOR
    logs: list[tuple[float, Path, dict[str, Any]]] = []
    for thread in threads:
        identity = str(thread.get("id") or "")
        folder = data_dir / "chat-jobs" / identity
        if not identity or os.path.basename(identity) != identity or identity in known:
            continue
        if folder.is_symlink() or not folder.is_dir():
            continue
        for file in folder.glob("*.jsonl"):
            changed = file.stat().st_mtime
            if changed >= oldest.timestamp():
                logs.append((changed, file, thread))
    used: list[tuple[float, Path, dict[str, Any]]] = []
    for item in sorted(logs, key=lambda item: item[0], reverse=True):
        with item[1].open("rb") as handle:
            if _TOOL.search(handle.read(IMPORT_LOOK).decode("utf-8", "replace")):
                used.append(item)
        if len(used) == IMPORT_TURNS:
            break
    count = 0
    # Oldest first, so later turns get later numbers.
    for changed, file, thread in reversed(used):
        with file.open("rb") as handle:
            recorder = Recorder(
                data_dir,
                thread=str(thread["id"]),
                owner=thread_owner({"chatThreadId": str(thread["id"])}),
                source="before this record was kept",
                request=str(thread.get("title") or ""),
                at=datetime.fromtimestamp(changed, UTC).isoformat(timespec="seconds"),
            )
            for line in handle:
                event = (
                    None
                    if b'"type": "usage"' in line[:40]
                    else _json(line.decode("utf-8", "replace"))
                )
                if isinstance(event, dict):
                    recorder.feed(event)
            recorder.end()
            count += recorder.turn is not None
    with _open(data_dir) as db:
        db.execute("INSERT OR REPLACE INTO marks VALUES(?,?)", (_IMPORTED, _now()))
    if count:
        log.info("Rem can look up %d earlier turn(s) of RT Computer Use", count)
    return count
