"""A small Tk window for RT Computer Use's real-display checks.

It shows a code drawn on a canvas (pixels only: no text a screen reader or window
title carries), a field and a Submit button. Submit writes what was typed to the
file named first on the command line. Run: python3 computer-target.py OUT CODE
"""

import json
import sys
import tkinter as tk

out, code = sys.argv[1], sys.argv[2]
root = tk.Tk()
root.title("RT target")
root.geometry("640x420+220+160")
canvas = tk.Canvas(root, width=600, height=130, bg="white", highlightthickness=0)
canvas.pack(pady=10)
canvas.create_text(300, 65, text=code, font=("DejaVu Sans", 54, "bold"), fill="#1d4ed8")
tk.Label(root, text="Type the code shown above, then press Submit", font=("DejaVu Sans", 13)).pack()
entry = tk.Entry(root, font=("DejaVu Sans", 22), width=12)
entry.pack(pady=10)
status = tk.Label(root, text="", font=("DejaVu Sans", 13))


def submit() -> None:
    with open(out, "w", encoding="utf-8") as handle:
        json.dump({"typed": entry.get()}, handle)
    status.config(text="Submitted")


tk.Button(root, text="Submit", font=("DejaVu Sans", 16), command=submit).pack()
status.pack(pady=6)
root.mainloop()
