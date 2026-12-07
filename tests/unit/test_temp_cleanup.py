from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from gofer.ui import scratch_cleanup, temp_cleanup
from gofer.ui.temp_cleanup import STALE_SECONDS, clean_worker_temp

pytestmark = pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="Worker temp roots are cleared on Linux"
)

UID = os.getuid()
HOUR = 60 * 60
# Every check runs "later", so files made by the test are old without touching ctime.
LATER = STALE_SECONDS + HOUR


def _root(tmp_path: Path) -> Path:
    root = tmp_path / f"claude-{UID}"
    root.mkdir(mode=0o700)
    return root


def _profile(path: Path, size: int = 64 * 1024) -> Path:
    """A browser profile like the ones test runs leave behind."""
    path.mkdir(parents=True)
    (path / "places.sqlite").write_bytes(b"x" * size)
    (path / "cache2").mkdir()
    (path / "cache2" / "entry").write_bytes(b"y" * 1024)
    return path


def _fresh(path: Path, now: float) -> None:
    """Make one file inside ``path`` change at ``now``, as a running test would."""
    target = next(item for item in path.rglob("*") if item.is_file())
    os.utime(target, (now, now))


def _sweep(root: Path, **options: object) -> temp_cleanup.TempCleanupResult:
    options.setdefault("held", [])
    options.setdefault("used_percent", lambda _path: 10.0)
    # This computer's own memory must not decide the tests.
    options.setdefault("memory_short", lambda: None)
    now = float(options.pop("now", time.time() + LATER))  # type: ignore[arg-type]
    return clean_worker_temp([root], now=now, **options)  # type: ignore[arg-type]


def test_leftover_test_folders_are_removed_and_live_ones_kept(tmp_path: Path) -> None:
    root = _root(tmp_path)
    now = time.time() + LATER
    # What a sandboxed test run left in /tmp/claude-<uid> before test-tmp.cjs cleaned up.
    leftover = _profile(root / "firefox-port-test-AbC123")
    killed_run = _profile(
        root / f"raticode-tests-{UID}" / "n1ulakm0-r4242-AbCdEf" / "firefox-profile-x"
    )
    stray_file = root / "after.txt"
    stray_file.write_text("notes")
    # A profile a running browser has open, and one a test wrote to a moment ago.
    live = _profile(root / "firefox-rem-test-Live01")
    fresh = _profile(root / "firefox-stream-test-Fresh1")
    _fresh(fresh, now)
    # Claude Code's own per-project folder: each session in it is judged on its own.
    project = root / "-home-me-Projects-app"
    old_session = _profile(project / "old-session" / "tasks")
    new_session = _profile(project / "new-session" / "tasks")
    _fresh(new_session, now)

    result = _sweep(root, now=now, held=[f"{live}/places.sqlite"])

    assert not leftover.exists()
    assert not killed_run.parent.exists()
    assert not stray_file.exists()
    assert not old_session.parent.exists()
    assert live.exists() and fresh.exists() and new_session.exists()
    assert project.is_dir() and (root / f"raticode-tests-{UID}").is_dir()
    assert sorted(path.name for path in result.removed) == [
        "after.txt",
        "firefox-port-test-AbC123",
        "n1ulakm0-r4242-AbCdEf",
        "old-session",
    ]
    assert result.freed_bytes >= 3 * 64 * 1024


def test_links_are_removed_as_links_and_their_targets_stay(tmp_path: Path) -> None:
    root = _root(tmp_path)
    outside = _profile(tmp_path / "outside")
    (root / "points-out").symlink_to(outside)
    holder = _profile(root / "profile-with-link")
    (holder / "linked").symlink_to(outside)

    _sweep(root)

    assert not os.path.lexists(root / "points-out")
    assert not holder.exists()
    assert (outside / "places.sqlite").stat().st_size == 64 * 1024
    assert (outside / "cache2" / "entry").exists()


@pytest.mark.parametrize("swapped", ["container", "root"])
def test_a_folder_swapped_for_a_link_after_the_survey_never_leads_the_delete_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, swapped: str
) -> None:
    """Nightly audit, 26 November: the sweep checked a container folder (or the root) by
    path and then deleted by path again, so a worker that swapped it for a link to the
    user's home between the two had ``rmtree`` delete ``~/Projects``."""
    root = _root(tmp_path)
    decoy = _profile(root / "-x" / "Projects")
    home = tmp_path / "home"
    victim = _profile(home / "Projects")
    survey = temp_cleanup._survey

    def survey_then_swap(*args: object, **kwargs: object) -> object:
        found = survey(*args, **kwargs)  # type: ignore[arg-type]
        moved = root / "-x" if swapped == "container" else root
        if not os.path.islink(moved):
            moved.rename(moved.with_name(moved.name + "-real"))
            moved.symlink_to(home if swapped == "container" else tmp_path / "fake-root")
            if swapped == "root":
                (tmp_path / "fake-root").mkdir()
                (tmp_path / "fake-root" / "-x").symlink_to(home)
        return found

    monkeypatch.setattr(temp_cleanup, "_survey", survey_then_swap)
    _sweep(root)

    assert (victim / "places.sqlite").stat().st_size == 64 * 1024
    assert (victim / "cache2" / "entry").exists()
    # What the survey judged, in the folder it was found in, is what went.
    real = root.with_name(root.name + "-real") / "-x" if swapped == "root" else root / "-x-real"
    assert not (real / "Projects").exists()
    # The old path now leads through the link to the victim, which is still there.
    assert decoy.resolve() == victim.resolve()


def test_a_folder_a_process_uses_is_kept(tmp_path: Path) -> None:
    root = _root(tmp_path)
    by_cwd = _profile(root / "server-cwd-AAAAAA")
    by_env = _profile(root / f"raticode-tests-{UID}" / "n1-r1-BBBBBB")
    gone = _profile(root / "firefox-watchdog-test-CCCCCC")
    script = "import time; time.sleep(60)"
    env = {**os.environ, "TMPDIR": str(by_env)}
    processes = [
        subprocess.Popen([sys.executable, "-c", script], cwd=by_cwd),
        subprocess.Popen([sys.executable, "-c", script], env=env),
    ]
    try:
        # held=None reads every process's folders, files and environment from /proc.
        result = _sweep(root, held=None)
    finally:
        for process in processes:
            process.kill()
            process.wait()

    assert by_cwd.exists() and by_env.exists()
    assert not gone.exists()
    assert [path.name for path in result.removed] == ["firefox-watchdog-test-CCCCCC"]


def test_files_changed_since_a_running_turn_began_are_kept(tmp_path: Path) -> None:
    root = _root(tmp_path)
    now = time.time() + 6 * HOUR
    before = _profile(root / "before-turn")
    during = _profile(root / "during-turn")
    for item in [during, *during.rglob("*")]:
        os.utime(item, (now - 4 * HOUR, now - 4 * HOUR), follow_symlinks=False)

    # Both are older than the age limit, but a turn that began 5 hours "ago" may
    # still use what changed after it started.
    _sweep(root, now=now, running_since=now - 5 * HOUR)

    assert not before.exists()
    assert during.exists()

    _sweep(root, now=now)
    assert not during.exists()


def test_a_full_temp_folder_clears_files_idle_for_an_hour(tmp_path: Path) -> None:
    root = _root(tmp_path)
    profile = _profile(root / "firefox-real-everyday-AAAAAA")
    now = time.time() + 2 * HOUR

    _sweep(root, now=now, used_percent=lambda _path: 50.0)
    assert profile.exists()

    _sweep(root, now=now, used_percent=lambda _path: 95.0)
    assert not profile.exists()


def test_nearly_full_swap_clears_files_idle_for_an_hour(tmp_path: Path) -> None:
    """/tmp lives in RAM and swap, so idle caches go sooner while memory is short.

    On 30 Nov 2026 swap was 100% full with /tmp only 73% full, and 11 GB of package
    caches idle for 1.5 to 2.7 hours waited out the 3-hour rule.
    """
    root = _root(tmp_path)
    cache = _profile(root / "uvc")
    now = time.time() + 2 * HOUR

    _sweep(root, now=now, used_percent=lambda _path: 73.0)
    assert cache.exists()

    _sweep(root, now=now, used_percent=lambda _path: 73.0, memory_short=lambda: "swap is 100% full")
    assert not cache.exists()


def test_memory_short_reads_swap_and_free_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    from gofer.core import command_slots

    monkeypatch.setattr(command_slots, "swap_used_share", lambda: 0.5)
    monkeypatch.setattr(command_slots, "memory_available_bytes", lambda: 16 * 1024**3)
    monkeypatch.setattr(command_slots, "memory_total_bytes", lambda: 32 * 1024**3)
    assert temp_cleanup._memory_short() is None
    monkeypatch.setattr(command_slots, "swap_used_share", lambda: 0.85)
    assert temp_cleanup._memory_short() == "swap is 85% full"
    monkeypatch.setattr(command_slots, "swap_used_share", lambda: 0.5)
    monkeypatch.setattr(command_slots, "memory_available_bytes", lambda: 2 * 1024**3)
    assert temp_cleanup._memory_short() == "only 2.0 GB of memory is free"


def test_a_folder_with_a_pipe_waits_longer(tmp_path: Path) -> None:
    root = _root(tmp_path)
    server = _profile(root / "raticode-dbus-AAAAAA")
    os.mkfifo(server / "bus")

    _sweep(root)
    assert server.exists()

    _sweep(root, now=time.time() + temp_cleanup.SERVER_STALE_SECONDS + HOUR)
    assert not server.exists()


def test_roots_others_could_change_are_left_alone(tmp_path: Path) -> None:
    shared = _root(tmp_path)
    shared.chmod(0o777)
    kept = _profile(shared / "firefox-profile-test-AAAAAA")
    real = tmp_path / "real"
    real.mkdir(mode=0o700)
    target = _profile(real / "firefox-profile-test-BBBBBB")
    linked = tmp_path / "linked-root" / f"claude-{UID}"
    linked.parent.mkdir()
    linked.symlink_to(real)

    assert _sweep(shared).removed == []
    assert _sweep(linked).removed == []
    assert kept.exists() and target.exists()


def test_a_file_dated_in_the_future_doesnt_keep_its_folder(tmp_path: Path) -> None:
    root = _root(tmp_path)
    probe = _profile(root / "symprobe")
    year_3000 = 32503680000.0
    for item in [probe, *probe.rglob("*")]:
        os.utime(item, (year_3000, year_3000), follow_symlinks=False)

    _sweep(root)

    assert not probe.exists()


def test_a_dry_run_reports_without_removing(tmp_path: Path) -> None:
    root = _root(tmp_path)
    profile = _profile(root / "firefox-port-test-AAAAAA")

    result = _sweep(root, dry_run=True)

    assert profile.exists()
    assert [path.name for path in result.removed] == ["firefox-port-test-AAAAAA"]


class _Reported:
    """A stat result that reports other values for some of its fields."""

    def __init__(self, info: object, **changes: int) -> None:
        self._info = info
        self._changes = changes

    def __getattr__(self, field: str) -> object:
        if field in self._changes:
            return self._changes[field]
        return getattr(self._info, field)


class _ReportingEntry:
    """A directory entry whose ``stat()`` reports other values for some fields."""

    def __init__(self, entry: os.DirEntry[str], changes: dict[str, int]) -> None:
        self._entry = entry
        self._changes = changes

    def __getattr__(self, attribute: str) -> object:
        return getattr(self._entry, attribute)

    def stat(self, *, follow_symlinks: bool = True) -> _Reported:
        return _Reported(self._entry.stat(follow_symlinks=follow_symlinks), **self._changes)


def _report_nested(monkeypatch: pytest.MonkeyPatch, name: str, **changes: int) -> None:
    """Make the sweep's folder listings report ``changes`` for every entry called
    ``name``. Only the module's ``os`` is swapped, so nothing else sees it."""

    class Listing:
        def __init__(self, folder: int) -> None:
            self._found = os.scandir(folder)

        def __enter__(self) -> Listing:
            return self

        def __exit__(self, *_exc: object) -> None:
            self._found.close()

        def __iter__(self) -> Iterator[object]:
            for entry in self._found:
                yield _ReportingEntry(entry, changes) if entry.name == name else entry

    class ReportingOs:
        def __getattr__(self, attribute: str) -> object:
            return getattr(os, attribute)

        @staticmethod
        def scandir(folder: int) -> Listing:
            return Listing(folder)

    monkeypatch.setattr(temp_cleanup, "os", ReportingOs())


@pytest.mark.parametrize("field", ["st_uid", "st_dev"])
def test_a_folder_holding_another_accounts_or_file_systems_file_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, field: str
) -> None:
    """A stale profile with one file another account owns (st_uid) or that sits on
    another file system mounted inside it (st_dev) is never removed: deleting it
    would reach past what this account made."""
    root = _root(tmp_path)
    profile = _profile(root / "firefox-port-test-AAAAAA")
    other = _profile(root / "firefox-port-test-BBBBBB")
    nested = profile / "places.sqlite"
    real = nested.stat()
    _report_nested(monkeypatch, "places.sqlite", **{field: getattr(real, field) + 1})
    # Only the one profile's places.sqlite is reported as foreign.
    (other / "places.sqlite").rename(other / "places.db")

    result = _sweep(root)

    assert profile not in result.removed
    assert result.kept == 1
    assert nested.stat().st_size == 64 * 1024
    assert (profile / "cache2" / "entry").exists()
    # The sweep did run: the profile with nothing foreign in it went.
    assert result.removed == [other]
    assert not other.exists()


@pytest.mark.parametrize("field", ["st_uid", "st_dev"])
@pytest.mark.parametrize("kind", ["folder", "file"])
def test_a_top_level_entry_of_another_account_or_file_system_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, field: str, kind: str
) -> None:
    root = _root(tmp_path)
    if kind == "folder":
        foreign = _profile(root / "firefox-port-test-AAAAAA")
    else:
        foreign = root / "after.txt"
        foreign.write_text("notes")
    other = _profile(root / "firefox-port-test-BBBBBB")
    lstat = temp_cleanup._lstat

    def reporting(unit: temp_cleanup._Unit) -> object:
        info = lstat(unit)
        if info is not None and unit.name == foreign.name:
            return _Reported(info, **{field: getattr(info, field) + 1})
        return info

    monkeypatch.setattr(temp_cleanup, "_lstat", reporting)

    result = _sweep(root)

    assert foreign.exists()
    assert foreign not in result.removed
    assert result.kept == 1
    assert result.removed == [other]


def test_a_folder_swapped_between_its_check_and_its_opening_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The name led to another folder when the survey opened it, and back by the time
    it was removed. The survey only read the stand-in, so the folder must stay."""
    root = _root(tmp_path)
    target = _profile(root / "firefox-port-test-AAAAAA")
    other = _profile(root / "firefox-port-test-BBBBBB")
    aside = root.with_name("aside")
    open_child = temp_cleanup._open_child
    swaps: list[str] = []

    def open_swapped(parent: int, name: str) -> int | None:
        if name != target.name or swaps:
            return open_child(parent, name)
        swaps.append(name)
        target.rename(aside)
        target.mkdir()
        try:
            return open_child(parent, name)
        finally:
            target.rmdir()
            aside.rename(target)

    monkeypatch.setattr(temp_cleanup, "_open_child", open_swapped)

    result = _sweep(root)

    assert swaps == [target.name]
    assert (target / "places.sqlite").stat().st_size == 64 * 1024
    assert target not in result.removed
    assert result.kept == 1
    assert result.removed == [other]


def test_an_entry_the_removal_left_behind_is_reported_as_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    root = _root(tmp_path)
    stuck = _profile(root / "firefox-port-test-AAAAAA")
    monkeypatch.setattr(temp_cleanup, "_remove", lambda unit, identity: None)

    with caplog.at_level("WARNING", logger=temp_cleanup.__name__):
        result = _sweep(root)

    assert stuck.exists()
    assert result.removed == []
    assert result.kept == 1
    assert result.freed_bytes == 0
    warnings = [
        record.getMessage()
        for record in caplog.records
        if "Couldn't fully remove the worker temp entry" in record.getMessage()
    ]
    assert warnings == [f"Couldn't fully remove the worker temp entry {stuck}"]


def test_running_turns_hold_back_the_sweep_until_they_end() -> None:
    first = temp_cleanup.turn_started()
    started = time.time()
    second = temp_cleanup.turn_started()
    try:
        since = temp_cleanup.running_turns_since()
        assert since is not None and since <= started
        temp_cleanup.turn_finished(first)
        later = temp_cleanup.running_turns_since()
        assert later is not None and later >= started
    finally:
        temp_cleanup.turn_finished(first)
        temp_cleanup.turn_finished(second)
    # A turn stuck for half a day no longer holds anything back.
    assert temp_cleanup.running_turns_since(time.time() + 13 * HOUR) is None


def test_the_sweeper_runs_at_start_and_again_after_a_turn_ends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sweeps: list[str] = []
    swept = threading.Semaphore(0)

    def worker_temp() -> temp_cleanup.TempCleanupResult:
        sweeps.append("temp")
        swept.release()
        return temp_cleanup.TempCleanupResult()

    monkeypatch.setattr(temp_cleanup, "clean_worker_temp", worker_temp)
    monkeypatch.setattr(temp_cleanup, "sweeps_worker_temp", lambda: True)
    monkeypatch.setattr(
        scratch_cleanup, "clean_stale_scratch", lambda data_dir: sweeps.append("scratch")
    )
    monkeypatch.setattr(temp_cleanup, "TURN_END_SWEEP_GAP_SECONDS", 0)

    stop = temp_cleanup.start_temp_cleanup(tmp_path, interval=3600)
    try:
        assert swept.acquire(timeout=10)
        assert sweeps == ["scratch", "temp"]
        temp_cleanup.turn_finished(temp_cleanup.turn_started())
        assert swept.acquire(timeout=10)
        assert sweeps == ["scratch", "temp", "scratch", "temp"]
    finally:
        stop()
    # With the sweeper stopped, a turn's end asks nothing of anyone.
    temp_cleanup.request_temp_cleanup()


def test_a_backend_inside_a_worker_never_sweeps_the_shared_roots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("RATICODE_AGENT_SESSION", raising=False)
    monkeypatch.delenv("RATICODE_COMMAND_SANDBOX", raising=False)
    monkeypatch.setattr(temp_cleanup, "_inside_own_process_namespace", lambda: False)
    assert temp_cleanup.sweeps_worker_temp()
    # A sandbox with its own process numbers sees only some processes.
    monkeypatch.setattr(temp_cleanup, "_inside_own_process_namespace", lambda: True)
    assert not temp_cleanup.sweeps_worker_temp()
    monkeypatch.setattr(temp_cleanup, "_inside_own_process_namespace", lambda: False)
    monkeypatch.setenv("RATICODE_COMMAND_SANDBOX", "1")
    assert not temp_cleanup.sweeps_worker_temp()
    monkeypatch.delenv("RATICODE_COMMAND_SANDBOX")
    monkeypatch.setenv("RATICODE_AGENT_SESSION", "1")
    assert not temp_cleanup.sweeps_worker_temp()


def test_the_default_roots_are_the_sandbox_temp_folder_and_test_run_folders() -> None:
    assert temp_cleanup.temp_roots(1000) == [
        Path("/tmp/claude-1000"),
        Path("/var/tmp/raticode-tests-1000"),
        Path("/tmp/raticode-tests-1000"),
    ]


# Chat snapshot folders ------------------------------------------------------------


def _spool(folder: Path, name: str) -> Path:
    path = folder / name
    path.mkdir()
    (path / "blob").write_bytes(b"z" * 4096)
    return path


def test_chat_snapshots_go_in_a_private_folder_named_after_their_backend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gofer.ui.chat import _ChatSnapshot

    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    snapshot = _ChatSnapshot()
    spool = Path(snapshot.spool.name)
    try:
        assert spool.parent == tmp_path.resolve() / f"raticode-chat-{UID}"
        assert spool.name.startswith(f"{os.getpid()}-")
        assert spool.parent.stat().st_mode & 0o777 == 0o700
    finally:
        snapshot.spool.cleanup()


def test_chat_snapshots_left_by_a_stopped_backend_are_removed(tmp_path: Path) -> None:
    # A backend stopped mid-turn (an app restart) never removes its snapshot folders,
    # and in a RAM-backed /tmp they took memory until the computer restarted.
    folder, prefix = temp_cleanup.chat_spool_folder(tmp_path)
    own = _spool(folder, f"{prefix}own")
    live = _spool(folder, "4242-live")
    stopped = _spool(folder, "999999-stopped")
    other = _spool(folder, "not-a-snapshot")
    result = temp_cleanup.clean_chat_spools(tmp_path, alive=lambda pid: pid == 4242, held=[])
    assert result.removed == [stopped]
    assert not stopped.exists()
    assert own.is_dir() and live.is_dir() and other.is_dir()
    assert result.freed_bytes >= 4096


def test_older_chat_snapshots_in_the_temp_folder_go_by_age_and_use(tmp_path: Path) -> None:
    # Made by a version before the private folder; a running older backend may still
    # use one, so these follow the worker temp rules.
    old = _spool(tmp_path, "raticode-chat-ab12cd34")
    used = _spool(tmp_path, "raticode-chat-ef56gh78")
    unrelated = _spool(tmp_path, "raticode-mcp-zz")
    now = time.time()
    fresh = temp_cleanup.clean_chat_spools(tmp_path, alive=lambda pid: True, held=[], now=now)
    assert fresh.removed == [] and old.is_dir()
    later = temp_cleanup.clean_chat_spools(
        tmp_path, alive=lambda pid: True, held=[str(used / "blob")], now=now + LATER
    )
    assert later.removed == [old]
    assert used.is_dir() and unrelated.is_dir()


def test_chat_snapshots_skip_a_shared_folder_another_account_could_reach(
    tmp_path: Path,
) -> None:
    shared = tmp_path / f"raticode-chat-{UID}"
    shared.mkdir(mode=0o700)
    shared.chmod(0o777)
    assert temp_cleanup.chat_spool_folder(tmp_path) == (tmp_path, "raticode-chat-")
    stray = _spool(shared, "999999-stopped")
    temp_cleanup.clean_chat_spools(tmp_path, alive=lambda pid: False, held=[])
    assert stray.is_dir()


# Turn temp folders ------------------------------------------------------------------


def test_turn_temp_folders_go_on_disk_when_the_system_temp_is_ram(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A RAM-backed /tmp fills swap (30 Nov 2026); /var/tmp is on disk."""
    disk = tmp_path / "var-tmp"
    disk.mkdir()
    monkeypatch.setattr(temp_cleanup.sys, "platform", "linux")
    monkeypatch.setattr(temp_cleanup, "_ram_backed", lambda path: True)
    assert temp_cleanup.turn_temp_base(Path("/tmp"), disk) == disk
    # A temp folder chosen with TMPDIR, or a /tmp on disk, stays as it is.
    assert temp_cleanup.turn_temp_base(tmp_path / "chosen", disk) == tmp_path / "chosen"
    monkeypatch.setattr(temp_cleanup, "_ram_backed", lambda path: False)
    assert temp_cleanup.turn_temp_base(Path("/tmp"), disk) == Path("/tmp")
    # macOS and Windows temp folders are on disk already.
    monkeypatch.setattr(temp_cleanup, "_ram_backed", lambda path: True)
    monkeypatch.setattr(temp_cleanup.sys, "platform", "darwin")
    assert temp_cleanup.turn_temp_base(Path("/tmp"), disk) == Path("/tmp")


def test_ram_backed_reads_the_mount_table(tmp_path: Path) -> None:
    mounts = tmp_path / "mounts"
    mounts.write_text(
        "/dev/nvme0n1p2 / btrfs rw 0 0\ntmpfs /tmp tmpfs rw,nosuid 0 0\n"
        "/dev/nvme0n1p2 /var/tmp btrfs rw 0 0\n"
    )
    assert temp_cleanup._ram_backed(Path("/tmp"), mounts)
    assert not temp_cleanup._ram_backed(Path("/var/tmp"), mounts)
    assert not temp_cleanup._ram_backed(Path("/tmp"), tmp_path / "missing")


def test_a_turn_temp_folder_goes_when_its_turn_ends(tmp_path: Path) -> None:
    token = temp_cleanup.turn_started()
    env = temp_cleanup.turn_temp_environment(token, tmp_path)
    folder = Path(env["TMPDIR"])
    assert env == {"TMPDIR": str(folder), "TMP": str(folder), "TEMP": str(folder)}
    assert folder.parent == tmp_path / temp_cleanup.TURN_TEMPS.format(user=UID)
    assert oct(folder.parent.stat().st_mode & 0o777) == "0o700"
    (folder / "pytest-of-me" / "run").mkdir(parents=True)
    (folder / "pytest-of-me" / "run" / "big.bin").write_bytes(b"x" * 4096)
    # A running turn's folder is never swept.
    assert temp_cleanup.clean_turn_temps(tmp_path).removed == []
    temp_cleanup.turn_finished(token)
    assert not folder.exists()


def test_a_turn_temp_folder_a_leftover_process_uses_stays_until_it_is_unused(
    tmp_path: Path,
) -> None:
    token = temp_cleanup.turn_started()
    folder = Path(temp_cleanup.turn_temp_environment(token, tmp_path)["TMPDIR"])
    # A server the turn started and left running, working in its temp folder.
    server = subprocess.Popen(["sleep", "60"], cwd=folder)
    try:
        temp_cleanup.turn_finished(token)
        assert folder.is_dir()
        assert temp_cleanup.clean_turn_temps(tmp_path).removed == []
    finally:
        server.kill()
        server.wait()
    assert temp_cleanup.clean_turn_temps(tmp_path).removed == [folder]


def test_leftover_turn_temp_folders_of_stopped_backends_are_swept(tmp_path: Path) -> None:
    root = tmp_path / temp_cleanup.TURN_TEMPS.format(user=UID)
    root.mkdir(mode=0o700)
    stopped = root / "999999-3-abcd"
    other = root / "424242-1-efgh"
    for folder in (stopped, other):
        (folder / "cache").mkdir(parents=True)
    # Another Raticode still running, such as a dev app beside the installed one.
    result = temp_cleanup.clean_turn_temps(tmp_path, alive=lambda pid: pid == 424242)
    assert result.removed == [stopped]
    assert other.is_dir()


def test_no_turn_temp_folder_where_the_root_is_shared(tmp_path: Path) -> None:
    root = tmp_path / temp_cleanup.TURN_TEMPS.format(user=UID)
    root.mkdir(mode=0o700)
    root.chmod(0o777)
    token = temp_cleanup.turn_started()
    try:
        assert temp_cleanup.turn_temp_environment(token, tmp_path) == {}
    finally:
        temp_cleanup.turn_finished(token)
