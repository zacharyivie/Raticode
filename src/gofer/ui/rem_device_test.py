"""The emulator lane: Raticode runs a named Android device test on a private emulator.

Unattended worker and review turns run their shell in a sandbox with a private ``/dev``
(no ``/dev/kvm``) and their own network (no host adb server), so they can't start an
Android emulator. Loosening that sandbox would give the agent the host's devices and
network, so the agent never runs the emulator. Instead it names the test, as it names a
proving test (``Device test: dev.raticode.mobile.SomeUiTest`` or ``…SomeUiTest#method``),
or asks for a run with the ``rem_device_test.run_device_test`` tool, and Raticode runs it
itself (``run``):

- in the project check's bubblewrap box (``rem_project_checks.sandboxed_command``: the
  whole file system read-only, credentials and the data folder hidden, no network), plus
  only ``/dev/kvm`` bound into its private ``/dev``. The box has its own network namespace
  with only loopback, so its emulator, adb server and test never reach the host's adb, the
  user's phones or the internet, and parallel lanes can't collide on ports;
- writes go only to the Gradle project being tested and the lane's own folder under
  ``/var/tmp/raticode-device-tests-<uid>`` (disk, not the RAM-backed ``/tmp``): its temp
  files, the emulator's throwaway disk (``ANDROID_TMP``), a fresh adb key, and the
  overlay layers that take the writes to ``~/.gradle`` and the AVD's folder;
- Gradle runs ``--offline`` with no daemon and builds only the app and test APKs; adb
  installs them on a ``-read-only -no-window -no-audio -no-snapshot`` emulator of
  ``AVD``, and ``am instrument`` runs the class with ``screenshots=true``. PNGs the test
  leaves in ``/data/local/tmp`` are pulled into the run's evidence folder;
- one lane at a time per computer user (a file lock), in a ``test`` command slot and
  Raticode's memory-limited slice. Afterwards the emulator is killed (and everything in
  the box dies with it) and the lane's folder is removed; a later run sweeps any folder a
  crash left.

Before a review, a develop or maintain result that names ``Device test:`` gets one run on
a fresh worktree of the work's commit; its receipt (``raticode_device_test``) and
screenshots go to the reviewer, whose screenshot check counts them. The tool runs the
turn's own folder for a worker, uncommitted changes included, and a fresh worktree of the
folder's commit for a reviewer. Fresh worktrees go under ``WORKTREE_FOLDER``, made and
removed while the run holds the lane lock, so a project check's clean-up never takes one.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import shutil
import stat
import sys
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from gofer.core import command_slots
from gofer.ui import rem_project_checks as checks
from gofer.ui import rem_proving_test as proving_tests
from gofer.ui import worktree_setup
from gofer.utils.atomic_output import open_folder_below
from gofer.utils.git_pointer import NestedGitPointerUnreadable

# The emulator lane runs only on Linux (lane_problem), but rem_home imports this module
# on every computer, so Windows must be able to import it without fcntl.
if sys.platform != "win32":
    import fcntl

log = logging.getLogger(__name__)

AVD = "Raticode_Pixel_8_API_36"
# The box has its own network namespace, so the emulator's console and adb ports are its
# own too: the same port in every lane never collides with another emulator.
PORT = 5554
TIMEOUT_SECONDS = 2400
OUTPUT_CHARS = 4000
MAX_SCREENSHOTS = 20
SCREENSHOT_BYTES = 10 * 1024 * 1024
# A run Raticode didn't make reads as the proving test's does.
NOT_RUN = proving_tests.NOT_RUN
not_run = proving_tests.not_run
# Inside a run's evidence folder: where its device test's screenshots are kept.
SHOTS_FOLDER = "device-test"
LANE_PREFIX = "lane-"
# A lane folder older than this whose lock is free was left by a crash.
STALE_SECONDS = 600
# Under the data folder: where the lane's fresh worktrees go, each in a ``check-<id>``
# folder below ``run-scratch``. Not the data folder's own ``run-scratch``, whose project
# checks and proving tests remove every ``check-*`` folder without the lane lock, and
# would take a build's worktree away mid-build. Only a run holding the lane lock makes or
# removes one here.
WORKTREE_FOLDER = ("rem-work", "device-tests")

DEVICE_LINE = re.compile(r"^[\s>*_-]*device test[*_\s]*:[*_\s]*(.+)$", re.IGNORECASE | re.M)
# A fully qualified test class, optionally with one method: pkg.Class or pkg.Class#method.
TEST_NAME = re.compile(
    r"^(?:[A-Za-z_][A-Za-z0-9_]*\.)+([A-Za-z_][A-Za-z0-9_]*)(?:#([A-Za-z_]\w*))?$"
)
# Folders never searched for Gradle projects.
SKIPPED_FOLDERS = frozenset({".git", "node_modules", "build", ".gradle", ".venv", "dist"})
GRADLE_DEPTH = 4

# Exit codes of LANE_SCRIPT, and what each says.
OUTCOMES = {
    0: "passed",
    10: "failed",
    11: "not_found",
    20: "build_failed",
    30: "no_emulator",
    31: "cannot_install",
}

# For develop and maintain workers, where the lane can run (``guidance``).
WORKER_GUIDANCE = (
    " If the change needs an Android emulator test (an androidTest class) and your shell "
    "can't start an emulator (no /dev/kvm, no adb), don't loosen the sandbox or ask for "
    "full access: Raticode runs it for you. Call rem_device_test.run_device_test with the "
    "test's fully qualified class (`package.ClassName` or `package.ClassName#method`) to "
    "build your folder as it is and run it on a private headless emulator; it returns "
    "pass or fail, the output and the screenshots the test saved in /data/local/tmp "
    "(Screenshots.take with screenshots=true). Open those screenshots and link them like "
    "your own. Also write `Device test: <package.ClassName>` in your result: Raticode then "
    "runs it once more on your commit and shows the reviewer the result and screenshots."
)
# For a reviewer shown ``raticode_device_test``.
REVIEW_GUIDANCE = (
    "raticode_device_test is Raticode's own run of the device test the worker named, on a "
    "private headless Android emulator built from a fresh worktree of the work's commit; "
    "the worker can't write or change it. When its ran is true, trust passed over the "
    "worker's claims: passed false means the test doesn't pass on the committed work, so "
    "fail the criterion it backs. Its screenshots are files you can open: open them to "
    "judge the phone UI. When its status is 'not run by Raticode', not_run_reason says "
    "why; judge from the worker's receipts. If you need another run, call "
    "rem_device_test.run_device_test.\n"
)


def guidance(platform: str | None = None) -> str:
    """The worker's device-test rule, only where the emulator lane can run."""
    return WORKER_GUIDANCE if lane_problem(platform) is None else ""


# Runs inside the box. Settings come from LANE_* variables, never from the command line.
LANE_SCRIPT = r"""
set -u
out="$LANE_OUT"
adb="$ANDROID_HOME/platform-tools/adb"
say() { echo "[device test] $*"; }
stop() {
  "$adb" -s "$ANDROID_SERIAL" emu kill >/dev/null 2>&1
  n=0
  while [ -n "${emu_pid:-}" ] && kill -0 "$emu_pid" 2>/dev/null && [ $n -lt 20 ]; do
    sleep 1; n=$((n + 1))
  done
  "$adb" kill-server >/dev/null 2>&1
}
say "starting the $LANE_AVD emulator (headless, read-only, private network)"
"$ANDROID_HOME/emulator/emulator" -avd "$LANE_AVD" -read-only -no-window -no-audio \
  -no-boot-anim -no-snapshot -no-metrics -port "$LANE_PORT" \
  > "$out/emulator.log" 2>&1 < /dev/null &
emu_pid=$!
# Error dialogs off as early in the boot as the settings service answers: a busy computer
# can make System UI late to respond, and its dialog would cover every screenshot.
(
  n=0
  until "$adb" -s "$ANDROID_SERIAL" shell settings put global hide_error_dialogs 1 \
      >/dev/null 2>&1 || [ $n -ge "$LANE_BOOT_SECONDS" ]; do
    sleep 2; n=$((n + 2))
  done
) &
say "building $LANE_MODULE:assembleDebug and assembleDebugAndroidTest offline"
cd "$LANE_PROJECT" || exit 20
# No file system watching: a one-off build gains nothing from it, and Gradle's mount list
# reader fails with a bare NullPointerException on the box's many masked mounts.
if ! ./gradlew --offline --no-daemon --no-watch-fs --console=plain -Dorg.gradle.daemon=false \
    -Pkotlin.compiler.execution.strategy=in-process \
    "$LANE_MODULE:assembleDebug" "$LANE_MODULE:assembleDebugAndroidTest" \
    > "$out/build.log" 2>&1; then
  tail -n 60 "$out/build.log"
  say "the build failed"
  stop
  exit 20
fi
say "build finished; waiting for the emulator to boot"
booted=0
n=0
while [ $n -lt "$LANE_BOOT_SECONDS" ]; do
  if ! kill -0 "$emu_pid" 2>/dev/null; then break; fi
  state=$("$adb" -s "$ANDROID_SERIAL" shell getprop sys.boot_completed 2>/dev/null)
  if [ "$(printf '%s' "$state" | tr -d '\r')" = 1 ]; then
    booted=1; break
  fi
  sleep 2; n=$((n + 2))
done
if [ $booted != 1 ]; then
  tail -n 40 "$out/emulator.log"
  say "the emulator didn't boot"
  stop
  exit 30
fi
say "emulator booted"
"$adb" -s "$ANDROID_SERIAL" shell settings put global hide_error_dialogs 1 >/dev/null 2>&1
# A "not responding" dialog that showed before that is closed ("Wait") before the test.
n=0
while [ $n -lt 10 ]; do
  focus=$("$adb" -s "$ANDROID_SERIAL" shell dumpsys window 2>/dev/null | grep -m 1 mCurrentFocus)
  case "$focus" in
    *"Not Responding"*|*"Application Error"*|*"isn't responding"*)
      say "closing a dialog: $focus"
      "$adb" -s "$ANDROID_SERIAL" shell input keyevent KEYCODE_BACK >/dev/null 2>&1
      sleep 2; n=$((n + 1));;
    *) break;;
  esac
done
"$adb" -s "$ANDROID_SERIAL" shell 'rm -f /data/local/tmp/*.png' >/dev/null 2>&1
before=$("$adb" -s "$ANDROID_SERIAL" shell pm list instrumentation 2>/dev/null | tr -d '\r' | sort)
for kind in "$LANE_APKS" "$LANE_TEST_APKS"; do
  # A glob, not ls: the folder's path may hold spaces.
  set -- "$kind"/*.apk
  if [ ! -f "$1" ]; then say "no APK in $kind"; stop; exit 31; fi
  if [ $# -eq 1 ]; then install=install; else install=install-multiple; fi
  if ! "$adb" -s "$ANDROID_SERIAL" $install -r -t "$@"; then
    say "adb couldn't install $*"; stop; exit 31
  fi
done
after=$("$adb" -s "$ANDROID_SERIAL" shell pm list instrumentation 2>/dev/null | tr -d '\r' | sort)
runner=$(printf '%s\n' "$after" | grep -vxF -e "$before" \
  | sed -n 's/^instrumentation:\([^ ]*\) .*/\1/p' | head -n 1)
if [ -z "$runner" ]; then
  say "the test APK has no instrumentation the emulator lists"
  stop
  exit 31
fi
say "running $LANE_CLASS with $runner"
"$adb" -s "$ANDROID_SERIAL" shell am instrument -w -e class "$LANE_CLASS" \
  -e screenshots true "$runner" > "$out/instrument.log" 2>&1
tr -d '\r' < "$out/instrument.log" | grep -v '^$' | tail -n 80
mkdir -p "$out/shots"
shots=$("$adb" -s "$ANDROID_SERIAL" shell 'ls /data/local/tmp/*.png' 2>/dev/null | tr -d '\r')
for shot in $shots; do
  "$adb" -s "$ANDROID_SERIAL" pull "$shot" "$out/shots/" >/dev/null 2>&1
done
stop
log=$(tr -d '\r' < "$out/instrument.log")
if printf '%s\n' "$log" | grep -q '^OK (0 tests)'; then exit 11; fi
if printf '%s\n' "$log" | grep -q '^OK ('; then exit 0; fi
exit 10
"""


def named_test(answer: str) -> str | None:
    """The device test the worker's result names on its last ``Device test:`` line.

    A name in backticks wins; otherwise the first word, without trailing punctuation.
    """
    found = DEVICE_LINE.findall(answer or "")
    if not found:
        return None
    rest = found[-1].strip()
    quoted = re.search(r"`([^`]+)`", rest)
    words = (quoted.group(1) if quoted else rest).split()
    if not words:
        return None
    return words[0].strip("\"'").rstrip(".,;:)") or None


def target(name: str) -> dict[str, str] | str:
    """``{class, method, test}`` for a fully qualified test class (``pkg.Class`` or
    ``pkg.Class#method``), or why Raticode can't run ``name``."""
    found = TEST_NAME.match(name or "")
    if not found:
        return (
            f"{name} isn't a fully qualified Android test class (package.ClassName or "
            "package.ClassName#method), so Raticode can't run it on an emulator"
        )
    cls, _, method = name.partition("#")
    return {"class": cls, "method": method, "test": name}


def find_test(checkout: Path, plan: dict[str, str]) -> dict[str, str] | str:
    """The Gradle project and module whose ``src/androidTest`` holds the class, or why
    none does: ``{root, module, module_dir, source}``, with paths absolute."""
    checkout = checkout.resolve()
    relative = plan["class"].replace(".", "/")
    roots: list[Path] = []

    def walk(folder: Path, depth: int) -> None:
        if (folder / "gradlew").is_file():
            roots.append(folder)
        if depth >= GRADLE_DEPTH:
            return
        with contextlib.suppress(OSError):
            for entry in sorted(folder.iterdir()):
                if entry.name in SKIPPED_FOLDERS or entry.is_symlink() or not entry.is_dir():
                    continue
                walk(entry, depth + 1)

    walk(checkout, 0)
    for root in roots:
        modules = [root] + sorted(p for p in root.iterdir() if p.is_dir() and not p.is_symlink())
        for module in modules:
            for language in ("java", "kotlin"):
                for suffix in (".kt", ".java"):
                    source = module / "src" / "androidTest" / language / (relative + suffix)
                    if source.is_file() and not source.is_symlink():
                        name = "" if module == root else ":" + module.name
                        return {
                            "root": str(root),
                            "module": name,
                            "module_dir": str(module),
                            "source": str(source.relative_to(checkout)),
                        }
    return (
        f"no Gradle project in {checkout} has {plan['class']} under src/androidTest"
        if roots
        else f"{checkout} has no Gradle project (no gradlew) to build {plan['class']} with"
    )


def _sdk() -> Path:
    for name in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        value = os.environ.get(name)
        if value and Path(value).is_dir():
            return Path(value)
    return Path.home() / "Android" / "Sdk"


def _avd_home() -> Path:
    value = os.environ.get("ANDROID_AVD_HOME")
    return Path(value) if value else Path.home() / ".android" / "avd"


def _gradle_home() -> Path:
    value = os.environ.get("GRADLE_USER_HOME")
    return Path(value) if value else Path.home() / ".gradle"


def lane_root() -> Path:
    """The lane's folder: on disk under ``/var/tmp``, one per computer user."""
    return Path("/var/tmp") / f"raticode-device-tests-{os.getuid()}"


def worktree_root(data_dir: Path) -> Path:
    """Where the lane's fresh worktrees go (``WORKTREE_FOLDER``); its ``run-scratch``
    folder holds them."""
    return data_dir.joinpath(*WORKTREE_FOLDER)


def lane_root_problem() -> str | None:
    """Why the lane's folder (made when missing) can't hold the lane, or None.

    ``/var/tmp`` is shared by every account, so another one may have made the folder
    first, left a link in its place, or the folder may let others write into it, which
    would let them swap the lock or a lane's overlay folders under a run.
    """
    root = lane_root()
    folder = f"the emulator lane's folder {root}"
    remake = "remove it and Raticode makes the folder again"
    try:
        os.mkdir(root, 0o700)
    except FileExistsError:
        pass
    except OSError as exc:
        return f"{folder} can't be made ({exc})"
    try:
        info = os.lstat(root)
    except OSError as exc:
        return f"{folder} can't be read ({exc})"
    if stat.S_ISLNK(info.st_mode):
        return f"{folder} is a link: {remake}"
    if not stat.S_ISDIR(info.st_mode):
        return f"{folder} isn't a folder: {remake}"
    if info.st_uid != os.getuid():
        return (
            f"{folder} belongs to another account (uid {info.st_uid}): "
            "remove it, or chown it to this account and chmod 700 it"
        )
    mode = stat.S_IMODE(info.st_mode)
    if mode & 0o077:
        return f"other accounts can use {folder} (mode {mode:o}): chmod 700 it, or {remake}"
    return None


def lane_problem(
    platform: str | None = None,
    *,
    kvm: Path = Path("/dev/kvm"),
    sdk: Path | None = None,
    avd_home: Path | None = None,
) -> str | None:
    """Why the emulator lane can't run on this computer, or None."""
    platform = platform or sys.platform
    if not platform.startswith("linux"):
        return "the emulator lane runs only on Linux"
    problem = checks.sandbox_problem(platform)
    if problem:
        return f"its sandbox can't start on this computer: {problem}"
    try:
        if not stat.S_ISCHR(kvm.stat().st_mode):
            return f"{kvm} isn't a device"
    except OSError:
        return f"{kvm} doesn't exist, so the emulator has no hardware acceleration"
    if not os.access(kvm, os.R_OK | os.W_OK):
        return f"this user can't open {kvm}"
    sdk = sdk or _sdk()
    for tool in ("emulator/emulator", "platform-tools/adb"):
        if not (sdk / tool).is_file():
            return f"the Android SDK at {sdk} has no {tool}"
    avd_home = avd_home or _avd_home()
    if not (avd_home / f"{AVD}.ini").is_file() or not (avd_home / f"{AVD}.avd").is_dir():
        return f"the {AVD} emulator (AVD) isn't in {avd_home}"
    if not os.environ.get("JAVA_HOME") and shutil.which("java") is None:
        return "no Java to run Gradle with (JAVA_HOME isn't set and java isn't on PATH)"
    return None


def box_command(
    command: list[str],
    *,
    project: Path,
    lane: Path,
    data_dir: Path,
    gradle_home: Path,
    avd_dir: Path,
    kvm: Path = Path("/dev/kvm"),
) -> list[str]:
    """``command`` in the project check's box plus ``kvm`` (``/dev/kvm``, the device
    ``lane_problem`` checked before the lane starts): no network (its own
    namespace), writes only to ``project`` and ``lane``; ``~/.gradle`` and the AVD's
    folder are overlays whose writes go to ``lane``. The git folders in ``project`` are
    read-only (``git_read_only``).

    Raises NestedGitPointerUnreadable like ``git_read_only``.
    """
    from gofer.rattish import mcp_tool

    overlays = []
    for name, folder in (("gradle", gradle_home), ("avd", avd_dir)):
        if folder.is_dir():
            overlays.append((folder, lane / f"{name}-upper", lane / f"{name}-work"))
    return mcp_tool.bwrap_command(
        command,
        settings=mcp_tool.SandboxSettings(network=[], working_dir=project),
        data_dir=data_dir,
        scratch=lane / "scratch",
        proxy_dir=None,
        read_only=git_read_only(project),
        devices=[kvm],
        overlays=overlays,
    )


def git_read_only(project: Path) -> list[Path]:
    """What a build in ``project`` must not change: its own ``.git`` as a whole, and each
    nested repository's git folders as the worker's own sandbox keeps them
    (``claude_sandbox.nested_git_limits``), whole folders here, since a build never
    commits. A worker's run builds its own folder in place, and the build's scripts are
    the worker's: writing ``.git/hooks`` or ``core.fsmonitor`` there would run a program
    outside every sandbox the next time the user or Raticode ran git.

    Raises NestedGitPointerUnreadable (``NestedRepositoryScanTooLarge`` included) for a
    nested repository Raticode can't follow, so the lane refuses rather than build with
    it writable.
    """
    from gofer.ui import claude_sandbox

    if (project / ".git").is_symlink():
        # A read-only mount would land on the link's target, and the box could still
        # replace the link itself.
        raise NestedGitPointerUnreadable(f"{project / '.git'} is a link")
    limits = claude_sandbox.nested_git_limits(project)
    found = [project / ".git", *limits.writable, *limits.read_only]
    return [path for path in dict.fromkeys(found) if os.path.lexists(path)]


def _environment(lane: Path, settings: dict[str, str]) -> dict[str, str]:
    scratch = lane / "scratch"
    env = checks._environment(scratch)
    folders = {
        "HOME": scratch / "home",
        "ANDROID_USER_HOME": scratch / "android",
        "ANDROID_EMULATOR_HOME": scratch / "android",
        "ANDROID_TMP": scratch / "emulator-tmp",
        "LANE_OUT": scratch / "out",
    }
    for path in folders.values():
        path.mkdir(parents=True, exist_ok=True)
    env.update({name: str(path) for name, path in folders.items()})
    sdk = str(_sdk())
    env.update(
        {
            "ANDROID_HOME": sdk,
            "ANDROID_SDK_ROOT": sdk,
            "ANDROID_AVD_HOME": str(_avd_home()),
            "GRADLE_USER_HOME": str(_gradle_home()),
            "ANDROID_SERIAL": f"emulator-{PORT}",
            "LANE_AVD": AVD,
            "LANE_PORT": str(PORT),
            "LANE_BOOT_SECONDS": "300",
            **settings,
        }
    )
    return env


@contextlib.contextmanager
def _lane_lock(cancel: threading.Event | None, deadline: float) -> Iterator[str | None]:
    """Hold the computer-wide lane lock; yields None while held, else why it wasn't
    taken: the lane's folder can't be trusted (``lane_root_problem``, checked before the
    lock file is opened) or another run held the lock until the time ran out."""
    problem = lane_root_problem()
    if problem:
        yield problem
        return
    handle = os.open(lane_root() / "lane.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if (cancel is not None and cancel.is_set()) or time.monotonic() > deadline:
                    yield "another device test held the emulator lane until the time ran out"
                    return
                time.sleep(2)
        try:
            yield None
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
    finally:
        os.close(handle)


OVERLAYS = ("gradle", "avd")


def remove_lane(lane: Path) -> bool:
    """Remove a lane's folder; whether it is gone. Overlayfs leaves its ``work/work``
    folder with no permissions, which ``rmtree`` alone can't empty or remove."""
    for name in OVERLAYS:
        inner = lane / f"{name}-work" / "work"
        with contextlib.suppress(OSError):
            if inner.is_dir() and not inner.is_symlink():
                inner.chmod(0o700)
    shutil.rmtree(lane, ignore_errors=True)
    return not lane.exists()


def sweep() -> int:
    """Remove lane folders earlier runs left (a crash, a backend restart); how many.
    The caller holds the lane lock, so no lane is running."""
    root = lane_root()
    removed = 0
    with contextlib.suppress(OSError):
        for entry in root.iterdir():
            if not entry.name.startswith(LANE_PREFIX) or entry.is_symlink():
                continue
            with contextlib.suppress(OSError):
                if time.time() - entry.stat().st_mtime < STALE_SECONDS:
                    continue
            removed += remove_lane(entry)
    return removed


_DIRECTORY = (
    os.O_RDONLY
    | getattr(os, "O_DIRECTORY", 0)
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_CLOEXEC", 0)
)
_NEW_FILE = (
    os.O_WRONLY
    | os.O_CREAT
    | os.O_EXCL
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_CLOEXEC", 0)
)


def _open_below(trusted: Path, folder: Path) -> int | None:
    """``folder`` opened from ``trusted`` one name at a time, none of them a link; None
    when one is a link, isn't a folder or is missing. ``trusted`` itself is Raticode's."""
    try:
        names = folder.relative_to(trusted).parts
    except ValueError:
        return None
    try:
        start = os.open(trusted, _DIRECTORY & ~getattr(os, "O_NOFOLLOW", 0))
        return open_folder_below(start, names)
    except OSError:
        return None


def _open_evidence(evidence: Path) -> int | None:
    """``evidence`` (made when missing) opened through its parent and that one's parent,
    none of the three a link: the worker can write its scratch folder, so any of them may
    be a link it planted (``rem_ui_review._open_evidence`` for the first two)."""
    from gofer.ui.rem_ui_review import _open_evidence as open_scratch_evidence

    try:
        parent = open_scratch_evidence(evidence.parent)
    except OSError:
        return None
    if parent is None or parent < 0:
        return None
    try:
        with contextlib.suppress(FileExistsError):
            os.mkdir(evidence.name, 0o700, dir_fd=parent)
        return os.open(evidence.name, _DIRECTORY, dir_fd=parent)
    except OSError:
        return None
    finally:
        os.close(parent)


def _keep_screenshots(
    found: Path, evidence: Path | None, *, trusted: Path | None = None
) -> list[str]:
    """Copy the pulled PNGs (plain files, at most ``MAX_SCREENSHOTS``) into ``evidence``.

    The box writes ``found`` and the worker writes ``evidence``, so either side may hold
    links. ``found`` is opened from ``trusted`` (default its parent) without following a
    link on the way, each picture is read from one descriptor that refused a link or a
    FIFO, and each copy is made inside the open evidence folder with O_EXCL and
    O_NOFOLLOW, so no link on either side decides what is read or where bytes land.
    """
    from gofer.utils.regular_files import open_regular

    if evidence is None or not (hasattr(os, "O_DIRECTORY") and hasattr(os, "O_NOFOLLOW")):
        return []
    source = _open_below(trusted or found.parent, found)
    if source is None:
        return []
    kept: list[str] = []
    destination: int | None = None
    try:
        names = sorted(os.listdir(source))
        for name in names:
            if len(kept) >= MAX_SCREENSHOTS:
                break
            if not name.lower().endswith(".png"):
                continue
            fd = open_regular(name, limit=SCREENSHOT_BYTES, dir_fd=source)
            if fd is None:
                continue
            try:
                with os.fdopen(fd, "rb") as handle:
                    data = handle.read(SCREENSHOT_BYTES + 1)
            except OSError:
                continue
            if not 0 < len(data) <= SCREENSHOT_BYTES:
                continue
            if destination is None:
                destination = _open_evidence(evidence)
                if destination is None:
                    return []
            with contextlib.suppress(FileNotFoundError, IsADirectoryError, PermissionError):
                os.unlink(name, dir_fd=destination)
            try:
                out = os.open(name, _NEW_FILE, 0o600, dir_fd=destination)
            except OSError:
                continue
            try:
                with os.fdopen(out, "wb") as handle:
                    handle.write(data)
            except OSError:
                continue
            kept.append(str(evidence / name))
    except OSError:
        return kept
    finally:
        os.close(source)
        if destination is not None:
            os.close(destination)
    return kept


def _lane(
    plan: dict[str, str],
    checkout: Path,
    *,
    data_dir: Path,
    evidence: Path | None,
    cancel: threading.Event | None,
    timeout: int,
    work: checks.Work | None = None,
    source: str | Path | None = None,
) -> dict[str, Any]:
    """Build and run the test in one lane; the run's record.

    Without ``work`` the lane builds ``checkout`` as it is. With it, the lane builds a
    fresh worktree of the work's commit (its setup made from ``source``, default
    ``checkout``), made and removed while the run holds the lane lock."""
    # A missing class in a checkout built as it is is told before waiting for the emulator.
    found = find_test(checkout, plan) if work is None else None
    if isinstance(found, str):
        return {"skipped": found, "outcome": "not_found"}
    deadline = time.monotonic() + timeout
    with _lane_lock(cancel, deadline) as refused, contextlib.ExitStack() as cleanup:
        if refused:
            return {"skipped": refused}
        sweep()
        # A worktree left here (a crash, a backend restart) isn't in use: this run holds
        # the lane lock that every run making one holds until it removes it.
        worktrees = worktree_root(data_dir)
        checks._sweep(worktrees)
        if work is not None:
            box = checks._new_box(worktrees)
            cleanup.callback(checks._remove_box, box)
            try:
                checkout, _, _ = checks._make_fresh(
                    checks.folder_commit(work, work.commit),
                    box,
                    data_dir=data_dir,
                    source=Path(source) if source else checkout,
                    cancel=cancel,
                )
            except (checks.NoFreshWorktree, OSError) as exc:
                return {"skipped": f"no fresh worktree of commit {work.commit[:12]}: {exc}"}
            found = find_test(checkout, plan)
        if not isinstance(found, dict):
            return {"skipped": found or "no checkout to build", "outcome": "not_found"}
        lane = lane_root() / f"{LANE_PREFIX}{uuid4().hex}"
        lease = None
        try:
            lane.mkdir(mode=0o700)
            module = found["module"]
            module_dir = Path(found["module_dir"])
            env = _environment(
                lane,
                {
                    "LANE_PROJECT": found["root"],
                    "LANE_MODULE": module,
                    "LANE_CLASS": plan["test"],
                    "LANE_APKS": str(module_dir / "build/outputs/apk/debug"),
                    "LANE_TEST_APKS": str(module_dir / "build/outputs/apk/androidTest/debug"),
                },
            )
            argv = box_command(
                ["/bin/sh", "-c", LANE_SCRIPT, "device-test"],
                project=Path(found["root"]),
                lane=lane,
                data_dir=data_dir,
                gradle_home=_gradle_home(),
                avd_dir=_avd_home() / f"{AVD}.avd",
            )
            for name in OVERLAYS:
                for layer in ("upper", "work"):
                    # The lane is new, so a folder already there was put there by
                    # something else: refuse it rather than mount it.
                    (lane / f"{name}-{layer}").mkdir(mode=0o700, exist_ok=False)
            argv = command_slots.scoped_command(argv, {**env, **command_slots.slice_environment()})
            with contextlib.suppress(OSError, ValueError):
                lease = command_slots.acquire(
                    command_slots.slots_root(data_dir),
                    "test",
                    command=f"device test {plan['test']}"[:200],
                    label="Raticode's emulator lane",
                    notify=lambda message: log.info("%s", message),
                )
            step = worktree_setup._run_command(argv, Path(found["root"]), env, deadline, cancel)
            shots = _keep_screenshots(lane / "scratch" / "out" / "shots", evidence, trusted=lane)
        except NestedGitPointerUnreadable as exc:
            return {"skipped": f"the project's git folders can't all be kept read-only: {exc}"}
        except OSError as exc:
            return {"skipped": f"the lane's folder couldn't be made: {exc}"}
        finally:
            if lease is not None:
                lease.release()
            if not remove_lane(lane):
                log.warning("Couldn't fully remove the emulator lane's folder %s", lane)
    code = step.get("exitCode")
    if isinstance(code, int) and not isinstance(code, bool) and code >= 0:
        outcome = OUTCOMES.get(code, "cannot_run" if code in checks.BROKEN_COMMAND else "failed")
    else:
        outcome = "stopped"
    return {
        "project": found["root"],
        "module": found["module"] or ":",
        "source": found["source"],
        "exit_code": code,
        "outcome": outcome,
        "passed": outcome == "passed",
        "seconds": step.get("seconds"),
        "detail": str(step.get("detail") or ""),
        "output": str(step.get("output") or "")[-OUTPUT_CHARS:],
        "screenshots": shots,
    }


def run(
    test: str,
    folder: str | Path,
    *,
    data_dir: Path,
    evidence: Path | None,
    work: checks.Work | None = None,
    source: str | Path | None = None,
    in_place: bool = False,
    cancel: threading.Event | None = None,
    timeout: int = TIMEOUT_SECONDS,
    platform: str | None = None,
) -> dict[str, Any]:
    """Run the device test ``test`` through the emulator lane.

    With ``in_place`` the lane builds ``folder`` as it is, uncommitted changes included
    (a worker's own request); otherwise a fresh worktree of the work's commit (``work``,
    else the folder's own repository and commit), removed afterwards. Screenshots are
    copied into ``evidence``. The result has ``ran``, ``passed``, ``outcome`` and the
    output's tail, or ``not_run_reason``.
    """
    plan = target(test)
    if isinstance(plan, str):
        return not_run(test, plan)
    problem = lane_problem(platform) or lane_root_problem()
    if problem:
        return not_run(test, problem)
    folder = Path(folder).resolve()
    ran_at = datetime.now(UTC).isoformat(timespec="seconds")
    if in_place:
        work = None
        found: dict[str, Any] = {
            "folder": str(folder),
            "commit": checks.head(folder),
            "in_place": True,
        }
    else:
        if work is None:
            try:
                work = checks.recorded_work(folder)
            except (checks.NoFreshWorktree, OSError) as exc:
                return not_run(test, f"the work's commit can't be read ({exc})")
        found = {"folder": str(folder), "commit": work.commit, "in_place": False}
    result = _lane(
        plan,
        folder,
        data_dir=data_dir,
        evidence=evidence,
        cancel=cancel,
        timeout=timeout,
        work=work,
        source=source,
    )
    if result.get("skipped"):
        return not_run(test, str(result["skipped"]), **found)
    return {
        "test": test,
        "ran": True,
        "ran_at": ran_at,
        **found,
        **result,
        "status": result["outcome"],
    }


def _how(result: dict[str, Any]) -> str:
    code = result.get("exit_code")
    return {
        "passed": "passed",
        "failed": "failed",
        "not_found": "ran no tests (is the class or method name right?)",
        "build_failed": "didn't build (Gradle failed offline)",
        "no_emulator": "couldn't run: the emulator didn't boot",
        "cannot_install": "couldn't run: adb couldn't install the app or test APK",
        "cannot_run": f"couldn't run (exit code {code})",
    }.get(str(result.get("outcome")), f"was stopped ({result.get('detail') or 'time limit'})")


def summary(result: dict[str, Any]) -> str:
    """One line for the turn, the reviewer and the run's record."""
    test = result.get("test") or ""
    if not result.get("ran"):
        return f"Device test `{test}` was {NOT_RUN}: {result.get('not_run_reason')}."
    where = (
        "the task's folder as it is"
        if result.get("in_place")
        else f"a fresh worktree of commit {str(result.get('commit'))[:12]}"
    )
    shots = result.get("screenshots") or []
    return (
        f"Raticode ran device test `{test}` on a private headless {AVD} emulator, built from "
        f"{where}: it {_how(result)}"
        + (f", with {len(shots)} screenshot{'s' if len(shots) != 1 else ''}." if shots else ".")
    )


def receipt(result: dict[str, Any]) -> dict[str, Any]:
    """Raticode's own run of the device test as the turn and the reviewer see it."""
    shown: dict[str, Any] = {
        "produced_by": "Raticode, not the worker",
        "test": result.get("test") or "",
        "ran": bool(result.get("ran")),
        "status": result.get("status") or NOT_RUN,
        "summary": summary(result),
    }
    if not result.get("ran"):
        shown["not_run_reason"] = result.get("not_run_reason") or ""
        return shown
    return {
        **shown,
        "passed": bool(result.get("passed")),
        "commit": result.get("commit") or "",
        "built_in_place": bool(result.get("in_place")),
        "exit_code": result.get("exit_code"),
        "seconds": result.get("seconds"),
        "screenshots": list(result.get("screenshots") or []),
        "output_tail": str(result.get("output") or ""),
        "ran_at": result.get("ran_at") or "",
    }


def reusable(previous: dict[str, Any], test: str, commit: str) -> bool:
    """Whether a stored run stands for the same test on the same committed work, with its
    screenshots still there."""
    return bool(
        previous.get("ran")
        and not previous.get("in_place")
        and previous.get("test") == test
        and previous.get("commit") == commit
        and all(Path(p).is_file() for p in previous.get("screenshots") or [])
    )


def screenshots(result: dict[str, Any] | None) -> list[str]:
    """The screenshots a stored run kept that are still there."""
    return [p for p in (result or {}).get("screenshots") or [] if Path(str(p)).is_file()]


def evidence_shots(evidence: Path) -> Path:
    """Where a run's device-test screenshots go in its evidence folder."""
    return evidence / SHOTS_FOLDER
