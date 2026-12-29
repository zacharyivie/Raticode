"""Live check of RT Computer Use with real provider CLIs, through Raticode's own turn path.

For each provider it starts RT Computer Use's desktop service on a hidden display
(frontend/electron/tests/computer-host.cjs), opens a small window that shows a random
six-digit code drawn as pixels only, and runs one real thread turn
(gofer.ui.chat.stream_workflow_chat) with only the Computer switch on. The model passes
only if it reads the code from a screenshot, types it into the window and presses
Submit: the window then writes what was typed. A stand-in for the user answers the
on-screen approvals through the same admin route the phone uses, and every question
is recorded.

With --reaction, time the first correct click on a newly revealed square instead.
With --voice, time each of four queued live voice instructions from Rem taking it to its
first input.
See benchmarks/README.md for trial outputs and timing boundaries.

usage: .venv/bin/python benchmarks/computer_use_live.py [options] OUTDIR PROVIDER[:MODEL] ...

It uses the providers' own sign-ins and spends their allowance. Results go to
OUTDIR/<provider>[-<model>]/ (summary.json, events.jsonl, approvals.json, screen.png) and
OUTDIR/summary.json.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "src"))

from benchmarks import computer_reaction as reaction  # noqa: E402
from benchmarks import computer_voice_steps as voice_steps  # noqa: E402
from gofer.core.provider_groups import ACP_PERMISSION_MODE_PROVIDERS  # noqa: E402
from gofer.ui import chat  # noqa: E402
from gofer.ui.computer_tools import (  # noqa: E402
    ADMIN_TOKEN_ENV,
    FEATURE_ENV,
    NAME,
    SERVICE_URL_ENV,
    UNAVAILABLE,
)
from gofer.ui.desktop_grants import post, thread_owner  # noqa: E402

ELECTRON = ROOT / "frontend" / "node_modules" / "electron" / "dist" / "electron"
HOST = ROOT / "frontend" / "electron" / "tests" / "computer-host.cjs"
TARGET = ROOT / "frontend" / "electron" / "tests" / "fixtures" / "computer-target.py"
# A turn that runs longer is stopped and counted as failed.
TURN_SECONDS = float(os.environ.get("RATICODE_COMPUTER_LIVE_SECONDS", "240"))
# RATICODE_COMPUTER_LIVE_PROMPT replaces the task, e.g. to probe one provider's tools.
PROMPT = os.environ.get("RATICODE_COMPUTER_LIVE_PROMPT") or (
    "This is a test of your computer tools. Use only the computer tools: call "
    "computer_observe, find the window titled 'RT target', read the six-digit code drawn "
    "in it, click the text field below the code, type the code, then click Submit. "
    "Check the screenshot shows 'Submitted'. Reply with one line: the code you typed."
)


def own_display() -> tuple[subprocess.Popen[bytes], str]:
    """An Xvfb on a number Xvfb itself picked as free. The browser tests search upward from
    1000 and two can land on one display; a model must never see or click another test."""
    read, write = os.pipe()
    options = ["-displayfd", str(write), "-screen", "0", "1920x1080x24", "-nolisten", "tcp"]
    server = subprocess.Popen(["Xvfb", *options], pass_fds=[write], stderr=subprocess.DEVNULL)
    os.close(write)
    with os.fdopen(read) as pipe:
        number = pipe.readline().strip()
    if not number:
        raise RuntimeError("Xvfb didn't start")
    return server, f":{number}"


class Host:
    def __init__(self, out: Path) -> None:
        self.file = out / "host.json"
        self.file.unlink(missing_ok=True)
        self.display, display = own_display()
        env = {
            **os.environ,
            "RATICODE_TEST_COMPUTER_HOST_FILE": str(self.file),
            # As background-display.cjs sets for its own display: no desktop session.
            "RATICODE_TEST_BACKGROUND_DISPLAY": "1",
            "DISPLAY": display,
            "XDG_SESSION_TYPE": "x11",
            "NO_AT_BRIDGE": "1",
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=/nonexistent/raticode-test-session-bus",
        }
        for name in ("WAYLAND_DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_PID"):
            env.pop(name, None)
        electron = [str(ELECTRON), "--no-sandbox", "--disable-gpu", "--ozone-platform=x11"]
        self.process = subprocess.Popen(
            [*electron, "--password-store=basic", str(HOST)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=(out / "host.log").open("w"),
            env=env,
            text=True,
        )
        deadline = time.monotonic() + 60
        while not self.file.exists():
            if self.process.poll() is not None or time.monotonic() > deadline:
                self.process.kill()
                self.display.terminate()
                raise RuntimeError(f"The computer host didn't start; see {out / 'host.log'}")
            time.sleep(0.2)
        time.sleep(0.3)
        self.info = json.loads(self.file.read_text())

    def send(self, command: dict[str, Any]) -> dict[str, Any]:
        assert self.process.stdin and self.process.stdout
        self.process.stdin.write(json.dumps(command) + "\n")
        self.process.stdin.flush()
        response: dict[str, Any] = json.loads(self.process.stdout.readline())
        if "error" in response:
            raise RuntimeError(response["error"])
        return response

    def admin(self, payload: dict[str, Any]) -> dict[str, Any]:
        return post(
            self.info["url"] + "/admin",
            self.info["adminToken"],
            payload,
            timeout=10,
            name=NAME,
            unavailable=UNAVAILABLE,
        )

    def close(self) -> None:
        if self.process.stdin:
            self.process.stdin.close()
        try:
            self.process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.process.kill()
        self.display.terminate()
        self.display.wait(timeout=15)


def approve(host: Host, stop: threading.Event, asked: list[dict[str, Any]]) -> None:
    """Stands in for the user: allows each approval and answers Continue."""
    seen: set[str] = set()
    while not stop.is_set():
        try:
            status = host.admin({"action": "status"})
        except ValueError:
            status = {}
        for item in status.get("approvals") or []:
            if item["id"] in seen:
                continue
            seen.add(item["id"])
            value = "Continue" if item["kind"] == "question" else "allow"
            asked.append({"kind": item["kind"], "text": item["text"], "answer": value})
            host.admin({"action": "answer", "id": item["id"], "value": value})
        stop.wait(0.3)


def gof_shim(out: Path) -> Path:
    shim = out / "gof"
    shim.write_text(
        "#!/bin/sh\n"
        f'PYTHONPATH="{ROOT / "src"}" exec "{sys.executable}" -c '
        "\"import sys; sys.argv=['gof']+sys.argv[1:]; from gofer.cli.main import app; app()\" "
        '"$@"\n'
    )
    shim.chmod(0o755)
    return shim


async def turn(
    provider: str,
    model: str,
    project: Path,
    data: Path,
    reaction_start: Path | None = None,
    voice: tuple[Host, int] | None = None,
) -> list[dict[str, Any]]:
    workflow: dict[str, Any] = {
        "projectRoot": str(project),
        "projectName": "project",
        "chatThreadId": f"computer-live-{provider}-{secrets.token_hex(4)}",
        "remResources": {"shell": False, "web": False, "agents": False, "computer": True},
    }
    events = []
    prompt = PROMPT
    if reaction_start is not None:
        prompt = reaction.PROMPT
        reaction_start.touch()
    if voice is not None:
        host, seed = voice
        prompt = voice_steps.MESSAGE
        queue = {
            "owner": thread_owner(workflow),
            "instructions": voice_steps.instructions(seed),
        }
        workflow.update(remComputerVoice=True, remVoicePlan=host.send({"voice": queue})["plan"])
    async for event in chat.stream_workflow_chat(
        provider,
        model,
        [{"role": "user", "body": prompt}],
        workflow,
        working_dir=project,
        data_dir=data,
        conversation_id=workflow["chatThreadId"],
        # As a desktop thread does: Antigravity and Grok run under their own policies.
        permission_mode="cli-managed" if provider in ACP_PERMISSION_MODE_PROVIDERS else None,
    ):
        if isinstance(event, dict):
            events.append(event)
    return events


def _run_trial(
    provider: str,
    model: str,
    folder: Path,
    host: Host,
    seed: int | None = None,
    voice: bool = False,
) -> dict[str, Any]:
    project = folder / "project"
    data = folder / "data"
    project.mkdir(parents=True)
    data.mkdir()
    (project / "README.md").write_text("RT Computer Use live check\n")
    result = folder / "result.json"
    reaction_start = None
    if seed is None:
        code = f"{secrets.randbelow(900000) + 100000}"
        host.send({"target": ["/usr/bin/python3", str(TARGET), str(result), code]})
        time.sleep(2)
    else:
        script = voice_steps.__file__ if voice else reaction.__file__
        host.send({"target": ["/usr/bin/python3", script, str(result), str(seed)]})
        deadline = time.monotonic() + 10
        while not result.exists():
            if time.monotonic() >= deadline:
                raise RuntimeError("The blank reaction target did not open")
            time.sleep(0.01)
        reaction_start = None if voice else result.with_suffix(".start")
    shim = gof_shim(folder)
    chat.ensure_local_gofer_cli = lambda _data: shim  # type: ignore[assignment]
    asked: list[dict[str, Any]] = []
    stop = threading.Event()
    approver = threading.Thread(target=approve, args=(host, stop, asked), daemon=True)
    approver.start()
    started = time.monotonic()
    errors: list[str] = []
    events: list[dict[str, Any]] = []
    timed_out = False
    try:
        speaking = (host, seed) if voice and seed is not None else None
        task = turn(provider, model, project, data, reaction_start, speaking)
        events = asyncio.run(asyncio.wait_for(task, TURN_SECONDS))
    except Exception as exc:  # noqa: BLE001 - recorded in the summary
        timed_out = isinstance(exc, TimeoutError)
        errors.append(f"{type(exc).__name__}: {exc}")
    ended = time.monotonic()
    stop.set()
    computer_calls = host.send({"timings": True})["calls"]
    if voice:
        host.send({"voiceEnd": True})
    approver.join(timeout=2)
    errors.extend(str(e.get("error")) for e in events if e.get("type") == "error")
    try:
        host.send({"shot": str(folder / "screen.png")})
    except (RuntimeError, OSError, ValueError) as exc:
        errors.append(f"Final screenshot failed: {exc}")
    final: dict[str, Any] = next((e for e in reversed(events) if e.get("type") == "final"), {})
    reply = str((final.get("message") or {}).get("body") or "")
    # A call's title, or for Antigravity's "call mcp tool" its input, which names the
    # tool. Providers that only report results count once per result.
    calls = [e["trace"] for e in events if isinstance(e.get("trace"), dict)]
    traces = [t for t in calls if t.get("phase") in {"start", None}] or [
        t for t in calls if t.get("phase") == "result"
    ]
    tools = [
        str(t.get("title") or t.get("name") or "")
        + (f" {t.get('input')}" if t.get("title") == "call mcp tool" else "")
        for t in traces
    ]
    summary: dict[str, Any] = {
        "provider": provider,
        "model": model or "(provider default)",
        "reply": reply[:400],
        "seconds": round(ended - started, 1),
        "computer_calls": computer_calls,
        "computer_tool_calls": sum(1 for title in tools if "computer_" in title.lower()),
        "approvals": asked,
        "errors": errors,
    }
    if seed is None:
        typed = json.loads(result.read_text()).get("typed") if result.exists() else None
        summary.update(code=code, typed=typed, passed=typed == code, reply_has_code=code in reply)
    elif voice:
        summary.update(voice_steps.score(computer_calls, json.loads(result.read_text()), seed))
        summary["seed"] = seed
    else:
        summary["seed"] = seed
        cutoff = min(ended, started + TURN_SECONDS)
        summary.update(reaction.score(result, started, cutoff, timed_out))
    (folder / "events.jsonl").write_text("".join(json.dumps(e, default=str) + "\n" for e in events))
    (folder / "approvals.json").write_text(json.dumps(asked, indent=2))
    (folder / "summary.json").write_text(json.dumps(summary, indent=2))
    return summary


def run(
    provider: str,
    model: str,
    out: Path,
    host: Host,
    *,
    seed: int | None = None,
    trials: int = 1,
    voice: bool = False,
) -> dict[str, Any]:
    folder = out / (f"{provider}-{model.replace('/', '_')}" if model else provider)
    shutil.rmtree(folder, ignore_errors=True)
    if seed is None:
        return _run_trial(provider, model, folder, host)
    samples = [
        _run_trial(provider, model, folder / f"trial-{i + 1}", host, seed + i, voice)
        for i in range(trials)
    ]
    summary = voice_steps.summarize(samples) if voice else reaction.summarize(samples)
    summary["trials"] = samples
    (folder / "summary.json").write_text(json.dumps(summary, indent=2))
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Live RT Computer Use check. Uses provider allowance.", allow_abbrev=False
    )
    parser.add_argument("--reaction", action="store_true", help="time clicks on a new square")
    parser.add_argument("--voice", action="store_true", help="time queued live voice instructions")
    parser.add_argument("--seed", type=int, help="first seed (default 0)")
    parser.add_argument("--trials", type=int, help="turns per selection (default 1)")
    parser.add_argument("outdir", type=Path)
    parser.add_argument("providers", nargs="+", metavar="PROVIDER[:MODEL]")
    args = parser.parse_args()
    if args.reaction and args.voice:
        parser.error("--reaction and --voice are separate runs")
    timed = args.reaction or args.voice
    if not timed and (args.seed is not None or args.trials is not None):
        parser.error("--seed and --trials require --reaction or --voice")
    if args.trials is not None and args.trials < 1:
        parser.error("--trials must be positive")
    seed = (args.seed or 0) if timed else None
    out = args.outdir.resolve()
    out.mkdir(parents=True, exist_ok=True)
    os.environ[FEATURE_ENV] = "1"
    host = Host(out)
    os.environ[SERVICE_URL_ENV] = host.info["url"]
    os.environ[ADMIN_TOKEN_ENV] = host.info["adminToken"]
    results = []
    try:
        for item in args.providers:
            provider, _, model = item.partition(":")
            summary = run(
                provider, model, out, host, seed=seed, trials=args.trials or 1, voice=args.voice
            )
            if timed:
                print(json.dumps({k: v for k, v in summary.items() if k != "trials"}), flush=True)
            else:
                keys = ("provider", "passed", "typed", "code", "seconds", "errors")
                print(json.dumps({k: summary[k] for k in keys}), flush=True)
            results.append(summary)
    finally:
        host.close()
    (out / "summary.json").write_text(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
