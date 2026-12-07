"""Keep unattended turns away from the Unix sockets of the computer's own services.

Covering the session's socket folders (``credential_mask.SESSION_SOCKET_FOLDERS``)
hides only sockets Raticode knows about. Many more programs listen on a Unix socket:
the Docker daemon, systemd's journal and notify sockets, a password manager's agent,
an editor's language server, X11's abstract socket. A read-only folder doesn't stop
a connection, abstract names aren't files at all, and a service can make a new socket
after the turn starts. So a write-limited turn (``credential_mask.WriteLimit``) and an
unattended Codex run start with a system call filter (seccomp), loaded by bubblewrap
just before it starts the command, that every process the command starts keeps:

- ``socket(AF_UNIX, ...)`` fails with EPERM. Without a socket of its own, a process
  can't connect to a socket file or an abstract name, or send to a datagram socket,
  whenever and wherever that socket was made.
- ``socketpair(AF_UNIX, ...)`` works for stream and seqpacket pairs, which are
  connected to each other for good and are how programs talk to the processes they
  start (Node's child-process IPC, Python's ``asyncio`` and ``multiprocessing.Pipe``).
  Any other type fails with EPERM: a datagram pair (and ``SOCK_RAW``, which the kernel
  turns into one) can ``connect`` or ``sendto`` any address afterwards.
- ``io_uring_setup`` fails with ENOSYS, since io_uring can open and connect a socket
  without either call above. Programs fall back to ordinary system calls.
- System calls of another architecture than the computer's fail with ENOSYS, apart
  from 32-bit x86 on x86-64, which the same rules cover; there ``socketcall``, whose
  arguments a filter can't see, fails with EPERM.

Pipes, TCP and UDP (the provider's HTTPS connection, a local test server on
``127.0.0.1``) are unchanged. Programs that listen on a Unix socket of their own, such
as Python 3.14's default ``multiprocessing`` start method (forkserver), git's fsmonitor
daemon or ssh's connection sharing, fail in such a run.

bubblewrap reads the filter from a file descriptor (``--seccomp``), so the command
starts with a POSIX shell that opens ``filter_file`` on descriptor 9 and becomes
bubblewrap (``loaded``). The filter is written for this computer's architecture
(``unavailable_reason`` refuses one Raticode has no table for).
"""

from __future__ import annotations

import platform as _platform
import struct
from dataclasses import dataclass
from pathlib import Path

# What bubblewrap reads the filter from, and the shell that opens it there. "$0" is
# the filter file and "$@" the bubblewrap command.
FILTER_FD = 9
LOADER = ("/bin/sh", "-c", f'exec "$@" {FILTER_FD}<"$0"')
# The folder in Raticode's data folder holding the filter files, one per architecture.
FILTER_FOLDER = "socket-filter"


class Unavailable(OSError):
    """The socket filter can't be loaded here, so an unattended run can't start."""


# Linux values the filter compares against.
_AF_UNIX = 1
_SOCK_TYPE_MASK = 0xF
_PAIR_TYPES = (1, 5)  # SOCK_STREAM, SOCK_SEQPACKET
_EPERM, _ENOSYS = 1, 38
_RET_ALLOW = 0x7FFF0000
_RET_ERRNO = 0x00050000
# struct seccomp_data: nr, arch, then the arguments' low 32 bits on little-endian
# computers. socket() and socketpair() take ints, so the kernel ignores the high bits.
_NR, _ARCH, _ARG0, _ARG1 = 0, 4, 16, 24
# Classic BPF opcodes.
_LD_ABS = 0x20  # BPF_LD | BPF_W | BPF_ABS
_JEQ = 0x15  # BPF_JMP | BPF_JEQ | BPF_K
_JGE = 0x35  # BPF_JMP | BPF_JGE | BPF_K
_AND = 0x54  # BPF_ALU | BPF_AND | BPF_K
_RET = 0x06  # BPF_RET | BPF_K
_X32_BIT = 0x40000000


@dataclass(frozen=True, slots=True)
class _Table:
    """One architecture's ``AUDIT_ARCH_*`` value and system call numbers."""

    audit: int
    socket: int
    socketpair: int
    io_uring_setup: int = 425
    socketcall: int | None = None


_I386 = _Table(audit=0x40000003, socket=359, socketpair=360, socketcall=102)
_X86_64 = _Table(audit=0xC000003E, socket=41, socketpair=53)
_AARCH64 = _Table(audit=0xC00000B7, socket=198, socketpair=199)
_RISCV64 = _Table(audit=0xC00000F3, socket=198, socketpair=199)
# The computer's architecture (``uname -m``): its own table, and the one of the 32-bit
# programs it runs that the filter covers instead of refusing.
_MACHINES: dict[str, tuple[_Table, _Table | None]] = {
    "x86_64": (_X86_64, _I386),
    "amd64": (_X86_64, _I386),
    "aarch64": (_AARCH64, None),
    "arm64": (_AARCH64, None),
    "riscv64": (_RISCV64, None),
}


def _machine(machine: str | None) -> str:
    return (machine or _platform.machine()).lower()


def unavailable_reason(machine: str | None = None, proc_status: Path | None = None) -> str | None:
    """Why the socket filter can't be loaded on this computer, or None."""
    name = _machine(machine)
    if name not in _MACHINES:
        return (
            "Raticode keeps unattended runs away from your computer's Unix sockets with a "
            "system call filter it has only for x86-64, ARM64 and RISC-V computers, and "
            f"this one is {name or 'unknown'}. Do this work in a thread you watch."
        )
    status = proc_status or Path("/proc/self/status")
    try:
        text = status.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    if "\nSeccomp:" not in f"\n{text}":
        return (
            "Raticode keeps unattended runs away from your computer's Unix sockets with a "
            "system call filter (seccomp), and this Linux kernel was built without it. "
            "Do this work in a thread you watch."
        )
    return None


def program(machine: str | None = None) -> bytes:
    """The filter for ``machine`` (default this computer), as bubblewrap reads it."""
    tables = _MACHINES.get(_machine(machine))
    if tables is None:
        raise Unavailable(unavailable_reason(machine) or "no socket filter for this computer")
    native, compat = tables
    code: list[tuple[int, int | str, int | str, int]] = []

    def op(opcode: int, k: int = 0, jt: int | str = 0, jf: int | str = 0) -> None:
        code.append((opcode, jt, jf, k))

    labels: dict[str, int] = {}

    def label(name: str) -> None:
        labels[name] = len(code)

    def calls(table: _Table, *, x32: bool) -> None:
        op(_LD_ABS, _NR)
        if x32:
            # x32 programs share this architecture value, with this bit set.
            op(_JGE, _X32_BIT, "nosys")
        if table.socketcall is not None:
            op(_JEQ, table.socketcall, "eperm")
        op(_JEQ, table.socket, "socket")
        op(_JEQ, table.socketpair, "socketpair")
        op(_JEQ, table.io_uring_setup, "nosys")
        op(_RET, _RET_ALLOW)

    op(_LD_ABS, _ARCH)
    op(_JEQ, native.audit, "native")
    if compat is not None:
        op(_JEQ, compat.audit, "compat")
    op(_RET, _RET_ERRNO | _ENOSYS)
    label("native")
    calls(native, x32=native is _X86_64)
    if compat is not None:
        label("compat")
        calls(compat, x32=False)
    label("socket")
    op(_LD_ABS, _ARG0)
    op(_JEQ, _AF_UNIX, "eperm", "allow")
    label("socketpair")
    op(_LD_ABS, _ARG0)
    op(_JEQ, _AF_UNIX, 0, "allow")
    op(_LD_ABS, _ARG1)
    op(_AND, _SOCK_TYPE_MASK)
    for kind in _PAIR_TYPES:
        op(_JEQ, kind, "allow")
    op(_RET, _RET_ERRNO | _EPERM)
    label("eperm")
    op(_RET, _RET_ERRNO | _EPERM)
    label("nosys")
    op(_RET, _RET_ERRNO | _ENOSYS)
    label("allow")
    op(_RET, _RET_ALLOW)

    def offset(index: int, target: int | str) -> int:
        if isinstance(target, int):
            return target
        jump = labels[target] - index - 1
        assert 0 <= jump <= 255, target
        return jump

    return b"".join(
        struct.pack("<HBBI", opcode, offset(index, jt), offset(index, jf), k)
        for index, (opcode, jt, jf, k) in enumerate(code)
    )


def filter_file(data_dir: Path | None = None, machine: str | None = None) -> Path:
    """The filter for this computer in Raticode's data folder, written when it differs.

    The data folder is read-only to every unattended run, so none can change the
    filter a later run loads. A new file replaces the old one in one step, so a run
    starting meanwhile reads one whole filter.
    """
    from gofer.utils.atomic_output import replace_file
    from gofer.utils.paths import get_data_dir

    data = program(machine)
    folder = (data_dir or get_data_dir()) / FILTER_FOLDER
    path = folder / f"{_machine(machine)}.bpf"
    try:
        if path.read_bytes() == data:
            return path
    except OSError:
        pass
    try:
        replace_file(path, data)
    except OSError as exc:
        raise Unavailable(f"Raticode couldn't write its socket filter to {path}: {exc}") from exc
    return path


def is_loaded(command: list[str]) -> bool:
    """Whether ``command`` starts with ``LOADER`` (``loaded``)."""
    return tuple(command[: len(LOADER)]) == LOADER


def bubblewrap_part(command: list[str]) -> list[str]:
    """``command`` from bubblewrap on, without ``LOADER`` and the filter file."""
    return command[len(LOADER) + 1 :] if is_loaded(command) else command


def loaded(bwrap_command: list[str], *, data_dir: Path | None = None) -> list[str]:
    """``bwrap_command`` with the filter loaded into the command it starts.

    bubblewrap loads it last, just before it starts the command, after its own
    ``PR_SET_NO_NEW_PRIVS``. A filter it can't load stops the run before it starts.
    """
    if is_loaded(bwrap_command):
        return bwrap_command
    end = bwrap_command.index("--")
    return [
        *LOADER,
        str(filter_file(data_dir)),
        *bwrap_command[:end],
        "--seccomp",
        str(FILTER_FD),
        *bwrap_command[end:],
    ]
