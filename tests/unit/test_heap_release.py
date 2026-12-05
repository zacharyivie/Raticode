"""The backend gives memory it freed back to the system instead of leaving it to swap."""

from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
from pathlib import Path

import pytest

from gofer.core import heap_release

SOURCE = Path(__file__).resolve().parents[2] / "src"

glibc_only = pytest.mark.skipif(
    not sys.platform.startswith("linux") or platform.libc_ver()[0] != "glibc",
    reason="glibc's allocator only",
)

# Rem's startup recovery as it was: fetchall() every run body, then decode each one.
# 300 distinct runs of about 440 KB, like the average run in a real 1.9 GB database.
WORKLOAD = """
import gc, json, sqlite3, sys
from gofer.core import heap_release

def resident_mb():
    for line in open("/proc/self/status"):
        if line.startswith("VmRSS"):
            return int(line.split()[1]) // 1024

mode, path = sys.argv[1], sys.argv[2]
if mode == "backend":
    stop = heap_release.start_heap_release(interval=3600)
db = sqlite3.connect(path)
db.execute("CREATE TABLE runs(id INTEGER PRIMARY KEY, body TEXT)")
traces = [{"text": "x" * 200, "n": i} for i in range(2000)]
db.executemany(
    "INSERT INTO runs(body) VALUES(?)",
    [(json.dumps({"id": i, "worker_traces": traces}),) for i in range(300)],
)
db.commit()
db.close()
db = sqlite3.connect(path)
gc.collect()
before = resident_mb()
for row in db.execute("SELECT body FROM runs").fetchall():
    run = json.loads(row[0])
del row, run
gc.collect()
kept = resident_mb() - before
if mode == "trim":
    heap_release.release_freed_memory()
print(json.dumps({"kept": kept, "after": resident_mb() - before}))
"""


def kept_after_reading(tmp_path: Path, mode: str) -> dict[str, int]:
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join([str(SOURCE), os.environ.get("PYTHONPATH", "")]),
    }
    done = subprocess.run(
        [sys.executable, "-c", WORKLOAD, mode, str(tmp_path / f"{mode}.sqlite3")],
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
        check=True,
    )
    found: dict[str, int] = json.loads(done.stdout.strip().splitlines()[-1])
    return found


@glibc_only
def test_run_records_the_backend_read_and_freed_go_back_to_the_system(tmp_path: Path):
    # Without it, glibc keeps the freed records: about the 130 MB just read.
    plain = kept_after_reading(tmp_path, "plain")
    assert plain["kept"] >= 60, plain
    backend = kept_after_reading(tmp_path, "backend")
    assert backend["kept"] <= 20, backend


@glibc_only
def test_a_trim_returns_the_free_pages_left_in_the_heap(tmp_path: Path):
    trimmed = kept_after_reading(tmp_path, "trim")
    assert trimmed["kept"] >= 60, trimmed
    assert trimmed["after"] <= 20, trimmed


def test_other_platforms_are_left_as_they_are(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(heap_release.sys, "platform", "darwin")
    assert heap_release.keep_large_blocks_returnable() is False
    assert heap_release.release_freed_memory() is False
    stop = heap_release.start_heap_release(interval=0.01)
    stop()
