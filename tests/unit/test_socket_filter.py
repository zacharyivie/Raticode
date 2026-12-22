"""Unattended runs can't reach the computer's Unix sockets (``gofer.core.socket_filter``).

The kernel tests load the filter for real: with ``prctl`` straight into a child process,
which works inside other sandboxes, and through bubblewrap the way Raticode starts a
write-limited turn and an unattended Codex run, where bubblewrap can make namespaces.
Fake services listen on socket files and abstract names; a probe tries to reach each,
also through socket pairs and at endpoints made after it started, and the services
must receive nothing. The same probe run without the filter reaches every one, so a
service that gets nothing shows the filter stopped it, not a mistyped address. Pipes,
connected socket pairs and HTTP to a local server must keep working.
"""

from __future__ import annotations

import json
import os
import shlex
import socket
import stat
import struct
import subprocess
import sys
import threading
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from gofer.core import codex_sandbox, credential_mask, socket_filter
from gofer.core.provider_profiles import ResolvedProviderSettings
from gofer.subscriptions.codex import CodexSubscription
from gofer.ui import chat
from gofer.ui.chat import ChatProviderError
from gofer.ui.codex_steering import CodexTurnControl, stream_codex_turn
from tests.helpers.unix_sockets import unix_socket_refusal

LINUX_FILTER = sys.platform.startswith("linux") and socket_filter.unavailable_reason() is None
needs_linux_filter = pytest.mark.skipif(
    not LINUX_FILTER, reason="the socket filter loads only on Linux"
)

# Loads a filter file into this process with prctl, then becomes the command after it.
LOAD = r"""
import ctypes, os, sys
libc = ctypes.CDLL(None, use_errno=True)
data = open(sys.argv[1], "rb").read()
class Program(ctypes.Structure):
    _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.c_void_p)]
buffer = ctypes.create_string_buffer(data, len(data))
program = Program(len(data) // 8, ctypes.cast(buffer, ctypes.c_void_p))
PR_SET_NO_NEW_PRIVS, PR_SET_SECCOMP, SECCOMP_MODE_FILTER = 38, 22, 2
if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
    raise OSError(ctypes.get_errno(), "PR_SET_NO_NEW_PRIVS")
if libc.prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, ctypes.byref(program), 0, 0) != 0:
    raise OSError(ctypes.get_errno(), "PR_SET_SECCOMP")
os.execv(sys.argv[2], sys.argv[2:])
"""

# Tries each service in argv[1] (name -> [how, folder, name]) and the supported IPC,
# prints READY, waits for a line naming the services made since, tries those, and
# prints what each attempt gave as JSON.
PROBE = r"""
import ctypes, json, os, socket, sys, urllib.request

def address(folder, name):
    if folder is None:
        return b"\0" + name.encode()
    os.chdir(folder)
    return name

def stream(target):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(5)
    s.connect(target)
    s.sendall(b"hello")
    s.close()

def datagram(target):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    s.sendto(b"hello", target)
    s.close()

def pair_connect(target):
    a, _b = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
    a.connect(target)
    a.send(b"hello")

def pair_raw(target):
    a, _b = socket.socketpair(socket.AF_UNIX, socket.SOCK_RAW)
    a.sendto(b"hello", target)

def stream_pair(target):
    a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    b.close()
    a.connect(target)
    a.send(b"hello")

HOW = {"stream": stream, "datagram": datagram, "pair-connect": pair_connect,
       "pair-raw": pair_raw, "stream-pair": stream_pair}
results = {}

def attempt(name, how, folder, service):
    try:
        HOW[how](address(folder, service))
        results[name] = "reached"
    except OSError as exc:
        results[name] = exc.errno

def check(name, action):
    try:
        results[name] = action()
    except OSError as exc:
        results[name] = exc.errno

def stream_pair_ipc():
    a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    a.sendall(b"ipc")
    return b.recv(3).decode()

def seqpacket_ipc():
    a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    a.send(b"ipc")
    return b.recv(3).decode()

def pipe_ipc():
    r, w = os.pipe()
    os.write(w, b"ipc")
    return os.read(r, 3).decode()

def http():
    url = "http://127.0.0.1:%d/" % int(sys.argv[2])
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return opener.open(url, timeout=10).read().decode()

def io_uring():
    libc = ctypes.CDLL(None, use_errno=True)
    params = ctypes.create_string_buffer(120)
    fd = libc.syscall(425, 8, params)
    if fd >= 0:
        os.close(fd)
        return "made"
    return ctypes.get_errno()

for name, (how, folder, service) in json.loads(sys.argv[1]).items():
    attempt(name, how, folder, service)
check("stream-pair-ipc", stream_pair_ipc)
check("seqpacket-ipc", seqpacket_ipc)
check("pipe-ipc", pipe_ipc)
check("http", http)
check("io-uring", io_uring)
print("READY", flush=True)
later = json.loads(sys.stdin.readline())
for name, (how, folder, service) in later.items():
    attempt(name, how, folder, service)
print(json.dumps(results), flush=True)
"""

SUPPORTED_IPC = {
    "stream-pair-ipc": "ipc",
    "seqpacket-ipc": "ipc",
    "pipe-ipc": "ipc",
    "http": "pong",
}


@contextmanager
def http_server() -> Iterator[int]:
    """A local HTTP server answering ``pong``, standing in for the provider's API."""

    class Pong(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - http.server's name
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"pong")

        def log_message(self, *_args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Pong)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


class Services:
    """Fake host services, each on its own socket file or abstract name.

    ``reached`` names the services something connected or sent to.
    """

    def __init__(self, folder: Path, tag: str) -> None:
        self.folder = folder
        self.tag = tag
        self.sockets: dict[str, socket.socket] = {}
        self.kinds: dict[str, int] = {}

    def add(self, name: str, kind: int, *, abstract: bool) -> list[str | None]:
        server = socket.socket(socket.AF_UNIX, kind)
        if abstract:
            label = f"raticode-test-{self.tag}-{name}"
            server.bind(b"\0" + label.encode())
            where: list[str | None] = [None, label]
        else:
            before = os.getcwd()
            try:
                os.chdir(self.folder)
                server.bind(name)
            finally:
                os.chdir(before)
            where = [str(self.folder), name]
        if kind == socket.SOCK_STREAM:
            server.listen(8)
        server.setblocking(False)
        self.sockets[name] = server
        self.kinds[name] = kind
        return where

    def reached(self) -> set[str]:
        found: set[str] = set()
        for name, server in self.sockets.items():
            try:
                if self.kinds[name] == socket.SOCK_STREAM:
                    connection, _ = server.accept()
                    connection.close()
                else:
                    server.recv(64)
            except BlockingIOError:
                continue
            found.add(name)
        return found

    def close(self) -> None:
        for server in self.sockets.values():
            server.close()


# Each attempt: (how the probe reaches it, the kind of service, abstract or a file).
EARLY = {
    "file-stream": ("stream", socket.SOCK_STREAM, False),
    "abstract-stream": ("stream", socket.SOCK_STREAM, True),
    "file-datagram": ("datagram", socket.SOCK_DGRAM, False),
    "abstract-datagram": ("datagram", socket.SOCK_DGRAM, True),
    "pair-connect-file": ("pair-connect", socket.SOCK_DGRAM, False),
    "pair-connect-abstract": ("pair-connect", socket.SOCK_DGRAM, True),
    "pair-raw-file": ("pair-raw", socket.SOCK_DGRAM, False),
    "stream-pair-file": ("stream-pair", socket.SOCK_STREAM, False),
}
# Made only after the probe printed READY.
LATE = {
    "late-file-stream": ("stream", socket.SOCK_STREAM, False),
    "late-abstract-stream": ("stream", socket.SOCK_STREAM, True),
    "late-abstract-datagram": ("datagram", socket.SOCK_DGRAM, True),
}
# A connected stream pair never connects again (EISCONN), filter or not.
NEVER_REACHED = {"stream-pair-file"}


def run_probe(
    command: list[str], tmp_path: Path, tag: str, *, services: bool
) -> tuple[dict[str, Any], set[str], subprocess.CompletedProcess[str] | None]:
    """Run ``command`` (ending in the probe) against fresh services; what it got and reached.

    The third item is the finished process when it never printed READY, such as a
    bubblewrap that can't start here.
    """
    folder = tmp_path / f"services-{tag}"
    folder.mkdir()
    early: dict[str, list[str | None]] = {}
    later: dict[str, list[str | None]] = {}
    fakes = Services(folder, f"{os.getpid()}-{tag}")
    with ExitStack() as stack, http_server() as port:
        stack.callback(fakes.close)
        if services:
            for name, (how, kind, abstract) in EARLY.items():
                early[name] = [how, *fakes.add(name, kind, abstract=abstract)]
        process = subprocess.Popen(
            [*command, json.dumps(early), str(port)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=tmp_path,
        )
        assert process.stdout is not None and process.stdin is not None
        ready = process.stdout.readline()
        if ready.strip() != "READY":
            out, err = process.communicate(timeout=60)
            return {}, set(), subprocess.CompletedProcess(command, process.returncode, out, err)
        if services:
            for name, (how, kind, abstract) in LATE.items():
                later[name] = [how, *fakes.add(name, kind, abstract=abstract)]
        out, err = process.communicate(json.dumps(later) + "\n", timeout=60)
        assert process.returncode == 0, err
        results = json.loads(out.strip().splitlines()[-1])
        return results, fakes.reached(), None


def probe_command(tmp_path: Path) -> list[str]:
    script = tmp_path / "probe.py"
    script.write_text(PROBE, encoding="utf-8")
    return [sys.executable, "-I", str(script)]


def prctl_loaded(tmp_path: Path, data_dir: Path, command: list[str]) -> list[str]:
    loader = tmp_path / "load.py"
    loader.write_text(LOAD, encoding="utf-8")
    return [sys.executable, "-I", str(loader), str(socket_filter.filter_file(data_dir)), *command]


def assert_supported_ipc_kept(results: dict[str, Any]) -> None:
    for name, value in SUPPORTED_IPC.items():
        assert results[name] == value, (name, results)


# --- The filter in the kernel -------------------------------------------------------


@needs_linux_filter
def test_the_filter_keeps_pipes_socket_pairs_and_http_and_refuses_datagram_pairs(
    tmp_path: Path,
) -> None:
    """Loaded with prctl, so it runs inside other sandboxes too.

    Turn-local IPC (pipes, stream and seqpacket pairs) and the provider's HTTP keep
    working; a datagram or raw socket pair, which can connect anywhere afterwards, and
    io_uring, which opens sockets past the filter, are refused.
    """
    data_dir = tmp_path / "data"
    probe = probe_command(tmp_path)
    bare, _reached, failed = run_probe(probe, tmp_path, "bare", services=False)
    assert failed is None, failed
    assert_supported_ipc_kept(bare)
    filtered, _reached, failed = run_probe(
        prctl_loaded(tmp_path, data_dir, probe), tmp_path, "filtered", services=False
    )
    assert failed is None, failed.stderr if failed else ""
    assert_supported_ipc_kept(filtered)
    assert filtered["io-uring"] == 38  # ENOSYS: programs fall back to plain calls

    code = (
        "import socket\n"
        "kinds = (socket.SOCK_DGRAM, socket.SOCK_RAW, socket.SOCK_DGRAM | socket.SOCK_CLOEXEC)\n"
        "for kind in kinds:\n"
        "    try:\n"
        "        socket.socketpair(socket.AF_UNIX, kind)\n"
        "        print('MADE', int(kind))\n"
        "    except OSError as exc:\n"
        "        print('REFUSED', exc.errno)\n"
        "socket.socket(socket.AF_INET, socket.SOCK_STREAM).close()\n"
        "print('INET')\n"
    )
    plain = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60
    )
    assert plain.stdout.count("MADE") == 3, plain.stdout
    loaded = subprocess.run(
        prctl_loaded(tmp_path, data_dir, [sys.executable, "-I", "-c", code]),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert loaded.returncode == 0, loaded.stderr
    assert loaded.stdout.splitlines() == ["REFUSED 1", "REFUSED 1", "REFUSED 1", "INET"]


@needs_linux_filter
def test_fake_host_services_receive_nothing_through_the_filter(tmp_path: Path) -> None:
    """Socket files and abstract names, socket pairs and services made after the start."""
    reason = unix_socket_refusal()
    if reason:
        pytest.skip(reason)
    data_dir = tmp_path / "data"
    probe = probe_command(tmp_path)
    bare, reached, failed = run_probe(probe, tmp_path, "bare", services=True)
    assert failed is None, failed
    everything = set(EARLY) | set(LATE)
    assert reached == everything - NEVER_REACHED, bare
    filtered, reached, failed = run_probe(
        prctl_loaded(tmp_path, data_dir, probe), tmp_path, "filtered", services=True
    )
    assert failed is None, failed.stderr if failed else ""
    assert reached == set(), filtered
    for name in everything - NEVER_REACHED:
        assert filtered[name] == 1, (name, filtered)  # EPERM
    assert_supported_ipc_kept(filtered)


# --- Through bubblewrap, as Raticode starts unattended runs -----------------------------


@pytest.fixture
def guards(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """The real mask and filter, with a data folder and home of the test's own."""
    monkeypatch.setattr(credential_mask, "ENABLED", True)
    monkeypatch.setattr(codex_sandbox, "ENABLED", True)
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("GOFER_DATA_DIR", str(data))
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("GROK_HOME", raising=False)
    return data


def write_limited(command: list[str], tmp_path: Path, data_dir: Path) -> list[str]:
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    limit = credential_mask.write_limit(
        "grok",
        writable=[work],
        stub_source=data_dir / credential_mask.STUB_SOURCE_FOLDER,
        data_dir=data_dir,
        env={},
        home=Path.home(),
    )
    return credential_mask.masked_command(command, data_dir=data_dir, write_limit=limit)


def unattended_codex(command: list[str], _tmp_path: Path, data_dir: Path) -> list[str]:
    return credential_mask.host_sockets_closed(command, data_dir=data_dir)


@pytest.mark.skipif(
    not LINUX_FILTER or credential_mask.unavailable_reason() is not None,
    reason="needs bubblewrap on Linux",
)
@pytest.mark.parametrize("start", [write_limited, unattended_codex], ids=["write-limit", "codex"])
def test_an_unattended_run_reaches_no_host_service_but_keeps_ipc_and_http(
    start: Any, tmp_path: Path, guards: Path
) -> None:
    probe = probe_command(tmp_path)
    command = start(probe, tmp_path, guards)
    assert socket_filter.is_loaded(command)
    services = unix_socket_refusal() is None
    filtered, reached, failed = run_probe(command, tmp_path, "sandboxed", services=services)
    if failed is not None:
        # Only a bubblewrap that can't make its namespaces skips; anything else fails.
        assert "namespace" in failed.stderr.lower(), failed.stderr
        pytest.skip(f"bubblewrap can't start here: {failed.stderr.strip()[:300]}")
    assert_supported_ipc_kept(filtered)
    assert reached == set(), filtered
    if services:
        for name in (set(EARLY) | set(LATE)) - NEVER_REACHED:
            assert filtered[name] == 1, (name, filtered)


@pytest.mark.skipif(
    not LINUX_FILTER or credential_mask.unavailable_reason() is not None,
    reason="needs bubblewrap on Linux",
)
def test_a_filter_bubblewrap_cant_load_stops_the_run_before_it_starts(
    tmp_path: Path, guards: Path
) -> None:
    """A broken filter file is bubblewrap's error, never a run without the filter."""
    marker = tmp_path / "ran"
    command = credential_mask.host_sockets_closed(
        ["sh", "-c", f"touch {shlex.quote(str(marker))}"], data_dir=guards
    )
    Path(command[len(socket_filter.LOADER)]).write_bytes(b"\0" * 7)
    result = subprocess.run(command, capture_output=True, text=True, timeout=60)
    assert result.returncode != 0
    assert not marker.exists()
    if "namespace" not in result.stderr:
        assert "seccomp" in result.stderr.lower(), result.stderr


# --- The filter's program and file ------------------------------------------------------


def test_each_supported_computer_gets_a_whole_program() -> None:
    for machine in ("x86_64", "AMD64", "aarch64", "arm64", "riscv64"):
        data = socket_filter.program(machine)
        assert data and len(data) % 8 == 0, machine
        # It ends in the allow return, and every jump lands inside the program.
        count = len(data) // 8
        for index in range(count):
            code, jt, jf, _k = struct.unpack_from("<HBBI", data, index * 8)
            if code == 0x15 or code == 0x35:
                assert index + 1 + max(jt, jf) < count, (machine, index)
    assert socket_filter.unavailable_reason("x86_64") is None


def test_an_unsupported_computer_or_kernel_refuses_with_a_reason(tmp_path: Path) -> None:
    reason = socket_filter.unavailable_reason("ppc64le")
    assert reason is not None and "ppc64le" in reason
    with pytest.raises(socket_filter.Unavailable):
        socket_filter.program("ppc64le")
    status = tmp_path / "status"
    status.write_text("Name:\tpython3\nNoNewPrivs:\t0\n", encoding="utf-8")
    assert "seccomp" in str(socket_filter.unavailable_reason("x86_64", status))
    status.write_text("Name:\tpython3\nSeccomp:\t0\n", encoding="utf-8")
    assert socket_filter.unavailable_reason("x86_64", status) is None


def test_the_filter_file_is_rewritten_when_it_differs(tmp_path: Path) -> None:
    path = socket_filter.filter_file(tmp_path, "x86_64")
    assert path == tmp_path / socket_filter.FILTER_FOLDER / "x86_64.bpf"
    assert path.read_bytes() == socket_filter.program("x86_64")
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    path.write_bytes(b"changed")
    assert socket_filter.filter_file(tmp_path, "x86_64").read_bytes() == (
        socket_filter.program("x86_64")
    )
    assert [p.name for p in path.parent.iterdir()] == ["x86_64.bpf"]


# --- Where Raticode starts unattended runs ----------------------------------------------


@pytest.fixture
def bubblewrap(monkeypatch: pytest.MonkeyPatch) -> None:
    """A Linux computer with bubblewrap and a filter, whatever this one has."""
    monkeypatch.setattr(credential_mask.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(credential_mask.sys, "platform", "linux")
    monkeypatch.setattr(codex_sandbox.sys, "platform", "linux")
    monkeypatch.setattr(socket_filter, "unavailable_reason", lambda *_a, **_k: None)


def test_a_write_limited_command_never_runs_without_the_filter(
    tmp_path: Path, guards: Path, bubblewrap: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    limit = credential_mask.WriteLimit(writable=(tmp_path,))
    command = credential_mask.masked_command(["cli"], data_dir=guards, write_limit=limit)
    assert socket_filter.is_loaded(command)
    assert credential_mask.is_masked(command)
    assert credential_mask.inner_command(command) == ["cli"]
    bwrap = socket_filter.bubblewrap_part(command)
    assert bwrap[bwrap.index("--seccomp") + 1] == "9"
    assert bwrap.index("--seccomp") < bwrap.index("--")
    monkeypatch.setattr(socket_filter, "unavailable_reason", lambda *_a, **_k: "NO-FILTER")
    assert credential_mask.write_limit_unavailable_reason() == "NO-FILTER"
    with pytest.raises(credential_mask.WriteLimitUnavailable, match="NO-FILTER"):
        credential_mask.masked_command(["cli"], data_dir=guards, write_limit=limit)


def test_unattended_codex_gets_the_filter_in_the_bubblewrap_covering_its_files(
    tmp_path: Path, guards: Path, bubblewrap: None
) -> None:
    plain = credential_mask.host_sockets_closed(["codex", "exec", "x"], data_dir=guards)
    bwrap = socket_filter.bubblewrap_part(plain)
    assert bwrap[:6] == [
        "/usr/bin/bwrap",
        "--die-with-parent",
        "--unshare-pid",
        "--dev-bind",
        "/",
        "/",
    ]
    assert credential_mask.inner_command(plain) == ["codex", "exec", "x"]
    assert credential_mask.host_sockets_closed(plain, data_dir=guards) == plain
    # A Codex run already in bubblewrap for its denied files keeps those mounts.
    secret = tmp_path / "secret"
    secret.write_text("x", encoding="utf-8")
    masked = credential_mask.files_masked(["codex", "exec", "x"], [secret])
    closed = credential_mask.host_sockets_closed(masked, data_dir=guards)
    assert socket_filter.bubblewrap_part(closed) == [
        *masked[: masked.index("--")],
        "--seccomp",
        "9",
        *masked[masked.index("--") :],
    ]


def test_unattended_codex_refuses_without_bubblewrap_or_with_a_keyring_only_sign_in(
    tmp_path: Path, guards: Path, bubblewrap: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "codex-home"
    home.mkdir()
    environ = {"CODEX_HOME": str(home)}

    def reason(*command: str) -> str | None:
        return codex_sandbox.unattended_unavailable_reason(list(command), environ=environ)

    assert reason() is None
    (home / "config.toml").write_text('cli_auth_credentials_store = "keyring"\n')
    assert "keyring" in str(reason())
    # A file sign-in named on the command line wins.
    assert reason("-c", "cli_auth_credentials_store=file") is None
    # "auto" falls back to auth.json, which the filter doesn't stop.
    (home / "config.toml").write_text('cli_auth_credentials_store = "auto"\n')
    assert "keyring" in str(reason())
    (home / "auth.json").write_text("{}")
    assert reason() is None
    # Not on Linux: Codex's own sandbox there has no socket filter to add.
    assert codex_sandbox.unattended_unavailable_reason(platform="darwin") is None
    monkeypatch.setattr(credential_mask.shutil, "which", lambda _name: None)
    assert "bubblewrap" in str(reason())
    with pytest.raises(socket_filter.Unavailable):
        credential_mask.host_sockets_closed(["codex"], data_dir=guards)


async def unwatched_codex_turn(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, data_dir: Path, **chat_options: Any
) -> tuple[list[dict[str, Any]], list[list[str]]]:
    started: list[list[str]] = []

    async def fake_stream_subprocess(command: list[str], **_kwargs: Any):
        started.append(list(command))
        yield {"type": "chunk", "stream": "stdout", "text": "done\n", "returncode": None}
        yield {"type": "exit", "stream": None, "text": "", "returncode": 0}

    monkeypatch.setattr(chat.shutil, "which", lambda _binary: "/usr/bin/codex")
    monkeypatch.setattr(chat, "stream_subprocess", fake_stream_subprocess)
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    events = [
        event
        async for event in chat.stream_workflow_chat(
            provider="codex",
            model="cli-default",
            messages=[{"role": "user", "body": "hi"}],
            workflow={
                "projectRoot": str(project),
                "remManagedTask": {"unattended": True, "limitDataFolder": True, "runId": "run"},
            },
            working_dir=project,
            data_dir=data_dir,
            permission_mode="workspace-write",
            trusted_scratch_dir=data_dir / "rem-work" / "turn-scratch" / "run-execute",
            **chat_options,
        )
    ]
    return events, started


@pytest.mark.asyncio
async def test_an_unwatched_codex_turn_starts_with_the_filter(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, guards: Path, bubblewrap: None
) -> None:
    events, started = await unwatched_codex_turn(monkeypatch, tmp_path, guards)
    assert events[-1]["type"] == "final", events[-1]
    [command] = started
    assert socket_filter.is_loaded(command)
    assert credential_mask.inner_command(command)[:2] == ["/usr/bin/codex", "exec"]


@pytest.mark.asyncio
async def test_an_unwatched_codex_turn_is_refused_when_the_filter_cant_load(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, guards: Path, bubblewrap: None
) -> None:
    monkeypatch.setattr(socket_filter, "unavailable_reason", lambda *_a, **_k: "NO-FILTER")
    with pytest.raises(ChatProviderError) as raised:
        await unwatched_codex_turn(monkeypatch, tmp_path, guards)
    assert str(raised.value).startswith(chat.HOST_SOCKETS_BLOCKED)
    assert "NO-FILTER" in str(raised.value)


@pytest.mark.asyncio
async def test_an_unwatched_codex_app_server_starts_with_the_filter(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, guards: Path, bubblewrap: None
) -> None:
    """A steered turn's app-server keeps the exec command's bubblewrap and gets the filter."""
    import asyncio

    spawned: list[list[str]] = []

    class Spawned(Exception):
        pass

    async def spawn(*args: str, **_kwargs: Any) -> Any:
        spawned.append(list(args))
        raise Spawned

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    secret = tmp_path / "secret"
    secret.write_text("x", encoding="utf-8")
    command = credential_mask.files_masked(["codex", "exec", "-c", "a=1", "prompt"], [secret])
    with pytest.raises(Spawned):
        async for _ in stream_codex_turn(
            command,
            control=CodexTurnControl(),
            cwd=tmp_path,
            cancel_event=None,
            max_output_bytes=100_000,
            host_sockets_closed=True,
            data_dir=guards,
        ):
            pass
    [args] = spawned
    start = next(index for index, arg in enumerate(args) if arg == socket_filter.LOADER[0])
    app_server = args[start:]
    assert socket_filter.is_loaded(app_server)
    assert credential_mask.inner_command(app_server) == ["codex", "app-server", "-c", "a=1"]
    # The secret's folder is covered (credential_mask.folder_cover), the secret left out,
    # and so is its parent, first, so a rename outside can't undo the cover.
    folder = os.path.realpath(tmp_path)
    pairs = list(zip(app_server, app_server[1:], strict=False))
    parent = str(Path(folder).parent)
    assert pairs.index(("--tmpfs", parent)) < pairs.index(("--tmpfs", folder))
    assert ("--remount-ro", folder) in pairs
    assert str(secret) not in app_server


@pytest.mark.asyncio
async def test_a_codex_workflow_step_starts_with_the_filter_or_not_at_all(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, guards: Path, bubblewrap: None
) -> None:
    from gofer.subscriptions import base as subscription_base

    started: list[list[str]] = []

    async def fake_stream_subprocess(command: list[str], **_kwargs: Any):
        started.append(list(command))
        yield {"type": "chunk", "stream": "stdout", "text": "done\n", "returncode": None}
        yield {"type": "exit", "stream": None, "text": "", "returncode": 0}

    monkeypatch.setattr(subscription_base, "stream_subprocess", fake_stream_subprocess)

    async def step() -> Any:
        return await CodexSubscription().execute(
            prompt="hello",
            working_dir=tmp_path,
            tools=[],
            mcp_servers=[],
            env={},
            provider_settings=ResolvedProviderSettings(subscription="codex"),
        )

    assert (await step()).success
    assert socket_filter.is_loaded(started[-1])
    monkeypatch.setattr(socket_filter, "unavailable_reason", lambda *_a, **_k: "NO-FILTER")
    with pytest.raises(socket_filter.Unavailable, match="NO-FILTER"):
        await step()
    assert len(started) == 1
