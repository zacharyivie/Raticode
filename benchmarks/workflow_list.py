"""Time the workflow list the desktop window reads at launch and every 2 seconds after.

Each sample starts the real backend as Electron does (``ui serve --port 0``), asks for
``/api/workflows`` as soon as it is ready, then reads it every 2 seconds as the window
does. Meanwhile a second client asks for ``/api/health`` every 25 ms, to show how long
any other request waits while the list is made.

Usage, from the repository root on Linux:

    .venv/bin/python benchmarks/workflow_list.py --before SRC [--data DATA_FOLDER]
        [--workflows N] [--pairs N] [--polls N] [--output FILE]

``--before`` is the ``src`` folder of another checkout of this repository. Runs alternate
which side goes first, and the probe fails unless both sides answer with the same list.
``--data`` reads the registry of a real data folder and copies only the workflow files it
names, so nothing in that folder or its projects is written. Without it the probe makes
N workflows from the installed starters, one in eight of them broken. The output holds
timings and counts, never names or paths.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

REPOSITORY = Path(__file__).resolve().parents[1]
READY = "GOFER_UI_READY "
START = "from gofer.cli.main import app; app()"
POLL_SECONDS = 2.0
PROBE_SECONDS = 0.025
# Longer than workflow_summaries.SETTLED_SECONDS, so files the probe just wrote count as
# unchanged, as a user's workflows do.
SETTLE_SECONDS = 3.0


def copy_registered(data: Path, scratch: Path) -> int:
    """Copy a real registry's workflow files into scratch projects and register those."""
    registry = json.loads((data / "radish" / "workspace-registry.json").read_text("utf-8"))
    projects: dict[str, Path] = {}
    for item in registry["workflows"]:
        old_project = Path(item["project_root"])
        project = projects.setdefault(
            item["project_root"], scratch / "projects" / f"project-{len(projects)}"
        )
        project.mkdir(parents=True, exist_ok=True)
        source = Path(item["entrypoint"])
        for field in ("workflow_root", "entrypoint"):
            item[field] = str(project / Path(item[field]).relative_to(old_project))
        item["project_root"] = str(project)
        if source.is_file() and not source.is_symlink():
            target = Path(item["entrypoint"])
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
    return write_registry(scratch, registry["workflows"])


def generate(count: int, scratch: Path) -> int:
    rattish = REPOSITORY / "rattish"
    starters = sorted((rattish / "starters").glob("*/workflow.rattish"))
    sources = [*starters, rattish / "conformance" / "invalid" / "break-route" / "workflow.rattish"]
    project = scratch / "projects" / "generated"
    workflows = []
    for number in range(count):
        root = project / ".raticode" / f"workflow-{number}"
        root.mkdir(parents=True)
        shutil.copyfile(sources[number % len(sources)], root / "workflow.rattish")
        workflows.append(
            {
                "id": f"workflow-{number}",
                "name": f"Workflow {number}",
                "project_root": str(project),
                "workflow_root": str(root),
                "entrypoint": str(root / "workflow.rattish"),
                "created_at": "2026-12-22T00:00:00+00:00",
            }
        )
    return write_registry(scratch, workflows)


def write_registry(scratch: Path, workflows: list[dict[str, Any]]) -> int:
    path = scratch / "data" / "radish" / "workspace-registry.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"registry_version": 1, "workflows": workflows}), "utf-8")
    return len(workflows)


class Backend:
    """One backend process over the scratch data folder, stopped on exit."""

    def __init__(self, source: Path, scratch: Path) -> None:
        home = scratch / "home"
        home.mkdir(exist_ok=True)
        started = time.perf_counter()
        self.process = subprocess.Popen(
            [sys.executable, "-c", START, "ui", "serve", "--port", "0"]
            + ["--data-dir", str(scratch / "data")],
            env={
                "PATH": os.environ["PATH"],
                "HOME": str(home),
                "PYTHONPATH": str(source),
                "GOFER_DATA_DIR": str(scratch / "data"),
                "GOFER_UI_EMIT_READY_TOKEN": "1",
            },
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        assert self.process.stdout is not None
        for line in self.process.stdout:
            if line.startswith(READY):
                break
        else:
            raise RuntimeError("The backend stopped before it was ready")
        self.ready_ms = (time.perf_counter() - started) * 1000
        ready = json.loads(line[len(READY) :])
        self.base = f"http://127.0.0.1:{ready['port']}"
        self.token = ready["apiToken"]

    def get(self, path: str) -> tuple[float, bytes]:
        request = urllib.request.Request(self.base + path, headers={"X-Gofer-UI-Token": self.token})
        started = time.perf_counter()
        with urllib.request.urlopen(request, timeout=120) as response:
            body = response.read()
        return (time.perf_counter() - started) * 1000, body

    def cpu_ms(self) -> float:
        fields = Path(f"/proc/{self.process.pid}/stat").read_text("utf-8").rsplit(")", 1)[1]
        ticks = sum(int(value) for value in fields.split()[11:13])
        return ticks * 1000 / os.sysconf("SC_CLK_TCK")

    def __enter__(self) -> Backend:
        return self

    def __exit__(self, *_exc: object) -> None:
        # Stopping in order takes 3 s and the folder is thrown away.
        self.process.kill()
        self.process.wait()


def sample(source: Path, scratch: Path, polls: int) -> tuple[dict[str, float], Any]:
    with Backend(source, scratch) as backend:
        waits: list[float] = []
        stop = threading.Event()

        def probe() -> None:
            while not stop.is_set():
                waits.append(backend.get("/api/health")[0])
                stop.wait(PROBE_SECONDS)

        other = threading.Thread(target=probe)
        other.start()
        try:
            cpu = backend.cpu_ms()
            first_ms, body = backend.get("/api/workflows")
            first_cpu = backend.cpu_ms() - cpu
            launch_waits = list(waits)
            waits.clear()
            cpu, polled = backend.cpu_ms(), []
            for _ in range(polls):
                started = time.perf_counter()
                polled.append(backend.get("/api/workflows"))
                time.sleep(max(0.0, POLL_SECONDS - (time.perf_counter() - started)))
            poll_cpu = (backend.cpu_ms() - cpu) / polls
        finally:
            stop.set()
            other.join()
        # Compared parsed: a list made by compiling may order an input's schema keys
        # differently from one read back from a compiled file.
        answer = json.loads(body)
        if any(json.loads(again) != answer for _, again in polled):
            raise RuntimeError("The list changed between polls")
        return {
            "ready_ms": backend.ready_ms,
            "first_list_ms": first_ms,
            "first_list_cpu_ms": first_cpu,
            "other_request_worst_ms_at_launch": max(launch_waits, default=0.0),
            "poll_ms": statistics.median(ms for ms, _ in polled),
            "cpu_ms_per_poll_interval": poll_cpu,
            "other_request_p95_ms_while_polling": statistics.quantiles(waits, n=20)[-1],
            "other_request_worst_ms_while_polling": max(waits),
        }, answer


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--before", type=Path, required=True)
    parser.add_argument("--data", type=Path)
    parser.add_argument("--workflows", type=int, default=100)
    parser.add_argument("--pairs", type=int, default=3)
    parser.add_argument("--polls", type=int, default=2)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    sides = {"before": args.before.resolve(), "after": REPOSITORY / "src"}
    samples: dict[str, list[dict[str, float]]] = {"before": [], "after": []}
    with tempfile.TemporaryDirectory(prefix="raticode-workflow-list-") as folder:
        scratch = Path(folder).resolve()
        registered = (
            copy_registered(args.data, scratch) if args.data else generate(args.workflows, scratch)
        )
        time.sleep(SETTLE_SECONDS)
        # Compile everything once, as an earlier run of the app would have.
        answers = {side: sample(source, scratch, 1)[1] for side, source in sides.items()}
        for pair in range(args.pairs):
            for side in ("before", "after") if pair % 2 == 0 else ("after", "before"):
                figures, answers[side] = sample(sides[side], scratch, args.polls)
                samples[side].append(figures)
                if answers["before"] != answers["after"]:
                    raise RuntimeError("The two sides list different workflows")
            print(f"pair {pair + 1} of {args.pairs}", file=sys.stderr, flush=True)
    listed = answers["after"]["workflows"]
    result = {
        "registered": registered,
        "listed": len(listed),
        "broken": sum(item["invalid"] for item in listed),
        "pairs": args.pairs,
        "same_answers": True,
        "median": {
            name: {
                side: round(statistics.median(item[name] for item in samples[side]), 1)
                for side in sides
            }
            for name in samples["before"][0]
        },
        "samples": {
            side: [{name: round(value, 1) for name, value in item.items()} for item in items]
            for side, items in samples.items()
        },
    }
    print(json.dumps(result["median"], indent=2))
    if args.output:
        args.output.write_text(json.dumps(result, indent=2) + "\n", "utf-8")


if __name__ == "__main__":
    main()
