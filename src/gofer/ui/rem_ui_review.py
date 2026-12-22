"""The screenshot review of develop and maintain work that changes what a user sees.

It is optional and off by default: the Rem setting ``ui_review`` (``SETTING``) turns it
on, in Settings > Rem or with ``Raticode rem screenshot-review set``. While it is off,
workers and reviewers get none of this guidance, the reviewer gets no ``ui_changes`` and
no review is sent back for screenshots. A run's review keeps the value it started with.

Raticode reads which files the work changed (``ui_files``): style sheets, markup,
components and screen code in any project, such as the desktop app's frontend, the
phone app's layouts and Compose screens, the website's theme or another project's
pages. For such work the reviewer must capture screenshots of the changed screens
itself, headless, look at each one and answer ``ui_review`` next to its criteria
(``REVIEW_GUIDANCE``). The worker is asked for the same before it finishes
(``WORKER_GUIDANCE``).

``judge`` turns that answer into the gate's step. A screenshot counts only when it is
an image that belongs to the work, in one of the run's screenshot folders or linked in
the worker's result (``worker_screenshots``), and the reviewer opened it (or the same
image) with a file tool in this review: saying it looked isn't enough. Problems seen in
the screenshots, or no screenshot at all, send the work back with what was seen; a
review that skipped the screenshots is checked again in a fresh session first. A
reviewer that can't take its own screenshots where it runs (a phone change reviewed
without /dev/kvm for the emulator) judges the worker's linked screenshots of this run
instead, and passes the gate once it opened them. When the worker couldn't take any
either and says why (``No screenshots: <reason>``), the gate passes and says the UI
wasn't checked from screenshots. The reviewer's own capture limits go in its
``not_captured`` list, never back to the worker. A
review that never opens the screenshots the worker linked doesn't send the work back:
the worker can't fix a review's miss. Only an accepted pass keeps
a final screenshot (``keep_final``), copied into the run's evidence folder, where it
is linked from the work thread, the ticket's Evidence and Rem's update in chat.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from gofer.subscriptions.tool_trace import SUCCESS_STATUSES, tool_call_trace
from gofer.utils.images import sniff_image_type
from gofer.utils.regular_files import open_regular, read_regular

# The Rem setting that turns the screenshot review on: {"enabled": bool}, off by default.
SETTING = "ui_review"
# The tool calls that show the model an image, by their title lowercased with spaces as
# underscores: Claude Code's and OpenCode's read, Cursor's readToolCall, Copilot's view,
# Antigravity's read_file (view_file before agy 1.5.25) and Codex's View image. A call
# with a category is known only by it: a Grok ACP call of kind read counts (its title
# names the file), and a Codex MCP call never does, whatever its tool is called.
LOOKING_TOOLS = frozenset({"read", "readtoolcall", "view", "read_file", "view_file", "view_image"})
LOOKING_CATEGORY = "read"
FAILED_STATUSES = frozenset({"error", "failed", "cancelled", "canceled"})

# Files whose type alone says they shape what a user sees.
UI_SUFFIXES = frozenset(
    {
        ".css",
        ".scss",
        ".sass",
        ".less",
        ".styl",
        ".html",
        ".htm",
        ".vue",
        ".svelte",
        ".astro",
        ".jsx",
        ".tsx",
        ".svg",
        ".xaml",
        ".storyboard",
        ".xib",
        ".qml",
        ".ui",
        ".jinja",
        ".jinja2",
        ".j2",
        ".hbs",
        ".ejs",
        ".erb",
        ".twig",
    }
)
# What marks a code file as screen code, in its own language (SCREEN_CODE): a component,
# the DOM or an Electron window in JavaScript, a Compose or Android view in Kotlin and
# Java, SwiftUI or UIKit, a Flutter widget, or a Python UI toolkit. Each language is read
# for its own marks only, so a Python script holding a page's HTML in a string isn't
# screen code. Two words are split so this file's own text doesn't count (it isn't).
WEB_CODE = re.compile(
    r"from\s+['\"](?:react|preact|vue|svelte|solid-js|lit)['\"]|\brequire\(['\"]react['\"]\)"
    r"|\bclassName\s*=|\bdocument\.(?:querySelector|getElementById|createElement|body)"
    r"|\.inner"
    r"HTML\b|\bnew\s+BrowserWindow\b|\bcustomElements\.define\b"
)
JVM_CODE = re.compile(
    r"@Compos"
    r"able\b|\bimport\s+androidx\.compose\.ui\b|\bsetContentView\("
)
# Spaces and tabs only around the import: with `\s`, the line anchor ran across every blank
# line after it, so a worker's file of blank lines took minutes to read with the GIL held.
PYTHON_CODE = re.compile(
    r"^[ \t]*(?:import|from)[ \t]+(?:streamlit|tkinter|PyQt\d|PySide\d|gradio|dash|nicegui"
    r"|textual|flet|pygame)\b|\brender_template\(",
    re.MULTILINE,
)
SCREEN_CODE = {
    **dict.fromkeys((".js", ".mjs", ".cjs", ".ts", ".mts"), WEB_CODE),
    **dict.fromkeys((".kt", ".java"), JVM_CODE),
    ".swift": re.compile(r"\bimport\s+SwiftUI\b|\bimport\s+UIKit\b"),
    ".dart": re.compile(r"\bWidget\s+build\("),
    ".py": PYTHON_CODE,
}
# Folders whose files are tests, fixtures or build output, not the shipped screens.
NOT_SCREENS = frozenset(
    {
        "test",
        "tests",
        "__tests__",
        "__snapshots__",
        "spec",
        "specs",
        "e2e",
        "fixtures",
        "browser-tests",
        "androidTest",
        "testShared",
        "testFixtures",
        "node_modules",
        "dist",
        "build",
        "out",
        ".venv",
        "vendor",
    }
)
TEST_NAME = re.compile(r"(?:^test_|_test\.|\.test\.|\.spec\.|\.stories\.)")
# Android resources whose change shows: layouts, drawables, menus, colours, themes, text.
ANDROID_RESOURCES = re.compile(r"(?:^|/)res/(?:layout|drawable|mipmap|menu|values|anim|color|font)")
# How much of a code file is read for SCREEN_CODE.
READ_BYTES = 200_000
# The most changed UI files named to the reviewer.
LISTED = 60

# The file suffix of each image type a screenshot may have (told by sniff_image_type).
IMAGE_SUFFIXES = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
}
SCREENSHOT_BYTES = 25 * 1024 * 1024
FINAL_NAME = "final-ui-screenshot"
PROBLEM_CHARS = 600
MAX_PROBLEMS = 20
MAX_SCREENSHOTS = 40
# How many of the worker result's linked files are read for its screenshots.
LINKED_FILES = 200
RESULTS = ("pass", "fail", "unknown", "not_ui")

HEADLESS = (
    "Capture them headless, so no window opens and nothing takes focus on the user's "
    "screen: a headless Chromium or Playwright page for web pages, the project's hidden-"
    "display launcher or Electron with --ozone-platform=headless for a desktop app, and "
    "the project's screenshot tests or an emulator started with -no-window for a phone "
    "app. Follow the project's own instructions for screenshots when it has them. Wait "
    "until the screen has finished loading: a blank or half-drawn screenshot shows nothing, "
    "so take it again."
)

WORKER_GUIDANCE = (
    "\nIf your change alters anything a user sees, in this app or any other (a desktop "
    "app, a phone app, a website or another project's screens), take screenshots of each "
    "changed screen before you finish. "
    + HEADLESS
    + " Open every screenshot and look at it. Fix a regression in what was already there, "
    "a broken, clipped, overlapping, cramped, unreadable or ugly layout, and anything "
    "that doesn't do what the task asked, then take them again. Save the final "
    "screenshots in your evidence folder and link them in your result. Never save them "
    "anywhere else in Raticode's data folder: links there can't be attached. The "
    "reviewer takes and checks its own screenshots too, and sends the work back with the "
    "problems it sees. If your sandbox can't take a screenshot at all (the "
    "capture is blocked, or it needs a tool you don't have on), don't keep trying: write "
    "`No screenshots: <reason>` in your result with what blocked it."
)
# The worker's line saying its sandbox couldn't take screenshots (WORKER_GUIDANCE).
NO_SCREENSHOTS = re.compile(r"No screenshots:[ \t]*(\S[^\n]*)")
NO_SCREENSHOTS_CHARS = 300

REVIEW_GUIDANCE = (
    "Screenshot review. ui_changes, when given, lists files Raticode found that change "
    "what a user sees. When it is given, or the change alters anything a user sees in "
    "another way (a desktop app, a phone app, a website or another project's screens), "
    "take screenshots of each changed screen yourself, in the state the task is about. "
    + HEADLESS
    + " Open every screenshot with your file-reading tool and look at it, and open the "
    "worker's own screenshots (worker_screenshots, when given) the same way. Name the "
    "files you opened, not copies of them. When you can't take your own where you run "
    "(no display, no emulator, a sandbox that blocks the capture, or a tool such as "
    "Browser that is off), judge the changed screens from the worker's screenshots you "
    "opened: answer pass or fail from what they show, and say in not_captured that you "
    "couldn't take your own. Fail it for a "
    "regression in what was already there, a broken, clipped, overlapping, cramped, "
    "unreadable or ugly layout, a screen that doesn't do what the task asked, or a "
    "changed screen no screenshot shows when one could be taken. A screen neither you "
    "nor the worker could capture in a sandbox like yours, such as a website page while "
    "Browser is off and headless capture is blocked, isn't a fail: judge it from its "
    "source and build receipts and name it in not_captured. Return "
    "ui_review:{result:pass|fail|unknown|not_ui,screenshots:[absolute path of each "
    "image you opened],final_screenshot:absolute path of the one that best shows the "
    "finished change, for a pass,problems:[one line per problem you saw in the work, "
    "naming the screen],not_captured:[one line per screen you couldn't capture and "
    "why]}. problems are only what the worker can fix in its work; never your own "
    "sandbox's limits or a request for a screenshot its sandbox can't take either. "
    "not_ui only when nothing a user sees changed and ui_changes is not given. "
    "unknown only when you could neither take screenshots nor open the worker's, with "
    "why in not_captured. A worker result line `No screenshots: <reason>` says its "
    "sandbox couldn't take them. fail sends the work back with your problems; only a "
    "pass keeps final_screenshot as the task's evidence.\n"
)


def is_on(stored: dict[str, Any]) -> bool:
    """Whether the stored setting turns the screenshot review on. Off unless it says so."""
    return stored.get("enabled") is True


def setting_change(payload: dict[str, Any]) -> dict[str, Any]:
    """The stored setting for the user's change, ``{"enabled": true|false}``."""
    if set(payload) != {"enabled"} or not isinstance(payload["enabled"], bool):
        raise ValueError("Give enabled: true or false")
    return {"enabled": payload["enabled"]}


def reviewer_folder_rule(folder: Path) -> str:
    """Where a reviewer saves the screenshots it takes (one of the run's screenshot folders)."""
    return (
        f" Save the screenshots you take in {folder}. Raticode keeps only the final "
        "screenshot of a pass and removes the rest after the review."
    )


def _shown(path: str) -> bool:
    """Whether a changed path is a shipped file, not a test, fixture or build output."""
    parts = PurePosixPath(path).parts
    if any(part in NOT_SCREENS for part in parts[:-1]):
        return False
    return not TEST_NAME.search(parts[-1] if parts else "")


def _screen_code(file: Path, marks: re.Pattern[str]) -> bool:
    fd = open_regular(file)
    if fd is None:
        return False
    try:
        with os.fdopen(fd, "rb") as handle:
            text = handle.read(READ_BYTES).decode("utf-8", "replace")
    except OSError:
        return False
    return bool(marks.search(text))


def ui_files(paths: list[str], top: Path | None) -> list[str]:
    """The changed files among ``paths`` (relative to the checkout ``top``) that change
    what a user sees, in the order given, at most LISTED.

    A style sheet, markup, a component or an Android resource counts by its path. A code
    file counts when its text in the checkout draws a screen (SCREEN_CODE); a deleted one
    can't be read and doesn't count. Tests, fixtures, build output and Markdown never do.
    """
    found: list[str] = []
    for path in paths:
        pure = PurePosixPath(path)
        suffix = pure.suffix.lower()
        if not _shown(path):
            continue
        if suffix in UI_SUFFIXES or (suffix == ".xml" and ANDROID_RESOURCES.search(path)):
            found.append(path)
        elif (
            suffix in SCREEN_CODE
            and top is not None
            and _screen_code(top / path, SCREEN_CODE[suffix])
        ):
            found.append(path)
        if len(found) >= LISTED:
            break
    return found


@dataclass
class UiReview:
    """The reviewer's ``ui_review`` answer, cleaned."""

    result: str
    screenshots: list[str] = field(default_factory=list)
    final: str = ""
    problems: list[str] = field(default_factory=list)
    # The screens the reviewer couldn't capture where it runs, and why: its own limits,
    # never sent back to the worker.
    not_captured: list[str] = field(default_factory=list)


def parse(value: Any) -> UiReview | None:
    """The reviewer's ``ui_review``, or None when it gave none or gave one that can't be read."""
    if not isinstance(value, dict) or value.get("result") not in RESULTS:
        return None

    def items(key: str) -> list[Any]:
        found = value.get(key)
        return found if isinstance(found, list) else []

    def path(item: Any) -> str:
        # A path keeps its own spaces; only the ends are trimmed. A reviewer may write its
        # home folder as ~, where the tool it read the file with had the whole path.
        if not isinstance(item, str):
            return ""
        text = item.strip()[:4096]
        return os.path.expanduser(text) if text.startswith("~") else text

    def line(item: Any) -> str:
        return " ".join(item.split())[:PROBLEM_CHARS] if isinstance(item, str) else ""

    return UiReview(
        result=str(value["result"]),
        screenshots=[s for s in map(path, items("screenshots")) if s][:MAX_SCREENSHOTS],
        final=path(value.get("final_screenshot")),
        problems=[p for p in map(line, items("problems")) if p][:MAX_PROBLEMS],
        not_captured=[p for p in map(line, items("not_captured")) if p][:MAX_PROBLEMS],
    )


def no_screenshots_reason(answer: str) -> str:
    """The worker result's ``No screenshots: <reason>`` reason, or empty when it has none."""
    found = NO_SCREENSHOTS.search(str(answer or ""))
    if found is None:
        return ""
    reason = " ".join(found.group(1).split()).strip("` ")[:NO_SCREENSHOTS_CHARS]
    # The guidance's own placeholder, quoted back, gives no reason.
    return "" if reason.casefold() in {"<reason>", "reason"} else reason


def image_suffix(path: Path) -> str | None:
    """The image type of a regular file no larger than SCREENSHOT_BYTES, or None.

    A link, a folder, a FIFO or a file that isn't a PNG, JPEG, GIF or WebP image is None.
    """
    fd = open_regular(path, limit=SCREENSHOT_BYTES)
    if fd is None:
        return None
    try:
        with os.fdopen(fd, "rb") as handle:
            head = handle.read(16)
    except OSError:
        return None
    return IMAGE_SUFFIXES.get(sniff_image_type(head) or "")


def _inside(path: Path, folders: list[Path]) -> bool:
    """Whether ``path`` leads to a file inside one of ``folders``, links followed."""
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError):
        return False
    for folder in folders:
        try:
            if folder.is_symlink() or not folder.is_dir():
                continue
            if resolved.is_relative_to(folder.resolve()):
                return True
        except OSError:
            continue
    return False


def _path_forms(path: str) -> set[str]:
    """``path`` as a tool's input may hold it: as it is or as the file it leads to, each
    plain, inside a JSON string or as a ``file://`` URL."""
    names = {path}
    try:
        names.add(os.path.realpath(path))
    except (OSError, ValueError):
        pass
    forms: set[str] = set()
    for name in names:
        forms |= {name, json.dumps(name)[1:-1], json.dumps(name, ensure_ascii=False)[1:-1]}
        try:
            forms.add(Path(name).as_uri())
        except ValueError:
            pass
    return {form for form in forms if form}


# What can't touch a named path on either side: a character that makes it a longer path.
PATH_CHAR = r"[\w.~/\\-]"


def _naming(path: str) -> re.Pattern[str]:
    """Text that names ``path`` as a whole path, not as part of a longer one."""
    forms = sorted(_path_forms(path), key=len, reverse=True)
    return re.compile(rf"(?<!{PATH_CHAR})(?:{'|'.join(map(re.escape, forms))})(?!{PATH_CHAR})")


def _calls(traces: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """The tool calls in ``traces``, each as its traces in order.

    A call's start, update and result traces share its ID. Some providers number their
    calls afresh in each turn (Antigravity by step, Codex as item_0, item_1 and so on), and
    a review's traces can hold more than one turn (a restated verdict adds its own), so an
    ID seen again after its call finished starts a new call. Traces without an ID are a
    call each.
    """
    calls: list[list[dict[str, Any]]] = []
    current: dict[str, tuple[list[dict[str, Any]], bool]] = {}
    for trace in traces:
        if not tool_call_trace(trace):
            continue
        status = str(trace.get("status") or "").lower()
        finishes = bool(trace.get("error")) or status in SUCCESS_STATUSES | FAILED_STATUSES
        key = str(trace.get("id") or "")
        found = current.get(key) if key else None
        if found is None or found[1]:
            found = ([], False)
            calls.append(found[0])
        found[0].append(trace)
        if key:
            current[key] = (found[0], found[1] or finishes)
    return calls


def opened(path: str, traces: list[dict[str, Any]]) -> bool:
    """Whether a finished, successful file-reading tool call in ``traces`` names ``path``.

    Each provider's reviewer shows its look at an image its own way: Claude Code's Read,
    Cursor's read tool, Copilot's view, OpenCode's read, a Grok ACP call of kind read
    (its title names the file), Antigravity's read_file (view_file before agy 1.5.25)
    and Codex's view_image
    (codex_rollout). The traces of one call are taken together (_calls): Claude Code
    streams a call's input in its update trace, and only the result says the call
    succeeded. The path may be in the call's input, detail or title, in any turn of the
    review, and the call may be the reviewer's own or a subagent's it started.

    Only those calls count (LOOKING_TOOLS). Any other call that names the file doesn't,
    since it doesn't show the image to the model: a shell command, a call that writes,
    edits, searches for or lists the file, a tool search, a skill, an MCP tool, or one
    that only asks a subagent to look. The worker's narration never does.
    """
    naming = _naming(path)
    for call in _calls(traces):
        named = ok = looks = False
        for trace in call:
            status = str(trace.get("status") or "").lower()
            if trace.get("error") or status in FAILED_STATUSES:
                break
            looks = looks or _shows_image(trace)
            ok = ok or status in SUCCESS_STATUSES
            text = " ".join(str(trace.get(key) or "") for key in ("input", "detail", "title"))
            named = named or bool(naming.search(text))
        else:
            if looks and named and ok:
                return True
    return False


def _shows_image(trace: dict[str, Any]) -> bool:
    """Whether ``trace`` is a step of a call that shows the model an image (opened)."""
    category = trace.get("category")
    if category:
        return bool(category == LOOKING_CATEGORY)
    return str(trace.get("title") or "").lower().replace(" ", "_") in LOOKING_TOOLS


def worker_screenshots(answer: str, data_dir: Path | None = None) -> list[str]:
    """The images the worker's result links with Markdown links, in order.

    Only files that exist as regular images count, and never one the sensitive-file rule
    protects (file_mentions.linked_files), so they are the same files the user sees as
    the result's attachments. A worker may save its screenshots where it ran them, such
    as /var/tmp, rather than in its evidence folder, and these links are how the review
    knows they belong to this work. The ones it saved in Raticode's data folder are
    copied into the run's evidence folder first (collect_screenshots).
    """
    from gofer.ui.file_mentions import linked_files

    found = linked_files(str(answer or ""), data_dir, limit=LINKED_FILES)
    return [
        str(item["path"]) for item in found if image_suffix(Path(str(item["path"]))) is not None
    ][:MAX_SCREENSHOTS]


@dataclass
class Collected:
    """The images a worker's result links from Raticode's data folder (collect_screenshots).

    ``copies`` are their copies in the run's evidence folder and ``sources`` the linked
    files they were copied from, in the same order; both count as the worker's linked
    screenshots. ``held`` are the linked images there that weren't copied, which the
    send-back names (judge).
    """

    copies: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    held: list[str] = field(default_factory=list)

    @property
    def linked(self) -> list[str]:
        return [*self.copies, *self.sources]


def _read_checked(real: Path, limit: int) -> bytes | None:
    """The bytes of ``real`` when the file opened is still the one at that checked path.

    ``O_NOFOLLOW`` covers only the last part of a path, so a folder above it swapped for
    a link after the checks would lead the open somewhere else, such as a credential
    folder. On Linux the open descriptor names the file the kernel actually opened, and
    it must be ``real`` itself. Elsewhere the path must still resolve to ``real`` and name
    the same file as the descriptor.
    """
    fd = open_regular(real, limit=limit)
    if fd is None:
        return None
    try:
        proc = Path(f"/proc/self/fd/{fd}")
        if proc.is_symlink():
            same = Path(os.readlink(proc)) == real
        else:
            opened, now = os.fstat(fd), os.stat(real, follow_symlinks=False)
            same = (opened.st_dev, opened.st_ino) == (now.st_dev, now.st_ino)
            same = same and real.resolve() == real
        if not same:
            return None
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            return handle.read(max(limit, 0) + 1)
    except (OSError, RuntimeError, ValueError):
        return None
    finally:
        if fd >= 0:
            os.close(fd)


def collect_screenshots(
    answer: str,
    data_dir: Path,
    evidence: Path,
    *,
    since: float | None,
    copy: bool,
) -> Collected:
    """Copy the images the worker's result links from Raticode's data folder into the
    run's ``evidence`` folder, where the review can count them.

    A link into the data folder gets no attachment (file_mentions.held_back_files), so
    worker_screenshots never sees it, and the review used to tell a worker that had
    linked its screenshots that it hadn't. Only a regular PNG, JPEG, GIF or WebP image of
    at most SCREENSHOT_BYTES is copied, read once and never through a link, and only one
    changed since the run started (``since``). Never one in a credential folder, a browser
    or editor profile or a credential store, or one with a secret-looking name
    (rem_home.sensitive_path without its data-folder rule). Images elsewhere that the rule
    protects are left alone. ``copy`` is False for a worker that couldn't write the data
    folder itself (a sandboxed or write-limited turn): what it links there isn't its own
    work. A copy already in the folder with the same bytes is used again, so each review
    of the same result collects the same files.
    """
    from gofer.core.agent_credentials import inside_credential_folder
    from gofer.ui.file_mentions import held_back_files
    from gofer.ui.rem_home import SensitivePlaces, data_folders, sensitive_path

    found = Collected()
    data, _ = data_folders(data_dir)
    places: SensitivePlaces | None = None
    for link in held_back_files(str(answer or ""), data_dir, limit=LINKED_FILES):
        try:
            real = Path(link).resolve()
        except (OSError, RuntimeError, ValueError):
            continue
        if not real.is_relative_to(data) or image_suffix(real) is None:
            continue
        if places is None:
            places = SensitivePlaces.build()
        if (
            not copy
            or sensitive_path(real, places=places)
            or inside_credential_folder(real, data) is not None
            or (since is not None and _modified(real) < since)
        ):
            found.held.append(link)
            continue
        content = _read_checked(real, SCREENSHOT_BYTES)
        suffix = IMAGE_SUFFIXES.get(sniff_image_type(content or b"") or "")
        kept = (
            None
            if content is None or suffix is None or len(content) > SCREENSHOT_BYTES
            else _save(content, evidence, _stem(real.stem), suffix, reuse=True)
        )
        if kept is None:
            found.held.append(link)
            continue
        found.copies.append(str(kept))
        found.sources.append(link)
    return found


def _stem(name: str) -> str:
    """A copied screenshot's name without its type: the original's, in safe characters."""
    return re.sub(r"[^\w.-]+", "-", name).strip(".-")[:100] or "screenshot"


def _digest(path: Path) -> str | None:
    """The SHA-256 of the image at ``path``, read once from a regular file of at most
    SCREENSHOT_BYTES, or None when it isn't one."""
    fd = open_regular(path, limit=SCREENSHOT_BYTES)
    if fd is None:
        return None
    digest = hashlib.sha256()
    size = 0
    try:
        with os.fdopen(fd, "rb") as handle:
            head = handle.read(16)
            if sniff_image_type(head) is None:
                return None
            digest.update(head)
            size = len(head)
            while chunk := handle.read(1 << 20):
                size += len(chunk)
                if size > SCREENSHOT_BYTES:
                    return None
                digest.update(chunk)
    except OSError:
        return None
    return digest.hexdigest()


def _modified(path: Path) -> float:
    """When the file at ``path`` last changed, or minus infinity when it can't be read."""
    try:
        return path.stat().st_mtime
    except (OSError, ValueError):
        return float("-inf")


def _real(path: str) -> str:
    try:
        return os.path.realpath(path)
    except (OSError, ValueError):
        return path


def seen_screenshots(
    review: UiReview,
    folders: list[Path],
    traces: list[dict[str, Any]],
    linked: list[str] | tuple[str, ...] = (),
) -> list[str]:
    """The reviewer's screenshots that count: images that belong to this work and that
    it opened in ``traces``.

    An image belongs to the work when it is in one of the run's screenshot folders
    (``folders``) or the worker's result links it (``linked``, worker_screenshots). An
    image counts as opened when the reviewer read that file with a file tool, or when it
    has the same bytes as another named image it read: a reviewer that opened the
    worker's screenshot and then copied it into its own folder (with cp, which shows it
    nothing new) saw what the copy shows.
    """
    named = [*review.screenshots, *([review.final] if review.final else [])]
    belongs = {_real(item) for item in linked}
    images: dict[str, str] = {}
    for item in dict.fromkeys(named):
        path = Path(item)
        if path.is_absolute():
            data = _digest(path)
            if data is not None:
                images[item] = data
    looked = {images[item] for item in images if opened(item, traces)}
    seen: list[str] = []
    for item, data in images.items():
        path = Path(item)
        if not (_inside(path, folders) or (_real(item) in belongs and not path.is_symlink())):
            continue
        if data in looked:
            seen.append(item)
    return seen


def looked_elsewhere(review: UiReview, traces: list[dict[str, Any]]) -> list[str]:
    """Images the reviewer named and opened that are neither in the run's screenshot
    folders nor linked by the worker, so they can't count (seen_screenshots)."""
    named = [*review.screenshots, *([review.final] if review.final else [])]
    return [
        item
        for item in dict.fromkeys(named)
        if Path(item).is_absolute()
        and image_suffix(Path(item)) is not None
        and opened(item, traces)
    ]


@dataclass
class Judgment:
    """What the screenshot review means for the gate.

    skip: no UI changed. accept: the screenshots pass, and ``final`` is the one to keep;
    an accept with ``feedback`` and no ``final`` is one no sandbox could take screenshots
    for, and ``feedback`` says so on the finished task. recheck: the review skipped them;
    review again in a fresh session. repair: send the work back with ``feedback``. block:
    the worker's screenshots exist but the fresh recheck didn't open them either; the
    worker can't fix that, so the gate reviews once more (RemHome._acceptance) and then
    stops with ``feedback`` as the reason.

    ``raticode_caused`` marks a repair that only asks the worker to move screenshots it
    did link out of Raticode's data folder: Raticode, not the work, caused it, so it
    doesn't use one of the worker's repairs (RemHome._settle_review).
    """

    action: Literal["skip", "accept", "recheck", "repair", "block"]
    feedback: str = ""
    final: str = ""
    why: str = ""
    raticode_caused: bool = False


def _held_note(held: list[str], evidence: Path | None) -> str:
    """What the send-back says about screenshots the result links from Raticode's data
    folder that couldn't be counted (collect_screenshots)."""
    where = f"in your evidence folder, {evidence}," if evidence is not None else "elsewhere"
    # The cause comes first: a stopped run's recap keeps only the opening sentences.
    return (
        "Your result links screenshots, but they're in Raticode's data folder, where links "
        f"can't be attached, so Raticode couldn't count them. Save them {where} and link "
        "those copies in your result instead of these:\n"
        + "\n".join(f"- {item}" for item in held[:10])
    )


SHOOT_AGAIN = (
    "Fix each one, take new headless screenshots of the changed screens, open them and "
    "look at them, and link the final ones in your result."
)


def judge(
    value: Any,
    *,
    changed: list[str],
    folders: list[Path],
    traces: list[dict[str, Any]],
    rechecked: bool,
    linked: list[str] | tuple[str, ...] = (),
    since: float | None = None,
    unable: str = "",
    held: list[str] | tuple[str, ...] = (),
    evidence: Path | None = None,
) -> Judgment:
    """The gate's step for a review's ``ui_review`` (``value``).

    ``changed`` is what ``ui_files`` found, ``folders`` the run's screenshot folders,
    ``traces`` the review's own traces, ``rechecked`` whether this review already is
    the fresh recheck, ``linked`` the images the worker's result links
    (worker_screenshots), ``since`` when the run started (a POSIX time), when known, and
    ``unable`` the worker's reason its sandbox couldn't take screenshots
    (no_screenshots_reason). ``held`` are images the result links from Raticode's data
    folder that couldn't be counted (Collected.held) and ``evidence`` the worker's
    evidence folder: a send-back that only these explain says so and names the folder,
    and is marked ``raticode_caused``. Work Raticode found no UI in is reviewed for
    screenshots only when the reviewer says it changed what a user sees.

    An unknown, the reviewer couldn't take its own screenshots, passes when it opened
    worker-linked screenshots made during this run. When the worker couldn't take any
    either (``unable``), it passes with a note saying the UI wasn't checked from
    screenshots: sending it back would ask for what neither sandbox can make. Otherwise
    it sends the work back, without the reviewer's own limits. A fail that names no
    problem in the work, only screens the reviewer couldn't capture, is an unknown.

    A pass with no screenshot that counts is rechecked once. Then, when the worker's
    result links screenshots that exist, the work isn't sent back (block: the review
    missed them); otherwise it is, saying whether the review opened screenshots the
    worker never linked or none at all. Only the last is a missing screenshot.
    """
    review = parse(value)
    required = bool(changed)
    if review is None or review.result == "not_ui":
        if not required:
            return Judgment("skip")
        why = "the review didn't check the changed UI from screenshots"
        if not rechecked:
            return Judgment("recheck", why=why)
        listed = ", ".join(changed[:10])
        return Judgment(
            "repair",
            feedback="This change alters what a user sees (" + listed + "), but the review "
            "couldn't check it from screenshots. Take headless screenshots of each changed "
            "screen, open them and look at them, and link them in your result.",
            why=why,
        )
    problems = "\n".join(f"- {p}" for p in review.problems)
    if review.result == "fail" and not review.problems and review.not_captured:
        # Nothing wrong was seen in the work, only screens the review couldn't capture:
        # the worker can't fix the review's sandbox.
        review.result = "unknown"
    if review.result == "fail":
        return Judgment(
            "repair",
            feedback="The screenshot review found these UI problems:\n"
            + (problems or "- The reviewer didn't say which.")
            + "\n"
            + SHOOT_AGAIN,
            why="the screenshots show UI problems",
        )
    if review.result == "unknown":
        # A reviewer that can't take its own screenshots where it runs (no /dev/kvm for a
        # phone emulator, no display) but opened the worker's linked screenshots of this
        # run has the evidence the gate asks for: the worker can't fix the review's
        # sandbox, so sending the work back only returns the same result. Screenshots it
        # saw problems in are a fail, not an unknown.
        current = [item for item in linked if since is None or _modified(Path(item)) >= since]
        seen = seen_screenshots(review, [], traces, current)
        if seen:
            final = review.final if review.final in seen else seen[-1]
            return Judgment(
                "accept",
                final=final,
                why="the review couldn't take its own screenshots and judged the worker's",
            )
        if held and not current:
            # The worker did link screenshots; only where it saved them kept them out.
            return Judgment(
                "repair",
                feedback="The reviewer couldn't take its own screenshots of the changed UI. "
                + _held_note(list(held), evidence)
                + ("\nIt also found:\n" + problems if problems else ""),
                why="the worker's screenshots are in Raticode's data folder",
                raticode_caused=True,
            )
        if unable and not current:
            return Judgment(
                "accept",
                feedback="Not checked from screenshots: neither the worker nor the review "
                f"could take them here ({unable}).",
                why="neither the worker nor the review could take screenshots here",
            )
        # What the reviewer saw wrong goes back; its own capture limits (not_captured)
        # never do.
        return Judgment(
            "repair",
            feedback="The reviewer couldn't check the changed UI from screenshots: it "
            "couldn't take its own, and your result links none from this run."
            + ("\nIt also found:\n" + problems if problems else "")
            + "\nTake headless screenshots of each changed screen, open them and look at "
            "them, save them in your evidence folder when you have one, and link them in "
            "your result. If your sandbox can't take them either, write `No screenshots: "
            "<reason>` in your result instead.",
            why="the UI couldn't be checked from screenshots",
        )
    seen = seen_screenshots(review, folders, traces, linked)
    if seen:
        final = review.final if review.final in seen else seen[-1]
        return Judgment("accept", final=final)
    if linked:
        # The worker's screenshots exist and its result links them: the review is what
        # missed them, so the work isn't sent back. The worker could only send the same
        # result again, which stops the task as a repeat.
        why = "the review passed the UI without opening the screenshots the worker linked"
        if not rechecked:
            return Judgment("recheck", why=why)
        return Judgment(
            "block",
            feedback="Each review passed the UI without opening the screenshots the "
            "worker's result links ("
            + ", ".join(dict.fromkeys(PurePosixPath(item).name for item in linked[:10]))
            + "), so Raticode couldn't count them. They exist, so the work wasn't sent "
            "back; use Run again to review it again.",
            why=why,
        )
    elsewhere = looked_elsewhere(review, traces)
    # Screenshots the result does link, kept from the review only by where they are.
    protected = {_real(item) for item in held}
    unlinked = [item for item in elsewhere if _real(item) not in protected]
    if elsewhere and not unlinked:
        why = "the review opened screenshots the worker saved in Raticode's data folder"
        if not rechecked:
            return Judgment("recheck", why=why)
        return Judgment(
            "repair", feedback=_held_note(list(held), evidence), why=why, raticode_caused=True
        )
    if elsewhere:
        # The reviewer looked, but at images nothing ties to this work: the worker never
        # linked them and they aren't in the run's screenshot folders.
        why = "the review opened screenshots the worker didn't link"
        if not rechecked:
            return Judgment("recheck", why=why)
        return Judgment(
            "repair",
            feedback="The review opened these screenshots, but your result doesn't link "
            "them, so Raticode couldn't tie them to this work:\n"
            + "\n".join(f"- {item}" for item in unlinked)
            + "\nIf they show your finished change, link each one in your result; "
            "otherwise take headless screenshots of each changed screen and link those."
            + ("\n" + _held_note(list(held), evidence) if held else ""),
            why=why,
        )
    why = "the review passed the UI without opening a screenshot it saved"
    if not rechecked:
        return Judgment("recheck", why=why)
    if held:
        return Judgment(
            "repair",
            feedback="The review passed the UI without a screenshot it could show. "
            + _held_note(list(held), evidence),
            why=why,
            raticode_caused=True,
        )
    return Judgment(
        "repair",
        feedback="The review passed the UI without a screenshot it could show. Take "
        "headless screenshots of each changed screen, open them and look at them, and "
        "link them in your result.",
        why=why,
    )


def keep_final(source: str, evidence: Path) -> Path | None:
    """Copy the accepted final screenshot into the run's ``evidence`` folder.

    Named FINAL_NAME with the image's own type, numbered when one is already there. None
    when the file is no longer an image or can't be copied.

    The source is opened once and copied from that descriptor, so a screenshot the
    reviewer's folder swaps for a link, a FIFO or a larger file after it was judged is
    never what lands in the evidence folder.

    The worker can write its scratch folder, so the evidence folder in it may be a link
    the worker made. The scratch folder and then the evidence folder are opened without
    following a link, and the file is made inside the open evidence folder: None when
    either one is a link, so the backend never writes where a worker's link points.
    """
    data = read_regular(source, SCREENSHOT_BYTES)
    if data is None:
        return None
    suffix = IMAGE_SUFFIXES.get(sniff_image_type(data) or "")
    if suffix is None or len(data) > SCREENSHOT_BYTES:
        return None
    return _save(data, evidence, FINAL_NAME, suffix, reuse=False)


def _save(data: bytes, evidence: Path, stem: str, suffix: str, *, reuse: bool) -> Path | None:
    """Write ``data`` as a new file named ``stem`` and ``suffix`` in the ``evidence``
    folder, numbered when that name is taken, and return its path (keep_final).

    With ``reuse``, a file already there under one of those names with the same bytes is
    returned instead of writing another. None when the folder or the file can't be made.
    """
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_BINARY", 0)
    )
    try:
        folder = _open_evidence(evidence)
    except OSError:
        return None
    if folder is None:
        return None
    try:
        number = 1
        while True:
            name = f"{stem}{suffix}" if number == 1 else f"{stem}-{number}{suffix}"
            try:
                out = _create(name, evidence, folder, flags)
                break
            except FileExistsError:
                if reuse and _same(name, evidence, folder, data):
                    return evidence / name
                number += 1
        try:
            with os.fdopen(out, "wb") as handle:
                handle.write(data)
        except OSError:
            with contextlib.suppress(OSError):
                _unlink(name, evidence, folder)
            return None
    except OSError:
        return None
    finally:
        if folder >= 0:
            os.close(folder)
    return evidence / name


# Whether folders open by descriptor here; never on Windows, which lacks O_DIRECTORY.
_BY_DESCRIPTOR = (
    hasattr(os, "O_DIRECTORY")
    and hasattr(os, "O_NOFOLLOW")
    and os.open in os.supports_dir_fd
    and os.mkdir in os.supports_dir_fd
    and os.unlink in os.supports_dir_fd
)


def _open_evidence(evidence: Path) -> int | None:
    """An open descriptor on ``evidence`` (created when missing) and its scratch folder,
    neither one a link: None when one is. -1 where folders don't open by descriptor
    (Windows), after the same link checks by path."""
    scratch = evidence.parent
    scratch.parent.mkdir(parents=True, exist_ok=True)
    if not _BY_DESCRIPTOR:
        for folder in (scratch, evidence):
            if _is_link(folder):
                return None
            folder.mkdir(mode=0o700, exist_ok=True)
            if _is_link(folder):
                return None
        return -1
    with contextlib.suppress(FileExistsError):
        os.mkdir(scratch, 0o700)
    directory = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    try:
        parent = os.open(scratch, directory)
    except OSError:
        # ELOOP: a link; ENOTDIR: a file or a FIFO in its place.
        return None
    try:
        with contextlib.suppress(FileExistsError):
            os.mkdir(evidence.name, 0o700, dir_fd=parent)
        try:
            return os.open(evidence.name, directory, dir_fd=parent)
        except OSError:
            return None
    finally:
        os.close(parent)


def _is_link(path: Path) -> bool:
    return path.is_symlink() or bool(getattr(path, "is_junction", lambda: False)())


def _create(name: str, evidence: Path, folder: int, flags: int) -> int:
    if folder < 0:
        return os.open(evidence / name, flags, 0o600)
    return os.open(name, flags, 0o600, dir_fd=folder)


def _unlink(name: str, evidence: Path, folder: int) -> None:
    if folder < 0:
        (evidence / name).unlink(missing_ok=True)
    else:
        os.unlink(name, dir_fd=folder)


def _same(name: str, evidence: Path, folder: int, data: bytes) -> bool:
    """Whether the regular file ``name`` in the open evidence folder holds ``data``."""
    fd = (
        open_regular(evidence / name, limit=len(data))
        if folder < 0
        else open_regular(name, limit=len(data), dir_fd=folder)
    )
    if fd is None:
        return False
    try:
        with os.fdopen(fd, "rb") as handle:
            return handle.read(len(data) + 1) == data
    except OSError:
        return False


def clear_folders(folders: list[Path]) -> None:
    """Remove the reviewer's screenshot folders once the review's step is settled.

    An emptied parent scratch folder goes too: nothing else is kept there.
    """
    for folder in folders:
        if folder.is_symlink():
            continue
        shutil.rmtree(folder, ignore_errors=True)
        try:
            folder.parent.rmdir()
        except OSError:
            pass


def summary_line(value: Any) -> str:
    """The screenshot review's line in the review's summary in the work thread, or nothing."""
    review = parse(value)
    if review is None or review.result == "not_ui":
        return ""
    said = {
        "pass": "the changed UI looks right",
        "fail": "the changed UI has problems",
        "unknown": "the reviewer couldn't take its own screenshots of the changed UI",
    }[review.result]
    lines = [f"Screenshot review: {said}."]
    lines += [f"- {p}" for p in review.problems]
    return "\n".join(lines)
