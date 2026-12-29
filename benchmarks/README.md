# Performance fixtures

The Git and editor probes use generated data and test doubles. They never launch a provider or a user workflow. The baseline is commit `9aacc8e1a48004480ba0723c928ee0aaea7cecfc`; recorded samples are in `results/performance-2026-09-14.json`.

From the repository root:

```sh
uv sync --extra dev
node benchmarks/git_performance.cjs
```

`benchmarks/brain_passages.py COPY_OF_A_BRAIN` indexes a copy of a folder of notes in a throwaway data folder and times what the Second Brain view downloads: the library snapshot after a change, and the `passages` it fetches for every document on the first load and for one changed document. Point it at a copy, because opening a brain writes into its folder and the probe edits files to give documents stored versions. `results/brain-passages-2026-11-24.json` has the samples from an 814-document brain, before and after the snapshot stopped carrying passages: a poll after one change went from 20.1 MB (about 136 ms to build, 73 ms to encode, 38 ms to parse) to 3.1 MB plus 13 KB of passages (about 139 ms, 13 ms and 5 ms). The first load now fetches the passages separately, 16.8 MB in about 130 ms plus 64 ms to encode and 31 ms to parse, after the document list is already on screen.

`PYTHONPATH=src .venv/bin/python benchmarks/rattish_loop_run.py [STEPS]` times a workflow run whose count loop runs STEPS `bash-command` steps of `echo hi` (default 1,000) against a throwaway data folder, through the same `run_rattish_file` the app uses. Each step really starts a shell. Run it with `RATICODE_AGENT_SLICE` unset inside a Rem turn, or every step fails trying to reach the user session bus. `results/rattish-loop-run-2026-11-26.json` has the samples: 282 s before a running run's record was saved at most once a second and checked only for what changed, about 4 s after. `results/rattish-loop-run-journal-2026-11-26.json` shows the run journal, which adds each finished step to `RUN_ID.journal` at once, keeps it at about 3.5 s, and how many steps a resume runs again after the runner is killed at step 600: 0 or 1 with the journal, up to 601 without.

`python benchmarks/rem_retrieval.py --old SRC COPY --new SRC COPY` compares what Rem retrieves for a chat reply (recall, and the Second Brain search) between two revisions, each on its own private copy of a data folder. Both answer the same real message right after each other, so a busy computer slows both, and it counts how many results were identical. Never name the live folder: it writes to the store. It prints times and counts, never message text. `results/rem-retrieval-2026-12-22.json` has the samples from a store with 2,480 runs and 10,023 chat messages, while other work kept the computer busy. With recall reading only the fields it needs, recall after new activity went from a median of 2.98 s to 0.67 s on the 16 newest messages and from 4.16 s to 0.94 s on 16 others. The Second Brain search went from 0.84 s to 0.58 s and from 1.31 s to 0.80 s by ranking three ways at once, for the same CPU time. Every result was identical.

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

`frontend/benchmarks/git-changes.cjs` times the project sidebar when a project has thousands of Git changes. After `npm run build`, run it from `frontend/`:

```sh
PERF_CHANGES=11687 PERF_RESULT=/tmp/git-changes.json node_modules/.bin/electron --no-sandbox benchmarks/git-changes.cjs
```

It sends real key and mouse input to the production build (`PERF_DIST` picks another one) with a made-up project (`git-changes-fixture.cjs`, served by `git-changes-preload.cjs`), and times each action to the next paint: arrow keys in the file tree, opening a folder, opening Changes and staging a file. It also records the window's CPU time per action, how busy the window is while nothing happens, the Git marks in the tree, and a jump to the last change. A run takes about 30 seconds, and a build too slow to finish leaves the steps it reached in `PERF_RESULT`. `results/git-changes-2026-12-22.json` has three paired rounds at 0, 200, 2,000 and 11,687 changes (the count in the maintainer's notes project), before and after the tree looked changes up by path and Changes drew only the rows near the visible part. At 11,687 changes, an arrow key with every folder closed went from 1,627 to 22 ms of CPU, and the idle window from 91% to 8% busy.

`frontend/benchmarks/bundle-budget.js` enforces a 1,000,000-byte entry budget and a 3,600,000-byte Monaco budget during the normal production build. The Monaco budget counts the `monaco` chunk plus the Monaco code it imports; with Monaco 0.57 that measured 3,472,628 bytes (0.52 measured 2,960,247). `frontend/dev/monaco-patches.js` stops Monaco's language features from lazily loading nearly every other editor feature in a chunk this budget would not count. Other lazy chunks, including `App`, have no size limit. All limits use uncompressed JavaScript bytes. The ordinary Vite warning is advisory; this plugin fails builds that exceed their budgets.

`bash scripts/build-avatar-assets.sh` regenerates aligned 224 and 336 pixel delivery images using ImageMagick, preserving the original artwork and background filter.

`PYTHONPATH=src .venv/bin/python benchmarks/kanban_ticket_change.py [COPY_OF_A_DATA_FOLDER]` times one board field change (a priority edit) as the desktop's ticket route answers it: with the whole board and self-work view, as every change was answered before, and with `?only=ticket`, the changed ticket alone, as the board's own changes now ask. Each sample times the write and building the answer apart. Point it at a copy of `rem-home.sqlite3` and `usage.sqlite3` (take one with `VACUUM INTO`, which doesn't block the running app), since it edits a ticket; without a folder it builds boards of 100, 1,000 and 3,000 tickets. `results/kanban-ticket-change-2026-12-04.json` has the samples: on a copy of the maintainer's 917-ticket store, building the answer took 145 ms and 447 KB with the whole board and 4.7 ms and 3 KB with one ticket; on generated boards the whole board took 8, 62 and 90 ms and one ticket under 1 ms at every size. The write itself (about 10 to 130 ms on a busy machine, mostly SQLite's commit) is the same either way, and the board no longer waits for it to show a change.

`.venv/bin/python benchmarks/workflow_list.py --before OTHER_CHECKOUT/src [--data DATA_FOLDER]` times the workflow list the desktop window reads at launch and every 2 seconds, on Linux. It starts the real backend as Electron does, asks for the list as soon as the backend is ready, then polls it while a second client asks for `/api/health` every 25 ms, which shows how long other requests wait. Runs alternate between the two checkouts, and the probe fails unless both list the same workflows. `--data` reads a real data folder's registry and copies only the workflow files it names into a throwaway folder; without it the probe generates `--workflows N` from the installed starters, one in eight broken. `results/workflow-list-2026-12-22.json` has the samples from a copy of the maintainer's registry (112 workflows listed, 45 of them broken or missing) and from 200 generated ones, on a machine at a load average of about 45 on 16 cores: on the copy, the first list after launch went from 3,210 ms of CPU and 4.2 s to 170 ms and 0.16 s, and a later read from 383 ms to 74 ms. The generated run overlapped other tests at a load average of up to 80, so read its CPU time: 12,810 ms to 230 ms for the first list, since the old code parsed every file again on each read past 128 workflows. `ready_ms` varies with disk and load, not with this change.

`PYTHONPATH=src .venv/bin/python benchmarks/rem_saved_threads.py [COPY_OF_A_DATA_FOLDER]` times Rem's scheduling loop, which runs four times a second, with eight tasks under way, plus one save of a run, one read of Rem's settings and a workflow scan of this repository beside the running loop. Point it at a copy of `rem-home.sqlite3`, since it changes runs; without a folder it fills stores with 100, 1,000 and 3,000 threads in the window. To compare two commits, run it with each one's `src` as `PYTHONPATH`, in turns. `results/rem-saved-threads-2026-12-22.json` has the samples from before and after the window's thread list left Rem's config, where every run saved a copy of it. On copies of the maintainer's store with 3,116 threads, the median CPU time of a pass went from 166 ms to 14 ms, of a run save from 66 ms to 45 ms and of a settings read from 11 ms to 1.2 ms. On generated stores a pass took 9, 35 and 102 ms before and 5 to 6 ms at every size after.

`PYTHONPATH=src .venv/bin/python benchmarks/device_file_stream.py` times what a paired phone waits for: a real desktop listener and a phone's side of both protocols in one process, through a local proxy with the round trip and rate of each network. It takes about a minute. Before file streams a phone fetched a whole file, 16 KiB for each round trip, before it could show any of it. `results/device-file-stream-2026-12-28.json` has the samples for an 8 MiB video: on Wi-Fi (4 ms, 300 Mbit/s) 9.4 s before, and after a thumbnail in 25 ms, playback's first 512 KiB in 37 ms, a seek in 22 ms and the whole file in 233 ms, where the network alone needs 228 ms. Over a 40 ms, 50 Mbit/s link it was 28.5 s before, and 61 ms, 179 ms, 127 ms and 1.4 s after. The phone's own work isn't counted on either side, and drawing a thumbnail the first time comes on top: the benchmark answers in the desktop window's place.

## RT Computer Use calls by provider and model

**Offline verification** uses fake provider turns, a simulated desktop and a controlled clock. Run from the repository root. Neither test starts Electron or spends provider allowance. The second test uses the desktop service on loopback.

```sh
nvm use
PYTHONPATH=src .venv/bin/python -m pytest -v tests/unit/test_computer_use_live.py
node --test --test-name-pattern='benchmark timings' frontend/electron/tests/computer-desktop.test.cjs
```

**Live runs spend each provider's allowance.** `.venv/bin/python benchmarks/computer_use_live.py OUTDIR PROVIDER[:MODEL] ...` runs one thread turn per selection with only Computer on. On a hidden display, the model reads a six-digit code drawn as pixels, types it and presses Submit. A stand-in answers on-screen approvals through the admin route. `RATICODE_COMPUTER_LIVE_SECONDS` caps each turn (default 240) and `RATICODE_COMPUTER_LIVE_PROMPT` replaces the prompt.

`OUTDIR/<provider>[-<model>]/summary.json` and the combined `OUTDIR/summary.json` include `passed` (the submitted code matched), `seconds` (the whole provider turn, excluding target setup and the final screen capture) and `computer_tool_calls` (the count inferred from provider traces). Traces can omit calls. Use the length of `computer_calls` for the count that reached the desktop controller.

Only the benchmark host times the controller. Each entry in `computer_calls` describes one call, in start order. A batch counts once.

| Field | Measurement |
| --- | --- |
| `action`, `outcome` | Computer action or `unknown`, and `ok`, `stopped`, `paused`, `observation_error`, `error` or `incomplete`. A call still running at the end of the turn is timed up to the snapshot. |
| `start_ms`, `duration_ms` | Start relative to the first call and elapsed time from controller entry to return or error, on the desktop's monotonic clock. |
| `approvals`, `approval_ms` | Each approval's kind and duration, plus the sum for the call. Timing runs from opening to closing the prompt, including the stand-in's polling delay. |
| `desktop_ms` | Duration minus approval time. Includes desktop waits, capture and encoding when requested. |
| `image_bytes`, `image_unchanged` | Image size before base64 expansion. Text replies and skipped images count zero bytes. A suppressed repeat sets `image_unchanged` to true. |
| `gap_ms` | Time since the last outstanding call finished. The first gap is null. Overlapping calls have zero gap. |

Gaps can include transport, provider processing and other work. These measurements cannot isolate model latency. Summing call durations can double-count overlaps and misses startup and the final reply.

Timing fields omit pixels, input text, credentials and error messages. Keep the live output folder private. The existing summaries include the code, typed text, replies and approval prompts, and the host also writes events, a final screenshot and connection details. If the final screenshot fails, the benchmark records the failure in `errors`, keeps the task result and timings, and continues with the next model.

### Reaction time on the hidden display

Without `--reaction`, the six-digit pixel-code check and its output stay the same. To check reaction timing offline, run the pytest command above. `test_seeded_reaction_trials` drives the callbacks in `computer_reaction.py` with a scripted clock and clicks. It needs no display or provider.

**Live trials spend provider allowance.** This example runs four turns per selection. Use a fresh output folder because the benchmark replaces each selection's folder.

```sh
.venv/bin/python benchmarks/computer_use_live.py --reaction --seed 7 --trials 4 OUTDIR PROVIDER[:MODEL] ...
```

The target opens blank. When the turn starts, the runner signals the window to draw a blue square after one second. Each selection gets the same sequence of positions, starting with the given seed and adding one per trial. Defaults are seed 0 and one trial. Reaction trials use their own prompt and the same `RATICODE_COMPUTER_LIVE_SECONDS` limit.

Each `trial-N/summary.json` under the selection records the seed and the square's top-left corner and size in canvas pixels. The target and runner use Python's monotonic clock.

| Field | Measurement |
| --- | --- |
| `reveal_ms`, `correct_click_ms` | Milliseconds from turn start to Tk finishing the square's redraw and to the first left-button press inside it, respectively. Missing events are null. |
| `reaction_ms` | Correct click minus reveal. This includes observation, provider decisions and any approvals during that interval. The square turns green on a hit. |
| `early_clicks`, `misses` | Left presses on the blank canvas and presses outside the revealed square before the first hit. Neither ends the trial. |
| `seconds`, `computer_calls` | Whole turn including the final reply, and the existing per-call measurements above. Call offsets use the first controller call as their origin. |

Scoring stops at turn end or the time limit, whichever comes first. A turn that times out counts as a timeout even if it clicked correctly before the limit. The selection's `summary.json` and `OUTDIR/summary.json` include the trials, totals for early clicks and misses, and separate counts for `successes`, `timeouts` and other turns without a correct click (`no_hit`). Each selection's `reaction_ms` gives p50 and p95 across successful trials only, with linear interpolation between samples. Both are null with no successes.

### Queued live voice instructions

`--voice` times the step from Rem taking an instruction to its first input. **It spends provider allowance.**

```sh
.venv/bin/python benchmarks/computer_use_live.py --voice --seed 1 --trials 3 OUTDIR PROVIDER[:MODEL] ...
```

Each trial starts live voice on the hidden display with four queued instructions, such as "click the green square once", and runs one worker turn through them. `computer_voice_steps.py` draws the four squares and records each click. The seed sets both the order asked and the order on screen. The host ends live voice when the queue is empty.

`steps` has one entry per instruction: `ms` from the start of `computer_next` to the start of the next `computer_act`, and `looks`, the `computer_observe` calls in between. `passed` means the squares were clicked in the order asked. The clock covers the desktop's look, transport and the provider's decision, but not speech, Rem's reply or the start of the turn. To compare two commits, copy the benchmark and host files into a checkout of the older one and run both at the same time with the same seeds.

[Paired samples](results/computer-voice-steps-2026-12-22.json) from 22 December 2026, before (`61c52bde`) and after instructions arrived with a look. Codex ran `gpt-6.1-terra` for six turns and 24 instructions a side, Claude Code `claude-sonnet-5-6` for four turns and 16. In `61c52bde`, live voice with Claude Code couldn't reach the Computer tools at all, so its "before" checkout also had that one fix (`turn_grant_files`).

| Measurement | Codex before | Codex after | Claude before | Claude after |
| --- | ---: | ---: | ---: | ---: |
| Take to first input, p50 | 4,642 ms | 2,718 ms | 1,955 ms | 2,184 ms |
| Take to first input, p90 | 7,115 ms | 4,382 ms | 3,719 ms | 2,575 ms |
| First instruction of a turn, median | 6,174 ms | 2,799 ms | 3,597 ms | 2,143 ms |
| Later instructions, median | 4,153 ms | 2,688 ms | 1,845 ms | 2,192 ms |
| Looks asked for before acting | 18 | 0 | 4 | 0 |
| Whole turn, median | 50.3 s | 38.7 s | 26.1 s | 26.5 s |
| Turns with every click correct | 6 of 6 | 6 of 6 | 4 of 4 | 4 of 4 |

The median paired ratio was 0.61 with Codex (95% bootstrap interval 0.49 to 0.70, resampling whole turns) and 1.09 with Claude Code (1.01 to 1.16), which rarely asked for a look after its first instruction. The computer was busy (load average 37 to 42 on 16 cores), so compare the columns with each other rather than with other runs.

The benchmark starts its own Xvfb on a display number Xvfb picks as free, so no other test's window can appear on it.

## RT Computer Use screenshot comparison

Run from the repository root with local Git history. This uses a simulated display and starts no provider.

```sh
nvm use
node benchmarks/computer_digest.cjs
```

The benchmark compares the controller at `d960b70fab0f` with the working copy. Each receives the same fixed BGRA frame, an empty window list and a stub encoder. After the first image, every `observe` with `imageOnChange` must return `imageUnchanged: true` and no image.

The timer starts just before queuing a `setImmediate` callback and calling `observe`. Callback delay measures when the event loop runs that callback. Observation time measures when the controller returns, independently of the callback. These timings exclude real screen capture, JPEG encoding and provider latency.

[Recorded medians](results/computer-digest-2026-12-16.json) in milliseconds on Node 22.23.4, with five warmups per controller and 31 pairs alternating which controller went first.

| Screen | Callback before | Callback after | Delay reduction | Observation before | Observation after |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1920 × 1080 | 13.992 | 1.843 | 86.83% | 13.966 | 14.105 |
| 3840 × 2160 | 55.530 | 1.836 | 96.69% | 55.509 | 55.927 |

### Overlapping restricted windows

Run `node benchmarks/computer_digest.cjs --masks` after `nvm use` to compare the working copy with `148668abd580`. Both controllers see 32 restricted windows covering the same 3840 × 2160 display. The benchmark resets the frame before each timer starts and compares every byte with the pinned controller's masked frame after timing. It uses the same simulated capture, encoder and `imageOnChange` checks as above.

[Recorded samples](results/computer-masks-2026-12-16.json) on Node 22.23.4, with five warmups per controller and 31 pairs alternating which controller went first. All frames matched.

| Median | Before | After | Reduction |
| --- | ---: | ---: | ---: |
| Observation time | 122.587 ms | 59.211 ms | 51.70% |
| Callback delay | 66.929 ms | 0.296 ms | 99.56% |

## RT Computer Use JPEG preparation

Run `node benchmarks/computer_jpeg.cjs` from the repository root after `nvm use`. The probe alternates the encoder at `83f9994f91f5` with the working copy on the same simulated BGRA frame. It checks every output pixel and verifies that the source stays intact.

Each timer starts just before the probe queues a `setImmediate` callback and calls the encoder. Preparation ends at entry to `createFromBitmap`. Callback delay ends when the queued callback runs. The probe stubs native image calls and excludes screen capture, resizing and JPEG compression.

[Recorded medians](results/computer-jpeg-2026-12-17.json) in milliseconds on Node 22.23.4, with five warmups per encoder and 31 pairs alternating which encoder went first.

| Screen | Preparation before | Preparation after | Callback before | Callback after |
| --- | ---: | ---: | ---: | ---: |
| 1920 × 1080 | 2.276 | 2.596 | 2.313 | 0.318 |
| 3840 × 2160 | 9.265 | 8.966 | 9.310 | 0.557 |

## RT Computer Use on a hidden X11 display

Run from the repository root on Linux with Xvfb, `ip`, `unshare`, unprivileged user namespaces and the local Git history for the comparison. No provider starts. Only the overlay checks start Electron.

```sh
nvm use
unshare -Urn sh -ec 'ip link set lo up; exec node benchmarks/computer_x11.cjs'
```

The benchmark starts one 640 × 480 Xvfb display in the private network namespace. It uses TCP over loopback because the sandbox blocks Unix sockets. It creates 12 visible windows with titles, classes and process IDs and sets the window manager's stacking and focus properties. Both drivers use the same X11 client code and control logic. After five warmups per driver, the benchmark runs 40 pairs, alternating which driver goes first.

A scan times `driver.windows()`. The concurrent driver checks visibility in groups of four windows and reads up to five details per visible window at once, for at most 20 outstanding requests per scan. An action times a pointer move through `createComputerControl.handle()`, including the program checks, XTEST input, 150 ms wait, second scan, screen capture and masking. Timing ends before JPEG encoding. Each sample checks the window order, focus, pointer position and masked pixels.

[Recorded samples](results/computer-x11-2026-12-16.json) on Node 22.23.4 gave these medians. Desktop timings will vary with transport and load.

| Measurement | Sequential (`3b11b117d96b`) | Concurrent |
| --- | ---: | ---: |
| Window scan | 2.465 ms | 0.908 ms |
| Move to observation | 157.508 ms | 154.016 ms |

### Guarded edits and window changes

```sh
unshare -Urn sh -ec 'ip link set lo up; exec node benchmarks/computer_x11.cjs --reaction'
```

This runs 30 alternating pairs after two warmups on the same hidden display. It compares the controller at `8191f46e3e7c` with the current controller. Both use the current X11 driver. The earlier controller sends click, Ctrl+A and typing separately. It also runs the same edit in a single unguarded batch as a control, reported as `unguardedEdit`. The current controller uses one `sameWindow` batch. Each call ends with a masked screenshot. The fixture checks the receiving window, click coordinates and key sequence. An extra guarded batch switches focus to another Notes window after the click and checks that no keys arrive.

The `type64` sample measures one 64-character input without a screenshot. A separate interruption check moves focus to the restricted window after the first character of "notes". The original window must receive just "n" and no later key may arrive at either window.

The output reports median and nearest-rank p95 milliseconds. `firstClick` measures request to button press at the fixture, and `edit` measures request through the last masked capture. `title` and `focus` measure the time from requesting an X11 property change to receiving verified window details, with the change scheduled 25 to 84 ms into a one-second wait. `stop` measures cancellation of a pending wait. Approvals are immediate. The timings exclude JPEG encoding, application rendering, provider time and transport to the provider.

### Move with the desktop overlay

With Electron installed in `frontend/`, run the pixel test and the timed comparison separately.

```sh
unshare -Urn sh -ec 'ip link set lo up; exec node benchmarks/computer_x11.cjs --check-overlay'
unshare -Urn sh -ec 'ip link set lo up; exec node benchmarks/computer_x11.cjs --overlay'
```

The pixel test checks the first click and a second click with the mark window already loaded. It checks that screenshots omit the ring and label, that teaching marks last until a screenshot or expiry, and that **Stop** cancels capture after a click.

The comparison runs the controller from `6285d92183e1` and the current controller against the same Electron bar, mark window and X11 driver on one hidden 640 × 480 display. Both move between two points four pixels apart. Each sample checks that the overlay drew a mark and that the entire mark area is clear in the returned image. Timing starts before the action and ends when the masked image returns, before JPEG encoding.

After five warmups per controller, [40 pairs in alternating order](results/computer-x11-overlay-2026-12-16.json) on Electron 45.7.0 gave a median of **243.14 ms before** and **161.61 ms after**. Hiding the ring during the 150 ms settling interval saved 81.53 ms in this run.

### Move followed by a 500 ms wait

Add `--wait` to compare the control code at `a58ee9978b8e` with the current code. Both use the current X11 driver.

```sh
unshare -Urn sh -ec 'ip link set lo up; exec node benchmarks/computer_x11.cjs --wait'
```

The [40 paired samples](results/computer-x11-wait-2026-12-16.json) on Node 22.23.4 gave a median of 654.6 ms before and 504.6 ms after. Each batch moved the pointer, waited 500 ms and returned a masked screenshot. The wait now covers the 150 ms settling interval after the move. Each sample checks both actions completed, the returned pointer position, the hidden title and pixels inside and outside the masked window.

### Waiting for a window title

Run this comparison after `nvm use` with the same Xvfb setup.

```sh
unshare -Urn sh -ec 'ip link set lo up; exec node benchmarks/computer_x11.cjs --title-wait'
```

The controller at `4e1d4f704a3b` and the working copy each wait one second for "Saved" on the same X11 driver. The 64 managed windows keep their titles throughout. Timing includes the first scan and the text reply. Counts include all reads from scans started before the reply, even if they finish later. Each run checks the window list, focused title and absence of screenshots.

After one warmup each, [six pairs in alternating order](results/computer-x11-title-wait-2026-12-17.json) gave these medians.

| Measurement | Before | After |
| --- | ---: | ---: |
| Full scans | 9 | 3 |
| Title reads | 576 | 204.5 |
| Elapsed time | 1,001.349 ms | 1,001.014 ms |

The timeout stays at one second. X11 round trips affect how many polls fit in the last 10 ms. The simulated clock in `frontend/electron/tests/computer-x11.test.cjs` exercises every poll.

### 1080p screenshot capture

```sh
unshare -Urn sh -ec 'ip link set lo up; exec node benchmarks/computer_x11.cjs --capture'
```

Both runs use the same RT Computer Use driver and one hidden 1920 × 1080 Xvfb display. Only the X11 client changes. After five warmups per client, the benchmark alternates which client goes first for 40 pairs. It times `driver.capture()` through delivery of the BGRA pixels, before encoding, then checks every frame against the first one.

The [capture times and socket chunk sizes](results/computer-x11-capture-2026-12-16.json) on Node 22.23.4 show a median of 101.49 ms at `d0927ae098dc` and 6.99 ms with one copy per fragmented reply. Chunks ranged from 32 bytes to 64 KiB on private TCP loopback. The most common size was 64 KiB for both clients. Desktop timings depend on transport and load.

For fixed 32 KiB and 64 KiB chunks, `node --test frontend/electron/tests/x11-client.test.cjs` counts bytes copied during assembly and checks the entire 8,294,432-byte reply.

### 4K screenshot capture

```sh
unshare -Urn sh -ec 'ip link set lo up; exec node benchmarks/computer_x11.cjs --capture-4k'
```

Both clients assembled the same 3840 × 2160 reply. The earlier client copied the pixels again before handing them to the driver. The current client returns a view starting after the 32-byte header.

| Measurement | `5de54ac25cd4` | Pixel view |
| --- | ---: | ---: |
| Bytes copied to assemble the reply | 33,177,632 | 33,177,632 |
| Additional bytes copied to deliver the pixels | 33,177,600 | 0 |
| Median capture time | 21.84 ms | 14.87 ms |

The [recorded samples](results/computer-x11-capture-4k-2026-12-16.json) used Node 22.23.4 on Linux 7.3.0-3-cachyos, an Intel Core i7-10700KF and one hidden Xvfb 21.1.25 display over private TCP loopback. After five warmups per client, 40 pairs alternated which client went first. Each sample timed `driver.capture()` through BGRA delivery, before masking or JPEG encoding. Every frame matched the first byte for byte.

One extra untimed capture per client counted full-frame `Buffer.concat` outputs for assembly and `Buffer.from(Buffer)` outputs for pixel delivery. The counts exclude socket traffic and the encoder's private copy.

## Python waits in the backend

`PYTHONPATH=src .venv/bin/python benchmarks/backend_python_waits.py [COPY_OF_A_DATA_FOLDER]` times what an open Second Brain page and a connected phone ask the backend for again and again: the CPU time, the wall time and the time other threads wait for Python meanwhile, counted by the watch behind the `gofer.core.python_busy` warning. Without a folder it times the phone's reads on a generated store of 300 shared threads. With one that holds a copy of `second-brains/library.sqlite3`, it times the Second Brain reads. `--only minute` picks the reads whose name has that word, and `--json` prints the samples. To compare two commits, run it with each one's `src` as `PYTHONPATH` at the same time, so other work slows both alike.

[`results/backend-python-waits-2026-12-22.json`](results/backend-python-waits-2026-12-22.json) has the samples from before and after three changes: the minute's health check compares file answers instead of rebuilding the library, thread polls keep each thread's ID and list fields, and a phone sync reads one page of threads. Load average was about 40 on 16 threads.
