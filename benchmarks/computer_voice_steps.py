"""Four spoken instructions for the live RT Computer Use benchmark (--voice).

Run as a script it is the target: a small window with four coloured squares, drawn as
pixels only, that writes every click to OUT. Imported, it builds the instructions and
scores a turn: the time from Rem taking an instruction to its first input, and whether
the squares were clicked in the order asked. usage: python3 computer_voice_steps.py OUT SEED
"""

from __future__ import annotations

import json
import random
import statistics
import sys
from functools import partial
from pathlib import Path
from typing import Any

COLORS = {"red": "#dc2626", "green": "#16a34a", "blue": "#2563eb", "yellow": "#facc15"}
TITLE = "RT steps"
MESSAGE = "Live voice: continue with the instruction queue."
SIZE = 150


def order(seed: int) -> list[str]:
    """The colours to click, in the order asked."""
    return random.Random(seed).sample(sorted(COLORS), len(COLORS))


def instructions(seed: int) -> list[str]:
    return [f"In the {TITLE} window, click the {color} square once" for color in order(seed)]


def layout(seed: int) -> list[str]:
    """The colours from left to right, in another order than the one asked."""
    return random.Random(f"layout-{seed}").sample(sorted(COLORS), len(COLORS))


def score(calls: list[dict[str, Any]], clicks: list[str], seed: int) -> dict[str, Any]:
    """Per instruction, from the host's calls in start order: the time from computer_next's
    request to the next computer_act, and the looks asked for in between."""
    steps = []
    for index, call in enumerate(calls):
        if call["action"] != "next":
            continue
        looks = 0
        for later in calls[index + 1 :]:
            if later["action"] == "observe":
                looks += 1
            elif later["action"] == "act":
                steps.append({"ms": later["start_ms"] - call["start_ms"], "looks": looks})
                break
            elif later["action"] == "next":
                break
    return {
        "steps": steps,
        "calls": len(calls),
        "clicks": clicks,
        "asked": order(seed),
        "passed": clicks == order(seed),
    }


def summarize(trials: list[dict[str, Any]]) -> dict[str, Any]:
    steps = [step for trial in trials for step in trial["steps"]]
    times = sorted(step["ms"] for step in steps)
    return {
        "provider": trials[0]["provider"],
        "model": trials[0]["model"],
        "passed": sum(trial["passed"] for trial in trials),
        "turns": len(trials),
        "instructions": len(steps),
        "looks": sum(step["looks"] for step in steps),
        "take_to_input_ms": {
            "p50": round(statistics.median(times)) if times else None,
            "max": round(times[-1]) if times else None,
        },
        "seconds": [trial["seconds"] for trial in trials],
    }


def main() -> None:
    import tkinter as tk

    out, seed = Path(sys.argv[1]), int(sys.argv[2])
    clicks: list[str] = []
    root = tk.Tk()
    root.title(TITLE)
    root.geometry("680x240+180+160")
    canvas = tk.Canvas(root, width=680, height=240, bg="white", highlightthickness=0)
    canvas.pack()

    def press(color: str, _event: object) -> None:
        clicks.append(color)
        out.write_text(json.dumps(clicks), encoding="utf-8")

    for index, color in enumerate(layout(seed)):
        left = 16 + index * (SIZE + 16)
        square = canvas.create_rectangle(left, 40, left + SIZE, 40 + SIZE, fill=COLORS[color])
        canvas.tag_bind(square, "<Button-1>", partial(press, color))
    root.update()
    out.write_text("[]", encoding="utf-8")
    root.mainloop()


if __name__ == "__main__":
    main()
