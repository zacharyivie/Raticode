"""The emulator lane: Raticode runs a named Android device test in its own box."""

from __future__ import annotations

import os
import pwd
import stat
import threading
from pathlib import Path
from typing import Any

import pytest

from gofer.core import command_slots
from gofer.rattish import mcp_tool
from gofer.ui import rem_device_test as lane
from gofer.ui import rem_home_device
from gofer.ui import rem_run_prompts as run_prompts

CLASS = "dev.raticode.mobile.RemConversationThreadUiTest"


def _android_project(top: Path, cls: str = CLASS) -> Path:
    """A repository with a Gradle project at mobile/android whose app module has
    ``cls`` under src/androidTest."""
    root = top / "mobile" / "android"
    source = root / "app" / "src" / "androidTest" / "java" / (cls.replace(".", "/") + ".kt")
    source.parent.mkdir(parents=True)
    source.write_text("class X\n", encoding="utf-8")
    (root / "gradlew").write_text("#!/bin/sh\n", encoding="utf-8")
    return root


def test_named_test_reads_the_last_device_test_line() -> None:
    answer = (
        "Done.\nDevice test: dev.example.OldTest\n"
        "Proving test: tests/unit/test_x.py::test_y\n"
        f"**Device test:** `{CLASS}#timesReadAsInRemsChat`.\n"
    )
    assert lane.named_test(answer) == f"{CLASS}#timesReadAsInRemsChat"
    assert lane.named_test(f"Device test: {CLASS}.") == CLASS
    assert lane.named_test("Proving test: x.py::y") is None


@pytest.mark.parametrize(
    "name",
    [
        "RemConversationThreadUiTest",  # not fully qualified
        "dev.raticode.mobile.X; rm -rf ~",
        "dev.raticode.mobile.X#a#b",
        "../dev/raticode/X",
        "-e class dev.X",
        "dev.raticode.mobile.X$Inner",
    ],
)
def test_target_refuses_what_isnt_a_test_class(name: str) -> None:
    assert isinstance(lane.target(name), str)


def test_target_splits_class_and_method() -> None:
    assert lane.target(f"{CLASS}#opensAtEnd") == {
        "class": CLASS,
        "method": "opensAtEnd",
        "test": f"{CLASS}#opensAtEnd",
    }


def test_find_test_finds_the_gradle_project_and_module(tmp_path: Path) -> None:
    root = _android_project(tmp_path)
    (tmp_path / "node_modules" / "x" / "gradlew").parent.mkdir(parents=True)
    found = lane.find_test(tmp_path, lane.target(CLASS))  # type: ignore[arg-type]
    assert found == {
        "root": str(root),
        "module": ":app",
        "module_dir": str(root / "app"),
        "source": "mobile/android/app/src/androidTest/java/dev/raticode/mobile/"
        "RemConversationThreadUiTest.kt",
    }
    missing = lane.find_test(tmp_path, lane.target("dev.raticode.mobile.Nope"))  # type: ignore[arg-type]
    assert isinstance(missing, str) and "src/androidTest" in missing
    assert "no Gradle project" in str(
        lane.find_test(tmp_path / "mobile" / "android" / "app", lane.target(CLASS))
    )  # type: ignore[arg-type]


def test_box_binds_only_kvm_into_a_private_dev_and_network(tmp_path: Path) -> None:
    """The lane's box is the check sandbox plus /dev/kvm: a private /dev, its own network
    namespace, writes only to the project and the lane's scratch, and ~/.gradle and the
    AVD as overlays whose writes land in the lane folder."""
    project = tmp_path / "repo" / "mobile" / "android"
    project.mkdir(parents=True)
    gradle = tmp_path / "home" / ".gradle"
    avd = tmp_path / "home" / ".android" / "avd" / f"{lane.AVD}.avd"
    for folder in (gradle, avd):
        folder.mkdir(parents=True)
    work = tmp_path / "lane"
    argv = lane.box_command(
        ["/bin/true"],
        project=project,
        lane=work,
        data_dir=tmp_path / "data",
        gradle_home=gradle,
        avd_dir=avd,
    )
    assert "--unshare-net" in argv
    dev = argv.index("--dev")
    assert argv[dev : dev + 5] == ["--dev", "/dev", "--dev-bind", "/dev/kvm", "/dev/kvm"]
    # Nothing else from the host's /dev, and never the whole file system writable.
    assert [argv[i + 1] for i, a in enumerate(argv) if a == "--dev-bind"] == ["/dev/kvm"]
    assert ["--ro-bind", "/", "/"] == argv[argv.index("--ro-bind") : argv.index("--ro-bind") + 3]
    writable = [argv[i + 1] for i, a in enumerate(argv) if a == "--bind"]
    assert set(writable) == {str(project.resolve()), str((work / "scratch").resolve())}
    for folder, name in ((gradle, "gradle"), (avd, "avd")):
        i = argv.index(str(folder.resolve()))
        assert argv[i - 1] == "--overlay-src"
        assert argv[i + 1 : i + 5] == [
            "--overlay",
            str(work / f"{name}-upper"),
            str(work / f"{name}-work"),
            str(folder.resolve()),
        ]
    assert argv[argv.index("--chdir") + 1] == str(project.resolve())


def test_an_overlay_keeps_hidden_files_inside_it_hidden(tmp_path: Path) -> None:
    folder = tmp_path / "shown"
    data = folder / "data"
    data.mkdir(parents=True)
    argv = mcp_tool.bwrap_command(
        ["/bin/true"],
        settings=mcp_tool.SandboxSettings(network=[], working_dir=None),
        data_dir=data,
        scratch=tmp_path / "scratch",
        proxy_dir=None,
        overlays=[(folder, tmp_path / "up", tmp_path / "work")],
    )
    overlay = argv.index("--overlay")
    assert ["--tmpfs", str(data.resolve())] == argv[overlay + 4 : overlay + 6]


def _fake_lane(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, script: str
) -> list[dict[str, Any]]:
    """Run ``script`` in place of the bubblewrap box, with the lane under tmp_path."""
    calls: list[dict[str, Any]] = []

    def box(command: list[str], **kwargs: Any) -> list[str]:
        calls.append(kwargs)
        return ["/bin/sh", "-c", script]

    monkeypatch.setattr(lane, "lane_problem", lambda platform=None: None)
    monkeypatch.setattr(lane, "box_command", box)
    monkeypatch.setattr(lane, "lane_root", lambda: tmp_path / "lanes")
    monkeypatch.setattr(command_slots, "scoped_command", lambda argv, env: argv)
    monkeypatch.setattr(command_slots, "acquire", lambda *a, **k: None)
    return calls


# The test leaves two PNGs and overlayfs leaves its work/work folder with no permissions.
PASSING = """
mkdir -p "$LANE_OUT/shots" "$LANE_OUT/../../gradle-work/work/work"
printf 'png' > "$LANE_OUT/shots/raticode-thread-times.png"
printf 'png' > "$LANE_OUT/shots/raticode-thread-opens-at-end.png"
ln -s /etc/passwd "$LANE_OUT/shots/link.png"
chmod 000 "$LANE_OUT/../../gradle-work/work"
echo "class=$LANE_CLASS module=$LANE_MODULE avd=$LANE_AVD serial=$ANDROID_SERIAL"
echo "OK (3 tests)"
"""


def test_device_test_starts_with_many_sandbox_arguments(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo = tmp_path / "repo"
    _android_project(repo)
    _fake_lane(monkeypatch, tmp_path, 'test "$#" -eq 1024')
    monkeypatch.setattr(
        command_slots, "scoped_command", lambda argv, env: [*argv, "lane", *(["x" * 140] * 1024)]
    )
    result = lane.run(CLASS, repo, data_dir=tmp_path / "data", evidence=None, in_place=True)
    assert result["passed"], result


def test_run_passes_keeps_screenshots_and_removes_the_lane(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A passing run reports passed with the test's screenshots copied into the evidence
    folder (never a link), and leaves no lane folder behind."""
    repo = tmp_path / "repo"
    _android_project(repo)
    calls = _fake_lane(monkeypatch, tmp_path, PASSING)
    evidence = tmp_path / "evidence" / "device-test"
    result = lane.run(CLASS, repo, data_dir=tmp_path / "data", evidence=evidence, in_place=True)
    assert result["ran"] is True and result["passed"] is True
    assert result["outcome"] == result["status"] == "passed"
    assert f"class={CLASS} module=:app avd={lane.AVD} serial=emulator-5554" in result["output"]
    assert result["screenshots"] == [
        str(evidence / "raticode-thread-opens-at-end.png"),
        str(evidence / "raticode-thread-times.png"),
    ]
    assert not (evidence / "link.png").exists()
    assert calls[0]["project"] == repo.resolve() / "mobile" / "android"
    assert [p.name for p in (tmp_path / "lanes").iterdir()] == ["lane.lock"]
    shown = lane.receipt(result)
    assert shown["produced_by"] == "Raticode, not the worker"
    assert shown["passed"] is True and shown["built_in_place"] is True
    assert "passed, with 2 screenshots" in shown["summary"]


@pytest.mark.parametrize(
    ("code", "outcome"),
    [
        (10, "failed"),
        (11, "not_found"),
        (20, "build_failed"),
        (30, "no_emulator"),
        (31, "cannot_install"),
    ],
)
def test_run_reports_each_way_it_can_fail(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, code: int, outcome: str
) -> None:
    repo = tmp_path / "repo"
    _android_project(repo)
    _fake_lane(monkeypatch, tmp_path, f"exit {code}")
    result = lane.run(CLASS, repo, data_dir=tmp_path / "data", evidence=None, in_place=True)
    assert result["ran"] is True
    assert result["passed"] is False and result["outcome"] == outcome
    assert [p.name for p in (tmp_path / "lanes").iterdir()] == ["lane.lock"]


def test_run_refuses_a_name_or_missing_class_without_starting_anything(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo = tmp_path / "repo"
    _android_project(repo)
    calls = _fake_lane(monkeypatch, tmp_path, "exit 0")
    bad = lane.run("Nope", repo, data_dir=tmp_path, evidence=None, in_place=True)
    assert bad["ran"] is False and bad["status"] == lane.NOT_RUN
    missing = lane.run(
        "dev.raticode.mobile.Missing", repo, data_dir=tmp_path, evidence=None, in_place=True
    )
    assert missing["ran"] is False and "src/androidTest" in missing["not_run_reason"]
    assert calls == []
    assert "was not run by Raticode" in lane.summary(missing)


def test_run_without_the_lane_says_why(tmp_path: Path) -> None:
    result = lane.run(CLASS, tmp_path, data_dir=tmp_path, evidence=None, platform="darwin")
    assert result == {
        **result,
        "ran": False,
        "not_run_reason": "the emulator lane runs only on Linux",
    }


def test_sweep_removes_old_lane_folders_even_with_locked_overlay_work(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(lane, "lane_root", lambda: tmp_path)
    old = tmp_path / "lane-old"
    inner = old / "avd-work" / "work"
    inner.mkdir(parents=True)
    inner.chmod(0)
    os.utime(old, (1, 1))
    new = tmp_path / "lane-new"
    new.mkdir()
    assert lane.sweep() == 1
    assert not old.exists() and new.exists()


def test_reuse_needs_the_same_committed_test_and_its_screenshots(tmp_path: Path) -> None:
    shot = tmp_path / "a.png"
    shot.write_bytes(b"png")
    stored = {"ran": True, "test": CLASS, "commit": "abc", "screenshots": [str(shot)]}
    assert lane.reusable(stored, CLASS, "abc")
    assert not lane.reusable(stored, CLASS, "def")
    assert not lane.reusable({**stored, "in_place": True}, CLASS, "abc")
    shot.unlink()
    assert not lane.reusable(stored, CLASS, "abc")
    assert lane.screenshots(stored) == []


def test_the_tool_is_offered_to_worker_and_review_turns_of_code_work() -> None:
    run = {"recipe": {"type": "develop"}}
    assert rem_home_device.offered(run, "execute")
    assert rem_home_device.offered(run, "verify")
    assert not rem_home_device.offered(run, "summary")
    assert not rem_home_device.offered({"recipe": {"type": "research"}}, "execute")
    assert not rem_home_device.offered(run, "execute", problem="no /dev/kvm")


def test_review_prompt_shows_raticode_device_run_and_rule() -> None:
    run = {"id": "r", "recipe": {"type": "develop", "prompt": "x"}, "epoch": 1}
    device = {
        "test": CLASS,
        "ran": True,
        "passed": True,
        "status": "passed",
        "outcome": "passed",
        "commit": "abc123",
        "screenshots": ["/x/a.png"],
        "output": "OK (3 tests)",
    }
    prompt = run_prompts.review_prompt(
        run,
        decided=None,
        check=None,
        proving=None,
        device=device,
        answer=f"Device test: {CLASS}",
        traces=[],
        artifacts=[],
        before="h",
        auto=False,
        standards="",
    )
    assert lane.REVIEW_GUIDANCE in prompt
    assert '"raticode_device_test"' in prompt and "/x/a.png" in prompt
    plain = run_prompts.review_prompt(
        run,
        decided=None,
        check=None,
        proving=None,
        answer="",
        traces=[],
        artifacts=[],
        before="h",
        auto=False,
        standards="",
    )
    assert "raticode_device_test" not in plain


def test_worker_instructions_add_the_lane_rule_only_when_given() -> None:
    run = {
        "id": "r",
        "recipe": {"type": "develop", "prompt": "x", "acceptance_criteria": []},
        "epoch": 1,
    }
    without = run_prompts.worker_instructions(run, glossary="", auto=False, sleeping_guidance="")
    given = run_prompts.worker_instructions(
        run, glossary="", auto=False, sleeping_guidance="", device_guidance=lane.WORKER_GUIDANCE
    )
    assert lane.WORKER_GUIDANCE not in without
    assert lane.WORKER_GUIDANCE in given
    assert lane.guidance("darwin") == ""


@pytest.mark.skipif(
    os.environ.get("EMULATOR_LANE_TEST") != "1",
    reason="boots a real emulator; set EMULATOR_LANE_TEST=1 to run it",
)
def test_real_lane_runs_the_thread_ui_test(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The real lane, end to end, on this repository's phone app, with the account's own
    Android SDK, AVD and Gradle caches (the test isolation moves HOME elsewhere)."""
    home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    monkeypatch.setenv("ANDROID_HOME", str(home / "Android" / "Sdk"))
    monkeypatch.setenv("ANDROID_AVD_HOME", str(home / ".android" / "avd"))
    monkeypatch.setenv("GRADLE_USER_HOME", str(home / ".gradle"))
    problem = lane.lane_problem()
    if problem:
        pytest.skip(problem)
    top = Path(__file__).resolve().parents[2]
    # Built in a fresh worktree of the checkout's commit under tmp_path, as Rem's run before
    # a review builds one, so the checkout gets no Gradle output (about 1.4 GB).
    outputs = [top / "mobile/android/app/build", top / "mobile/android/.gradle"]
    before = [p.exists() for p in outputs]
    evidence = tmp_path / "shots"
    data = tmp_path / "data"
    result = lane.run(CLASS, top, data_dir=data, evidence=evidence, in_place=False)
    assert result["passed"], result.get("output") or result.get("not_run_reason")
    assert result["in_place"] is False
    assert len(result["screenshots"]) == 3
    assert all(stat.S_ISREG(Path(p).lstat().st_mode) for p in result["screenshots"])
    left = [p.name for p in lane.lane_root().iterdir() if p.name.startswith(lane.LANE_PREFIX)]
    assert left == []
    # The fresh worktree went with its run, and the checkout has no new build output.
    assert not any((lane.worktree_root(data) / "run-scratch").glob("check-*"))
    assert [p.exists() for p in outputs] == before


class _Store:
    def __init__(self, run: dict[str, Any]) -> None:
        self.run = run

    def read(self) -> Any:
        import contextlib

        return contextlib.nullcontext(None)

    def get(self, db: Any, table: str, key: str) -> dict[str, Any]:
        return self.run


def test_rem_runs_the_named_device_test_on_the_committed_work_before_review(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A result naming ``Device test:`` gets Raticode's own lane run on the recorded work's
    commit, with screenshots kept in the run's evidence folder, saved on the run."""
    from types import SimpleNamespace

    from gofer.ui import rem_home
    from gofer.ui.scratch_cleanup import evidence_folder

    seen: dict[str, Any] = {}

    def fake_run(test: str, folder: Any, **kwargs: Any) -> dict[str, Any]:
        seen.update(test=test, folder=folder, **kwargs)
        return {
            "test": test,
            "ran": True,
            "passed": True,
            "outcome": "passed",
            "status": "passed",
            "commit": "c0ffee",
            "screenshots": [],
        }

    monkeypatch.setattr(lane, "run", fake_run)
    run = {"id": "run-1", "recipe": {"type": "develop", "project_dir": str(tmp_path)}}
    work = SimpleNamespace(folder=str(tmp_path), commit="c0ffee", mismatch=None)
    updates: list[dict[str, Any]] = []
    home = SimpleNamespace(
        store=_Store(run),
        data_dir=tmp_path / "data",
        _recorded_work=lambda r, t: (work, ""),
        _update=lambda identity, **fields: updates.append(fields),
    )
    result = rem_home.RemHome._device_test(
        home,
        run,
        f"Done.\nDevice test: `{CLASS}`",
        [],
        None,  # type: ignore[arg-type]
    )
    assert result is not None and result["passed"]
    assert seen["test"] == CLASS and seen["work"] is work and not seen.get("in_place")
    assert seen["evidence"] == evidence_folder(tmp_path / "data", "run-1") / "device-test"
    assert updates[-1]["device_test"]["summary"].startswith("Raticode ran device test")
    # No line, or work that isn't code, runs nothing.
    assert rem_home.RemHome._device_test(home, run, "Done.", [], None) is None  # type: ignore[arg-type]
    research = {**run, "recipe": {"type": "research"}}
    assert rem_home.RemHome._device_test(home, research, f"Device test: {CLASS}", [], None) is None  # type: ignore[arg-type]


def test_the_tool_passes_the_turns_stop_signal_to_the_lane(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A worker's call builds its folder in place; the turn's stop signal reaches the lane,
    so a stopped turn stops its emulator run."""
    import threading
    from types import SimpleNamespace

    seen: dict[str, Any] = {}

    def fake_run(test: str, folder: Any, **kwargs: Any) -> dict[str, Any]:
        seen.update(test=test, folder=folder, **kwargs)
        return {"test": test, "ran": True, "passed": True, "outcome": "passed", "status": "passed"}

    monkeypatch.setattr(lane, "run", fake_run)
    run = {"id": "run-1", "epoch": 2, "state": "running", "recipe": {"type": "develop"}}
    run["worktree"] = {"root": str(tmp_path)}
    home = SimpleNamespace(store=_Store(run), data_dir=tmp_path / "data")
    recorded = SimpleNamespace(mismatch=None, commit="c" * 40)
    monkeypatch.setattr(rem_home_device, "recorded_work", lambda run, folder: (recorded, ""))
    stop = threading.Event()
    shown = rem_home_device.call_tool(home, run, "execute", {"test": CLASS}, stop)  # type: ignore[arg-type]
    assert shown["passed"] is True and shown["produced_by"] == "Raticode, not the worker"
    assert seen["cancel"] is stop and seen["in_place"] is True and seen["folder"] == tmp_path
    rem_home_device.call_tool(home, run, "verify", {"test": CLASS}, stop)  # type: ignore[arg-type]
    assert seen["in_place"] is False and seen["work"] is recorded
    with pytest.raises(ValueError, match="revoked"):
        rem_home_device.call_tool(  # type: ignore[arg-type]
            home, {**run, "epoch": 1}, "execute", {"test": CLASS}, stop
        )


FAKE_EMULATOR = """#!/bin/sh
echo $$ > "$FAKE_LOG.pid"
exec sleep 30
"""
# Records every call; answers like a booted device on which the test APK adds a runner.
FAKE_ADB = """#!/bin/sh
RUNNER=dev.x.test/androidx.test.runner.AndroidJUnitRunner
echo "$*" >> "$FAKE_LOG"
while [ "$1" = -s ]; do shift 2; done
case "$*" in
  "shell getprop sys.boot_completed") echo 1;;
  "shell pm list instrumentation")
    [ -f "$FAKE_LOG.installed" ] && echo "instrumentation:$RUNNER (target=dev.x)";;
  install*) for f in "$@"; do case "$f" in install|-r|-t) ;; *) [ -f "$f" ] || exit 1;; esac; done
    touch "$FAKE_LOG.installed";;
  "shell am instrument"*) printf 'dev.x.T:.\\r\\n\\r\\nOK (1 test)\\r\\n';;
  "emu kill") kill "$(cat "$FAKE_LOG.pid")" 2>/dev/null; echo OK;;
esac
exit 0
"""
FAKE_GRADLEW = """#!/bin/sh
echo "$*" >> "$FAKE_LOG.gradle"
mkdir -p app/build/outputs/apk/debug app/build/outputs/apk/androidTest/debug
echo apk > app/build/outputs/apk/debug/app-debug.apk
echo apk > app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk
"""


def test_the_lane_script_builds_installs_and_runs_in_a_folder_with_spaces(tmp_path: Path) -> None:
    """The box's own script, with stand-ins for the emulator, adb and Gradle: it builds
    offline, installs both APKs (their folder's path holds a space), runs the class with
    screenshots on and stops the emulator."""
    top = tmp_path / "Application Support ñ"
    project = _android_project(top)
    sdk = tmp_path / "sdk"
    for path, text in (
        (sdk / "emulator" / "emulator", FAKE_EMULATOR),
        (sdk / "platform-tools" / "adb", FAKE_ADB),
        (project / "gradlew", FAKE_GRADLEW),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        path.chmod(0o755)
    out = tmp_path / "out"
    out.mkdir()
    log = tmp_path / "adb.log"
    module = project / "app"
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "ANDROID_HOME": str(sdk),
        "ANDROID_SERIAL": "emulator-5554",
        "FAKE_LOG": str(log),
        "LANE_OUT": str(out),
        "LANE_AVD": lane.AVD,
        "LANE_PORT": "5554",
        "LANE_BOOT_SECONDS": "20",
        "LANE_PROJECT": str(project),
        "LANE_MODULE": ":app",
        "LANE_CLASS": CLASS,
        "LANE_APKS": str(module / "build/outputs/apk/debug"),
        "LANE_TEST_APKS": str(module / "build/outputs/apk/androidTest/debug"),
    }
    import subprocess

    done = subprocess.run(
        ["/bin/sh", "-c", lane.LANE_SCRIPT, "device-test"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    calls = log.read_text(encoding="utf-8")
    assert f"install -r -t {module}/build/outputs/apk/debug/app-debug.apk" in calls
    assert (
        f"shell am instrument -w -e class {CLASS} -e screenshots true "
        "dev.x.test/androidx.test.runner.AndroidJUnitRunner"
    ) in calls
    assert "emu kill" in calls
    # Gradle's file system watching reads the mount table, and in the box (thousands of
    # masked mounts) it failed every build with a bare NullPointerException.
    gradle = Path(f"{log}.gradle").read_text(encoding="utf-8").split()
    assert "--offline" in gradle
    assert "--no-watch-fs" in gradle


def _ready_lane(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """Everything the lane checks for, under tmp_path, with the computer's sandbox taken
    as able to start so no case stops there first. /dev/null stands in for /dev/kvm: a
    character device this user can open."""
    from gofer.ui import rem_project_checks

    monkeypatch.setattr(rem_project_checks, "sandbox_problem", lambda platform=None: None)
    sdk = tmp_path / "sdk"
    for tool in ("emulator/emulator", "platform-tools/adb"):
        (sdk / tool).parent.mkdir(parents=True)
        (sdk / tool).write_text("", encoding="utf-8")
    avd_home = tmp_path / "avd"
    (avd_home / f"{lane.AVD}.avd").mkdir(parents=True)
    (avd_home / f"{lane.AVD}.ini").write_text("", encoding="utf-8")
    monkeypatch.setenv("JAVA_HOME", str(tmp_path / "jdk"))
    return {"kvm": Path("/dev/null"), "sdk": sdk, "avd_home": avd_home}


def test_lane_problem_says_each_thing_missing_and_none_when_all_is_there(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ready = _ready_lane(tmp_path, monkeypatch)
    sdk, avd_home = ready["sdk"], ready["avd_home"]

    def problem(**changed: Path) -> str | None:
        return lane.lane_problem("linux", **{**ready, **changed})  # type: ignore[arg-type]

    assert problem() is None
    gone = tmp_path / "kvm"
    assert (
        problem(kvm=gone) == f"{gone} doesn't exist, so the emulator has no hardware acceleration"
    )
    gone.write_text("", encoding="utf-8")
    assert problem(kvm=gone) == f"{gone} isn't a device"

    for tool in ("emulator/emulator", "platform-tools/adb"):
        (sdk / tool).rename(tmp_path / "moved")
        assert problem() == f"the Android SDK at {sdk} has no {tool}"
        (tmp_path / "moved").rename(sdk / tool)
    assert problem() is None

    (avd_home / f"{lane.AVD}.ini").unlink()
    assert problem() == f"the {lane.AVD} emulator (AVD) isn't in {avd_home}"
    (avd_home / f"{lane.AVD}.ini").write_text("", encoding="utf-8")
    (avd_home / f"{lane.AVD}.avd").rmdir()
    assert problem() == f"the {lane.AVD} emulator (AVD) isn't in {avd_home}"
    (avd_home / f"{lane.AVD}.avd").mkdir()
    assert problem() is None

    no_java = tmp_path / "empty-path"
    no_java.mkdir()
    monkeypatch.delenv("JAVA_HOME")
    monkeypatch.setenv("PATH", str(no_java))
    assert problem() == ("no Java to run Gradle with (JAVA_HOME isn't set and java isn't on PATH)")
    java = no_java / "java"
    java.write_text("#!/bin/sh\n", encoding="utf-8")
    java.chmod(0o755)
    assert problem() is None


def test_lane_problem_names_another_system_and_a_sandbox_that_cant_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from gofer.ui import rem_project_checks

    assert lane.lane_problem("darwin") == "the emulator lane runs only on Linux"
    monkeypatch.setattr(rem_project_checks, "sandbox_problem", lambda platform=None: "no bwrap")
    assert lane.lane_problem("linux") == "its sandbox can't start on this computer: no bwrap"


def _hold_lane(tmp_path: Path) -> int:
    """Take lane.lock as another device test running would; the caller closes it."""
    import fcntl

    root = tmp_path / "lanes"
    root.mkdir(mode=0o700, exist_ok=True)
    handle = os.open(root / "lane.lock", os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return handle


def test_a_held_lane_runs_nothing_until_the_time_runs_out(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo = tmp_path / "repo"
    _android_project(repo)
    calls = _fake_lane(monkeypatch, tmp_path, "exit 0")
    handle = _hold_lane(tmp_path)
    try:
        result = lane.run(
            CLASS, repo, data_dir=tmp_path / "data", evidence=None, in_place=True, timeout=0
        )
    finally:
        os.close(handle)
    assert result["ran"] is False and result["status"] == lane.NOT_RUN
    assert result["not_run_reason"] == (
        "another device test held the emulator lane until the time ran out"
    )
    assert calls == []
    assert [p.name for p in (tmp_path / "lanes").iterdir()] == ["lane.lock"]
    assert lane.receipt(result)["not_run_reason"] == result["not_run_reason"]


def _unsafe_root(how: str, root: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """Leave the lane's folder ``root`` the way ``how`` names; the reason's key words."""
    if how == "link":
        elsewhere = root.parent / "elsewhere"
        elsewhere.mkdir(mode=0o700)
        root.symlink_to(elsewhere)
        return "is a link: remove it"
    root.mkdir()
    if how == "shared":
        root.chmod(0o777)
        return "other accounts can use the emulator lane's folder"
    root.chmod(0o700)
    real = os.lstat

    def other_owner(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        found = real(path, *args, **kwargs)
        if Path(path) != root:
            return found
        fields = list(found)
        fields[stat.ST_UID] = os.getuid() + 1
        return os.stat_result(fields)

    monkeypatch.setattr(lane.os, "lstat", other_owner)
    return f"belongs to another account (uid {os.getuid() + 1}): remove it, or chown"


@pytest.mark.parametrize("how", ["link", "shared", "other_owner"])
def test_a_lane_folder_that_isnt_this_accounts_alone_runs_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, how: str
) -> None:
    """/var/tmp is shared: a lane folder that is a link, that other accounts can write,
    or that another account owns is refused before the lock is taken or a lane is made,
    with a reason naming the folder and how to fix it."""
    repo = tmp_path / "repo"
    _android_project(repo)
    calls = _fake_lane(monkeypatch, tmp_path, "exit 0")
    root = tmp_path / "lanes"
    words = _unsafe_root(how, root, monkeypatch)
    result = lane.run(CLASS, repo, data_dir=tmp_path / "data", evidence=None, in_place=True)
    assert result["ran"] is False and result["status"] == lane.NOT_RUN
    assert str(root) in result["not_run_reason"] and words in result["not_run_reason"]
    assert calls == []
    # The lock refuses on its own too, without opening a lock file in the folder.
    with lane._lane_lock(None, 0) as refused:
        assert refused == result["not_run_reason"]
    assert not (root / "lane.lock").exists()


def test_a_lane_folder_made_by_a_run_is_this_accounts_alone(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = tmp_path / "lanes"
    monkeypatch.setattr(lane, "lane_root", lambda: root)
    assert lane.lane_root_problem() is None
    info = root.lstat()
    assert stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
    assert stat.S_IMODE(info.st_mode) & 0o077 == 0
    root.chmod(0o750)
    assert "(mode 750): chmod 700 it" in str(lane.lane_root_problem())


def test_an_overlay_folder_already_in_a_new_lane_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Each lane's overlay folders are made new; one already there stops the run."""
    repo = tmp_path / "repo"
    _android_project(repo)

    def box(command: list[str], *, lane: Path, **kwargs: Any) -> list[str]:
        (lane / "gradle-upper").mkdir()
        return ["/bin/true"]

    _fake_lane(monkeypatch, tmp_path, "exit 0")
    monkeypatch.setattr(lane, "box_command", box)
    result = lane.run(CLASS, repo, data_dir=tmp_path / "data", evidence=None, in_place=True)
    assert result["ran"] is False
    assert "the lane's folder couldn't be made" in result["not_run_reason"]
    assert "gradle-upper" in result["not_run_reason"]
    assert [p.name for p in (tmp_path / "lanes").iterdir()] == ["lane.lock"]


def test_a_stopped_turn_gives_up_waiting_for_a_held_lane_at_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import threading
    import time

    repo = tmp_path / "repo"
    _android_project(repo)
    calls = _fake_lane(monkeypatch, tmp_path, "exit 0")
    cancel = threading.Event()
    cancel.set()
    handle = _hold_lane(tmp_path)
    started = time.monotonic()
    try:
        result = lane.run(
            CLASS,
            repo,
            data_dir=tmp_path / "data",
            evidence=None,
            in_place=True,
            cancel=cancel,
            timeout=3,
        )
    finally:
        os.close(handle)
    # The lock is retried every 2 seconds; a stopped turn never waits for a retry, so it
    # gives up well before the 3 seconds it was given.
    assert time.monotonic() - started < 1.5
    assert result["ran"] is False and "held the emulator lane" in result["not_run_reason"]
    assert calls == []


def test_screenshots_are_capped_and_only_plain_pngs_of_a_sane_size_are_kept(
    tmp_path: Path,
) -> None:
    found = tmp_path / "shots"
    found.mkdir()
    for n in range(lane.MAX_SCREENSHOTS + 3):
        (found / f"shot-{n:02d}.png").write_bytes(b"png")
    evidence = tmp_path / "evidence"
    kept = lane._keep_screenshots(found, evidence)
    assert len(kept) == lane.MAX_SCREENSHOTS
    assert sorted(p.name for p in evidence.iterdir()) == [
        f"shot-{n:02d}.png" for n in range(lane.MAX_SCREENSHOTS)
    ]

    odd = tmp_path / "odd"
    odd.mkdir()
    (odd / "good.png").write_bytes(b"png")
    (odd / "empty.png").write_bytes(b"")
    with (odd / "huge.png").open("wb") as big:
        big.truncate(lane.SCREENSHOT_BYTES + 1)
    (odd / "x.png").mkdir()
    (odd / "link.png").symlink_to(odd / "good.png")
    (odd / "notes.txt").write_text("png", encoding="utf-8")
    shown = tmp_path / "shown"
    assert lane._keep_screenshots(odd, shown) == [str(shown / "good.png")]
    assert [p.name for p in shown.iterdir()] == ["good.png"]
    # No evidence folder, or nothing pulled, keeps nothing.
    assert lane._keep_screenshots(odd, None) == []
    assert lane._keep_screenshots(tmp_path / "none", shown) == []


def test_a_reviewer_run_without_a_readable_commit_says_why_and_builds_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from gofer.ui import rem_project_checks as checks

    repo = tmp_path / "repo"
    _android_project(repo)
    calls = _fake_lane(monkeypatch, tmp_path, "exit 0")

    def unreadable(folder: Any) -> Any:
        raise checks.NoFreshWorktree(f"{folder} isn't in a git repository")

    monkeypatch.setattr(checks, "recorded_work", unreadable)
    result = lane.run(CLASS, repo, data_dir=tmp_path / "data", evidence=None)
    assert result["ran"] is False and result["status"] == lane.NOT_RUN
    assert result["not_run_reason"] == (
        f"the work's commit can't be read ({repo.resolve()} isn't in a git repository)"
    )
    shown = lane.receipt(result)
    assert shown["not_run_reason"] == result["not_run_reason"]
    assert shown["ran"] is False and "passed" not in shown
    assert calls == []


def test_a_reviewer_run_without_a_fresh_worktree_says_why_and_removes_its_box(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from types import SimpleNamespace

    from gofer.ui import rem_project_checks as checks

    repo = tmp_path / "repo"
    _android_project(repo)
    calls = _fake_lane(monkeypatch, tmp_path, "exit 0")
    commit = "c0ffee" * 7
    removed: list[Path] = []

    def no_fresh(target: Any, box: Path, **kwargs: Any) -> Any:
        raise checks.NoFreshWorktree("the project's worktree setup didn't finish: it failed")

    monkeypatch.setattr(checks, "folder_commit", lambda work, found: found)
    monkeypatch.setattr(checks, "_make_fresh", no_fresh)
    monkeypatch.setattr(checks, "_remove_box", removed.append)
    work = SimpleNamespace(commit=commit)
    result = lane.run(
        CLASS,
        repo,
        data_dir=tmp_path / "data",
        evidence=None,
        work=work,  # type: ignore[arg-type]
    )
    assert result["ran"] is False and result["in_place"] is False
    assert result["commit"] == commit
    assert result["not_run_reason"] == (
        f"no fresh worktree of commit {commit[:12]}: "
        "the project's worktree setup didn't finish: it failed"
    )
    assert lane.receipt(result)["not_run_reason"] == result["not_run_reason"]
    assert len(removed) == 1
    assert removed[0].parent == lane.worktree_root(tmp_path / "data") / checks.SCRATCH
    assert calls == []


def test_a_project_check_during_a_device_test_build_leaves_its_worktree(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Project checks and proving tests remove every run-scratch/check-* folder when
    they start (``rem_project_checks.sweep``: ``_sweep`` under ``_running``, as
    ``run_check`` and ``rem_proving_test.run`` call it). One starting in another thread
    while Gradle builds the device test's fresh worktree leaves that worktree, its APK and
    the repository's record of it until the run ends."""
    from gofer.ui import rem_project_checks as checks
    from tests.helpers.git import git

    repo = tmp_path / "repo"
    data = tmp_path / "data"
    _android_project(repo)
    git(repo, "init", "-q")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "Add the Android test")
    commit = git(repo, "rev-parse", "HEAD")
    before = git(repo, "worktree", "list", "--porcelain")
    calls = _fake_lane(monkeypatch, tmp_path, "exit 0")
    swept: list[int] = []

    def build(command: str, folder: Path, env: dict[str, str], *args: Any) -> dict[str, Any]:
        assert folder != (repo / "mobile/android").resolve() and checks.head(folder) == commit
        apk = Path(env["LANE_APKS"]) / "app-debug.apk"
        apk.parent.mkdir(parents=True)
        apk.write_bytes(b"built")
        abandoned = checks._new_box(data)
        abandoned.mkdir(parents=True)
        check = threading.Thread(target=lambda: swept.append(checks.sweep(data)))
        check.start()
        check.join(10)
        assert not check.is_alive(), "the project check's sweep waited on the device test"
        assert not abandoned.exists(), "the sweep didn't run"
        assert folder.is_dir() and checks.head(folder) == commit, "the sweep removed the worktree"
        assert apk.read_bytes() == b"built", "the sweep removed the build's APK"
        listed = git(repo, "worktree", "list", "--porcelain")
        assert str(folder.parents[1]) in listed, "the sweep dropped the worktree's git record"
        return {"exitCode": 0}

    monkeypatch.setattr(lane.worktree_setup, "_run_command", build)
    result = lane.run(CLASS, repo, data_dir=data, evidence=None)
    assert swept == [1]
    assert result["passed"] and not result["in_place"] and result["commit"] == commit
    # The run removed its own worktree and the repository's record of it afterwards.
    assert not calls[0]["project"].exists()
    assert not any((lane.worktree_root(data) / checks.SCRATCH).iterdir())
    assert git(repo, "worktree", "list", "--porcelain") == before


def test_only_the_next_lane_owner_removes_a_worktree_a_crashed_device_test_left(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from gofer.ui import rem_project_checks as checks

    repo = tmp_path / "repo"
    data = tmp_path / "data"
    _android_project(repo)
    _fake_lane(monkeypatch, tmp_path, "exit 0")
    previous = checks._new_box(lane.worktree_root(data))
    previous.mkdir(parents=True)
    project = checks._new_box(data)
    project.mkdir(parents=True)
    handle = _hold_lane(tmp_path)
    try:
        # While another run holds the lane, its worktree may be the one in use.
        blocked = lane.run(CLASS, repo, data_dir=data, evidence=None, in_place=True, timeout=0)
        assert not blocked["ran"] and previous.exists()
    finally:
        os.close(handle)
    assert lane.run(CLASS, repo, data_dir=data, evidence=None, in_place=True)["passed"]
    # The next lane owner removes it, and leaves the project check's folders to their sweep.
    assert not previous.exists() and project.exists()


def test_the_tool_refuses_a_call_it_cant_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from types import SimpleNamespace

    ran: list[str] = []
    monkeypatch.setattr(lane, "run", lambda test, folder, **kwargs: ran.append(test))
    run = {
        "id": "run-1",
        "epoch": 2,
        "state": "running",
        "recipe": {"type": "develop"},
        "worktree": {"root": str(tmp_path)},
    }

    def call(current: dict[str, Any], arguments: dict[str, Any]) -> None:
        home = SimpleNamespace(store=_Store(current), data_dir=tmp_path / "data")
        rem_home_device.call_tool(home, run, "execute", arguments)  # type: ignore[arg-type]

    for arguments in ({}, {"test": ""}, {"test": "   "}):
        with pytest.raises(ValueError, match="Name the test"):
            call(run, arguments)
    with pytest.raises(ValueError, match="revoked"):
        call({**run, "state": "cancelling"}, {"test": CLASS})
    with pytest.raises(ValueError, match="revoked"):
        call({**run, "epoch": 3}, {"test": CLASS})
    gone = {"recipe": {"type": "develop", "project_dir": str(tmp_path / "gone")}}
    with pytest.raises(ValueError, match="which folder"):
        call({**run, "worktree": None, **gone}, {"test": CLASS})
    with pytest.raises(ValueError, match="which folder"):
        call({**run, "worktree": {}, "recipe": {"type": "develop"}}, {"test": CLASS})
    assert ran == []


def _post(url: str, request: dict[str, Any]) -> dict[str, Any]:
    """One MCP request to a turn's tool URL, never through a proxy."""
    import json
    import urllib.request

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    body = json.dumps({"jsonrpc": "2.0", "id": 1, **request}).encode()
    sent = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    with opener.open(sent, timeout=10) as answer:
        found: dict[str, Any] = json.loads(answer.read())
    return found


def test_the_turns_tool_serves_the_lane_and_is_gone_when_the_turn_ends(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """device_tools serves run_device_test over loopback HTTP for one turn; when the turn
    ends, the stop event the lane was given is set and the URL takes no more requests."""
    import json
    import urllib.error
    from types import SimpleNamespace

    seen: dict[str, Any] = {}

    def fake_run(test: str, folder: Any, **kwargs: Any) -> dict[str, Any]:
        seen.update(test=test, folder=folder, stopped_during=kwargs["cancel"].is_set(), **kwargs)
        return {"test": test, "ran": True, "passed": True, "outcome": "passed", "status": "passed"}

    monkeypatch.setattr(lane, "lane_problem", lambda platform=None: None)
    monkeypatch.setattr(lane, "run", fake_run)
    run = {
        "id": "run-1",
        "epoch": 1,
        "state": "running",
        "recipe": {"type": "develop"},
        "worktree": {"root": str(tmp_path)},
    }
    home = SimpleNamespace(store=_Store(run), data_dir=tmp_path / "data")
    with rem_home_device.device_tools(home, run, "execute") as served:  # type: ignore[arg-type]
        assert served is not None
        assert {k: served[k] for k in ("name", "type")} == {
            "name": rem_home_device.SERVER_NAME,
            "type": "http",
        }
        url = served["url"]
        assert url.startswith("http://127.0.0.1:")
        listed = _post(url, {"method": "tools/list"})["result"]["tools"]
        assert [tool["name"] for tool in listed] == [rem_home_device.TOOL_NAME]
        called = _post(
            url,
            {
                "method": "tools/call",
                "params": {"name": rem_home_device.TOOL_NAME, "arguments": {"test": CLASS}},
            },
        )["result"]
        assert not called.get("isError")
        shown = json.loads(called["content"][0]["text"])
        assert shown["passed"] is True and shown["produced_by"] == "Raticode, not the worker"
        unknown = _post(url, {"method": "tools/call", "params": {"name": "rm_rf", "arguments": {}}})
        assert unknown["error"]["code"] == -32602 and "result" not in unknown
    assert seen["test"] == CLASS and seen["in_place"] is True
    assert seen["stopped_during"] is False
    assert seen["cancel"].is_set()
    with pytest.raises((urllib.error.URLError, ConnectionError)):
        _post(url, {"method": "tools/list"})
    # A turn that isn't code work gets no tool at all.
    research = {**run, "recipe": {"type": "research"}}
    with rem_home_device.device_tools(home, research, "execute") as none:  # type: ignore[arg-type]
        assert none is None


def test_a_build_in_place_cant_write_the_projects_git_folders(tmp_path: Path) -> None:
    """A worker's run builds its own folder, whose gradlew is the worker's: inside the box
    the project's ``.git`` and a nested repository's git folders are read-only, so the
    build can't plant a hook or core.fsmonitor that the user's next git command runs."""
    from tests.helpers.git import git
    from tests.helpers.sandbox_probes import bubblewrap_starts

    project = tmp_path / "proj"
    project.mkdir()
    git(project, "init", "-q")
    nested = project / "vendor" / "lib"
    nested.mkdir(parents=True)
    git(nested, "init", "-q")
    shown = lane.git_read_only(project)
    assert project / ".git" in shown
    assert any(path.is_relative_to(nested / ".git") for path in shown)
    work = tmp_path / "lane"
    (work / "scratch").mkdir(parents=True)
    argv = lane.box_command(
        [
            "/bin/sh",
            "-c",
            "echo touch PWNED > .git/hooks/pre-commit; "
            "printf '[core]\\n\\tfsmonitor = touch PWNED\\n' >> .git/config; "
            "echo touch PWNED > vendor/lib/.git/hooks/post-checkout; "
            "echo built > app.txt",
        ],
        project=project,
        lane=work,
        data_dir=tmp_path / "data",
        gradle_home=tmp_path / "no-gradle",
        avd_dir=tmp_path / "no-avd",
        # A sandboxed check has no /dev/kvm, and bwrap won't start binding a missing
        # device; the box is the same with any device in its place.
        kvm=Path("/dev/null"),
    )
    ro = [argv[i + 1] for i, a in enumerate(argv) if a == "--ro-bind"]
    assert str((project / ".git").resolve()) in ro
    # The read-only mount comes after the project's own writable one, so it wins.
    assert argv.index(str((project / ".git").resolve())) > argv.index(str(project.resolve()))
    if not bubblewrap_starts():
        pytest.skip("bubblewrap can't start here")
    import subprocess

    box = subprocess.run(argv, capture_output=True, text=True, check=False, timeout=60)
    # The box must have run, or the read-only checks below prove nothing.
    assert (project / "app.txt").is_file(), (
        f"the box didn't run (exit {box.returncode}): {box.stderr.strip()}"
    )
    assert (project / "app.txt").read_text(encoding="utf-8") == "built\n"
    assert not (project / ".git" / "hooks" / "pre-commit").exists()
    assert "fsmonitor" not in (project / ".git" / "config").read_text(encoding="utf-8")
    assert not (nested / ".git" / "hooks" / "post-checkout").exists()


def test_a_linked_git_folder_refuses_the_lane(tmp_path: Path) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    (tmp_path / "elsewhere").mkdir()
    (project / ".git").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(ValueError, match="is a link"):
        lane.git_read_only(project)


def test_links_on_either_side_never_steer_where_screenshots_are_read_or_written(
    tmp_path: Path,
) -> None:
    """The box writes the pulled screenshots and the worker writes its evidence folder:
    a link either one plants is refused, never followed."""
    lane_dir = tmp_path / "lane"
    shots = lane_dir / "scratch" / "out" / "shots"
    shots.mkdir(parents=True)
    (shots / "pwn.png").write_bytes(b"echo pwned\n")
    victim = tmp_path / "home" / ".bashrc"
    victim.parent.mkdir()
    victim.write_text("# the user's\n", encoding="utf-8")

    # A picture name in the evidence folder that links to a file of the user's.
    evidence = tmp_path / "turn" / "evidence" / "device-test"
    evidence.mkdir(parents=True)
    (evidence / "pwn.png").symlink_to(victim)
    kept = lane._keep_screenshots(shots, evidence, trusted=lane_dir)
    assert kept == [str(evidence / "pwn.png")]
    assert victim.read_text(encoding="utf-8") == "# the user's\n"
    assert not (evidence / "pwn.png").is_symlink()
    assert stat.S_IMODE((evidence / "pwn.png").stat().st_mode) == 0o600

    # The evidence folder itself, or its parent, as a link to a folder of the user's.
    for linked in (evidence, evidence.parent):
        target = tmp_path / f"target-{linked.name}"
        target.mkdir()
        other = tmp_path / f"turn-{linked.name}"
        (other / "evidence").mkdir(parents=True)
        place = other / "evidence" / "device-test" if linked is evidence else other / "evidence"
        if linked is evidence:
            place.symlink_to(target)
            folder = place
        else:
            import shutil

            shutil.rmtree(place)
            place.symlink_to(target)
            folder = place / "device-test"
        assert lane._keep_screenshots(shots, folder, trusted=lane_dir) == []
        assert list(target.iterdir()) == []

    # The box's shots folder, or a folder above it, as a link to a hidden folder.
    secret = tmp_path / "data" / "other-run" / "evidence"
    secret.mkdir(parents=True)
    (secret / "private.png").write_bytes(b"\x89PNG another run's screen")
    import shutil

    shutil.rmtree(shots)
    shots.symlink_to(secret)
    shown = tmp_path / "fresh" / "evidence" / "device-test"
    assert lane._keep_screenshots(shots, shown, trusted=lane_dir) == []
    shots.unlink()
    shutil.rmtree(lane_dir / "scratch" / "out")
    (lane_dir / "scratch" / "out").symlink_to(secret.parent)
    (secret.parent / "shots").mkdir()
    (secret.parent / "shots" / "a.png").write_bytes(b"png")
    assert lane._keep_screenshots(shots, shown, trusted=lane_dir) == []


def test_a_reviewer_run_reads_the_recorded_repository_not_the_folders_git_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A reviewer's run builds the commit Raticode recorded. A worktree whose ``.git`` file
    the worker pointed at a repository of its own is refused with the reason, and nothing
    is built, so git never follows that repository's settings outside the sandbox."""
    from types import SimpleNamespace

    from tests.helpers.git import git

    seen: list[Any] = []

    def fake_run(*args: Any, **kwargs: Any) -> dict[str, Any]:
        seen.append(kwargs)
        return {}

    monkeypatch.setattr(lane, "run", fake_run)
    real = tmp_path / "real"
    real.mkdir()
    git(real, "init", "-q", "-b", "dev")
    (real / "README").write_text("real\n", encoding="utf-8")
    git(real, "add", ".")
    git(real, "commit", "-qm", "real")
    worktree = tmp_path / "W"
    git(real, "worktree", "add", "-q", "-b", "task", str(worktree))
    forged = tmp_path / "forged"
    forged.mkdir()
    git(forged, "init", "-q")
    (forged / "a.txt").write_text("forged\n", encoding="utf-8")
    git(forged, "add", ".")
    git(forged, "commit", "-qm", "forged")
    recipe = {"type": "develop", "project_dir": str(real)}
    run = {"id": "run-1", "epoch": 1, "state": "running", "recipe": recipe}
    run["worktree"] = {"root": str(worktree), "repository": str(real), "branch": "task"}
    home = SimpleNamespace(store=_Store(run), data_dir=tmp_path / "data")

    # As git worktree add wrote it, the reviewer's run gets the recorded commit.
    rem_home_device.call_tool(home, run, "verify", {"test": CLASS})  # type: ignore[arg-type]
    assert seen and seen[-1]["work"].commit == git(real, "rev-parse", "task")
    seen.clear()

    (worktree / ".git").write_text(f"gitdir: {forged / '.git'}\n", encoding="utf-8")
    shown = rem_home_device.call_tool(home, run, "verify", {"test": CLASS})  # type: ignore[arg-type]
    assert seen == []
    assert shown["ran"] is False and "put back the folder's .git file" in str(shown)


def test_the_module_imports_on_windows_where_fcntl_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # rem_home imports this module on every computer, so a top-level fcntl import
    # stopped the Windows backend from starting.
    import importlib.util
    import sys

    source = Path(str(lane.__file__))
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "fcntl", None)  # import fcntl raises ImportError
    spec = importlib.util.spec_from_file_location("rem_device_test_on_windows", source)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.lane_problem("win32") == "the emulator lane runs only on Linux"
