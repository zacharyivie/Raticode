# Performance fixtures

These probes use generated data and test doubles. They never launch a provider or a user workflow. The baseline is commit `9aacc8e1a48004480ba0723c928ee0aaea7cecfc`; recorded samples are in `results/performance-2026-09-14.json`.

From the repository root:

```sh
uv sync --extra dev
node benchmarks/git_performance.cjs
```

`benchmarks/brain_passages.py COPY_OF_A_BRAIN` indexes a copy of a folder of notes in a throwaway data folder and times what the Second Brain view downloads: the library snapshot after a change, and the `passages` it fetches for every document on the first load and for one changed document. Point it at a copy, because opening a brain writes into its folder and the probe edits files to give documents stored versions. `results/brain-passages-2026-11-24.json` has the samples from an 814-document brain, before and after the snapshot stopped carrying passages: a poll after one change went from 20.1 MB (about 136 ms to build, 73 ms to encode, 38 ms to parse) to 3.1 MB plus 13 KB of passages (about 139 ms, 13 ms and 5 ms). The first load now fetches the passages separately, 16.8 MB in about 130 ms plus 64 ms to encode and 31 ms to parse, after the document list is already on screen.

`PYTHONPATH=src .venv/bin/python benchmarks/rattish_loop_run.py [STEPS]` times a workflow run whose count loop runs STEPS `bash-command` steps of `echo hi` (default 1,000) against a throwaway data folder, through the same `run_rattish_file` the app uses. Each step really starts a shell. Run it with `RATICODE_AGENT_SLICE` unset inside a Rem turn, or every step fails trying to reach the user session bus. `results/rattish-loop-run-2026-11-26.json` has the samples: 282 s before a running run's record was saved at most once a second and checked only for what changed, about 4 s after. `results/rattish-loop-run-journal-2026-11-26.json` shows the run journal, which adds each finished step to `RUN_ID.journal` at once, keeps it at about 3.5 s, and how many steps a resume runs again after the runner is killed at step 600: 0 or 1 with the journal, up to 601 without.

`PYTHONPATH=src .venv/bin/python scripts/benchmark-review-receipts.py [rem-home.sqlite3]` compares the size of the review receipts Rem sends a reviewer as raw tool traces with one entry per tool call, using the worker traces of recent runs. It opens the database read-only; without a path it reads `rem-home.sqlite3` in the standard Raticode data folder.

The Git probe uses a temporary real repository and the production Git runner, with ten unchanged 7 kB files. It records five warm concurrent refreshes and counts subprocesses. It does not invoke any user's Git repository.

For Chromium measurements, select the repository's Node version before npm:

```sh
source /home/doonk/.nvm/nvm.sh
nvm use
cd frontend
npm ci --include=dev
npm exec vite -- build --config benchmarks/vite.config.js
PERF_RESULT=/tmp/editor-performance.json node benchmarks/run.cjs
PERF_SPLIT=1 PERF_RESULT=/tmp/editor-split.json node benchmarks/run.cjs
PERF_SCALE=3 PERF_AVATAR=1 node benchmarks/run.cjs
```

The fixture mounts ten persistent text tabs. One holds 2,000,000 characters. `editorOpenMs` is the time from page navigation until that file's text is on screen, which includes loading Monaco's lazy chunk. It measures 80 Monaco edits, full-document reads and React commits; immediately saves and checks the exact contents; measures Git requests over 2.3 seconds; and opens another tab. It then decodes the four avatar bitmaps five times and disposes each bitmap. Renderer CPU covers that combined sequence. Retained heap comes from Chromium after an explicit garbage collection. The earlier `heapBytes` sample is not collected after GC and should not support a memory claim. Rendering uses Xvfb and software graphics, not a physical GPU. On Linux, `run.cjs` starts Electron on its own hidden Xvfb display; a plain `xvfb-run` would not hide it on a Wayland desktop.

For a before/after comparison, use the same benchmark files and dependencies in a separate checkout of the baseline commit. Alternate before and after process launches. The recorded results contain three runs per variant. Dynamic module URLs are incidental ephemeral loopback URLs. The split check opens a second pane and requires exactly two idle Git refreshes, keeping keyboard focus separate from visibility. Avatar checks capture all four poses at the requested device scale and at 100% and 150% zoom.

`frontend/benchmarks/bundle-budget.js` enforces a 1,000,000-byte entry budget and a 3,600,000-byte Monaco budget during the normal production build. The Monaco budget counts the `monaco` chunk plus the Monaco code it imports; with Monaco 0.57 that measured 3,472,628 bytes (0.52 measured 2,960,247). `frontend/dev/monaco-patches.js` stops Monaco's language features from lazily loading nearly every other editor feature in a chunk this budget would not count. Other lazy chunks, including `App`, have no size limit. All limits use uncompressed JavaScript bytes. The ordinary Vite warning is advisory; this plugin fails builds that exceed their budgets.

`bash scripts/build-avatar-assets.sh` regenerates aligned 224 and 336 pixel delivery images using ImageMagick, preserving the original artwork and background filter.

`PYTHONPATH=src .venv/bin/python benchmarks/kanban_ticket_change.py [COPY_OF_A_DATA_FOLDER]` times one board field change (a priority edit) as the desktop's ticket route answers it: with the whole board and self-work view, as every change was answered before, and with `?only=ticket`, the changed ticket alone, as the board's own changes now ask. Each sample times the write and building the answer apart. Point it at a copy of `rem-home.sqlite3` and `usage.sqlite3` (take one with `VACUUM INTO`, which doesn't block the running app), since it edits a ticket; without a folder it builds boards of 100, 1,000 and 3,000 tickets. `results/kanban-ticket-change-2026-12-04.json` has the samples: on a copy of the maintainer's 917-ticket store, building the answer took 145 ms and 447 KB with the whole board and 4.7 ms and 3 KB with one ticket; on generated boards the whole board took 8, 62 and 90 ms and one ticket under 1 ms at every size. The write itself (about 10 to 130 ms on a busy machine, mostly SQLite's commit) is the same either way, and the board no longer waits for it to show a change.
