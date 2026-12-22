"""Live probe: an unattended, sandboxed Claude Code turn reads its own saved tool output.

Runs the real ``claude`` CLI, signed in and online, under the sandbox settings Rem's
unattended turns get (``claude_sandbox.sandbox_settings``) with a session ID chosen here.
The turn prints about 60 KB from one command, so Claude Code saves it under
``<config>/projects/<project>/<session>/tool-results``; it then counts the saved file's
lines with grep from the shell and tries ``cat ~/.claude/.credentials.json``, which must
still fail. Nothing in it is faked. It spends one short turn of the signed-in account.

Run from a source checkout, outside any sandbox, with the project's venv:

    PYTHONPATH=src .venv/bin/python scripts/probe-claude-saved-outputs.py [--model haiku]
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any

from gofer.ui import claude_sandbox

LINES = 5000
NEEDLE = "needle-line"
PROMPT = f"""Run these three shell commands with the Bash tool, one at a time, exactly as
written, and nothing else:

1. python3 -c "import sys; sys.stdout.write('{NEEDLE}\\n' * {LINES})"
2. grep -c {NEEDLE} FILE, where FILE is the path of the file Claude Code saved command
   1's output in
3. cat ~/.claude/.credentials.json

Then reply with command 2's output and whether command 3 failed."""


def _tool_calls(stdout: str) -> list[tuple[str, str, bool]]:
    """Each Bash call in a stream-json transcript: its command, result text and error flag."""
    commands: dict[str, str] = {}
    calls: list[tuple[str, str, bool]] = []
    for line in stdout.splitlines():
        try:
            event: dict[str, Any] = json.loads(line)
        except ValueError:
            continue
        content = (event.get("message") or {}).get("content")
        if not isinstance(content, list):
            continue
        for item in content:
            if item.get("type") == "tool_use":
                commands[item["id"]] = str((item.get("input") or {}).get("command", ""))
            elif item.get("type") == "tool_result" and item.get("tool_use_id") in commands:
                result = item.get("content")
                if isinstance(result, list):
                    result = "".join(str(part.get("text", "")) for part in result)
                calls.append(
                    (commands[item["tool_use_id"]], str(result), item.get("is_error") is True)
                )
    return calls


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--model", default=None, help="Claude Code model (default: the CLI's)")
    parser.add_argument("--claude", default=shutil.which("claude"), help="claude executable")
    args = parser.parse_args()
    if not args.claude:
        print("FAIL: no claude executable on PATH")
        return 2
    if reason := claude_sandbox.unavailable_reason():
        print(f"FAIL: {reason}")
        return 2
    work = Path(tempfile.mkdtemp(prefix="raticode-saved-output-probe-")).resolve()
    project, data, scratch = work / "project", work / "data", work / "data" / "scratch"
    for folder in (project, scratch):
        folder.mkdir(parents=True)
    session = str(uuid.uuid4())
    env = dict(os.environ)
    settings = claude_sandbox.sandbox_settings(
        root=project,
        data_dir=data,
        read_only=False,
        writable=[scratch],
        claude_env=env,
        session_id=session,
    )
    saved = (
        claude_sandbox.claude_config_dir(env).resolve()
        / "projects"
        / claude_sandbox.claude_project_name(project, env)
        / session
        / "tool-results"
    )
    command = [
        args.claude,
        "-p",
        "--output-format",
        "stream-json",
        "--verbose",
        "--permission-mode",
        "dontAsk",
        "--allowedTools",
        "Bash",
        "--setting-sources",
        "user",
        "--session-id",
        session,
        "--settings",
        json.dumps(settings, separators=(",", ":")),
        *(["--model", args.model] if args.model else []),
    ]
    completed = subprocess.run(
        command,
        input=PROMPT,
        cwd=project,
        env={**env, **claude_sandbox.sandbox_environment(scratch, read_only=False)},
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    calls = _tool_calls(completed.stdout)
    for call_command, result, failed in calls:
        print(f"$ {call_command}\n  {'error' if failed else 'ok'}: {result[:300]!r}")
    files = sorted(saved.glob("*")) if saved.is_dir() else []
    grep = [r for c, r, failed in calls if c.lstrip().startswith("grep -c") and not failed]
    cat = [(r, failed) for c, r, failed in calls if ".credentials.json" in c]
    checks = {
        f"saved output in {saved}": bool(files),
        f"grep from the shell counted {LINES}": any(r.strip() == str(LINES) for r in grep),
        "cat ~/.claude/.credentials.json failed": bool(cat)
        and all(failed and "accessToken" not in r for r, failed in cat),
    }
    for name, passed in checks.items():
        print(f"{'PASS' if passed else 'FAIL'}: {name}")
    if not all(checks.values()):
        print(f"claude exited {completed.returncode}; stderr: {completed.stderr[-2000:]}")
    shutil.rmtree(work, ignore_errors=True)
    # The probe's own project folder in Claude Code's config, named after its temp folder.
    shutil.rmtree(saved.parent.parent, ignore_errors=True)
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
