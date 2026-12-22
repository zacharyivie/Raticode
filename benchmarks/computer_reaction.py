"""Hidden Tk target and scoring for computer_use_live.py --reaction."""

from __future__ import annotations

import json
import random
import sys
import time
from pathlib import Path
from statistics import median, quantiles
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import tkinter as tk

WIDTH, HEIGHT = 640, 420
SIZE = 80
MARGIN = 24
PROMPT = (
    "Use only the computer tools. Observe the window titled 'RT target'. It starts "
    "blank. Keep observing until a blue square appears, then left-click it once as "
    "quickly as possible. It turns green on success. Reply with one line."
)


def prepare(canvas: tk.Canvas, result: Path, seed: int) -> None:
    rng = random.Random(seed)
    x = rng.randint(MARGIN, WIDTH - MARGIN - SIZE)
    y = rng.randint(MARGIN, HEIGHT - MARGIN - SIZE)
    events: list[tuple[str, float]] = []
    square: int | None = None

    def save() -> None:
        # The runner can read this while the target is still accepting input.
        temp = result.with_suffix(".tmp")
        temp.write_text(json.dumps({"x": x, "y": y, "size": SIZE, "events": events}))
        temp.replace(result)

    def click(event: tk.Event[tk.Canvas]) -> None:
        now = time.monotonic()
        if square is None:
            kind = "early"
        elif x <= event.x < x + SIZE and y <= event.y < y + SIZE:
            kind = "hit"
            canvas.unbind("<Button-1>")
            canvas.itemconfigure(square, fill="#15803d")
        else:
            kind = "miss"
        events.append((kind, now))
        save()

    def reveal() -> None:
        nonlocal square
        square = canvas.create_rectangle(x, y, x + SIZE, y + SIZE, fill="#1d4ed8", outline="")
        canvas.update_idletasks()
        events.append(("reveal", time.monotonic()))
        save()

    def wait_for_turn() -> None:
        if result.with_suffix(".start").exists():
            canvas.after(1000, reveal)
        else:
            canvas.after(10, wait_for_turn)

    canvas.bind("<Button-1>", click)
    save()  # The blank window is ready.
    wait_for_turn()


def score(result: Path, started: float, cutoff: float, timed_out: bool) -> dict[str, Any]:
    target = json.loads(result.read_text())
    reveal = hit = None
    early = misses = 0
    for kind, when in target.pop("events"):
        if not started <= when <= cutoff:
            continue
        if kind == "early":
            early += 1
        elif kind == "miss":
            misses += 1
        elif kind == "reveal":
            reveal = when
        elif kind == "hit":
            hit = when
            break
    return {
        "target": target,
        "reveal_ms": round((reveal - started) * 1000, 3) if reveal is not None else None,
        "correct_click_ms": round((hit - started) * 1000, 3) if hit is not None else None,
        "reaction_ms": round((hit - reveal) * 1000, 3)
        if hit is not None and reveal is not None
        else None,
        "early_clicks": early,
        "misses": misses,
        "timed_out": timed_out,
        "passed": hit is not None and reveal is not None and not timed_out,
    }


def summarize(trials: list[dict[str, Any]]) -> dict[str, Any]:
    times: list[float] = [t["reaction_ms"] for t in trials if t["passed"]]
    timeouts = sum(t["timed_out"] for t in trials)
    p50 = round(median(times), 3) if times else None
    p95 = round(quantiles(times, n=20, method="inclusive")[-1], 3) if len(times) > 1 else p50

    return {
        "provider": trials[0]["provider"],
        "model": trials[0]["model"],
        "successes": len(times),
        "timeouts": timeouts,
        "no_hit": len(trials) - len(times) - timeouts,
        "early_clicks": sum(t["early_clicks"] for t in trials),
        "misses": sum(t["misses"] for t in trials),
        "reaction_ms": {"p50": p50, "p95": p95},
    }


if __name__ == "__main__":
    import tkinter as tk

    root = tk.Tk()
    root.title("RT target")
    root.geometry(f"{WIDTH}x{HEIGHT}+220+160")
    canvas = tk.Canvas(root, bg="white", highlightthickness=0)
    canvas.pack(fill="both", expand=True)
    canvas.wait_visibility()
    canvas.update_idletasks()
    prepare(canvas, Path(sys.argv[1]), int(sys.argv[2]))
    root.mainloop()
