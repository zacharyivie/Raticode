"""Compare what Rem retrieves for a chat reply between two revisions, message by message.

    python benchmarks/rem_retrieval.py --old SRC COPY --new SRC COPY [--messages N] [--skip N]

Each SRC is a revision's ``src`` folder and each COPY a private copy of a data folder of
its own, holding ``rem-home.sqlite3`` and, for Second Brain searches,
``second-brains/library.sqlite3``. Never name the live folder: the store is opened for
writing, and a chat message and a thread are saved again before each reply, as live use
does.

Both revisions run in a process of their own and answer the same message right after each
other, the first one changing every time, so a busy computer slows both. Each of the
newest user messages gets the reads a reply makes:

- ``first``: a process's first recall, before anything is cached in it. Measured once.
- ``reply``: recall (``RemRecall.gather`` as ``ReplyPrompt`` asks for it) after a chat
  message and a worker's thread were saved.
- ``again``: the same recall with nothing saved since.
- ``brain``: the Second Brain search, on the first brain with passages.

It prints JSON: median wall and CPU seconds for each, the median and a bootstrapped 95%
interval of the paired wall ratio new/old, the samples, and how many results were the
same. It never prints message text.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import statistics
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any


def serve(folder: Path, count: int, skip: int) -> None:
    """Answer lines of ``READ PLACE`` on stdin with the time and digest of that read."""
    from gofer.ui.brain_library import BrainLibrary
    from gofer.ui.rem_home_recall import Recall, RemRecall
    from gofer.ui.rem_home_store import RemHomeStore

    store = RemHomeStore(folder)
    with store.read() as db:
        messages = [
            row[0]
            for row in db.execute(
                "SELECT json_extract(body, '$.body') FROM messages WHERE "
                "json_extract(body, '$.role')='user' AND length(json_extract(body, '$.body'))>8 "
                "ORDER BY seq DESC LIMIT ? OFFSET ?",
                (count, skip),
            )
        ]
        roots = db.execute("SELECT DISTINCT json_extract(body, '$.recipe.project_dir') FROM runs")
        projects = [{"root": row[0]} for row in roots if row[0]]
        newest = db.execute(
            "SELECT config FROM run_internals WHERE config IS NOT NULL ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
    # Every project and the newest run's brains, so permissions hide what they hide live.
    config = {"projects": projects, "brain": json.loads(newest[0]).get("brain") if newest else {}}
    library = brain = None
    if (folder / "second-brains" / "library.sqlite3").exists():
        # Without its background check: that indexes the brain's real folder, which the copy
        # still names, and writes brain.json there.
        library = BrainLibrary(folder, start=False)
        with library.connect() as db:
            row = db.execute("SELECT brain FROM passages LIMIT 1").fetchone()
        brain = row[0] if row else None

    def recall(text: str) -> Any:
        reader = RemRecall(store, config)
        return reader.gather(Recall(), text, brief_notices=True, focused=True)

    def search(text: str) -> Any:
        if library is None or brain is None:
            return None
        return library.search({"brainIds": [brain], "query": text, "mode": "exact", "plain": True})

    def save_as_live_use_does() -> None:
        with store.connect() as db:
            for table, key in (("messages", "seq"), ("threads", "rowid")):
                newest = f"(SELECT max({key}) FROM {table})"
                db.execute(f"UPDATE {table} SET body=body WHERE {key}={newest}")

    reads: dict[str, Callable[[str], Any]] = {
        "first": recall,
        "reply": recall,
        "again": recall,
        "brain": search,
    }
    print(json.dumps(len(messages)), flush=True)
    for line in sys.stdin:
        name, place = line.split()
        if name == "reply":
            save_as_live_use_does()
        wall, cpu = time.perf_counter(), time.process_time()
        found = reads[name](messages[int(place)])
        took = [time.perf_counter() - wall, time.process_time() - cpu]
        digest = hashlib.sha256(json.dumps(found, sort_keys=True).encode()).hexdigest()
        print(json.dumps([*took, digest]), flush=True)


def interval(ratios: list[float]) -> list[float]:
    """A bootstrapped 95% interval of the median, the same for the same samples."""
    chance = random.Random(1)
    medians = sorted(statistics.median(chance.choices(ratios, k=len(ratios))) for _ in range(4000))
    return [round(medians[100], 3), round(medians[3899], 3)]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--old", nargs=2, type=Path, metavar=("SRC", "COPY"))
    parser.add_argument("--new", nargs=2, type=Path, metavar=("SRC", "COPY"))
    parser.add_argument("--messages", type=int, default=12)
    parser.add_argument("--skip", type=int, default=0, help="leave out the newest messages")
    parser.add_argument("--serve", type=Path, help=argparse.SUPPRESS)
    options = parser.parse_args()
    if options.serve:
        serve(options.serve, options.messages, options.skip)
        return
    if not options.old or not options.new:
        parser.error("name both --old and --new")
    sides = []
    for source, copy in (options.old, options.new):
        command = [sys.executable, __file__, "--serve", str(copy)]
        command += ["--messages", str(options.messages), "--skip", str(options.skip)]
        sides.append(
            subprocess.Popen(
                command,
                env={**os.environ, "PYTHONPATH": str(source)},
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
            )
        )

    def ask(side: int, name: str, place: int) -> tuple[float, float, str]:
        process = sides[side]
        assert process.stdin and process.stdout
        process.stdin.write(f"{name} {place}\n")
        process.stdin.flush()
        wall, cpu, digest = json.loads(process.stdout.readline())
        return wall, cpu, digest

    count = min(json.loads(side.stdout.readline()) for side in sides if side.stdout)
    samples: dict[str, list[list[list[float]]]] = {}
    same = total = 0
    for place in range(-1, count):
        # The first message is asked twice: once cold, then like the rest.
        for name in ["first"] if place < 0 else ["reply", "again", "brain"]:
            order = (0, 1) if place % 2 else (1, 0)
            found = {side: ask(side, name, max(place, 0)) for side in order}
            samples.setdefault(name, []).append(
                [[round(value, 4) for value in found[side][:2]] for side in (0, 1)]
            )
            same += found[0][2] == found[1][2]
            total += 1
    for side in sides:
        side.communicate()
    result: dict[str, Any] = {"messages": count, "same_results": f"{same} of {total}"}
    if hasattr(os, "getloadavg"):
        result["load"] = round(os.getloadavg()[0], 1)
    for name, pairs in samples.items():
        ratios = [new[0] / old[0] for old, new in pairs]
        result[name] = {
            f"{side}_{unit}_s": round(statistics.median(pair[at][of] for pair in pairs), 3)
            for at, side in enumerate(("old", "new"))
            for of, unit in enumerate(("wall", "cpu"))
        }
        result[name]["wall_ratio"] = round(statistics.median(ratios), 3)
        if len(ratios) > 1:
            result[name]["wall_ratio_95"] = interval(ratios)
    print(json.dumps({**result, "samples": samples}))


if __name__ == "__main__":
    main()
