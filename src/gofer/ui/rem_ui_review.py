"""The screenshot review of develop and maintain work that changes what a user sees.

Raticode reads which files the work changed (``ui_files``): style sheets, markup,
components and screen code in any project, such as the desktop app's frontend, the
phone app's layouts and Compose screens, the website's theme or another project's
pages. For such work the reviewer must capture screenshots of the changed screens
itself, headless, look at each one and answer ``ui_review`` next to its criteria
(``REVIEW_GUIDANCE``). The worker is asked for the same before it finishes
(``WORKER_GUIDANCE``).

``judge`` turns that answer into the gate's step. A screenshot counts only when it is
an image in one of the run's screenshot folders and the reviewer opened it with a file
tool in this review: saying it looked isn't enough. Problems seen in the screenshots,
or no screenshot at all, send the work back with what was seen; a review that skipped
the screenshots is checked again in a fresh session first. Only an accepted pass keeps
a final screenshot (``keep_final``), copied into the run's evidence folder, where it
is linked from the work thread, the ticket's Evidence and Rem's update in chat.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from gofer.subscriptions.tool_trace import SUCCESS_STATUSES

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
# Code files that draw a screen only when their text says so (SCREEN_CODE).
CODE_SUFFIXES = frozenset(
    {".js", ".mjs", ".cjs", ".ts", ".mts", ".kt", ".java", ".swift", ".dart", ".py"}
)
# What marks a code file as screen code: a component, the DOM, an Electron window, a
# Compose, SwiftUI, Flutter or Android view, or a Python UI toolkit.
SCREEN_CODE = re.compile(
    r"from\s+['\"](?:react|preact|vue|svelte|solid-js|lit)['\"]|\brequire\(['\"]react['\"]\)"
    r"|\bclassName\s*=|\bdocument\.(?:querySelector|getElementById|createElement|body)"
    r"|\.innerHTML\b|\bnew\s+BrowserWindow\b|\bcustomElements\.define\b"
    r"|@Composable\b|\bimport\s+androidx\.compose\.ui\b|\bsetContentView\("
    r"|\bimport\s+SwiftUI\b|\bimport\s+UIKit\b|\bWidget\s+build\("
    r"|^\s*(?:import|from)\s+(?:streamlit|tkinter|PyQt\d|PySide\d|gradio|dash|nicegui"
    r"|textual|flet|pygame)\b|\brender_template\(",
    re.MULTILINE,
)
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

# Image types a screenshot may have, by their first bytes.
IMAGE_MAGIC = (
    (b"\x89PNG\r\n\x1a\n", ".png"),
    (b"\xff\xd8\xff", ".jpg"),
    (b"GIF87a", ".gif"),
    (b"GIF89a", ".gif"),
)
SCREENSHOT_BYTES = 25 * 1024 * 1024
FINAL_NAME = "final-ui-screenshot"
PROBLEM_CHARS = 600
MAX_PROBLEMS = 20
MAX_SCREENSHOTS = 40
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
    "screenshots in your evidence folder when you were given one and link them in your "
    "result. The reviewer takes and checks its own screenshots too, and sends the work "
    "back with the problems it sees."
)

REVIEW_GUIDANCE = (
    "Screenshot review. ui_changes, when given, lists files Raticode found that change "
    "what a user sees. When it is given, or the change alters anything a user sees in "
    "another way (a desktop app, a phone app, a website or another project's screens), "
    "take screenshots of each changed screen yourself, in the state the task is about. "
    + HEADLESS
    + " Open every screenshot with your file-reading tool and look at it, and look at the "
    "worker's own screenshots in its evidence folder when there are any. Fail it for a "
    "regression in what was already there, a broken, clipped, overlapping, cramped, "
    "unreadable or ugly layout, or a screen that doesn't do what the task asked. Return "
    "ui_review:{result:pass|fail|unknown|not_ui,screenshots:[absolute path of each "
    "image you opened],final_screenshot:absolute path of the one that best shows the "
    "finished change, for a pass,problems:[one line per problem you saw, naming the "
    "screen]}. not_ui only when nothing a user sees changed and ui_changes is not given. "
    "unknown when you couldn't take or open screenshots, with why in problems. fail and "
    "unknown send the work back with your problems; only a pass keeps final_screenshot "
    "as the task's evidence.\n"
)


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


def _screen_code(file: Path) -> bool:
    try:
        with file.open("rb") as handle:
            text = handle.read(READ_BYTES).decode("utf-8", "replace")
    except OSError:
        return False
    return bool(SCREEN_CODE.search(text))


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
        elif suffix in CODE_SUFFIXES and top is not None and _screen_code(top / path):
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


def parse(value: Any) -> UiReview | None:
    """The reviewer's ``ui_review``, or None when it gave none or gave one that can't be read."""
    if not isinstance(value, dict) or value.get("result") not in RESULTS:
        return None

    def items(key: str) -> list[Any]:
        found = value.get(key)
        return found if isinstance(found, list) else []

    def path(item: Any) -> str:
        # A path keeps its own spaces; only the ends are trimmed.
        return item.strip()[:4096] if isinstance(item, str) else ""

    def line(item: Any) -> str:
        return " ".join(item.split())[:PROBLEM_CHARS] if isinstance(item, str) else ""

    return UiReview(
        result=str(value["result"]),
        screenshots=[s for s in map(path, items("screenshots")) if s][:MAX_SCREENSHOTS],
        final=path(value.get("final_screenshot")),
        problems=[p for p in map(line, items("problems")) if p][:MAX_PROBLEMS],
    )


def image_suffix(path: Path) -> str | None:
    """The image type of a regular file no larger than SCREENSHOT_BYTES, or None.

    A link, a folder or a file that isn't a PNG, JPEG, GIF or WebP image is None.
    """
    try:
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode) or info.st_size > SCREENSHOT_BYTES:
            return None
        with path.open("rb") as handle:
            head = handle.read(16)
    except OSError:
        return None
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"
    for magic, suffix in IMAGE_MAGIC:
        if head.startswith(magic):
            return suffix
    return None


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


def opened(path: str, traces: list[dict[str, Any]]) -> bool:
    """Whether a finished, successful file tool call in ``traces`` names ``path``.

    A shell command doesn't count: it doesn't show the image to the model.
    """
    forms = {path, json.dumps(path)[1:-1]}
    for trace in traces:
        if trace.get("category") == "shell" or trace.get("error"):
            continue
        if str(trace.get("status") or "").lower() not in SUCCESS_STATUSES:
            continue
        given = str(trace.get("input") or "")
        if any(form and form in given for form in forms):
            return True
    return False


def seen_screenshots(
    review: UiReview, folders: list[Path], traces: list[dict[str, Any]]
) -> list[str]:
    """The reviewer's screenshots that are images in ``folders`` it opened in ``traces``."""
    named = [*review.screenshots, *([review.final] if review.final else [])]
    seen: list[str] = []
    for item in dict.fromkeys(named):
        path = Path(item)
        if (
            path.is_absolute()
            and _inside(path, folders)
            and image_suffix(path) is not None
            and opened(item, traces)
        ):
            seen.append(item)
    return seen


@dataclass
class Judgment:
    """What the screenshot review means for the gate.

    skip: no UI changed. accept: the screenshots pass, and ``final`` is the one to keep.
    recheck: the review skipped them; review again in a fresh session. repair: send the
    work back with ``feedback``.
    """

    action: Literal["skip", "accept", "recheck", "repair"]
    feedback: str = ""
    final: str = ""
    why: str = ""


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
) -> Judgment:
    """The gate's step for a review's ``ui_review`` (``value``).

    ``changed`` is what ``ui_files`` found, ``folders`` the run's screenshot folders,
    ``traces`` the review's own traces and ``rechecked`` whether this review already is
    the fresh recheck. Work Raticode found no UI in is reviewed for screenshots only when
    the reviewer says it changed what a user sees.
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
        return Judgment(
            "repair",
            feedback="The reviewer couldn't check the changed UI from screenshots"
            + (":\n" + problems if problems else ".")
            + "\nTake headless screenshots of each changed screen, open them and look at "
            "them, save them in your evidence folder when you have one, and link them in "
            "your result.",
            why="the UI couldn't be checked from screenshots",
        )
    seen = seen_screenshots(review, folders, traces)
    if not seen:
        why = "the review passed the UI without opening a screenshot it saved"
        if not rechecked:
            return Judgment("recheck", why=why)
        return Judgment(
            "repair",
            feedback="The review passed the UI without a screenshot it could show. Take "
            "headless screenshots of each changed screen, open them and look at them, and "
            "link them in your result.",
            why=why,
        )
    final = review.final if review.final in seen else seen[-1]
    return Judgment("accept", final=final)


def keep_final(source: str, evidence: Path) -> Path | None:
    """Copy the accepted final screenshot into the run's ``evidence`` folder.

    Named FINAL_NAME with the image's own type, numbered when one is already there. None
    when the file is no longer an image or can't be copied.
    """
    path = Path(source)
    suffix = image_suffix(path)
    if suffix is None:
        return None
    try:
        evidence.mkdir(parents=True, exist_ok=True)
        target = evidence / f"{FINAL_NAME}{suffix}"
        number = 2
        while target.exists() or target.is_symlink():
            target = evidence / f"{FINAL_NAME}-{number}{suffix}"
            number += 1
        shutil.copyfile(path, target, follow_symlinks=False)
    except OSError:
        return None
    return target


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
        "unknown": "the changed UI couldn't be checked",
    }[review.result]
    lines = [f"Screenshot review: {said}."]
    lines += [f"- {p}" for p in review.problems]
    return "\n".join(lines)
